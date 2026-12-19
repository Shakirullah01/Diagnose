"""Synthetic cases for specialist-confirmed facts, queue decisions and actual services."""

from datetime import date
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from children.models import Child, ChildProfile
from surveys.care import identity
from surveys.constants import KID_CATEGORY_CODES, STATUS_NORMAL, STATUS_RISK
from surveys.models import CareCase, ChildQueueState, QueueStateEvent, SurveySession, SurveyType
from surveys.queue_state import enrich_decision, states_for


def kid_statuses(**overrides):
    return dict.fromkeys(KID_CATEGORY_CODES, STATUS_NORMAL) | overrides


class SpecialistQueueStateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parent = User.objects.create_user("synthetic-family@example.org")
        cls.specialist = User.objects.create_user("synthetic-specialist@example.org", role="specialist")
        cls.colleague = User.objects.create_user("synthetic-colleague@example.org", role="specialist")
        cls.profile = ChildProfile.objects.create(
            parent=cls.parent, child_name="Тестовая анкета", birth_date=date(2025, 1, 1),
        )
        cls.survey, _ = SurveyType.objects.get_or_create(slug="kdi", defaults={"name": "KID"})

    def result(self, **changes):
        values = dict(
            user=self.parent, child_profile=self.profile, completed_at=timezone.now(),
            consent_to_send=True, survey_type=self.survey, child_age_months=11,
            per_category_status=kid_statuses(MOT=STATUS_RISK, COG=STATUS_RISK),
        )
        return SurveySession.objects.create(**(values | changes))

    def setUp(self):
        self.session = self.result()
        self.client.force_login(self.specialist)

    def post(self, action, session=None, reason="Синтетическое уточнение", **fields):
        return self.client.post(reverse("specialist_queue_change", args=[(session or self.session).pk]),
                                dict(action=action, reason=reason, **fields))

    def test_decision_persists_across_screenings_and_explicit_reset(self):
        payload = dict(choice="planned", reason="По итогам беседы")
        for _ in range(2):
            self.assertEqual(self.post("manual", **payload).status_code, 302)
        retest = self.result()
        state = states_for([retest])[identity(retest)]
        event = state.events.get()
        self.assertEqual((event.author, event.session, event.reason), (self.specialist, self.session, payload["reason"]))
        self.assertEqual(event.before["manual_choice"], "")
        self.assertEqual(event.after["manual_choice"], "planned")
        self.assertIsNotNone(event.created_at)
        decision = {"route": "review", "level": "", "label": "Требует решения", "high": 2, "affected": 2,
                    "attention": True, "reasons": ["Нужна проверка данных"], "codes": ["review_evidence"]}
        effective = enrich_decision(decision, state)
        self.assertEqual((effective["route"], effective["level"], effective["label"]), ("active", "planned", "Планово"))
        for key in ("high", "affected", "attention"):
            self.assertEqual(effective[key], decision[key])
        self.assertIn(payload["reason"], effective["reasons"][0])
        self.assertEqual(effective["codes"], ["manual_decision", "review_evidence"])
        self.assertEqual(decision["reasons"], ["Нужна проверка данных"])
        self.assertContains(self.client.get(reverse("specialist_case_detail", args=[retest.pk])), payload["reason"])
        self.assertEqual(self.post("reset", retest, reason="Появились новые результаты").status_code, 302)
        state.refresh_from_db()
        self.assertEqual(enrich_decision(decision, state), decision)
        self.assertEqual(state.events.count(), 2)
        self.assertEqual(state.events.first().before["manual_reason"], payload["reason"])
        retest.refresh_from_db()
        self.assertEqual(retest.status, SurveySession.STATUS_NEW)

    def test_every_manual_destination_maps_to_an_existing_section(self):
        for choice, route, level in (
            ("urgent", "active", "urgent"), ("soon", "active", "soon"), ("planned", "active", "planned"),
            ("review", "review", ""), ("speech", "speech", ""), ("outside", "normal", ""),
        ):
            with self.subTest(choice=choice):
                self.assertEqual(self.post("manual", choice=choice).status_code, 302)
                response = self.client.get(reverse("specialist_dashboard"), {"route": route})
                self.assertEqual(response.status_code, 200)
                row, = response.context["sections"][0]["rows"]
                self.assertEqual((row.decision["route"], row.decision["level"]), (route, level))

    def test_independent_tristate_facts_have_sources_and_history(self):
        self.post("fact", fact="skill_loss", value="yes", reason="Сообщение семьи")
        self.post("fact", fact="birth_diagnosis", value="no", reason="Выписка")
        self.post("fact", fact="birth_consequences", value="yes", reason="Заключение")
        retest = self.result()
        state = states_for([retest])[identity(retest)]
        self.assertEqual(state.facts, {"birth_diagnosis": False, "birth_consequences": True, "skill_loss": True})
        page = self.client.get(reverse("specialist_case_detail", args=[retest.pk]))
        for text in ("Сообщение семьи", "Выписка", "Заключение", self.specialist.email, "неизвестно → да"):
            self.assertContains(page, text)
        self.assertIn("skill_loss", page.context["decision"]["codes"])
        self.post("fact", retest, fact="skill_loss", value="unknown", reason="Сведения не подтверждены")
        state.refresh_from_db()
        self.assertIsNone(state.facts["skill_loss"])
        self.assertEqual(state.events.first().after, {"skill_loss": None})
        self.assertEqual(state.events.first().session, retest)

    def test_new_source_for_same_fact_is_recorded_once(self):
        for source in ("Документ семьи", "Ответ специалиста", "Ответ специалиста"):
            self.assertEqual(self.post("fact", fact="skill_loss", value="yes", reason=source).status_code, 302)
        self.assertEqual(list(QueueStateEvent.objects.values_list("reason", flat=True)),
                         ["Ответ специалиста", "Документ семьи"])
        self.assertIs(ChildQueueState.objects.get().skill_loss, True)

    def test_external_services_suspend_manual_route_but_never_create_calendar(self):
        self.post("manual", choice="soon")
        self.post("external_on", reason="Семья подтвердила начало занятий")
        self.post("external_on", reason="Семья подтвердила начало занятий")
        self.assertFalse(CareCase.objects.exists())
        retest = self.result()
        url = reverse("specialist_dashboard")
        self.assertNotContains(self.client.get(url), self.profile.child_name)
        external = self.client.get(url, {"route": "external"})
        self.assertContains(external, self.profile.child_name)
        self.assertNotContains(external, reverse("care_claim", args=[retest.pk]))
        self.assertEqual(self.client.post(reverse("care_claim", args=[retest.pk])).status_code, 302)
        self.assertFalse(CareCase.objects.exists())
        self.assertEqual(self.post("external_off", retest, reason="Занятия прекращены").status_code, 302)
        active = self.client.get(url, {"route": "active"})
        row, = active.context["sections"][0]["rows"]
        self.assertEqual(row.decision["level"], "soon")
        self.assertEqual(QueueStateEvent.objects.count(), 3)
        self.assertEqual(self.client.post(reverse("care_claim", args=[retest.pk])).status_code, 302)
        self.assertEqual(CareCase.objects.get().specialist, self.specialist)
        self.assertEqual(self.post("external_on").status_code, 400)
        self.assertFalse(ChildQueueState.objects.get().external_services)

    def test_all_actions_require_owner_even_when_posted_against_later_results(self):
        CareCase.objects.create(profile=self.profile, specialist=self.colleague)
        retest = self.result()
        for action, extra in (
            ("manual", {"choice": "urgent"}), ("reset", {}), ("fact", {"fact": "skill_loss", "value": "yes"}),
            ("external_on", {}), ("external_off", {}),
        ):
            with self.subTest(action=action):
                self.assertEqual(self.post(action, retest, **extra).status_code, 403)
        self.assertFalse(ChildQueueState.objects.exists())
        self.assertFalse(QueueStateEvent.objects.exists())
        self.client.force_login(self.colleague)
        self.assertEqual(self.post("manual", retest, choice="planned").status_code, 302)
        self.assertEqual(QueueStateEvent.objects.get().author, self.colleague)

    def test_consent_completion_role_method_and_csrf(self):
        url = reverse("specialist_queue_change", args=[self.session.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        for session in (self.result(consent_to_send=False), self.result(completed_at=None)):
            self.assertEqual(self.post("manual", session, choice="urgent").status_code, 404)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.specialist)
        self.assertEqual(strict.post(url, {"action": "manual", "choice": "urgent", "reason": "Источник"}).status_code, 403)
        for user in (None, self.parent):
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.assertEqual(self.post("manual", choice="planned").status_code, 302)
        self.assertFalse(ChildQueueState.objects.exists())
        self.assertFalse(QueueStateEvent.objects.exists())

    def test_bad_values_and_missing_reasons_write_nothing(self):
        for action, data in (
            ("manual", {"choice": "external"}), ("manual", {}), ("reset", {"reason": " "}),
            ("external_on", {"reason": ""}), ("external_off", {"reason": "x" * 1001}),
            ("fact", {"fact": "skill_loss", "value": "maybe"}), ("fact", {"fact": "manual_choice", "value": "yes"}),
            ("unknown", {}),
        ):
            with self.subTest(action=action, fields=data):
                self.assertEqual(self.post(action, **data).status_code, 400)
        self.assertFalse(ChildQueueState.objects.exists())
        self.assertFalse(QueueStateEvent.objects.exists())

    def test_state_and_audit_commit_together(self):
        with patch.object(QueueStateEvent.objects, "create", side_effect=IntegrityError("simulated failure")):
            with self.assertRaises(IntegrityError):
                self.post("manual", choice="soon")
        self.assertFalse(ChildQueueState.objects.exists())
        self.assertFalse(QueueStateEvent.objects.exists())

    def test_state_batch_uses_care_identity_and_one_query(self):
        legacy = Child.objects.create(parent=self.parent, first_name="Тест")
        profile_with_legacy = self.result(child=legacy)
        legacy_only = self.result(child_profile=None, child=legacy)
        guest_data = dict(user=None, child_profile=None, guest_child_profile_data={"child_name": "Тест"})
        guest1, guest2 = self.result(**guest_data), self.result(**guest_data)
        self.post("manual", profile_with_legacy, choice="urgent")
        self.post("manual", legacy_only, choice="planned")
        self.post("manual", guest1, choice="soon")
        with self.assertNumQueries(1):
            states = states_for([self.session, profile_with_legacy, legacy_only, guest1, guest2])
            self.assertEqual({k: v.manual_choice for k, v in states.items()},
                             {identity(self.session): "urgent", identity(legacy_only): "planned", identity(guest1): "soon"})
        with self.assertNumQueries(0):
            self.assertEqual(states_for([]), {})

    def test_database_guards_child_identity_and_valid_manual_state(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChildQueueState.objects.create()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChildQueueState.objects.create(profile=self.profile, intake_session=self.session)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChildQueueState.objects.create(profile=self.profile, manual_choice="fake", manual_reason="Источник")
        ChildQueueState.objects.create(profile=self.profile)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChildQueueState.objects.create(profile=self.profile)
