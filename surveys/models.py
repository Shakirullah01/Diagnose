from django.conf import settings
from django.db import models

from children.models import Child, ChildProfile


class SurveyType(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=50, unique=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Question(models.Model):
    survey_type = models.ForeignKey(SurveyType, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField()
    order = models.PositiveIntegerField(default=0)
    category = models.CharField(max_length=255, blank=True, db_index=True, verbose_name="Категория")
    is_active = models.BooleanField(default=True)
    age_min_months = models.PositiveSmallIntegerField(null=True, blank=True)
    age_max_months = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return f"{self.survey_type.slug}: {self.text[:60]}"


class AnswerOption(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="answer_options")
    text = models.CharField(max_length=200)
    value = models.CharField(max_length=50, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return self.text


class SurveyScaleOption(models.Model):
    """Standard answer scale per survey type (e.g. KID/RCDI: 1,2,3 with scores)."""

    survey_type = models.ForeignKey(SurveyType, on_delete=models.CASCADE, related_name="scale_options")
    value = models.PositiveSmallIntegerField(verbose_name="Значение (1, 2, 3)")
    text = models.CharField(max_length=200)
    score = models.PositiveSmallIntegerField(default=0, verbose_name="Балл")

    class Meta:
        ordering = ["survey_type", "value"]
        unique_together = (("survey_type", "value"),)

    def __str__(self) -> str:
        return f"{self.survey_type.slug}: {self.value} — {self.text}"


class KidNorm(models.Model):
    """KID norms: match by closest age_months + category (no sex)."""

    age_months = models.FloatField(verbose_name="Возраст (месяцев)")
    category = models.CharField(max_length=10, db_index=True, verbose_name="Категория")
    normal = models.FloatField(verbose_name="Норма (порог)")
    warning = models.FloatField(verbose_name="Пограничное (порог)")
    low = models.FloatField(verbose_name="Низкий уровень (порог)")

    class Meta:
        ordering = ["age_months", "category"]
        verbose_name = "Норма KID (по категории)"
        verbose_name_plural = "Нормы KID (по категориям)"
        indexes = [
            models.Index(fields=["category", "age_months"]),
        ]

    def __str__(self) -> str:
        return f"{self.age_months} мес. {self.category}: норма ≥{self.normal}"


class RCDINorm(models.Model):
    """RCDI norms: match by closest age_months + sex + category."""

    age_months = models.FloatField(verbose_name="Возраст (месяцев)")
    sex = models.CharField(max_length=1, choices=[("M", "М"), ("F", "Ж")], db_index=True)
    category = models.CharField(max_length=10, db_index=True, verbose_name="Категория")
    normal = models.FloatField(verbose_name="Норма (порог)")
    warning = models.FloatField(verbose_name="Пограничное (порог)")
    low = models.FloatField(verbose_name="Низкий уровень (порог)")

    class Meta:
        ordering = ["age_months", "sex", "category"]
        verbose_name = "Норма RCDI"
        verbose_name_plural = "Нормы RCDI"
        indexes = [
            models.Index(fields=["sex", "category", "age_months"]),
        ]

    def __str__(self) -> str:
        return f"{self.age_months} мес. {self.sex} {self.category}: норма ≥{self.normal}"


class SurveySession(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    child = models.ForeignKey(Child, on_delete=models.SET_NULL, null=True, blank=True, related_name="survey_sessions")
    child_profile = models.ForeignKey(
        ChildProfile, on_delete=models.SET_NULL, null=True, blank=True, related_name="survey_sessions"
    )
    survey_type = models.ForeignKey(SurveyType, on_delete=models.PROTECT)
    child_age_months = models.FloatField(null=True, blank=True, verbose_name="Возраст ребёнка (месяцев)")
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    total_score = models.FloatField(null=True, blank=True, verbose_name="Общий балл")
    risk_level = models.CharField(
        max_length=10,
        choices=[("low", "Низкий"), ("medium", "Средний"), ("high", "Высокий")],
        null=True,
        blank=True,
        verbose_name="Уровень риска",
    )
    ejs_routine_analysis = models.JSONField(
        null=True,
        blank=True,
        verbose_name="ЕЖС: анализ по рутинам",
    )
    problematic_routines_count = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name="ЕЖС: проблемных рутин",
    )
    recommended_specialist_consultation = models.BooleanField(
        default=False,
        verbose_name="ЕЖС: рекомендована консультация специалиста",
    )
    per_category_scores = models.JSONField(null=True, blank=True, verbose_name="Баллы по категориям")
    per_category_status = models.JSONField(null=True, blank=True, verbose_name="Оценка по категориям")
    result_text = models.TextField(blank=True, verbose_name="Заключение")
    consent_to_send = models.BooleanField(default=False, verbose_name="Согласие на отправку специалисту")

    # Guest flow (no account required before seeing results)
    guest_birth_date = models.DateField(null=True, blank=True, verbose_name="Дата рождения (гость)")
    guest_gender = models.CharField(max_length=10, null=True, blank=True, verbose_name="Пол (гость)")
    guest_child_profile_data = models.JSONField(null=True, blank=True, verbose_name="Анкета ребёнка (гость)")
    guest_contact_data = models.JSONField(null=True, blank=True, verbose_name="Контакты (гость)")

    STATUS_NEW = "new"
    STATUS_VIEWED = "viewed"
    STATUS_CHOICES = [
        (STATUS_NEW, "Новый"),
        (STATUS_VIEWED, "Просмотрено"),
    ]

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_NEW,
        verbose_name="Статус",
    )

    def __str__(self) -> str:
        return f"{self.survey_type.slug} ({self.started_at:%Y-%m-%d})"


class SurveyReminder(models.Model):
    """
    Напоминание родителю о повторном прохождении опроса для ребёнка.

    Email-рассылка пока не реализована: поле ``notification_sent_at`` зарезервировано
    под будущую отправку через SMTP (например, Yandex Mail или Gmail).
    """

    STATUS_ACTIVE = "active"
    STATUS_COMPLETED = "completed"
    STATUS_DISMISSED = "dismissed"
    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Активно"),
        (STATUS_COMPLETED, "Выполнено"),
        (STATUS_DISMISSED, "Скрыто"),
    ]

    parent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="survey_reminders",
        verbose_name="Родитель",
    )
    child_profile = models.ForeignKey(
        ChildProfile,
        on_delete=models.CASCADE,
        related_name="survey_reminders",
        verbose_name="Анкета ребёнка",
    )
    survey_type = models.ForeignKey(
        SurveyType,
        on_delete=models.CASCADE,
        related_name="survey_reminders",
        verbose_name="Тип опроса",
    )
    last_completed_date = models.DateField(verbose_name="Дата последнего завершения")
    next_survey_date = models.DateField(verbose_name="Рекомендуемая дата повторного прохождения", db_index=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
        db_index=True,
        verbose_name="Статус",
    )
    last_risk_level = models.CharField(
        max_length=10,
        blank=True,
        verbose_name="Уровень риска (снимок, если есть)",
    )
    result_excerpt = models.CharField(
        max_length=500,
        blank=True,
        verbose_name="Краткий снимок результата",
    )
    last_session = models.ForeignKey(
        "SurveySession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reminder_records",
        verbose_name="Последняя завершённая сессия",
    )
    notification_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Отправлено уведомление (email, будущее SMTP)",
        help_text="Заполняется после внедрения рассылки (Yandex Mail SMTP / Gmail SMTP и т.п.).",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создано")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Обновлено")

    class Meta:
        ordering = ["next_survey_date", "id"]
        verbose_name = "Напоминание о повторном опросе"
        verbose_name_plural = "Напоминания о повторных опросах"
        indexes = [
            models.Index(fields=["parent", "status", "next_survey_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.parent_id} / {self.child_profile_id} / {self.survey_type.slug} → {self.next_survey_date}"


class Answer(models.Model):
    session = models.ForeignKey(SurveySession, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    selected_option = models.ForeignKey(AnswerOption, on_delete=models.PROTECT, null=True, blank=True)
    selected_scale_option = models.ForeignKey(
        SurveyScaleOption, on_delete=models.PROTECT, null=True, blank=True, related_name="answers"
    )
    score = models.FloatField(null=True, blank=True, verbose_name="Балл")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (("session", "question"),)

    def __str__(self) -> str:
        return f"Answer({self.session_id}, q={self.question_id})"


class SpecialistNote(models.Model):
    survey_session = models.ForeignKey(SurveySession, on_delete=models.CASCADE, related_name="notes")
    specialist = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="specialist_notes")
    comment = models.TextField(blank=True, verbose_name="Комментарий")
    recommendation = models.TextField(blank=True, verbose_name="Рекомендация для родителей")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Note for session {self.survey_session_id} by {self.specialist_id}"
