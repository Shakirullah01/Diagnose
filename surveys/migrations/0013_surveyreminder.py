import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("children", "0003_child_profile_anketa"),
        ("surveys", "0012_expand_question_category_and_restore_ezhs_topics"),
    ]

    operations = [
        migrations.CreateModel(
            name="SurveyReminder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("last_completed_date", models.DateField(verbose_name="Дата последнего завершения")),
                (
                    "next_survey_date",
                    models.DateField(db_index=True, verbose_name="Рекомендуемая дата повторного прохождения"),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("active", "Активно"),
                            ("completed", "Выполнено"),
                            ("dismissed", "Скрыто"),
                        ],
                        db_index=True,
                        default="active",
                        max_length=20,
                        verbose_name="Статус",
                    ),
                ),
                (
                    "last_risk_level",
                    models.CharField(blank=True, max_length=10, verbose_name="Уровень риска (снимок, если есть)"),
                ),
                ("result_excerpt", models.CharField(blank=True, max_length=500, verbose_name="Краткий снимок результата")),
                (
                    "notification_sent_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="Заполняется после внедрения рассылки (Yandex Mail SMTP / Gmail SMTP и т.п.).",
                        null=True,
                        verbose_name="Отправлено уведомление (email, будущее SMTP)",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Создано")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Обновлено")),
                (
                    "child_profile",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="survey_reminders",
                        to="children.childprofile",
                        verbose_name="Анкета ребёнка",
                    ),
                ),
                (
                    "last_session",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="reminder_records",
                        to="surveys.surveysession",
                        verbose_name="Последняя завершённая сессия",
                    ),
                ),
                (
                    "parent",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="survey_reminders",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Родитель",
                    ),
                ),
                (
                    "survey_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="survey_reminders",
                        to="surveys.surveytype",
                        verbose_name="Тип опроса",
                    ),
                ),
            ],
            options={
                "verbose_name": "Напоминание о повторном опросе",
                "verbose_name_plural": "Напоминания о повторных опросах",
                "ordering": ["next_survey_date", "id"],
            },
        ),
        migrations.AddIndex(
            model_name="surveyreminder",
            index=models.Index(fields=["parent", "status", "next_survey_date"], name="surveys_sur_parent__e4e0c2_idx"),
        ),
    ]
