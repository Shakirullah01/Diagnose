"""PDF report generation for parent and specialist views."""

from __future__ import annotations

import math
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from xhtml2pdf import pisa

from surveys.age_utils import format_ezhs_skill_age_label, gender_for_display
from surveys.ejs_result import build_ejs_result
from surveys.mchat_scoring import CRITICAL_QUESTION_NUMBERS, RISK_TEXTS, infer_answer_from_score
from surveys.models import Answer, SurveySession
from surveys.result_display import build_development_result_context

SYSTEM_NAME = "Система ранней диагностики развития детей"

SURVEY_LABELS: dict[str, str] = {
    "kdi": "КИД",
    "rcdi": "RCDI",
    "ezhs": "ЕЖС",
    "m-chat": "M-CHAT",
}

SLUG_PDF_NAMES: dict[str, str] = {
    "kdi": "kid",
    "rcdi": "rcdi",
    "m-chat": "mchat",
    "ezhs": "ejs",
}

RCDI_CATEGORY_LABELS_PDF: dict[str, str] = {
    "SO": "Социальная сфера",
    "SE": "Самообслуживание",
    "GR": "Крупная моторика",
    "FI": "Мелкая моторика",
    "EX": "Экспрессивная речь",
    "LA": "Понимание речи",
}

FONT_PATH = Path(settings.BASE_DIR) / "assets" / "fonts" / "DejaVuSans.ttf"
FONT_DIR = FONT_PATH.parent
PDF_FONT_FAMILY = "DejaVuSans"
FONT_FILE_NAME = "DejaVuSans.ttf"
_PISA_FONT_PATCHED = False


def _register_pdf_font() -> None:
    if FONT_PATH.exists() and PDF_FONT_FAMILY not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(PDF_FONT_FAMILY, str(FONT_PATH)))


def _patch_pisa_font_loading() -> None:
    """Use the real TTF path so ReportLab can embed Cyrillic (avoids broken temp files on Windows)."""
    global _PISA_FONT_PATCHED
    if _PISA_FONT_PATCHED:
        return
    from xhtml2pdf.files import pisaFileObject

    font_path = str(FONT_PATH.resolve())
    original_get_named = pisaFileObject.getNamedFile

    def get_named_file(self):  # noqa: ANN001
        uri = self.uri
        if uri is not None:
            uri_norm = str(uri).replace("\\", "/")
            if uri_norm.endswith(FONT_FILE_NAME) or font_path.replace("\\", "/") in uri_norm:
                return font_path
        return original_get_named(self)

    pisaFileObject.getNamedFile = get_named_file
    _PISA_FONT_PATCHED = True


_register_pdf_font()


def _pdf_link_callback(uri: str, rel: str) -> str:
    if uri and (FONT_FILE_NAME in uri or uri.endswith(".ttf")):
        return str(FONT_PATH.resolve())
    return uri


def _pdf_font_context() -> dict[str, str]:
    return {
        "pdf_font_family": PDF_FONT_FAMILY,
        "pdf_font_file": FONT_FILE_NAME,
    }


def _floor_months(value: Any) -> str:
    if value is None or value == "":
        return "—"
    try:
        return str(int(math.floor(float(value))))
    except (TypeError, ValueError):
        return str(value)


def _format_date(value: date | datetime | None) -> str:
    if not value:
        return "—"
    if isinstance(value, datetime):
        value = timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    return value.strftime("%d.%m.%Y")


def _format_datetime(value: datetime | None) -> str:
    if not value:
        return "—"
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime("%d.%m.%Y %H:%M")


def pdf_filename(prefix: str, slug: str, when: date | datetime | None) -> str:
    slug_part = SLUG_PDF_NAMES.get(slug, slug.replace("-", ""))
    if isinstance(when, datetime):
        day = when.date()
    elif isinstance(when, date):
        day = when
    else:
        day = timezone.localdate()
    return f"{prefix}_{slug_part}_{day.isoformat()}.pdf"


