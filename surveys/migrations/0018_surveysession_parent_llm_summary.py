from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("surveys", "0017_child_queue_state"),
    ]

    operations = [
        migrations.AddField(
            model_name="surveysession",
            name="parent_llm_summary",
            field=models.TextField(
                blank=True,
                help_text="Кэшированный текст от GigaChat; пусто — ещё не сгенерировано или отключено",
                verbose_name="Краткое пояснение для родителя (ИИ)",
            ),
        ),
    ]
