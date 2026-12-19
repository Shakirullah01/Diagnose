"""Synthetic family → specialist flows through the normal application URLs."""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from children.models import ChildProfile
from surveys.constants import STATUS_NORMAL, STATUS_RISK
from surveys.models import CareCase, SurveySession, SurveyType


class SharedQueueFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parent = User.objects.create_user("test-parent@example.invalid")
        cls.specialist = User.objects.create_user("spec@example.invalid", role="specialist")
        cls.other = User.objects.create_user("other@example.invalid", role="specialist")
        cls.profile = ChildProfile.objects.create(
            parent=cls.parent, child_name="Тестовая семья", birth_week=33,
            birth_date=timezone.localdate() - timedelta(days=215), gender="Женский",
        )
        cls.kid, _ = SurveyType.objects.get_or_create(slug="kdi", defaults={"name": "KID"})

    def screening(self, **kw):
        defaults = dict(survey_type=self.kid, child_profile=self.profile, user=self.parent,
                        completed_at=timezone.now(), child_age_months=7,
                        per_category_status=dict.fromkeys(("COG", "MOT", "LAN", "SEL", "SOC"), STATUS_NORMAL))
        return SurveySession.objects.create(**(defaults | kw))

    def test_parent_consent_freezes_inputs_and_reaches_specialist(self):
        result = self.screening()
        url = reverse("survey_result", args=["kdi", result.pk])
        detail = reverse("specialist_case_detail", args=[result.pk])
        self.client.force_login(self.specialist)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(url, {"consent": "1"}).status_code, 403)
        self.client.force_login(self.parent)
        self.assertEqual(self.client.post(url, {"consent": "1"}).status_code, 302)
        ChildProfile.objects.filter(pk=self.profile.pk).update(birth_week=39)
        self.assertEqual(self.client.post(url, {"consent": "1"}).status_code, 302)
        result.refresh_from_db()
        self.assertEqual(result.queue_intake["birth_week"], 33)
        self.client.force_login(self.specialist)
        self.assertContains(self.client.get(reverse("specialist_dashboard")), detail)
        self.assertContains(self.client.get(detail), "Требует решения")
        self.client.post(detail, {"action": "mark_viewed"})
        self.assertFalse(CareCase.objects.exists())
        self.assertEqual(self.client.post(reverse("care_claim", args=[result.pk])).status_code, 302)
        self.assertTrue(CareCase.objects.filter(profile=self.profile, specialist=self.specialist).exists())
        self.assertNotContains(self.client.get(reverse("specialist_dashboard")), detail)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.assertEqual(self.client.get(reverse("specialist_case_pdf", args=[result.pk])).status_code, 403)

    def test_guest_form_is_atomic_and_identical_names_stay_distinct(self):
        results = [self.screening(user=None, child_profile=None) for _ in range(2)]
        form = dict(child_name="Тестовый гость", birth_date=self.profile.birth_date.isoformat(),
                    gender="female", seizures="false", filled_by="mother", email="guest@example.invalid")
        for i, result in enumerate(results):
            submit = reverse("guest_specialist_submit", args=["kdi", result.pk])
            self.assertEqual(self.client.post(submit, {}).status_code, 200)
            result.refresh_from_db()
            self.assertFalse(result.consent_to_send)
            payload = dict(form, birth_week=34) if i == 0 else form
            self.assertEqual(self.client.post(submit, payload).status_code, 302)
            self.assertEqual(self.client.post(submit, dict(form, birth_week=39)).status_code, 302)
            result.refresh_from_db()
            self.assertEqual(result.queue_intake["birth_week"], 34 if i == 0 else None)
            self.assertTrue(result.consent_to_send)
        self.client.force_login(self.specialist)
        for result, route in zip(results, ("review", "normal")):
            page = self.client.get(reverse("specialist_dashboard"), {"route": route})
            self.assertContains(page, reverse("specialist_case_detail", args=[result.pk]))

    def test_private_and_later_comparisons_never_reach_specialist(self):
        private = self.screening(completed_at=timezone.now() - timedelta(days=20))
        now = self.screening(consent_to_send=True, previous_session=private)
        later = self.screening(consent_to_send=True, per_category_status={"MOT": STATUS_RISK})
        url = reverse("specialist_case_detail", args=[now.pk])
        self.client.force_login(self.specialist)
        self.assertNotContains(self.client.get(url), "Первый результат")
        now.previous_session = later
        now.save(update_fields=["previous_session"])
        self.assertNotContains(self.client.get(url), "Первый результат")
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("survey_result", args=["kdi", now.pk])),
                            "Сравнение с предыдущим опросом")
        draft = self.screening(consent_to_send=True, completed_at=None)
        self.client.force_login(self.specialist)
        self.assertEqual(self.client.get(reverse("specialist_case_detail", args=[draft.pk])).status_code, 404)
