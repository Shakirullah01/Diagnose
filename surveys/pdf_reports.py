"""PDF report generation for parent and specialist views."""

from __future__ import annotations

import csv
import math
from datetime import date, datetime
from functools import lru_cache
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

from surveys.age_utils import format_age_months, format_ezhs_skill_age_label, gender_for_display
from surveys.ejs_result import build_ejs_result
from surveys.mchat_scoring import CRITICAL_QUESTION_NUMBERS, RISK_TEXTS, infer_answer_from_score
from surveys.models import Answer, SurveySession
from surveys.result_display import build_development_result_context

SYSTEM_NAME = "Система ранней диагностики развития детей"
FULL_REPORT_TITLE = "Полный отчёт по результатам опроса"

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

KID_CATEGORY_LABELS_PDF: dict[str, str] = {
    "F": "Сводный показатель",
    "COG": "Когнитивное развитие",
    "MOT": "Двигательное развитие",
    "LAN": "Развитие речи",
    "SEL": "Самообслуживание",
    "SOC": "Социальное взаимодействие",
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
FULL_REPORT_TEMPLATE = "reports/full_report_pdf.html"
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


@lru_cache(maxsize=1)
def _ejs_routine_full_names() -> tuple[str, ...]:
    path = Path(settings.BASE_DIR) / "data" / "system" / "ejs_questions.csv"
    names: set[str] = set()
    if not path.exists():
        return tuple()
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            topic = (row.get("topic") or "").strip()
            if topic:
                names.add(topic)
    return tuple(sorted(names, key=len, reverse=True))


def pdf_category_label(slug: str, code: str | None) -> str:
    """Map internal category code to Russian PDF label; fallback to original code."""
    if not code:
        return "—"
    key = str(code).strip().upper()
    if slug == "kdi":
        return KID_CATEGORY_LABELS_PDF.get(key, str(code).strip())
    if slug == "rcdi":
        return RCDI_CATEGORY_LABELS_PDF.get(key, str(code).strip())
    return str(code).strip()


def pdf_ejs_routine_display(name: str | None) -> str:
    """Resolve truncated or partial EJS routine names to full Russian titles."""
    raw = (name or "").strip()
    if not raw:
        return "—"
    full_names = _ejs_routine_full_names()
    if raw in full_names:
        return raw
    upper = raw.upper()
    prefix_matches = [full for full in full_names if full.upper().startswith(upper)]
    if len(prefix_matches) == 1:
        return prefix_matches[0]
    if len(prefix_matches) > 1:
        best = max(prefix_matches, key=len)
        if best.upper().startswith(upper):
            return best
    return raw


def _pdf_category_column(slug: str, raw_category: str | None) -> str:
    category = (raw_category or "").strip()
    if not category:
        return "—"
    if slug == "ezhs":
        return pdf_ejs_routine_display(category)
    if slug in ("kdi", "rcdi"):
        return pdf_category_label(slug, category)
    return category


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
            "age_display": format_age_months(age),
            "gender": cp.gender or "—",
        }
    if session.guest_child_profile_data:
        data = session.guest_child_profile_data or {}
        return {
            "name": data.get("child_name") or "—",
            "birth_date": session.guest_birth_date,
            "birth_date_display": _format_date(session.guest_birth_date),
            "age_months": session.child_age_months,
            "age_display": format_age_months(session.child_age_months),
            "gender": gender_for_display(session.guest_gender or data.get("gender")),
        }
    if session.child_id and session.child:
        ch = session.child
        return {
            "name": f"{ch.first_name} {ch.last_name}".strip() or "—",
            "birth_date": ch.date_of_birth,
            "birth_date_display": _format_date(ch.date_of_birth),
            "age_months": session.child_age_months or ch.age_months,
            "age_display": format_age_months(session.child_age_months or ch.age_months),
            "gender": "—",
        }
    return {
        "name": "—",
        "birth_date": None,
        "birth_date_display": "—",
        "age_months": session.child_age_months,
        "age_display": format_age_months(session.child_age_months),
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


def _yes_no_display(value: bool) -> str:
    return "Да" if value else "Нет"


def _build_mchat_context(session: SurveySession) -> dict[str, Any]:
    all_answers: list[dict[str, Any]] = []
    critical_answers: list[dict[str, Any]] = []
    risk_answers: list[dict[str, Any]] = []
    failed_answers: list[dict[str, Any]] = []

    for ans in session.answers.select_related("question", "selected_option").order_by("question__order"):
        order = ans.question.order
        if order is None:
            continue
        answer_yes_no = infer_answer_from_score(order, ans.score)
        answer_text = "Да" if answer_yes_no == "yes" else "Нет"
        is_critical = order in CRITICAL_QUESTION_NUMBERS
        is_risky = int(ans.score or 0) == 1
        row = {
            "order": order,
            "text": ans.question.text,
            "answer_text": answer_text,
            "is_critical": is_critical,
            "is_critical_display": _yes_no_display(is_critical),
            "is_risky": is_risky,
            "is_risky_display": _yes_no_display(is_risky),
        }
        all_answers.append(row)
        if is_critical:
            critical_answers.append(row)
        if is_risky:
            risk_answers.append(row)
            failed_answers.append(row)

    return {
        "mchat_all_answers": all_answers,
        "mchat_critical_answers": critical_answers,
        "mchat_risk_answers": risk_answers,
        "mchat_failed_answers": failed_answers,
        "mchat_failed_questions": int(session.total_score or 0),
        "mchat_risk_level_text": RISK_TEXTS.get(session.risk_level or "", "—"),
    }


def _apply_pdf_category_labels(slug: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if slug not in ("kdi", "rcdi"):
        return rows
    updated: list[dict[str, Any]] = []
    for row in rows:
        code = row.get("code")
        label = pdf_category_label(slug, code) if code else row.get("label")
        updated.append({**row, "label": label})
    return updated


def _enrich_ezhs_pack_for_pdf(ezhs_pack: dict[str, Any] | None) -> dict[str, Any] | None:
    if not ezhs_pack:
        return ezhs_pack
    pack = dict(ezhs_pack)
    routines = []
    for routine in pack.get("routines", []):
        routine_copy = dict(routine)
        routine_copy["name"] = pdf_ejs_routine_display(routine.get("name"))
        routines.append(routine_copy)
    pack["routines"] = routines

    key_signals = dict(pack.get("key_signals") or {})
    for signal_key in ("low_satisfaction_routines", "parent_requests_discussion"):
        values = key_signals.get(signal_key)
        if isinstance(values, list):
            key_signals[signal_key] = [pdf_ejs_routine_display(name) for name in values]
    pack["key_signals"] = key_signals

    if isinstance(pack.get("problematic_routines"), list):
        pack["problematic_routines"] = [pdf_ejs_routine_display(name) for name in pack["problematic_routines"]]
    return pack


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
    ezhs_pack = _enrich_ezhs_pack_for_pdf(ezhs_pack) or {}
    return {
        "ezhs_result": ezhs_pack,
        "ezhs_routines": ezhs_pack.get("routines", []),
        "ezhs_final_recommendation": ezhs_pack.get("final_recommendation", session.result_text),
    }


def _build_detail_rows(session: SurveySession, slug: str) -> list[dict[str, Any]]:
    if slug not in ("kdi", "rcdi"):
        return []
    pack = build_development_result_context(session, slug)
    detail_rows: list[dict[str, Any]] = []
    for row in pack.get("result_rows", []):
        code = row.get("code")
        detail_rows.append(
            {
                "code": code,
                "label": pdf_category_label(slug, code) if code else row.get("label", "—"),
                "score": row["score"],
                "normal": row.get("normal_display", "—"),
                "warning": row.get("warning_display", "—"),
                "status": row.get("status", ""),
            }
        )
    return detail_rows


def _build_answer_table_rows(session: SurveySession, slug: str) -> list[dict[str, Any]]:
    answer_table_rows: list[dict[str, Any]] = []
    answers = list(
        session.answers.select_related(
            "question",
            "selected_option",
            "selected_scale_option",
        ).order_by("question__order")
    )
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
        row: dict[str, Any] = {
            "number": q.order,
            "text": q.text,
            "answer_text": _answer_text(session, ans),
            "category": _pdf_category_column(slug, q.category),
            "age_label": age_label or "—",
        }
        if slug == "m-chat" and q.order is not None:
            row["is_critical_display"] = _yes_no_display(q.order in CRITICAL_QUESTION_NUMBERS)
            row["is_risky_display"] = _yes_no_display(int(ans.score or 0) == 1)
        answer_table_rows.append(row)
    return answer_table_rows


def build_full_pdf_context(session: SurveySession, slug: str | None = None) -> dict[str, Any]:
    """Shared full PDF context for parent and specialist downloads."""
    slug = slug or session.survey_type.slug
    child = _child_summary(session)
    contact = _parent_contact_summary(session)
    detail_rows = _build_detail_rows(session, slug)
    answer_table_rows = _build_answer_table_rows(session, slug)

    child_profile_fields: list[tuple[str, str]] = []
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
        "report_title": FULL_REPORT_TITLE,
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
        "answer_table_rows": answer_table_rows,
        "notes": notes,
        "is_guest": session.user_id is None,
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


def build_parent_pdf_context(session: SurveySession, slug: str) -> dict[str, Any]:
    return build_full_pdf_context(session, slug)


def build_specialist_pdf_context(session: SurveySession) -> dict[str, Any]:
    return build_full_pdf_context(session)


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
