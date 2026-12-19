"""Upgrade a synthetic pre-map database; never open the working database here."""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from surveys.constants import STATUS_NORMAL


class ExistingQueueUpgradeTests(TransactionTestCase):
    def test_old_priority_is_retained_but_not_used_for_routing(self):
        from surveys.queue_dashboard import child_decision
        from surveys.models import SurveySession

        old = [("surveys", "0016_child_care_and_exercises")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(old)
            before = executor.loader.project_state(old).apps
            kind, _ = before.get_model("surveys", "SurveyType").objects.get_or_create(
                slug="kdi", defaults={"name": "KID"}
            )
            pk = before.get_model("surveys", "SurveySession").objects.create(
                survey_type=kind, completed_at=timezone.now(), consent_to_send=True,
                queue_level="urgent", priority_score=97.0,
                per_category_status=dict.fromkeys(("COG", "MOT", "LAN", "SEL", "SOC"), STATUS_NORMAL),
            ).pk
        finally:
            MigrationExecutor(connection).migrate(latest)
        restored = SurveySession.objects.select_related("survey_type").get(pk=pk)
        self.assertEqual(restored.priority_score, 97.0)
        self.assertEqual(restored.queue_intake, {})
        self.assertEqual(child_decision([restored])["route"], "normal")
