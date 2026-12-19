"""
Кластеры слабых сфер для панели специалиста.

Специалист видит детей, сгруппированных по проблемной области
(моторика, речь, социальная и т.д.), а не только общий список.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from surveys.constants import (
    KID_CATEGORY_LABELS,
    RCDI_CATEGORY_LABELS,
    STATUS_BORDERLINE,
    STATUS_NORMAL,
    STATUS_RISK,
)

if TYPE_CHECKING:
    from surveys.models import SurveySession

# Специализированные кластеры (общие для KID и RCDI)
CLUSTER_MOTOR = "motor"
CLUSTER_SPEECH = "speech"
CLUSTER_SOCIAL = "social"
CLUSTER_COGNITIVE = "cognitive"
CLUSTER_SELFCARE = "selfcare"
CLUSTER_MULTI = "multi"
CLUSTER_SOC_SPEECH = "soc_speech"
CLUSTER_MCHAT = "mchat"
CLUSTER_EJS = "ejs"
CLUSTER_OK = "ok"
CLUSTER_OTHER = "other"

CLUSTER_LABELS: dict[str, str] = {
    CLUSTER_MOTOR: "Моторика",
    CLUSTER_SPEECH: "Речь / коммуникация",
    CLUSTER_SOCIAL: "Социальная сфера",
    CLUSTER_COGNITIVE: "Когнитивное развитие",
    CLUSTER_SELFCARE: "Самообслуживание",
    CLUSTER_MULTI: "Несколько сфер",
    CLUSTER_SOC_SPEECH: "Соц. + речь",
    CLUSTER_MCHAT: "M-CHAT (риск РАС)",
    CLUSTER_EJS: "ЕЖС (рутины)",
    CLUSTER_OK: "Без отклонений",
    CLUSTER_OTHER: "Прочее",
}

CLUSTER_HINTS: dict[str, str] = {
    CLUSTER_MOTOR: "Слабые двигательные сферы (KID MOT / RCDI GR, FI)",
    CLUSTER_SPEECH: "Слабая речь или экспрессия (KID LAN / RCDI LA, EX)",
    CLUSTER_SOCIAL: "Слабое социальное взаимодействие (KID SOC / RCDI SO)",
    CLUSTER_COGNITIVE: "Слабое когнитивное развитие (KID COG)",
    CLUSTER_SELFCARE: "Слабое самообслуживание (KID SEL / RCDI SE)",
    CLUSTER_MULTI: "Отклонения в 2+ сферах — профиль ранней помощи",
    CLUSTER_SOC_SPEECH: "Социальная + речь в риске — приоритетный сигнал",
    CLUSTER_MCHAT: "Высокий / средний риск по M-CHAT",
    CLUSTER_EJS: "Проблемные повседневные рутины",
    CLUSTER_OK: "Все сферы в норме",
    CLUSTER_OTHER: "Не удалось отнести к сфере",
}

# Какие коды категорий относятся к какому кластеру
KID_TO_CLUSTER: dict[str, str] = {
    "MOT": CLUSTER_MOTOR,
    "LAN": CLUSTER_SPEECH,
    "SOC": CLUSTER_SOCIAL,
    "COG": CLUSTER_COGNITIVE,
    "SEL": CLUSTER_SELFCARE,
}

RCDI_TO_CLUSTER: dict[str, str] = {
    "GR": CLUSTER_MOTOR,
    "FI": CLUSTER_MOTOR,
    "LA": CLUSTER_SPEECH,
    "EX": CLUSTER_SPEECH,
    "SO": CLUSTER_SOCIAL,
    "SE": CLUSTER_SELFCARE,
}

# Порядок карточек на панели
CLUSTER_CARD_ORDER = (
    CLUSTER_SOC_SPEECH,
    CLUSTER_MULTI,
    CLUSTER_SPEECH,
    CLUSTER_MOTOR,
    CLUSTER_SOCIAL,
    CLUSTER_COGNITIVE,
    CLUSTER_SELFCARE,
    CLUSTER_MCHAT,
    CLUSTER_EJS,
    CLUSTER_OK,
)


def _status_map(session: SurveySession) -> dict[str, str]:
    raw = session.per_category_status
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        out[k.strip().upper()] = v.strip().lower()
    return out


def _is_weak(status: str) -> bool:
    return status in (STATUS_RISK, STATUS_BORDERLINE)


def _is_risk(status: str) -> bool:
    return status == STATUS_RISK


def weak_category_codes(session: SurveySession) -> list[str]:
    """Коды слабых сфер (без F)."""
    slug = session.survey_type.slug if session.survey_type_id else ""
    statuses = _status_map(session)
    mapping = KID_TO_CLUSTER if slug == "kdi" else RCDI_TO_CLUSTER if slug == "rcdi" else {}
    codes = []
    for code in mapping:
        st = statuses.get(code)
        if st and _is_weak(st):
            codes.append(code)
    return codes


def weak_sphere_labels(session: SurveySession) -> list[dict]:
    """Список слабых сфер для бейджей: {code, label, status, severity}."""
    slug = session.survey_type.slug if session.survey_type_id else ""
    statuses = _status_map(session)
    labels = KID_CATEGORY_LABELS if slug == "kdi" else RCDI_CATEGORY_LABELS if slug == "rcdi" else {}
    mapping = KID_TO_CLUSTER if slug == "kdi" else RCDI_TO_CLUSTER if slug == "rcdi" else {}
    rows = []
    for code in mapping:
        st = statuses.get(code)
        if not st or not _is_weak(st):
            continue
        rows.append(
            {
                "code": code,
                "label": labels.get(code, code),
                "status": st,
                "severity": "risk" if _is_risk(st) else "borderline",
                "cluster": mapping[code],
            }
        )
    # Сначала риск, потом пограничное
    rows.sort(key=lambda r: (0 if r["severity"] == "risk" else 1, r["code"]))
    return rows


def specialty_clusters_for_session(session: SurveySession) -> set[str]:
    """Все specialty-кластеры, куда попадает ребёнок (для фильтра «сфера»)."""
    slug = session.survey_type.slug if session.survey_type_id else ""
    if slug == "m-chat":
        if (session.risk_level or "").lower() in ("high", "medium", "risk"):
            return {CLUSTER_MCHAT}
        return {CLUSTER_OK}
    if slug == "ezhs":
        if (session.problematic_routines_count or 0) >= 1:
            return {CLUSTER_EJS}
        return {CLUSTER_OK}

    mapping = KID_TO_CLUSTER if slug == "kdi" else RCDI_TO_CLUSTER if slug == "rcdi" else {}
    statuses = _status_map(session)
    found: set[str] = set()
    for code, cluster in mapping.items():
        st = statuses.get(code)
        if st and _is_weak(st):
            found.add(cluster)
    return found or {CLUSTER_OK}


def assign_primary_cluster(session: SurveySession) -> str:
    """
    Один главный кластер для карточки/сортировки:
    соц+речь → несколько сфер → одна слабая сфера → ок.
    """
    slug = session.survey_type.slug if session.survey_type_id else ""
    if slug == "m-chat":
        lvl = (session.risk_level or "").lower()
        if lvl in ("high", "medium", "risk"):
            return CLUSTER_MCHAT
        return CLUSTER_OK
    if slug == "ezhs":
        if (session.problematic_routines_count or 0) >= 1:
            return CLUSTER_EJS
        return CLUSTER_OK

    statuses = _status_map(session)
    mapping = KID_TO_CLUSTER if slug == "kdi" else RCDI_TO_CLUSTER if slug == "rcdi" else {}
    if not mapping:
        return CLUSTER_OTHER

    weak_by_cluster: dict[str, list[str]] = {}
    risk_by_cluster: dict[str, list[str]] = {}
    for code, cluster in mapping.items():
        st = statuses.get(code)
        if not st or not _is_weak(st):
            continue
        weak_by_cluster.setdefault(cluster, []).append(code)
        if _is_risk(st):
            risk_by_cluster.setdefault(cluster, []).append(code)

    if not weak_by_cluster:
        return CLUSTER_OK

    # Соц + речь в риске (или хотя бы обе слабые с риском в одной)
    has_social_risk = bool(risk_by_cluster.get(CLUSTER_SOCIAL))
    has_speech_risk = bool(risk_by_cluster.get(CLUSTER_SPEECH))
    has_social_weak = CLUSTER_SOCIAL in weak_by_cluster
    has_speech_weak = CLUSTER_SPEECH in weak_by_cluster
    if (has_social_risk and has_speech_weak) or (has_speech_risk and has_social_weak):
        return CLUSTER_SOC_SPEECH
    if has_social_weak and has_speech_weak and (
        any(_is_risk(statuses.get(c, "")) for c in weak_category_codes(session))
    ):
        return CLUSTER_SOC_SPEECH

    if len(weak_by_cluster) >= 2:
        return CLUSTER_MULTI

    # Ровно один specialty-кластер
    only = next(iter(weak_by_cluster.keys()))
    return only


def annotate_session_clusters(session: SurveySession) -> SurveySession:
    """Навешивает атрибуты для шаблона (не пишет в БД)."""
    session.primary_cluster = assign_primary_cluster(session)
    session.primary_cluster_label = CLUSTER_LABELS.get(session.primary_cluster, session.primary_cluster)
    session.specialty_clusters = specialty_clusters_for_session(session)
    session.weak_spheres = weak_sphere_labels(session)
    return session


def build_cluster_cards(sessions: list[SurveySession]) -> list[dict]:
    """Карточки кластеров с количеством (по primary)."""
    counts: dict[str, int] = {k: 0 for k in CLUSTER_CARD_ORDER}
    for s in sessions:
        key = getattr(s, "primary_cluster", None) or assign_primary_cluster(s)
        counts[key] = counts.get(key, 0) + 1

    cards = []
    for key in CLUSTER_CARD_ORDER:
        n = counts.get(key, 0)
        if n <= 0 and key in (CLUSTER_OK, CLUSTER_OTHER):
            continue
        cards.append(
            {
                "key": key,
                "label": CLUSTER_LABELS[key],
                "hint": CLUSTER_HINTS.get(key, ""),
                "count": n,
            }
        )
    # Показать пустые specialty тоже (чтобы специалист видел нули) — только если есть хоть один кейс
    if sessions:
        for key in (
            CLUSTER_SOC_SPEECH,
            CLUSTER_MULTI,
            CLUSTER_SPEECH,
            CLUSTER_MOTOR,
            CLUSTER_SOCIAL,
            CLUSTER_COGNITIVE,
            CLUSTER_SELFCARE,
        ):
            if not any(c["key"] == key for c in cards):
                cards.append(
                    {
                        "key": key,
                        "label": CLUSTER_LABELS[key],
                        "hint": CLUSTER_HINTS.get(key, ""),
                        "count": 0,
                    }
                )
        # keep order
        order_index = {k: i for i, k in enumerate(CLUSTER_CARD_ORDER)}
        cards.sort(key=lambda c: order_index.get(c["key"], 99))
    return cards


def filter_sessions_by_cluster(sessions: list[SurveySession], cluster_key: str) -> list[SurveySession]:
    """
    Фильтр:
    - multi / soc_speech / mchat / ejs / ok — по primary
    - motor/speech/... — все, у кого эта сфера слабая (не только primary)
    """
    if not cluster_key:
        return sessions
    specialty = {
        CLUSTER_MOTOR,
        CLUSTER_SPEECH,
        CLUSTER_SOCIAL,
        CLUSTER_COGNITIVE,
        CLUSTER_SELFCARE,
    }
    out = []
    for s in sessions:
        primary = getattr(s, "primary_cluster", None) or assign_primary_cluster(s)
        specialties = getattr(s, "specialty_clusters", None) or specialty_clusters_for_session(s)
        if cluster_key in specialty:
            if cluster_key in specialties:
                out.append(s)
        elif primary == cluster_key:
            out.append(s)
    return out
