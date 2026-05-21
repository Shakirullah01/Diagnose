"""Общие виджеты форм (даты в формате дд.мм.гггг)."""

from __future__ import annotations

from django import forms
from django.conf import settings


RUSSIAN_DATE_INPUT_FORMATS = list(
    getattr(
        settings,
        "DATE_INPUT_FORMATS",
        ["%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"],
    )
)


def russian_date_input_widget(
    *,
    max_today: bool = False,
    css_class: str = "form-control date-picker-ru rounded-4",
    **extra_attrs: str,
) -> forms.DateInput:
    """Текстовое поле + flatpickr (класс date-picker-ru), без type=date."""
    attrs = {
        "class": css_class,
        "placeholder": "дд.мм.гггг",
        "inputmode": "numeric",
        "autocomplete": "off",
    }
    if max_today:
        attrs["data-max-date"] = "today"
    attrs.update(extra_attrs)
    return forms.DateInput(format="%d.%m.%Y", attrs=attrs)

