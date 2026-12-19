"""Synthetic cases: these are executable queue examples, not expert-ranked patients."""

from datetime import timedelta

from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from children.models import ChildProfile
from surveys.constants import KID_CATEGORY_CODES, STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK
from surveys.models import ChildQueueState, KidNorm, SurveySession, SurveyType
from surveys.queue_dashboard import clustering_context, dashboard_context, screening_context


def kid(**overrides):
    return dict.fromkeys(KID_CATEGORY_CODES, STATUS_NORMAL) | overrides


class QueueDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parent = User.objects.create_user("queue-family@example.test")
        cls.specialist = User.objects.create_user("queue-specialist@example.test", role=User.ROLE_SPECIALIST)
        cls.methods = {
            slug: SurveyType.objects.get_or_create(slug=slug, defaults={"name": name})[0]
            for slug, name in (("kdi", "KID"), ("m-chat", "M-CHAT"), ("ezhs", "ЕЖС"))
        }

    def setUp(self):
        self.client.force_login(self.specialist)
        self.url = reverse("specialist_dashboard")

    def child(self, name):
        return ChildProfile.objects.create(
            parent=self.parent, child_name=name, birth_date=timezone.localdate() - timedelta(days=330),
        )

    def result(self, profile, statuses=None, slug="kdi", **kwargs):
        values = {
            "user": self.parent if profile else None, "child_profile": profile,
            "survey_type": self.methods[slug], "per_category_status": statuses,
            "child_age_months": 11, "completed_at": timezone.now(), "consent_to_send": True,
        }
        return SurveySession.objects.create(**(values | kwargs))

    def context(self, **filters):
        request = RequestFactory().get(self.url, filters)
        request.user = self.specialist
        return dashboard_context(request)

    @staticmethod
    def rows(context, key):
        return next(s["rows"] for s in context["sections"] if s["key"] == key)

    def test_priority_and_review_have_independent_order_visible_in_default_page(self):
        equal1, equal2, multiple, flagged, soon, plain, review_flag = [
            self.child(name) for name in ("Дана", "Зоя", "Максим", "Игорь", "Инна", "Яна", "Лев")
        ]
        two = kid(COG=STATUS_RISK, MOT=STATUS_RISK)
        self.result(equal2, two, priority_score=100, completed_at=timezone.now() - timedelta(days=30))
        self.result(equal1, two, priority_score=1)
        self.result(multiple, two | {"SEL": STATUS_RISK})
        wider = self.child("Фёдор")
        self.result(wider, two | {"SEL": STATUS_BORDERLINE})
        self.result(flagged, two)
        self.result(soon, kid(MOT=STATUS_BORDERLINE, SEL=STATUS_BORDERLINE))
        self.result(plain, kid(MOT=STATUS_RISK))
        self.result(review_flag, {"MOT": STATUS_RISK})
        for profile in (flagged, review_flag):
            ChildQueueState.objects.create(profile=profile, skill_loss=True)
        context = self.context()
        active = self.rows(context, "active")
        self.assertEqual([r.latest.child_profile for r in active], [flagged, multiple, wider, equal1, equal2, soon])
        self.assertEqual([r.position for r in active], list(range(1, 7)))
        self.assertEqual([r.decision["level"] for r in active], ["urgent"] * 5 + ["soon"])
        review = self.rows(context, "review")
        self.assertEqual([r.latest.child_profile for r in review], [review_flag, plain])
        self.assertTrue(all(r.position is None for r in review))
        self.assertEqual(context["review_attention"], 1)

        page = self.client.get(self.url)
        self.assertContains(page, 'href="#queue-review"')
        self.assertContains(page, "Требует решения · 2")
        self.assertContains(page, "Повышенное внимание: 1")
        self.assertContains(page, "Взять на сопровождение</button>", count=8)
        body = page.content.decode()
        for row in [*active, *review]:
            self.assertContains(page, row.latest.child_profile.child_name, count=1)
            self.assertTrue(row.decision["reasons"])
            self.assertContains(page, row.decision["reasons"][0])
        self.assertLess(body.index(flagged.child_name), body.index(soon.child_name))
        self.assertLess(body.index(review_flag.child_name), body.index(plain.child_name))
        self.assertNotIn(">Место<", body.split('<section id="queue-review"', 1)[1])

    def test_all_result_filters_select_a_child_without_truncating_their_evidence_or_rank(self):
        first = self.child("Руслан")
        self.result(first, kid(MOT=STATUS_RISK, COG=STATUS_RISK, SEL=STATUS_RISK))
        second = self.child("Мария")
        evidence = self.result(second, kid(MOT=STATUS_RISK, COG=STATUS_RISK), child_age_months=18.5, status="viewed")
        older = self.result(
            second, kid(MOT=STATUS_RISK), child_age_months=11, status="viewed",
            completed_at=timezone.now() - timedelta(days=40),
        )
        # M-CHAT must not appear in the KID/RCDI queue or change that child's place.
        mchat = self.result(second, slug="m-chat", risk_level="high", child_age_months=18.5)
        hidden = self.result(second, {"LAN": STATUS_RISK}, consent_to_send=False)
        draft = self.result(second, {"LAN": STATUS_RISK}, completed_at=None)
        filters = dict(route="active", cluster="motor", survey="kdi", risk="risk", status="viewed",
                       age_min="18", age_max="18.5")
        context = self.context(**filters)
        row, = self.rows(context, "active")
        # Attention from domain worsening ranks Мария above Руслан; place stays after filters.
        self.assertEqual(
            [r.latest.child_profile for r in self.rows(self.context(route="active"), "active")],
            [second, first],
        )
        self.assertEqual((row.position, row.decision["level"], row.decision["high"]), (1, "urgent", 2))
        self.assertEqual([s.pk for s in row.results], [evidence.pk, older.pk])
        self.assertEqual((context["total_cases"], context["pending_cases"]), (1, 0))
        counts = {c["key"]: c["count"] for c in context["cluster_cards"]}
        self.assertEqual(counts["motor"], 1)
        self.assertNotIn("speech", counts)
        page = self.client.get(self.url, filters)
        self.assertContains(page, second.child_name, count=1)
        self.assertNotContains(page, first.child_name)
        for s in (evidence, older):
            self.assertContains(page, reverse("specialist_case_detail", args=[s.pk]))
        for s in (mchat, hidden, draft):
            self.assertNotContains(page, reverse("specialist_case_detail", args=[s.pk]))
        self.assertEqual(self.context(**(filters | {"age_max": "18"}))["total_cases"], 0)
        self.assertEqual(self.context(**(filters | {"status": "new"}))["total_cases"], 0)
        self.assertEqual(self.context(**(filters | {"risk": "normal"}))["total_cases"], 0)
        self.assertEqual(self.context(**(filters | {"cluster": "speech"}))["total_cases"], 0)

    def test_separate_routes_and_cluster_counts_represent_children_not_results(self):
        speech, unremarkable, external, manual, work = [
            self.child(n) for n in ("Полина", "Леонид", "Юрий", "Вера", "Егор")
        ]
        self.result(speech, kid(LAN=STATUS_RISK))
        self.result(unremarkable, kid())
        ext = self.result(external, kid(SOC=STATUS_RISK, LAN=STATUS_RISK))
        ChildQueueState.objects.create(profile=external, external_services=True, external_reason="Услуги начаты")
        self.result(manual, kid(MOT=STATUS_RISK))
        state = ChildQueueState.objects.create(profile=manual, manual_choice="planned", manual_reason="После консультации")
        for _ in range(2):
            self.result(work, kid(MOT=STATUS_RISK, SEL=STATUS_RISK))
        page = self.client.get(self.url)
        for profile in (speech, unremarkable, external):
            self.assertNotContains(page, profile.child_name)
        for profile, route in ((speech, "speech"), (unremarkable, "normal"), (external, "external")):
            sublist = self.client.get(self.url, {"route": route})
            self.assertContains(sublist, profile.child_name, count=1)
            self.assertNotContains(sublist, work.child_name)
        self.assertNotContains(self.client.get(self.url, {"route": "external"}), reverse("care_claim", args=[ext.pk]))
        self.assertContains(page, state.manual_reason)
        c = self.context(route="active")
        self.assertEqual(c["total_cases"], 2)
        self.assertEqual({card["key"]: card["count"] for card in c["cluster_cards"]}["motor"], 2)
        self.assertEqual([(r.latest.child_profile, r.decision["level"]) for r in self.rows(c, "active")],
                         [(work, "urgent"), (manual, "planned")])
        self.assertEqual(self.context(route="speech", cluster="motor")["total_cases"], 0)
        state.manual_choice = ChildQueueState.Choice.OUTSIDE
        state.save()
        self.assertNotContains(self.client.get(self.url), manual.child_name)
        self.assertContains(self.client.get(self.url, {"route": "normal"}), manual.child_name)

    def test_parent_consent_updates_queue_once_but_draft_and_private_retest_do_not(self):
        child = self.child("Надежда")
        sent = self.result(child, kid(MOT=STATUS_BORDERLINE, COG=STATUS_BORDERLINE), consent_to_send=False)
        self.result(child, kid(MOT=STATUS_RISK, COG=STATUS_RISK), completed_at=None)
        self.result(child, kid(MOT=STATUS_RISK, COG=STATUS_RISK), consent_to_send=False)
        self.assertNotContains(self.client.get(self.url), child.child_name)
        self.client.force_login(self.parent)
        for _ in range(2):
            response = self.client.post(reverse("survey_result", args=["kdi", sent.pk]), {"consent": "1"})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.specialist)
        page = self.client.get(self.url)
        self.assertContains(page, child.child_name, count=1)
        self.assertContains(page, "Скоро")
        self.assertNotContains(page, ">Срочно<")

    def test_guest_intake_changes_route_without_merging_equal_names_or_repeating_a_row(self):
        self.client.logout()
        form = {"child_name": "Гость Безкабинета", "birth_date": (timezone.localdate() - timedelta(days=320)).strftime("%d.%m.%Y"),
                "gender": "male", "filled_by": "mother", "seizures": "false", "email": "guest@example.test"}
        for week in (34, 39):
            guest = self.result(None, kid(), consent_to_send=False)
            url = reverse("guest_specialist_submit", args=["kdi", guest.pk])
            for _ in range(2):
                self.assertEqual(self.client.post(url, form | {"birth_week": week}).status_code, 302)
        self.client.force_login(self.specialist)
        self.assertContains(self.client.get(self.url), form["child_name"], count=1)
        self.assertContains(self.client.get(self.url, {"route": "normal"}), form["child_name"], count=1)
        review, = self.rows(self.context(), "review")
        self.assertTrue(review.decision["attention"])

    def test_malformed_and_partial_results_are_not_filtered_as_normal(self):
        for name, statuses in (("Ольга", ["норма"]), ("Олег", {"F": STATUS_NORMAL, "MOT": STATUS_NORMAL})):
            self.result(self.child(name), statuses)
        self.assertEqual(self.context(route="review")["total_cases"], 2)
        page = self.client.get(self.url, {"risk": "normal"})
        self.assertNotContains(page, "Ольга")
        self.assertNotContains(page, "Олег")

    def test_normal_retest_replaces_old_high_cluster_but_keeps_both_shared_links(self):
        child = self.child("Алла")
        first = self.result(child, kid(COG=STATUS_RISK, MOT=STATUS_RISK), priority_score=100,
                            queue_level="urgent", completed_at=timezone.now() - timedelta(days=100))
        latest = self.result(child, kid())
        self.assertNotContains(self.client.get(self.url), child.child_name)
        # A historical result can match a result filter, but not contribute
        # obsolete domains to the child's current clinical decision.
        page = self.client.get(self.url, {"risk": "risk", "route": "normal"})
        self.assertContains(page, child.child_name, count=1)
        for result in (first, latest):
            self.assertContains(page, reverse("specialist_case_detail", args=[result.pk]))
        self.assertEqual(self.context(route="normal", cluster="motor")["total_cases"], 0)

    def test_recovered_legacy_scores_feed_both_priority_and_risk_filter_without_a_write(self):
        codes = [k for k in KID_CATEGORY_CODES if k != "F"]
        for code in codes:
            KidNorm.objects.create(category=code, age_months=11, normal=4, warning=2, low=0)
        # Two high areas, three normal. No legacy P, future backfill or new intake required.
        old = self.result(self.child("Артур"), per_category_scores=dict.fromkeys(codes, 4) | {"COG": 0, "SEL": 0})
        page = self.client.get(self.url, {"risk": "risk", "route": "active"})
        self.assertContains(page, "Артур", count=1)
        self.assertContains(page, ">Срочно<")
        old.refresh_from_db()
        self.assertIsNone(old.per_category_status)
        self.assertIsNone(old.priority_score)

    def test_dashboard_queries_do_not_write_or_grow_with_each_child(self):
        self.result(self.child("Борис"), kid(COG=STATUS_RISK, SEL=STATUS_RISK))

        def capture():
            with CaptureQueriesContext(connection) as queries:
                page = self.client.get(self.url)
                self.assertEqual(page.status_code, 200)
            self.assertTrue(all(q["sql"].lstrip().upper().startswith("SELECT") for q in queries))
            return len(queries)

        before = capture()
        for n in range(6):
            self.result(self.child(f"Тест-{n}"), kid(LAN=STATUS_RISK, SOC=STATUS_RISK))
        self.assertEqual(capture(), before)

    def test_clusters_nav_page_keeps_all_card_counts_when_one_area_is_open(self):
        motor = self.child("Кластер-мотор")
        speech = self.child("Кластер-речь")
        self.result(motor, kid(MOT=STATUS_RISK))
        self.result(speech, kid(LAN=STATUS_RISK))
        url = reverse("specialist_clusters")
        page = self.client.get(url)
        self.assertContains(page, "Кластеры")
        self.assertContains(page, reverse("specialist_clusters"))
        request = RequestFactory().get(url, {"cluster": "motor"})
        request.user = self.specialist
        context = clustering_context(request)
        counts = {card["key"]: card["count"] for card in context["cluster_cards"]}
        self.assertEqual(counts["motor"], 1)
        self.assertEqual(counts["speech"], 1)
        self.assertEqual(len(context["cluster_rows"]), 1)
        self.assertEqual(context["cluster_rows"][0].latest.child_profile, motor)
        opened = self.client.get(url, {"cluster": "motor"})
        self.assertContains(opened, motor.child_name)
        self.assertNotContains(opened, speech.child_name)

    def test_mchat_and_ejs_live_on_screening_page_not_main_queue(self):
        domain = self.child("Кира")
        only_mchat = self.child("София")
        only_ejs = self.child("Мирон")
        both = self.child("Амина")
        self.result(domain, kid(MOT=STATUS_RISK, COG=STATUS_RISK))
        mchat_only = self.result(only_mchat, slug="m-chat", risk_level="high", child_age_months=20)
        ejs_only = self.result(only_ejs, slug="ezhs", problematic_routines_count=2, child_age_months=24)
        self.result(both, kid(LAN=STATUS_BORDERLINE, SEL=STATUS_BORDERLINE))
        mchat_both = self.result(both, slug="m-chat", risk_level="medium", child_age_months=20)

        page = self.client.get(self.url)
        self.assertContains(page, domain.child_name)
        self.assertContains(page, both.child_name)
        self.assertNotContains(page, only_mchat.child_name)
        self.assertNotContains(page, only_ejs.child_name)
        for session in (mchat_only, ejs_only, mchat_both):
            self.assertNotContains(page, reverse("specialist_case_detail", args=[session.pk]))

        # Screening risk must not move a borderline KID child out of «Скоро».
        active = self.rows(self.context(), "active")
        self.assertEqual([r.latest.child_profile for r in active], [domain, both])
        both_row = next(r for r in active if r.latest.child_profile_id == both.pk)
        self.assertEqual(both_row.decision["level"], "soon")
        self.assertNotIn("mchat", both_row.decision["clusters"])

        url = reverse("specialist_screenings")
        screenings = self.client.get(url)
        self.assertContains(screenings, "M-CHAT / ЕЖС")
        self.assertContains(screenings, only_mchat.child_name)
        self.assertContains(screenings, only_ejs.child_name)
        self.assertContains(screenings, both.child_name)
        self.assertNotContains(screenings, domain.child_name)

        request = RequestFactory().get(url, {"survey": "m-chat", "risk": "risk"})
        request.user = self.specialist
        filtered = screening_context(request)
        self.assertEqual([r.latest.child_profile for r in filtered["rows"]], [only_mchat])
        self.assertEqual(self.client.get(url, {"survey": "ezhs"}).context["total_cases"], 1)
