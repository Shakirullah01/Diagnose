from django.contrib import admin

from .models import (
    Answer,
    AnswerOption,
    KidNorm,
    Question,
    RCDINorm,
    SpecialistNote,
    SurveyReminder,
    SurveyScaleOption,
    SurveySession,
    SurveyType,
)


@admin.register(SurveyType)
class SurveyTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "description_short")
    search_fields = ("name", "slug")

    @admin.display(description="Описание")
    def description_short(self, obj):
        if not obj.description:
            return "—"
        return obj.description[:60] + "…" if len(obj.description) > 60 else obj.description


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("survey_type", "order", "category", "is_active", "short_text")
    list_filter = ("survey_type", "is_active", "category")
    search_fields = ("text", "category")
    ordering = ("survey_type", "order")

    @admin.display(description="Текст вопроса")
    def short_text(self, obj):
        if len(obj.text) > 80:
            return f"{obj.text[:80]}…"
        return obj.text


@admin.register(AnswerOption)
class AnswerOptionAdmin(admin.ModelAdmin):
    list_display = ("question", "order", "text", "value")
    list_filter = ("question__survey_type",)
    search_fields = ("text", "value", "question__text")


@admin.register(SurveySession)
class SurveySessionAdmin(admin.ModelAdmin):
    list_display = (
        "survey_type",
        "child_display",
        "child_profile",
        "started_at",
        "completed_at",
        "total_score",
        "dynamics_score",
        "risk_level",
        "status",
        "consent_to_send",
    )
    list_filter = (
        "survey_type",
        "consent_to_send",
        "status",
        "risk_level",
        "completed_at",
    )
    search_fields = (
        "child__first_name",
        "child__last_name",
        "child_profile__child_name",
        "user__email",
    )
    readonly_fields = ("started_at", "queue_intake")
    exclude = ("queue_level", "priority_score", "priority_a", "priority_m", "priority_r")

    @admin.display(description="Ребёнок")
    def child_display(self, obj):
        if obj.child_profile_id:
            return obj.child_profile.child_name
        if obj.child_id:
            return str(obj.child)
        return "—"


@admin.register(SurveyScaleOption)
class SurveyScaleOptionAdmin(admin.ModelAdmin):
    list_display = ("survey_type", "value", "text", "score")
    list_filter = ("survey_type",)
    search_fields = ("text",)


@admin.register(KidNorm)
class KidNormAdmin(admin.ModelAdmin):
    list_display = ("age_months", "category", "normal", "warning", "low")
    list_filter = ("category",)
    search_fields = ("category",)
    ordering = ("age_months", "category")


@admin.register(RCDINorm)
class RCDINormAdmin(admin.ModelAdmin):
    list_display = ("age_months", "sex", "category", "normal", "warning", "low")
    list_filter = ("sex", "category")
    search_fields = ("category",)
    ordering = ("age_months", "sex", "category")


@admin.register(Answer)
class AnswerAdmin(admin.ModelAdmin):
    list_display = ("session", "question", "answer_display", "score", "created_at")
    list_filter = ("session__survey_type",)
    search_fields = ("question__text", "selected_option__text", "selected_scale_option__text")
    readonly_fields = ("created_at",)

    @admin.display(description="Ответ")
    def answer_display(self, obj):
        if obj.selected_option_id:
            return obj.selected_option.text
        if obj.selected_scale_option_id:
            return obj.selected_scale_option.text
        return "—"


@admin.register(SurveyReminder)
class SurveyReminderAdmin(admin.ModelAdmin):
    list_display = (
        "child_profile",
        "parent",
        "survey_type",
        "next_survey_date",
        "status",
        "last_completed_date",
    )
    list_filter = ("survey_type", "status", "next_survey_date")
    search_fields = ("child_profile__child_name", "parent__email")
    readonly_fields = ("created_at", "updated_at")


@admin.register(SpecialistNote)
class SpecialistNoteAdmin(admin.ModelAdmin):
    list_display = ("survey_session", "specialist", "comment_short", "created_at")
    list_filter = ("created_at",)
    search_fields = ("comment", "recommendation", "specialist__email", "survey_session__id")
    readonly_fields = ("created_at",)

    @admin.display(description="Комментарий")
    def comment_short(self, obj):
        if not obj.comment:
            return "—"
        return obj.comment[:60] + "…" if len(obj.comment) > 60 else obj.comment
