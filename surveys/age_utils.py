from __future__ import annotations

from datetime import date as date_type

from django.utils import timezone


def calculate_age_months_float(birth_date: date_type, *, today: date_type | None = None) -> float:
    """
    Дробный возраст в месяцах (как для `ChildProfile.age_months_float`):
    days / (365.25 / 12), округление до 2 знаков.
    """
    if today is None:
        today = timezone.now().date()
    days = (today - birth_date).days
    if days < 0:
        return 0.0
    return round(days / (365.25 / 12), 2)


def format_ezhs_skill_age_label(
    age_min_months: int | None,
    age_max_months: int | None = None,
    next_age_min_months: int | None = None,
) -> str:
    """Человекочитаемый диапазон возраста появления навыка для ЕЖС."""
    if age_min_months is None and age_max_months is None:
        return ""
    if age_min_months is not None and age_max_months is not None:
        return f"Возраст появления навыка: {age_min_months}–{age_max_months} мес."
    if age_min_months is not None:
        if next_age_min_months is not None and next_age_min_months > age_min_months:
            upper = int(next_age_min_months) - 1
            if upper >= age_min_months:
                return f"Возраст появления навыка: {age_min_months}–{upper} мес."
        return f"Возраст появления навыка: от {age_min_months} мес."
    if age_max_months is not None:
        return f"Возраст появления навыка: до {age_max_months} мес."
    return ""


def gender_for_display(gender: str | None) -> str:
    if not gender:
        return "—"
    g = str(gender).strip().lower()
    if g in {"male", "m", "м", "мужской", "мужской.", "boy"}:
        return "Мужской"
    if g in {"female", "f", "ж", "женский", "девочка", "girl"}:
        return "Женский"
    # fallback: show original
    return str(gender)

