"""
Заготовка под фоновую рассылку напоминаний (cron / Celery / Render scheduled job).

Сейчас команда только выводит в консоль, какие напоминания были бы отправлены по email.
Реальную отправку не выполняет: позже можно подключить SMTP
(Yandex Mail, Gmail и т.д.) и выставлять ``SurveyReminder.notification_sent_at``.
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from surveys.models import SurveyReminder


class Command(BaseCommand):
    help = "Печать напоминаний с наступившей датой (без отправки email)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Только вывести список (поведение по умолчанию и так же без отправки).",
        )

    def handle(self, *args, **options):
        today = timezone.localdate()
        qs = (
            SurveyReminder.objects.filter(status=SurveyReminder.STATUS_ACTIVE, next_survey_date__lte=today)
            .select_related("parent", "child_profile", "survey_type")
            .order_by("next_survey_date", "id")
        )
        count = qs.count()
        self.stdout.write(self.style.NOTICE(f"Напоминаний к обработке на {today}: {count}"))
        for r in qs:
            self.stdout.write(
                f"  — id={r.pk} parent={r.parent_id} child={r.child_profile.child_name!r} "
                f"survey={r.survey_type.slug} next={r.next_survey_date} "
                f"notification_sent_at={r.notification_sent_at!r}"
            )
        self.stdout.write(
            self.style.WARNING(
                "Email не отправляется. После настройки SMTP можно отметить notification_sent_at у отправленных."
            )
        )
