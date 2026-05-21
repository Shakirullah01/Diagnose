"""Разбор дат, введённых пользователем в формате дд.мм.гггг."""

from __future__ import annotations

from datetime import date, datetime


def parse_user_date(value: str | None) -> date | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def format_user_date(value: date | None) -> str:
    if not value:
        return ""
    return value.strftime("%d.%m.%Y")
