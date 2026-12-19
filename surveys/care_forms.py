from datetime import timedelta
from uuid import uuid4

from django import forms
from django.core.validators import URLValidator
from django.db import transaction
from django.utils import timezone

from .models import ExerciseAssignment, ExerciseDay


def date_field(label, *, required=True):
    return forms.DateField(
        label=label, required=required, input_formats=["%Y-%m-%d", "%d.%m.%Y"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control"}),
    )


def text(label, example, *, required=False, limit=2000):
    return forms.CharField(label=label, max_length=limit, required=required, widget=forms.Textarea(
        attrs={"rows": 2, "class": "form-control", "placeholder": example},
    ))


class AssignmentForm(forms.Form):
    submission_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)
    title = forms.CharField(label="Название занятия", max_length=150, widget=forms.TextInput(
        attrs={"class": "form-control", "placeholder": "Например, «Выбираем игрушку»"},
    ))
    development_area = forms.CharField(label="Область развития", required=False, max_length=100, widget=forms.TextInput(
        attrs={"class": "form-control", "placeholder": "Например, мелкая моторика, речь или общение"},
    ))
    goal = text("Что будем развивать?", "Например, учимся показывать, чего хочется.", required=True, limit=250)
    instructions = text("Как заниматься дома?", "Опишите шаги: что предложить ребёнку и как ему помочь.", required=True)
    first_date = date_field("Дата занятия или первый день")
    until = date_field("Повторять до", required=False)
    weekdays = forms.MultipleChoiceField(
        label="Дни для повторения", required=False, widget=forms.CheckboxSelectMultiple,
        choices=list(enumerate(("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"))),
    )
    duration_minutes = forms.IntegerField(label="Сколько минут займёт?", required=False, min_value=1, max_value=1440,
                                          widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Например, 5"}))
    materials = text("Что подготовить?", "Например, две знакомые игрушки.")
    observation = text("На что обратить внимание?", "Например, ребёнок посмотрел на игрушку или указал на неё?")
    easier_version = text("Как упростить занятие?", "Что попробовать, если ребёнку пока трудно?")
    resource_url = forms.URLField(label="Ссылка на пример", required=False, max_length=200,
                                  validators=[URLValidator(schemes=["https", "http"])],
                                  widget=forms.URLInput(attrs={"class": "form-control", "placeholder": "https://…"}))

    def clean(self):
        data = super().clean()
        start, end = data.get("first_date"), data.get("until")
        weekdays = {int(day) for day in data.get("weekdays", [])}
        if not start:
            return data
        if start < timezone.localdate():
            self.add_error("first_date", "Выберите сегодня или более позднюю дату.")
        if not end and not weekdays:
            data["dates"] = [start]
        elif not end:
            self.add_error("until", "Укажите, когда закончить повторения.")
        elif not weekdays:
            self.add_error("weekdays", "Выберите хотя бы один день недели.")
        elif end < start:
            self.add_error("until", "Последний день не может быть раньше первого.")
        elif (end - start).days > 365:
            self.add_error("until", "Составьте расписание не более чем на год.")
        else:
            data["dates"] = [start + timedelta(days=n) for n in range((end - start).days + 1)
                             if (start.weekday() + n) % 7 in weekdays]
            if not data["dates"]:
                self.add_error("weekdays", "В выбранный период таких дней недели нет.")
        return data

    @transaction.atomic
    def save(self, case):
        values = {name: self.cleaned_data[name] for name in (
            "title", "development_area", "goal", "instructions", "duration_minutes", "materials", "observation", "easier_version", "resource_url",
        )}
        lookup = {"case": case, "submission_key": self.cleaned_data["submission_key"]}
        # Write first, just as when claiming a case. Concurrent retries wait for
        # the winning transaction (including its dates) before reading on SQLite.
        ExerciseAssignment.objects.bulk_create([ExerciseAssignment(**lookup, **values)], ignore_conflicts=True)
        assignment = ExerciseAssignment.objects.get(**lookup)
        if not assignment.days.exists():
            ExerciseDay.objects.bulk_create([ExerciseDay(assignment=assignment, date=d) for d in self.cleaned_data["dates"]])
        return assignment


class ReviewForm(forms.Form):
    review_date = date_field("Когда вернуться к плану?", required=False)
    specialist_memo = text("Личная заметка специалиста", "Что вы хотите уточнить при следующем просмотре?")


class ChangeDayForm(forms.Form):
    date = date_field("Новая дата")
    instructions_override = text("Инструкция на этот день", "Оставьте пустым, чтобы использовать обычную инструкцию.")

    def clean_date(self):
        value = self.cleaned_data["date"]
        if value < timezone.localdate():
            raise forms.ValidationError("Выберите сегодня или более позднюю дату.")
        return value


class FeedbackForm(forms.Form):
    scheduled_for = forms.DateField(input_formats=["%Y-%m-%d"])
    status = forms.ChoiceField(choices=[(s.value, s.label) for s in (ExerciseDay.Status.DONE, ExerciseDay.Status.SKIPPED)])
    parent_note = text("Ваш комментарий", "Что получилось? Что оказалось трудным?")
