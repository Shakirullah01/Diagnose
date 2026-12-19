"""Optional repair of missing KID/RCDI domain statuses. The queue does not need it."""

from contextlib import nullcontext

from django.core.management.base import BaseCommand
from django.db import transaction

from surveys.models import SurveySession
from surveys.queue_recovery import AUDIT_KEY, DOMAINS, prepare_queue_sessions


class Command(BaseCommand):
    help = (
        "Проверить восстановление отсутствующих оценок сфер KID/RCDI. "
        "По умолчанию ничего не записывает; --apply сохраняет оценки и их происхождение."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Сохранить проверенные результаты.")

    def handle(self, *args, **options):
        apply = options["apply"]
        rows = SurveySession.objects.filter(
            completed_at__isnull=False, consent_to_send=True, survey_type__slug__in=DOMAINS,
        ).select_related("survey_type").order_by("pk")
        # A concurrent consent/status change must not be overwritten. Use short
        # transactions and a keyset cursor; interruption/retry needs no checkpoint.
        if apply:
            rows = rows.select_for_update()
        scanned = recovered = 0
        cursor = 0
        while True:
            with transaction.atomic() if apply else nullcontext():
                batch = list(rows.filter(pk__gt=cursor)[:200])
                if not batch:
                    break
                prepare_queue_sessions(batch)
                for s in batch:
                    statuses = getattr(s, "queue_domain_status", None)
                    if statuses is None or statuses == s.per_category_status:
                        continue
                    detail = s.dynamics_detail if s.dynamics_detail is not None else {}
                    if not isinstance(detail, dict) or AUDIT_KEY in detail:
                        continue  # Never discard unrecognised data or an older audit.
                    source = s.queue_recovery_source
                    if apply:
                        s.dynamics_detail = {
                            **detail,
                            AUDIT_KEY: {
                                "source": source, "previous_status": s.per_category_status,
                                "statuses": {c: statuses[c] for c in DOMAINS[s.survey_type.slug]},
                            },
                        }
                        s.per_category_status = statuses
                        s.save(update_fields=["per_category_status", "dynamics_detail"])
                    self.stdout.write(f"{s.pk}: {source}")
                    recovered += 1
                scanned += len(batch)
                cursor = batch[-1].pk
        mode = "APPLY" if apply else "DRY RUN"
        self.stdout.write(f"{mode}: scanned={scanned}, recoverable={recovered}, written={recovered if apply else 0}")
