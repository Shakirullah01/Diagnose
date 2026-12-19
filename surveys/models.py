from django.conf import settings
from django.db import models

from children.models import Child, ChildProfile


class SurveyType(models.Model):
    name = models.CharField(max_length=100, verbose_name="Название")
    slug = models.SlugField(max_length=50, unique=True, verbose_name="Код")
    description = models.TextField(blank=True, verbose_name="Описание")

    class Meta:
        ordering = ["name"]
        verbose_name = "Тип диагностики"
        verbose_name_plural = "Типы диагностик"

    def __str__(self) -> str:
        return self.name


class Question(models.Model):
    survey_type = models.ForeignKey(
        SurveyType,
        on_delete=models.CASCADE,
        related_name="questions",
        verbose_name="Тип диагностики",
        help_text="KID, RCDI, M-CHAT или ЕЖС",
    )
    text = models.TextField(verbose_name="Текст вопроса")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок")
    category = models.CharField(max_length=255, blank=True, db_index=True, verbose_name="Категория / сфера")
    is_active = models.BooleanField(default=True, verbose_name="Активен")
    age_min_months = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Мин. возраст (мес.)")
    age_max_months = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Макс. возраст (мес.)")

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "Вопрос диагностики"
        verbose_name_plural = "Вопросы диагностик"

    def __str__(self) -> str:
        return f"{self.survey_type.slug}: {self.text[:60]}"


class AnswerOption(models.Model):
    question = models.ForeignKey(
        Question, on_delete=models.CASCADE, related_name="answer_options", verbose_name="Вопрос"
    )
    text = models.CharField(max_length=200, verbose_name="Текст варианта")
    value = models.CharField(max_length=50, blank=True, verbose_name="Значение")
    order = models.PositiveIntegerField(default=0, verbose_name="Порядок")

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "Вариант ответа"
        verbose_name_plural = "Варианты ответов"

    def __str__(self) -> str:
        return self.text


class SurveyScaleOption(models.Model):
    """Standard answer scale per survey type (e.g. KID/RCDI: 1,2,3 with scores)."""

    survey_type = models.ForeignKey(
        SurveyType,
        on_delete=models.CASCADE,
        related_name="scale_options",
        verbose_name="Тип диагностики",
        help_text="KID, RCDI, M-CHAT или ЕЖС",
    )
    value = models.PositiveSmallIntegerField(verbose_name="Значение (1, 2, 3)")
    text = models.CharField(max_length=200, verbose_name="Текст варианта")
    score = models.PositiveSmallIntegerField(default=0, verbose_name="Балл")

    class Meta:
        ordering = ["survey_type", "value"]
        unique_together = (("survey_type", "value"),)
        verbose_name = "Шкала оценки"
        verbose_name_plural = "Шкалы оценки"

    def __str__(self) -> str:
        return f"{self.survey_type.slug}: {self.value} — {self.text}"


class KidNorm(models.Model):
    """KID norms: match by closest age_months + category (no sex)."""

    age_months = models.FloatField(
        verbose_name="Возраст (месяцев)",
        help_text="Используется системой для сравнения результата ребёнка с возрастной нормой",
    )
    category = models.CharField(max_length=10, db_index=True, verbose_name="Категория / сфера")
    normal = models.FloatField(verbose_name="Норма (порог)")
    warning = models.FloatField(verbose_name="Пограничное (порог)")
    low = models.FloatField(verbose_name="Низкий уровень (порог)")

    class Meta:
        ordering = ["age_months", "category"]
        verbose_name = "Возрастная норма KID"
        verbose_name_plural = "Возрастные нормы KID"
        indexes = [
            models.Index(fields=["category", "age_months"]),
        ]

    def __str__(self) -> str:
        return f"{self.age_months} мес. {self.category}: норма ≥{self.normal}"


