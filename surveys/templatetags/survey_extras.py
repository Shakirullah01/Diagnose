from __future__ import annotations

import math

from django import template

from surveys.age_utils import (
    format_age_months,
    format_ezhs_skill_age_label,
    format_months_from_to,
    months_noun,
)

register = template.Library()


@register.filter
def ezhs_skill_age_label(question, next_question=None):
    """Фильтр для шаблона: question [, next_question]."""
    next_min = None
    if next_question is not None:
        next_min = getattr(next_question, "age_min_months", None)
    return format_ezhs_skill_age_label(
        getattr(question, "age_min_months", None),
        getattr(question, "age_max_months", None),
        next_min,
    )


@register.filter
def floor_months(value):
    """Показывает возраст в месяцах целым вниз: 12.99 -> 12."""
    if value is None or value == "":
        return ""
    try:
        return int(math.floor(float(value)))
    except (TypeError, ValueError):
        return value


@register.filter
def months_word(value):
    """Склонение «месяц» для числа: {{ 3|months_word }} → месяца."""
    if value is None or value == "":
        return "месяцев"
    try:
        return months_noun(int(math.floor(float(value))))
    except (TypeError, ValueError):
        return "месяцев"


@register.filter
def format_months(value):
    """«12 месяцев», «1 месяц»: {{ age|format_months }}."""
    return format_age_months(value)


@register.filter
def months_range_from_to(bounds):
    """«от 2 до 16 месяцев» для пары (low, high)."""
    try:
        low, high = bounds
        return format_months_from_to(low, high)
    except (TypeError, ValueError):
        return ""

