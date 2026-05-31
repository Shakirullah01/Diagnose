from __future__ import annotations

import math
from datetime import date as date_type

from django.utils import timezone


def months_noun(count: int) -> str:
    """Склонение «месяц» по числу: 1 месяц, 2–4 месяца, 5+ месяцев."""
    n = abs(int(count))
    n100 = n % 100
    n10 = n % 10
    if 11 <= n100 <= 14:
        return "месяцев"
    if n10 == 1:
        return "месяц"
    if 2 <= n10 <= 4:
        return "месяца"
    return "месяцев"


def floor_months_int(value) -> int:
    if value is None or value == "":
        return 0
    return int(math.floor(float(value)))


def format_age_months(value, *, default: str = "—") -> str:
    """«12 месяцев», «1 месяц», «3 месяца»."""
    if value is None or value == "":
        return default
    try:
        n = floor_months_int(value)
    except (TypeError, ValueError):
        return default
    return f"{n} {months_noun(n)}"


def format_months_from_to(low, high) -> str:
    """«от 2 до 16 месяцев»."""
    hi = int(high)
    lo = int(low)
    return f"от {lo} до {hi} {months_noun(hi)}"


def format_months_span(low, high) -> str:
    """«2–16 месяцев»."""
    hi = int(high)
    lo = int(low)
    return f"{lo}–{hi} {months_noun(hi)}"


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
        return (
            f"Возраст появления навыка: {age_min_months}–{age_max_months} "
            f"{months_noun(age_max_months)}"
        )
    if age_min_months is not None:
        if next_age_min_months is not None and next_age_min_months > age_min_months:
            upper = int(next_age_min_months) - 1
            if upper >= age_min_months:
                return (
                    f"Возраст появления навыка: {age_min_months}–{upper} "
                    f"{months_noun(upper)}"
                )
        return f"Возраст появления навыка: от {age_min_months} {months_noun(age_min_months)}"
    if age_max_months is not None:
        return f"Возраст появления навыка: до {age_max_months} {months_noun(age_max_months)}"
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