def _child_summary(session: SurveySession) -> dict[str, Any]:
    if session.child_profile_id and session.child_profile:
        cp = session.child_profile
        age = session.child_age_months
        if age is None:
            age = cp.age_months_float()
        return {
            "name": cp.child_name or "—",
            "birth_date": cp.birth_date,
            "birth_date_display": _format_date(cp.birth_date),
            "age_months": age,
            "age_display": _floor_months(age),
            "gender": cp.gender or "—",
        }
    if session.guest_child_profile_data:
        data = session.guest_child_profile_data or {}
        return {
            "name": data.get("child_name") or "—",
            "birth_date": session.guest_birth_date,
            "birth_date_display": _format_date(session.guest_birth_date),
            "age_months": session.child_age_months,
            "age_display": _floor_months(session.child_age_months),
            "gender": gender_for_display(session.guest_gender or data.get("gender")),
        }
    if session.child_id and session.child:
        ch = session.child
        return {
            "name": f"{ch.first_name} {ch.last_name}".strip() or "—",
            "birth_date": ch.date_of_birth,
            "birth_date_display": _format_date(ch.date_of_birth),
            "age_months": session.child_age_months or ch.age_months,
            "age_display": _floor_months(session.child_age_months or ch.age_months),
            "gender": "—",
        }
    return {
        "name": "—",
        "birth_date": None,
        "birth_date_display": "—",
        "age_months": session.child_age_months,
        "age_display": _floor_months(session.child_age_months),
        "gender": "—",
    }


def _parent_contact_summary(session: SurveySession) -> dict[str, Any]:
    if session.child_profile_id and session.child_profile:
        cp = session.child_profile
        user = session.user
        return {
            "email": getattr(user, "email", "") if user else "—",
            "phone": cp.phone or "—",
            "address": cp.address or "—",
            "filled_by": cp.get_filled_by_display() if cp.filled_by else "—",
        }
    contact = session.guest_contact_data if isinstance(session.guest_contact_data, dict) else {}
    guest = session.guest_child_profile_data if isinstance(session.guest_child_profile_data, dict) else {}
    return {
        "email": contact.get("email") or "—",
        "phone": contact.get("phone") or "—",
        "address": contact.get("address") or "—",
        "filled_by": guest.get("filled_by") or "—",
        "max": contact.get("max") or "—",
        "vk": contact.get("vk") or "—",
    }


def _answer_text(session: SurveySession, ans: Answer) -> str:
    if ans.selected_scale_option_id:
        opt = ans.selected_scale_option
        return f"{opt.value} — {opt.text}"
    if ans.selected_option_id:
        return ans.selected_option.text
    if session.survey_type.slug == "m-chat":
        return "Да" if infer_answer_from_score(ans.question.order, ans.score) == "yes" else "Нет"
    return "не выбран"


def _build_mchat_context(session: SurveySession) -> dict[str, Any]:
    failed_answers = []
    for ans in session.answers.select_related("question").order_by("question__order"):
        if int(ans.score or 0) == 1:
            order = ans.question.order
            failed_answers.append(
                {
                    "order": order,
                    "text": ans.question.text,
                    "is_critical": bool(order in CRITICAL_QUESTION_NUMBERS) if order is not None else False,
                }
            )
    return {
        "mchat_failed_questions": int(session.total_score or 0),
        "mchat_risk_level_text": RISK_TEXTS.get(session.risk_level or "", "—"),
        "mchat_failed_answers": failed_answers,
    }