class RCDINorm(models.Model):
    """RCDI norms: match by closest age_months + sex + category."""

    age_months = models.FloatField(
        verbose_name="Возраст (месяцев)",
        help_text="Используется системой для сравнения результата ребёнка с возрастной нормой",
    )
    sex = models.CharField(max_length=1, choices=[("M", "М"), ("F", "Ж")], db_index=True, verbose_name="Пол")
    category = models.CharField(max_length=10, db_index=True, verbose_name="Категория / сфера")
    normal = models.FloatField(verbose_name="Норма (порог)")
    warning = models.FloatField(verbose_name="Пограничное (порог)")
    low = models.FloatField(verbose_name="Низкий уровень (порог)")

    class Meta:
        ordering = ["age_months", "sex", "category"]
        verbose_name = "Возрастная норма RCDI"
        verbose_name_plural = "Возрастные нормы RCDI"
        indexes = [
            models.Index(fields=["sex", "category", "age_months"]),
        ]

    def __str__(self) -> str:
        return f"{self.age_months} мес. {self.sex} {self.category}: норма ≥{self.normal}"


class SurveySession(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Пользователь",
    )
    child = models.ForeignKey(
        Child,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="survey_sessions",
        verbose_name="Ребёнок",
    )
    child_profile = models.ForeignKey(
        ChildProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="survey_sessions",
        verbose_name="Анкета ребёнка",
    )
    survey_type = models.ForeignKey(
        SurveyType,
        on_delete=models.PROTECT,
        verbose_name="Тип диагностики",
        help_text="KID, RCDI, M-CHAT или ЕЖС",
    )
    child_age_months = models.FloatField(null=True, blank=True, verbose_name="Возраст ребёнка (месяцев)")
    started_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата начала")
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Дата прохождения")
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
    result_text = models.TextField(blank=True, verbose_name="Результат")
    parent_llm_summary = models.TextField(
        blank=True,
        verbose_name="Краткое пояснение для родителя (ИИ)",
        help_text="Кэшированный текст от GigaChat; пусто — ещё не сгенерировано или отключено",
    )
    consent_to_send = models.BooleanField(
        default=False,
        verbose_name="Отправлено специалисту",
        help_text="Показывает, дал ли родитель согласие на передачу результата специалисту",
    )
    queue_intake = models.JSONField(default=dict, blank=True, verbose_name="Сведения анкеты на момент отправки")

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

    # Повторное прохождение / динамика / приоритет специалиста (KID/RCDI)
    previous_session = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="retest_sessions",
        verbose_name="Предыдущая сессия (тот же ребёнок)",
    )
    dynamics_score = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Динамика D (0..1)",
        help_text="0, если нет предыдущей завершённой сессии того же типа у этого ребёнка",
    )
    dynamics_detail = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Детали динамики",
    )
    priority_a = models.FloatField(null=True, blank=True, verbose_name="Фактор A (выраженность)")
    priority_m = models.FloatField(null=True, blank=True, verbose_name="Фактор M (несколько сфер)")
    priority_r = models.FloatField(null=True, blank=True, verbose_name="Фактор R (красные флаги)")
    priority_score = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Приоритет P (0..100)",
        help_text="P = 100*(0.40A + 0.30M + 0.20D + 0.10R)",
    )

    QUEUE_URGENT = "urgent"
    QUEUE_SOON = "soon"
    QUEUE_PLANNED = "planned"
    QUEUE_NONE = "none"
    QUEUE_LEVEL_CHOICES = [
        (QUEUE_URGENT, "Срочно"),
        (QUEUE_SOON, "Скоро"),
        (QUEUE_PLANNED, "Планово"),
        (QUEUE_NONE, "Вне очереди"),
    ]
    queue_level = models.CharField(
        max_length=20,
        choices=QUEUE_LEVEL_CHOICES,
        blank=True,
        default="",
        db_index=True,
        verbose_name="Уровень очереди",
    )

    class Meta:
        verbose_name = "Пройденная диагностика"
        verbose_name_plural = "Пройденные диагностики"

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
        verbose_name="Тип диагностики",
        help_text="KID, RCDI, M-CHAT или ЕЖС",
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
        verbose_name = "Напоминание о повторном прохождении"
        verbose_name_plural = "Напоминания о повторном прохождении"
        indexes = [
            models.Index(fields=["parent", "status", "next_survey_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.parent_id} / {self.child_profile_id} / {self.survey_type.slug} → {self.next_survey_date}"


class Answer(models.Model):
    session = models.ForeignKey(
        SurveySession, on_delete=models.CASCADE, related_name="answers", verbose_name="Пройденная диагностика"
    )
    question = models.ForeignKey(Question, on_delete=models.PROTECT, verbose_name="Вопрос")
    selected_option = models.ForeignKey(
        AnswerOption, on_delete=models.PROTECT, null=True, blank=True, verbose_name="Выбранный вариант"
    )
    selected_scale_option = models.ForeignKey(
        SurveyScaleOption,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="answers",
        verbose_name="Выбранная шкала",
    )
    score = models.FloatField(null=True, blank=True, verbose_name="Балл")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        unique_together = (("session", "question"),)
        verbose_name = "Ответ родителя"
        verbose_name_plural = "Ответы родителей"

    def __str__(self) -> str:
        return f"Answer({self.session_id}, q={self.question_id})"


class SpecialistNote(models.Model):
    survey_session = models.ForeignKey(
        SurveySession, on_delete=models.CASCADE, related_name="notes", verbose_name="Пройденная диагностика"
    )
    specialist = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="specialist_notes",
        verbose_name="Специалист",
    )
    comment = models.TextField(blank=True, verbose_name="Комментарий")
    recommendation = models.TextField(blank=True, verbose_name="Рекомендация для родителей")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Дата создания")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Комментарий специалиста"
        verbose_name_plural = "Комментарии специалиста"

    def __str__(self) -> str:
        return f"Note for session {self.survey_session_id} by {self.specialist_id}"


class CareCase(models.Model):
    """One specialist takes responsibility for one identifiable child, not one survey."""

    specialist = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="care_cases")
    started_at = models.DateTimeField(auto_now_add=True)
    review_date = models.DateField(null=True, blank=True)
    specialist_memo = models.TextField(blank=True)
    profile = models.OneToOneField(ChildProfile, null=True, blank=True, on_delete=models.CASCADE, related_name="care_case")
    legacy_child = models.OneToOneField(Child, null=True, blank=True, on_delete=models.CASCADE, related_name="care_case")
    # No reliable child identifier for a guest. Never merge families by name/email.
    intake_session = models.OneToOneField(SurveySession, null=True, blank=True, on_delete=models.CASCADE, related_name="individual_case")

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(profile__isnull=False, legacy_child__isnull=True, intake_session__isnull=True)
                    | models.Q(profile__isnull=True, legacy_child__isnull=False, intake_session__isnull=True)
                    | models.Q(profile__isnull=True, legacy_child__isnull=True, intake_session__isnull=False)
                ),
                name="care_has_one_child_identity",
            ),
        ]

    @property
    def child_name(self):
        if self.profile_id:
            return self.profile.child_name
        if self.legacy_child_id:
            return str(self.legacy_child)
        return (self.intake_session.guest_child_profile_data or {}).get("child_name") or "Ребёнок без анкеты"

    @property
    def has_parent_account(self):
        return bool(self.profile_id or self.legacy_child_id or self.intake_session.user_id)


