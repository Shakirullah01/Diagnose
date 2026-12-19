"""Тесты динамики D и приоритета P для повторных KID/RCDI одного ребёнка."""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from children.models import ChildProfile
from surveys.constants import STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK
from surveys.models import SurveySession, SurveyType
from surveys.priority import (
    QUEUE_NONE,
    QUEUE_URGENT,
    apply_priority_to_session,
    compute_dynamics_d,
    find_previous_session,
)


User = get_user_model()


class PriorityDynamicsTests(TestCase):
    def setUp(self):
        self.parent = User.objects.create_user(
            email="dyn-parent@example.com",
            password="testpass123",
            role=User.ROLE_PARENT,
        )
        self.profile = ChildProfile.objects.create(
            parent=self.parent,
            child_name="Иван Иванович",
            birth_date=date.today() - timedelta(days=240),
            gender="Мужской",
            seizures=False,
        )
        self.kdi, _ = SurveyType.objects.get_or_create(slug="kdi", defaults={"name": "KID"})

    def _session(self, *, statuses: dict, scores: dict | None = None, days_ago: int = 0, prev=None):
        completed = timezone.now() - timedelta(days=days_ago)
        return SurveySession.objects.create(
            user=self.parent,
            child_profile=self.profile,
            survey_type=self.kdi,
            child_age_months=8.0,
            completed_at=completed,
            per_category_status=statuses,
            per_category_scores=scores or {},
            previous_session=prev,
            result_text="test",
        )

    def test_find_previous_same_child_same_survey(self):
        first = self._session(
            statuses={"COG": STATUS_NORMAL, "LAN": STATUS_BORDERLINE},
            days_ago=100,
        )
        second = self._session(
            statuses={"COG": STATUS_NORMAL, "LAN": STATUS_RISK},
            days_ago=0,
        )
        found = find_previous_session(second)
        self.assertEqual(found.pk, first.pk)

    def test_dynamics_worsening_raises_d(self):
        first = self._session(
            statuses={
                "COG": STATUS_BORDERLINE,
                "MOT": STATUS_NORMAL,
                "LAN": STATUS_BORDERLINE,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
            scores={"COG": 30, "MOT": 50, "LAN": 20, "SEL": 22, "SOC": 30},
            days_ago=100,
        )
        second = self._session(
            statuses={
                "COG": STATUS_RISK,
                "MOT": STATUS_NORMAL,
                "LAN": STATUS_RISK,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
            scores={"COG": 20, "MOT": 50, "LAN": 10, "SEL": 22, "SOC": 30},
            days_ago=0,
            prev=first,
        )
        d, detail = compute_dynamics_d(second, first)
        self.assertGreater(d, 0)
        self.assertIn("COG", detail["worsened_categories"])
        self.assertIn("LAN", detail["worsened_categories"])

    def test_apply_priority_sets_fields(self):
        first = self._session(
            statuses={
                "COG": STATUS_RISK,
                "MOT": STATUS_RISK,
                "LAN": STATUS_RISK,
                "SEL": STATUS_BORDERLINE,
                "SOC": STATUS_RISK,
            },
            days_ago=120,
        )
        second = self._session(
            statuses={
                "COG": STATUS_RISK,
                "MOT": STATUS_RISK,
                "LAN": STATUS_RISK,
                "SEL": STATUS_RISK,
                "SOC": STATUS_RISK,
            },
            days_ago=0,
            prev=first,
        )
        pack = apply_priority_to_session(second)
        second.refresh_from_db()
        self.assertTrue(pack["applicable"])
        self.assertIsNotNone(second.priority_score)
        self.assertGreaterEqual(second.dynamics_score or 0, 0)
        self.assertEqual(second.previous_session_id, first.pk)
        self.assertIn(second.queue_level, {QUEUE_URGENT, "soon", "planned", QUEUE_NONE})

    def test_no_previous_means_d_zero(self):
        only = self._session(
            statuses={
                "COG": STATUS_NORMAL,
                "MOT": STATUS_NORMAL,
                "LAN": STATUS_NORMAL,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
        )
        pack = apply_priority_to_session(only)
        only.refresh_from_db()
        self.assertEqual(only.dynamics_score, 0.0)
        self.assertIsNone(only.previous_session_id)
        self.assertEqual(pack["dynamics_score"], 0.0)

    def test_child_detail_builds_retest_urls(self):
        first = self._session(
            statuses={
                "COG": STATUS_NORMAL,
                "LAN": STATUS_NORMAL,
                "MOT": STATUS_NORMAL,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
            days_ago=90,
        )
        from django.test import RequestFactory
        from children.views import child_profile_detail

        request = RequestFactory().get(reverse("child_profile_detail", args=[self.profile.pk]))
        request.user = self.parent
        resp = child_profile_detail(request, pk=self.profile.pk)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("Иван Иванович", html)
        self.assertIn(f"retest_of={first.pk}", html)