def _apply_pdf_category_labels(slug: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    PDF-only label normalization.
    - KID already uses full labels in constants.
    - RCDI constants are short; PDF should use full names.
    """
    if slug != "rcdi":
        return rows
    updated: list[dict[str, Any]] = []
    for row in rows:
        code = row.get("code")
        if code in RCDI_CATEGORY_LABELS_PDF:
            updated.append({**row, "label": RCDI_CATEGORY_LABELS_PDF[code]})
        else:
            updated.append(row)
    return updated


def _build_ezhs_context(session: SurveySession, routine_counts: dict | None = None) -> dict[str, Any]:
    if routine_counts is None:
        from surveys.views import _ezhs_routine_question_counts

        routine_counts = _ezhs_routine_question_counts(session)
    stored_disc = None
    if isinstance(session.ejs_routine_analysis, dict):
        dr = session.ejs_routine_analysis.get("parent_discussion_requests")
        if isinstance(dr, dict) and dr:
            stored_disc = dr
    ezhs_pack = build_ejs_result(
        list(session.answers.select_related("question", "selected_option").order_by("question__order")),
        routine_question_counts=routine_counts,
        parent_discussion_requests=stored_disc,
    )
    return {
        "ezhs_result": ezhs_pack,
        "ezhs_routines": ezhs_pack.get("routines", []),
        "ezhs_final_recommendation": ezhs_pack.get("final_recommendation", session.result_text),
    }


def build_parent_pdf_context(session: SurveySession, slug: str) -> dict[str, Any]:
    child = _child_summary(session)
    latest_note = session.notes.order_by("-created_at").first() if hasattr(session, "notes") else None
    context: dict[str, Any] = {
        "system_name": SYSTEM_NAME,
        "report_title": "Отчёт о результатах опроса",
        "report_generated_at": _format_datetime(timezone.now()),
        "survey_slug": slug,
        "survey_title": SURVEY_LABELS.get(slug, slug.upper()),
        "survey_type_name": session.survey_type.name,
        "session": session,
        "child": child,
        "survey_completed_at": _format_datetime(session.completed_at),
        "overall_result": session.result_text or "—",
        "latest_specialist_note": latest_note,
    }
    context.update(_pdf_font_context())
    context.update(build_development_result_context(session, slug))
    if context.get("development_result") and isinstance(context.get("result_rows"), list):
        context["result_rows"] = _apply_pdf_category_labels(slug, context["result_rows"])
    if slug == "ezhs":
        context.update(_build_ezhs_context(session))
    if slug == "m-chat":
        context.update(_build_mchat_context(session))
    return context


def build_specialist_pdf_context(session: SurveySession) -> dict[str, Any]:
    slug = session.survey_type.slug
    child = _child_summary(session)
    contact = _parent_contact_summary(session)

    detail_rows = []
    answer_table_rows = []
    answers = list(session.answers.all())
    questions_ordered = [a.question for a in answers]

    for idx, ans in enumerate(answers):
        q = ans.question
        next_q = questions_ordered[idx + 1] if idx + 1 < len(questions_ordered) else None
        next_min = getattr(next_q, "age_min_months", None) if next_q else None
        age_label = ""
        if slug == "ezhs":
            age_label = format_ezhs_skill_age_label(
                getattr(q, "age_min_months", None),
                getattr(q, "age_max_months", None),
                next_min,
            )
        answer_table_rows.append(
            {
                "number": q.order,
                "text": q.text,
                "answer_text": _answer_text(session, ans),
                "category": (q.category or "").strip() or "—",
                "age_label": age_label or "—",
            }
        )

    if slug in ("kdi", "rcdi"):
        pack = build_development_result_context(session, slug)
        for row in pack.get("result_rows", []):
            detail_rows.append(
                {
                    "code": row.get("code"),
                    "label": row["label"],
                    "score": row["score"],
                    "normal": row.get("normal_display", "—"),
                    "warning": row.get("warning_display", "—"),
                    "status": row.get("status", ""),
                }
            )
        if slug == "rcdi":
            for r in detail_rows:
                code = r.get("code")
                if code in RCDI_CATEGORY_LABELS_PDF:
                    r["label"] = RCDI_CATEGORY_LABELS_PDF[code]

    ezhs_pack = None
    if slug == "ezhs":
        ezhs_ctx = _build_ezhs_context(session)
        ezhs_pack = ezhs_ctx.get("ezhs_result")

    child_profile_fields: list[dict[str, str]] = []
    if session.child_profile_id and session.child_profile:
        cp = session.child_profile
        child_profile_fields = [
            ("Имя", cp.child_name),
            ("Дата рождения", _format_date(cp.birth_date)),
            ("Пол", cp.gender or "—"),
            ("Неделя рождения", str(cp.birth_week) if cp.birth_week else "—"),
            ("Состояние здоровья", cp.get_child_health_display() if cp.child_health else "—"),
            ("Судороги", "Да" if cp.seizures else "Нет"),
            ("Где растёт", cp.get_where_child_grows_display() if cp.where_child_grows else "—"),
            ("Язык в семье", cp.get_family_language_display() if cp.family_language else "—"),
            ("Кто заполнял", cp.get_filled_by_display() if cp.filled_by else "—"),
            ("Телефон", cp.phone or "—"),
            ("Адрес", cp.address or "—"),
        ]
    elif session.guest_child_profile_data:
        for key, val in (session.guest_child_profile_data or {}).items():
            child_profile_fields.append((str(key), str(val)))

    guest_contact_fields: list[tuple[str, str]] = []
    if isinstance(session.guest_contact_data, dict):
        for key, val in session.guest_contact_data.items():
            guest_contact_fields.append((str(key), str(val)))

    family_fields: list[tuple[str, str]] = []
    if session.child_profile_id and session.child_profile:
        cp = session.child_profile
        family_fields = [
            ("Email родителя", getattr(session.user, "email", "") if session.user else "—"),
            ("Кто заполнял", cp.get_filled_by_display() if cp.filled_by else "—"),
            ("Телефон", cp.phone or "—"),
            ("Адрес", cp.address or "—"),
            ("Где воспитывается", cp.get_where_child_grows_display() if cp.where_child_grows else "—"),
            ("Язык", cp.get_family_language_display() if cp.family_language else "—"),
            ("Детей в семье", str(cp.children_count) if cp.children_count else "—"),
            ("Основной воспитатель", cp.get_main_caregiver_display() if cp.main_caregiver else "—"),
        ]

    notes = list(session.notes.select_related("specialist").order_by("-created_at"))

    context: dict[str, Any] = {
        "system_name": SYSTEM_NAME,
        "report_title": "Полный отчёт по кейсу",
        "report_generated_at": _format_datetime(timezone.now()),
        "session": session,
        "survey_slug": slug,
        "survey_title": SURVEY_LABELS.get(slug, slug.upper()),
        "survey_type_name": session.survey_type.name,
        "child": child,
        "contact": contact,
        "child_profile_fields": child_profile_fields,
        "guest_contact_fields": guest_contact_fields,
        "family_fields": family_fields,
        "survey_completed_at": _format_datetime(session.completed_at),
        "detail_rows": detail_rows,
        "mchat_failed_answers": _build_mchat_context(session).get("mchat_failed_answers", []) if slug == "m-chat" else [],
        "answer_table_rows": answer_table_rows,
        "ezhs_result": ezhs_pack,
        "notes": notes,
        "is_guest": session.user_id is None,
    }
    context.update(_pdf_font_context())
    context.update(build_development_result_context(session, slug))
    if slug == "m-chat":
        context.update(_build_mchat_context(session))
    return context


def render_pdf(template_name: str, context: dict[str, Any]) -> bytes:
    if not FONT_PATH.exists():
        raise FileNotFoundError(
            f"PDF font not found at {FONT_PATH}. Place DejaVuSans.ttf in assets/fonts/."
        )
    _patch_pisa_font_loading()
    context = {**context, **_pdf_font_context()}
    html = render_to_string(template_name, context)
    result = BytesIO()
    pdf = pisa.CreatePDF(
        html,
        dest=result,
        encoding="utf-8",
        path=str(FONT_DIR.resolve()),
        link_callback=_pdf_link_callback,
    )
    if pdf.err:
        raise RuntimeError("PDF generation failed")
    return result.getvalue()


def pdf_http_response(pdf_bytes: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