class ChildQueueState(models.Model):
    """Only specialist-entered information; calculated queue positions are never persisted."""

    class Choice(models.TextChoices):
        URGENT = "urgent", "Срочно"
        SOON = "soon", "Скоро"
        PLANNED = "planned", "Планово"
        REVIEW = "review", "Требует решения"
        SPEECH = "speech", "К специалисту по развитию речи"
        OUTSIDE = "outside", "Вне активной очереди"

    FACT_LABELS = {
        "birth_diagnosis": "Диагноз с рождения",
        "birth_consequences": "Последствия осложнений при родах для ребёнка",
        "skill_loss": "Утрата ранее приобретённых навыков",
    }

    profile = models.OneToOneField(ChildProfile, null=True, blank=True, on_delete=models.CASCADE, related_name="queue_state")
    legacy_child = models.OneToOneField(Child, null=True, blank=True, on_delete=models.CASCADE, related_name="queue_state")
    intake_session = models.OneToOneField(SurveySession, null=True, blank=True, on_delete=models.CASCADE, related_name="individual_queue_state")
    manual_choice = models.CharField(max_length=12, choices=Choice.choices, default="", blank=True)
    manual_reason = models.CharField(max_length=1000, blank=True)
    birth_diagnosis = models.BooleanField(null=True, blank=True)
    birth_consequences = models.BooleanField(null=True, blank=True)
    skill_loss = models.BooleanField(null=True, blank=True)
    external_services = models.BooleanField(default=False)
    external_reason = models.CharField(max_length=1000, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(profile__isnull=False, legacy_child__isnull=True, intake_session__isnull=True)
                    | models.Q(profile__isnull=True, legacy_child__isnull=False, intake_session__isnull=True)
                    | models.Q(profile__isnull=True, legacy_child__isnull=True, intake_session__isnull=False)
                ), name="queue_has_one_child_identity",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(manual_choice="", manual_reason="")
                    | (models.Q(manual_choice__in=["urgent", "soon", "planned", "review", "speech", "outside"])
                       & ~models.Q(manual_reason=""))
                ), name="queue_valid_manual_choice",
            ),
            models.CheckConstraint(
                condition=(models.Q(external_services=False, external_reason="")
                           | (models.Q(external_services=True) & ~models.Q(external_reason=""))),
                name="queue_valid_external_reason",
            ),
        ]

    @property
    def facts(self):
        return {key: getattr(self, key) for key in self.FACT_LABELS}

    @property
    def history(self):
        # Loaded only on the specialist card; the dashboard never needs this log.
        return self.events.select_related("author")


