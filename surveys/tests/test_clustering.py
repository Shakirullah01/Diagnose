"""Тесты кластеров слабых сфер для панели специалиста."""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from children.models import ChildProfile
from surveys.clustering import (
    CLUSTER_MOTOR,
    CLUSTER_MULTI,
    CLUSTER_SOC_SPEECH,
    CLUSTER_SPEECH,
    assign_primary_cluster,
    filter_sessions_by_cluster,
    specialty_clusters_for_session,
)
from surveys.constants import STATUS_NORMAL, STATUS_RISK
from surveys.models import SurveySession, SurveyType

User = get_user_model()


class ClusteringTests(TestCase):
    def setUp(self):
        self.parent = User.objects.create_user(
            email="cluster-parent@example.com",
            password="testpass123",
            role=User.ROLE_PARENT,
        )
        self.profile = ChildProfile.objects.create(
            parent=self.parent,
            child_name="Тест Кластер",
            birth_date=date.today() - timedelta(days=300),
            gender="Мужской",
        )
        self.kdi, _ = SurveyType.objects.get_or_create(slug="kdi", defaults={"name": "KID"})
        self.rcdi, _ = SurveyType.objects.get_or_create(slug="rcdi", defaults={"name": "RCDI"})

    def _sess(self, slug, statuses):
        st = self.kdi if slug == "kdi" else self.rcdi
        return SurveySession.objects.create(
            user=self.parent,
            child_profile=self.profile,
            survey_type=st,
            child_age_months=10.0 if slug == "kdi" else 24.0,
            completed_at=timezone.now(),
            consent_to_send=True,
            per_category_status=statuses,
            result_text="t",
        )

    def test_single_motor_weak(self):
        s = self._sess(
            "kdi",
            {
                "COG": STATUS_NORMAL,
                "MOT": STATUS_RISK,
                "LAN": STATUS_NORMAL,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
        )
        self.assertEqual(assign_primary_cluster(s), CLUSTER_MOTOR)
        self.assertIn(CLUSTER_MOTOR, specialty_clusters_for_session(s))

    def test_multi_sphere(self):
        s = self._sess(
            "kdi",
            {
                "COG": STATUS_RISK,
                "MOT": STATUS_RISK,
                "LAN": STATUS_NORMAL,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_NORMAL,
            },
        )
        self.assertEqual(assign_primary_cluster(s), CLUSTER_MULTI)

    def test_soc_and_speech(self):
        s = self._sess(
            "kdi",
            {
                "COG": STATUS_NORMAL,
                "MOT": STATUS_NORMAL,
                "LAN": STATUS_RISK,
                "SEL": STATUS_NORMAL,
                "SOC": STATUS_RISK,
            },
        )
        self.assertEqual(assign_primary_cluster(s), CLUSTER_SOC_SPEECH)

    def test_filter_speech_includes_rcdi_la(self):
        s = self._sess(
            "rcdi",
            {
                "SO": STATUS_NORMAL,
                "SE": STATUS_NORMAL,
                "GR": STATUS_NORMAL,
                "FI": STATUS_NORMAL,
                "EX": STATUS_NORMAL,
                "LA": STATUS_RISK,
            },
        )
        self.assertEqual(assign_primary_cluster(s), CLUSTER_SPEECH)
        filtered = filter_sessions_by_cluster([s], CLUSTER_SPEECH)
        self.assertEqual(len(filtered), 1)
