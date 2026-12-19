"""
Напоминания о повторном прохождении опросов (родительский кабинет).

Рассылка email пока не делается: при появлении задачи можно подключить
django.core.mail или SMTP backend (Yandex Mail SMTP, Gmail SMTP и др.)
и выставлять ``SurveyReminder.notification_sent_at`` после успешной отправки.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import SurveyReminder, SurveySession

# Интервал по умолчанию после завершения (ТЗ: ~3 месяца).
REPEAT_MONTHS_AFTER_COMPLETION = 3

TRACKED_SURVEY_SLUGS = frozenset({"kdi", "rcdi", "m-chat", "ezhs"})


def add_calendar_months(day: date, months: int) -> date:
    """Добавить целое число календарных месяцев к дате (без внешних зависимостей)."""
    if months == 0:
        return day
    m0 = day.month - 1 + months
    year = day.year + m0 // 12
    month = m0 % 12 + 1
    last_dom = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_dom))


def _completion_local_date(session: SurveySession) -> date | None:
    if not session.completed_at:
        return None
    dt: datetime = timezone.localtime(session.completed_at)
    return dt.date()


def _result_excerpt(session: SurveySession) -> str:
    text = (session.result_text or "").strip().replace("\n", " ")
    if len(text) <= 500:
        return text
    return text[:497] + "..."


def sync_survey_reminder_for_completed_session(session: SurveySession) -> None:
    """
    После успешного завершения опроса родителем:
    - завершённые ранее активные напоминания по той же паре ребёнок+опрос помечаются completed;
    - создаётся новое активное напоминание с датой повтора (по умолчанию +3 месяца).

    Для M-CHAT при низком риске новое напоминание не создаётся (повтор опционален);
    существующие активные по этой паре закрываются как выполненные.
    """
    if not session.completed_at:
        return
    user = session.user
    child_profile = session.child_profile
    survey_type = session.survey_type
    if user is None or child_profile is None or survey_type is None:
        return
    if getattr(user, "is_specialist", False):
        return
    if getattr(user, "role", "") != "parent":
        return
    if child_profile.parent_id != user.id:
        return

    slug = survey_type.slug
    if slug not in TRACKED_SURVEY_SLUGS:
        return

    completed_day = _completion_local_date(session)
    if completed_day is None:
        return

    with transaction.atomic():
        active_qs = SurveyReminder.objects.select_for_update().filter(
            parent_id=user.id,
            child_profile_id=child_profile.id,
            survey_type_id=survey_type.id,
            status=SurveyReminder.STATUS_ACTIVE,
        )
        active_qs.update(status=SurveyReminder.STATUS_COMPLETED, updated_at=timezone.now())

        if slug == "m-chat" and (session.risk_level or "").lower() == "low":
            return

        next_day = add_calendar_months(completed_day, REPEAT_MONTHS_AFTER_COMPLETION)
        SurveyReminder.objects.create(
            parent=user,
            child_profile=child_profile,
            survey_type=survey_type,
            last_completed_date=completed_day,
            next_survey_date=next_day,
            status=SurveyReminder.STATUS_ACTIVE,
            last_risk_level=(session.risk_level or "")[:10],
            result_excerpt=_result_excerpt(session),
            last_session=session,
        )


def active_reminders_for_parent(parent):
    """Только активные напоминания по детям этого родителя."""
    return (
        SurveyReminder.objects.filter(parent=parent, status=SurveyReminder.STATUS_ACTIVE)
        .select_related("child_profile", "survey_type")
        .order_by("next_survey_date", "id")
    )


def reminder_urgency(next_survey_date: date, today: date) -> str:
    if next_survey_date > today:
        return "upcoming"
    if next_survey_date == today:
        return "due"
    return "overdue"


def build_reminder_cards_for_dashboard(parent):
    """
    Карточки для шаблона: сортировка — просроченные, «сегодня», затем предстоящие.
    """
    today = timezone.localdate()
    rows = list(active_reminders_for_parent(parent))
    cards = []
    for r in rows:
        urgency = reminder_urgency(r.next_survey_date, today)
        base = reverse("survey_start", args=[r.survey_type.slug])
        repeat_url = f"{base}?child_profile={r.child_profile_id}"
        if r.last_session_id:
            repeat_url += f"&retest_of={r.last_session_id}"
        cards.append(
            {
                "reminder": r,
                "urgency": urgency,
                "repeat_url": repeat_url,
            }
        )

    def sort_key(c):
        u = c["urgency"]
        order = 0 if u == "overdue" else 1 if u == "due" else 2
        return (order, c["reminder"].next_survey_date, c["reminder"].pk)

    cards.sort(key=sort_key)
    return cards