class QueueStateEvent(models.Model):
    class Action(models.TextChoices):
        MANUAL = "manual", "Ручное решение"
        RESET = "reset", "Возврат к автоматическому расчёту"
        FACT = "fact", "Уточнение сведений"
        EXTERNAL_ON = "external_on", "Начаты услуги в другой организации"
        EXTERNAL_OFF = "external_off", "Снята отметка о внешних услугах"

    state = models.ForeignKey(ChildQueueState, on_delete=models.CASCADE, related_name="events")
    session = models.ForeignKey(SurveySession, null=True, on_delete=models.SET_NULL, related_name="+")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=12, choices=Action.choices)
    reason = models.CharField(max_length=1000)
    # Changes are restricted to queue fields. Never copy a family's full intake into the log.
    before = models.JSONField()
    after = models.JSONField()

    class Meta:
        ordering = ["-created_at", "-pk"]

    @property
    def detail(self):
        if self.action in (self.Action.MANUAL, self.Action.RESET):
            labels = {"": "Автоматически", **dict(ChildQueueState.Choice.choices)}
            return f"{labels[self.before['manual_choice']]} → {labels[self.after['manual_choice']]}"
        if self.action == self.Action.FACT:
            key = next(iter(self.after))
            labels = {None: "неизвестно", False: "нет", True: "да"}
            return f"{ChildQueueState.FACT_LABELS[key]}: {labels[self.before[key]]} → {labels[self.after[key]]}"
        return ""


class ExerciseAssignment(models.Model):
    case = models.ForeignKey(CareCase, on_delete=models.CASCADE, related_name="assignments")
    submission_key = models.UUIDField()
    title = models.CharField(max_length=150)
    development_area = models.CharField(max_length=100, blank=True)
    goal = models.CharField(max_length=250)
    instructions = models.TextField()
    duration_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    materials = models.TextField(blank=True)
    observation = models.TextField(blank=True)
    easier_version = models.TextField(blank=True)
    resource_url = models.URLField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["case", "submission_key"], name="one_exercise_submission"),
        ]


class ExerciseDay(models.Model):
    class Status(models.TextChoices):
        PLANNED = "planned", "Запланировано"
        DONE = "done", "Выполнено"
        SKIPPED = "skipped", "Пропустили"

    assignment = models.ForeignKey(ExerciseAssignment, on_delete=models.CASCADE, related_name="days")
    date = models.DateField(db_index=True)
    instructions_override = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLANNED)
    parent_note = models.TextField(blank=True)

    class Meta:
        ordering = ["date", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "date"], name="one_exercise_per_assignment_date"),
        ]
