"""Generate a short parent-facing result summary via GigaChat."""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings

from surveys.gigachat import GigaChatError, chat_completion, gigachat_configured

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
Ты помощник сервиса ранней диагностики развития ребёнка (KID / RCDI).
Твоя задача — коротко и спокойно объяснить родителям уже посчитанный результат скрининга.

Жёсткие правила:
- Это скрининг/оценка, НЕ медицинский диагноз. Не ставь диагнозы (включая РАС, ЗПР и т.п.).
- Не выдумывай баллы, статусы и рекомендации, которых нет во входных данных.
- Не пугай. Пиши тепло, ясно, на русском, без канцелярита.
- Не обещай лечение и не назначай лекарства.
- Если есть зоны риска или отставание — мягко предложи обратиться в Службу ранней помощи / к специалисту.
- Не используй markdown, списки с маркерами и эмодзи.

Формат ответа:
- 1 короткий абзац (3–5 предложений) общим итогом.
- При необходимости второй короткий абзац «что делать дальше».
- Максимум ~120 слов суммарно.
"""


def _survey_label(slug: str) -> str:
    return {"kdi": "KID", "rcdi": "RCDI"}.get(slug, slug.upper())


def build_user_prompt(
    *,
    survey_slug: str,
    age_months: float | None,
    parent_result_status: str | None,
    final_conclusion: str | None,
    result_rows: list[dict[str, Any]],
) -> str:
    lines = [
        f"Методика: {_survey_label(survey_slug)}",
        f"Возраст ребёнка (месяцев): {age_months if age_months is not None else 'не указан'}",
        f"Итоговый статус для родителя: {parent_result_status or 'не указан'}",
        f"Заключение системы: {final_conclusion or 'нет'}",
        "Оценки по областям:",
    ]
    for row in result_rows:
        lines.append(
            f"- {row.get('label')}: балл {row.get('score')}, "
            f"норма {row.get('normal_display')}, статус «{row.get('status') or '—'}»"
        )
    lines.append(
        "Напиши короткое пояснение для родителя строго по этим данным."
    )
    return "\n".join(lines)


def generate_parent_summary_text(
    *,
    survey_slug: str,
    age_months: float | None,
    parent_result_status: str | None,
    final_conclusion: str | None,
    result_rows: list[dict[str, Any]],
) -> str:
    user_prompt = build_user_prompt(
        survey_slug=survey_slug,
        age_months=age_months,
        parent_result_status=parent_result_status,
        final_conclusion=final_conclusion,
        result_rows=result_rows,
    )
    return chat_completion(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.25,
        max_tokens=400,
    )


def get_or_create_parent_llm_summary(session, context: dict[str, Any]) -> str | None:
    """Return cached summary, or generate and persist once when GigaChat is enabled."""
    existing = (getattr(session, "parent_llm_summary", None) or "").strip()
    if existing:
        return existing

    if not context.get("development_result"):
        return None
    if not gigachat_configured():
        return None

    try:
        text = generate_parent_summary_text(
            survey_slug=session.survey_type.slug,
            age_months=session.child_age_months,
            parent_result_status=context.get("parent_result_status"),
            final_conclusion=context.get("final_conclusion_text"),
            result_rows=context.get("result_rows") or [],
        )
    except GigaChatError:
        logger.exception("GigaChat parent summary failed for session %s", session.pk)
        return None
    except Exception:
        logger.exception("Unexpected error generating parent summary for session %s", session.pk)
        return None

    text = (text or "").strip()
    if not text:
        return None

    session.parent_llm_summary = text
    session.save(update_fields=["parent_llm_summary"])
    return text


def parent_llm_summary_enabled() -> bool:
    return bool(getattr(settings, "GIGACHAT_ENABLED", False))
