from __future__ import annotations

import math

from django import template

from surveys.age_utils import format_ezhs_skill_age_label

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

