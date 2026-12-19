"""
Сравнения повторных KID/RCDI для семьи и совместимость со старой формулой.
Очередь специалиста рассчитывается отдельно в queue_policy и не читает P.

P = 100 * (0.40*A + 0.30*M + 0.20*D + 0.10*R)

D = 0, пока нет предыдущей завершённой сессии того же типа у того же ChildProfile.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q
from django.utils import timezone

from surveys.constants import (
    KID_CATEGORY_CODES,
    RCDI_CATEGORY_CODES,
    STATUS_BORDERLINE,
    STATUS_NORMAL,
    STATUS_RISK,
)

if TYPE_CHECKING:
    from surveys.models import SurveySession

WEIGHT_A = 0.40
WEIGHT_M = 0.30
WEIGHT_D = 0.20
WEIGHT_R = 0.10

QUEUE_URGENT = "urgent"
QUEUE_SOON = "soon"
QUEUE_PLANNED = "planned"
QUEUE_NONE = "none"

QUEUE_LEVEL_LABELS = {
    QUEUE_URGENT: "Срочно",
    QUEUE_SOON: "Скоро",
    QUEUE_PLANNED: "Планово",
    QUEUE_NONE: "Вне очереди",
}

STATUS_RANK = {
    STATUS_NORMAL: 0,
    STATUS_BORDERLINE: 1,
    STATUS_RISK: 2,
}

# Минимальный интервал для «официальной» динамики (как напоминания).
# При явном повторном прохождении D всё равно считается, если есть предыдущая сессия.
MIN_DYNAMICS_DAYS = 90


def _slug(session: SurveySession) -> str:
    return (session.survey_type.slug if session.survey_type_id else "") or ""


def _domain_codes(slug: str) -> tuple[str, ...]:
    if slug == "kdi":
        return tuple(c for c in KID_CATEGORY_CODES if c != "F")
    if slug == "rcdi":
        return RCDI_CATEGORY_CODES
    return ()


def _status_map(session: SurveySession) -> dict[str, str]:
    raw = session.per_category_status or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not v:
            continue
        out[str(k).strip().upper()] = str(v).strip().lower()
    return out


def _score_map(session: SurveySession) -> dict[str, float]:
    raw = session.per_category_scores or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        try:
            out[str(k).strip().upper()] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def find_previous_session(
    session: SurveySession,
    *,
    preferred_id: int | None = None,
) -> SurveySession | None:
    """Предыдущая завершённая сессия того же ребёнка и того же типа опроса."""
    if not session.child_profile_id or not session.survey_type_id:
        return None

    from surveys.models import SurveySession

    base = SurveySession.objects.filter(
        child_profile_id=session.child_profile_id,
        survey_type_id=session.survey_type_id,
        completed_at__isnull=False,
    ).exclude(pk=session.pk)

    if session.completed_at:
        base = base.filter(
            Q(completed_at__lt=session.completed_at)
            | Q(completed_at=session.completed_at, pk__lt=session.pk)
        )
    if preferred_id:
        preferred = base.filter(pk=preferred_id).first()
        if preferred:
            return preferred

    return base.order_by("-completed_at", "-id").first()


def compute_factor_a(session: SurveySession) -> float:
    """Выраженность: средняя тяжесть статусов / 2 → 0..1."""
    statuses = _status_map(session)
    codes = _domain_codes(_slug(session))
    vals = []
    for code in codes:
        st = statuses.get(code)
        if st in STATUS_RANK:
            vals.append(STATUS_RANK[st])
    if not vals and statuses:
        vals = [STATUS_RANK[s] for s in statuses.values() if s in STATUS_RANK]
    if not vals:
        return 0.0
    return round(sum(vals) / (len(vals) * 2.0), 4)


def compute_factor_m(session: SurveySession) -> float:
    """Доля сфер не в норме (без F для KID)."""
    statuses = _status_map(session)
    codes = _domain_codes(_slug(session)) or tuple(statuses.keys())
    if not codes:
        return 0.0
    present = [c for c in codes if c in statuses]
    if not present:
        return 0.0
    non_norm = sum(1 for c in present if statuses[c] != STATUS_NORMAL)
    return round(non_norm / len(present), 4)


def compute_factor_r(session: SurveySession) -> float:
    """Красные флаги из анкеты ребёнка (0..1)."""
    profile = session.child_profile
    if profile is None:
        return 0.0
    r = 0.0
    if getattr(profile, "seizures", False):
        r = max(r, 0.8)
    birth = (getattr(profile, "birth_conditions", "") or "").strip()
    if birth in ("child_complications", "both_complications"):
        r = max(r, 0.55)
    elif birth == "mother_complications":
        r = max(r, 0.25)
    week = getattr(profile, "birth_week", None)
    if week is not None and week < 37:
        r = max(r, 0.45 if week < 34 else 0.35)
    health = (getattr(profile, "child_health", "") or "").strip()
    if health == "ill":
        r = max(r, 0.4)
    elif health == "weakened":
        r = max(r, 0.25)
    return round(min(1.0, r), 4)


def compute_dynamics_d(current: SurveySession, previous: SurveySession | None) -> tuple[float, dict]:
    """
    D ∈ [0,1]: доля ухудшившихся сфер (статус) + вклад падения баллов.
    Без previous → (0, detail).
    """
    detail: dict = {
        "has_previous": bool(previous),
        "previous_session_id": previous.pk if previous else None,
        "worsened_categories": [],
        "improved_categories": [],
        "score_drops": [],
        "interval_days": None,
        "eligible_official": False,
    }
    if previous is None:
        return 0.0, detail

    if current.completed_at and previous.completed_at:
        delta = current.completed_at - previous.completed_at
        detail["interval_days"] = int(delta.total_seconds() // 86400)
        detail["eligible_official"] = detail["interval_days"] >= MIN_DYNAMICS_DAYS

    cur_st = _status_map(current)
    prev_st = _status_map(previous)
    codes = _domain_codes(_slug(current))
    comparable = [c for c in codes if c in cur_st and c in prev_st]
    if not comparable:
        comparable = sorted(set(cur_st) & set(prev_st))

    worsened = []
    improved = []
    for c in comparable:
        dlt = STATUS_RANK.get(cur_st[c], 0) - STATUS_RANK.get(prev_st[c], 0)
        if dlt > 0:
            worsened.append(c)
        elif dlt < 0:
            improved.append(c)
    detail["worsened_categories"] = worsened
    detail["improved_categories"] = improved

    cur_sc = _score_map(current)
    prev_sc = _score_map(previous)
    score_drops = []
    for c in comparable:
        if c in cur_sc and c in prev_sc and cur_sc[c] < prev_sc[c] - 0.5:
            score_drops.append({"category": c, "from": prev_sc[c], "to": cur_sc[c]})
    detail["score_drops"] = score_drops

    if not comparable:
        return 0.0, detail

    d_status = len(worsened) / len(comparable)
    d_score = (len(score_drops) / len(comparable)) if comparable else 0.0
    d = min(1.0, 0.75 * d_status + 0.25 * d_score)
    # Переход пограничное → риск хотя бы в одной сфере — заметный сигнал
    if any(
        prev_st.get(c) == STATUS_BORDERLINE and cur_st.get(c) == STATUS_RISK for c in comparable
    ):
        d = max(d, 0.5)
    if worsened and d < 0.25:
        d = 0.25
    return round(d, 4), detail


def assign_queue_level(
    *,
    slug: str,
    a: float,
    m: float,
    d: float,
    r: float,
    statuses: dict[str, str],
) -> str:
    """Клинические уровни: срочно / скоро / планово / вне очереди."""
    codes = _domain_codes(slug)
    present = [c for c in codes if c in statuses] or list(statuses.keys())
    if not present:
        if r >= 0.7:
            return QUEUE_URGENT
        return QUEUE_NONE

    risk_n = sum(1 for c in present if statuses.get(c) == STATUS_RISK)
    border_n = sum(1 for c in present if statuses.get(c) == STATUS_BORDERLINE)
    normal_n = sum(1 for c in present if statuses.get(c) == STATUS_NORMAL)
    n = len(present)

    if normal_n == n and r < 0.5 and d < 0.25:
        return QUEUE_NONE

    # Соц + речь
    if slug == "kdi":
        soc_com = statuses.get("SOC") == STATUS_RISK and statuses.get("LAN") == STATUS_RISK
    elif slug == "rcdi":
        soc_com = statuses.get("SO") == STATUS_RISK and (
            statuses.get("LA") == STATUS_RISK or statuses.get("EX") == STATUS_RISK
        )
    else:
        soc_com = False

    if r >= 0.7 or soc_com or (risk_n >= 2 and risk_n >= max(2, n // 2)) or d >= 0.5:
        return QUEUE_URGENT
    if risk_n >= 1 and m >= 0.5:
        return QUEUE_URGENT
    if m >= 0.5 and border_n >= risk_n and border_n >= 2:
        return QUEUE_SOON
    if risk_n == 1 and m <= (1.0 / max(n, 1) + 0.01):
        return QUEUE_PLANNED
    if risk_n >= 1 or border_n >= 1 or a >= 0.35:
        return QUEUE_SOON
    return QUEUE_PLANNED if a > 0 else QUEUE_NONE


def compute_priority_pack(
    session: SurveySession,
    *,
    previous: SurveySession | None = None,
    preferred_previous_id: int | None = None,
) -> dict:
    """Полный расчёт A, M, D, R, P и уровня очереди."""
    slug = _slug(session)
    if slug not in ("kdi", "rcdi"):
        return {
            "applicable": False,
            "previous_session": None,
            "priority_a": None,
            "priority_m": None,
            "dynamics_score": None,
            "priority_r": None,
            "priority_score": None,
            "queue_level": QUEUE_NONE,
            "dynamics_detail": {},
        }

    prev = previous
    if prev is None:
        prev = find_previous_session(session, preferred_id=preferred_previous_id)

    a = compute_factor_a(session)
    m = compute_factor_m(session)
    r = compute_factor_r(session)
    d, detail = compute_dynamics_d(session, prev)
    p = round(100.0 * (WEIGHT_A * a + WEIGHT_M * m + WEIGHT_D * d + WEIGHT_R * r), 2)
    level = assign_queue_level(slug=slug, a=a, m=m, d=d, r=r, statuses=_status_map(session))

    return {
        "applicable": True,
        "previous_session": prev,
        "priority_a": a,
        "priority_m": m,
        "dynamics_score": d,
        "priority_r": r,
        "priority_score": p,
        "queue_level": level,
        "dynamics_detail": detail,
    }


def apply_priority_to_session(
    session: SurveySession,
    *,
    preferred_previous_id: int | None = None,
    save: bool = True,
) -> dict:
    """Записать факторы приоритета и D в сессию."""
    pack = compute_priority_pack(session, preferred_previous_id=preferred_previous_id)
    if not pack["applicable"]:
        session.previous_session = None
        session.dynamics_score = None
        session.priority_a = None
        session.priority_m = None
        session.priority_r = None
        session.priority_score = None
        session.queue_level = ""
        session.dynamics_detail = None
        if save:
            session.save(
                update_fields=[
                    "previous_session",
                    "dynamics_score",
                    "priority_a",
                    "priority_m",
                    "priority_r",
                    "priority_score",
                    "queue_level",
                    "dynamics_detail",
                ]
            )
        return pack

    session.previous_session = pack["previous_session"]
    session.dynamics_score = pack["dynamics_score"]
    session.priority_a = pack["priority_a"]
    session.priority_m = pack["priority_m"]
    session.priority_r = pack["priority_r"]
    session.priority_score = pack["priority_score"]
    session.queue_level = pack["queue_level"]
    session.dynamics_detail = pack["dynamics_detail"]
    if save:
        session.save(
            update_fields=[
                "previous_session",
                "dynamics_score",
                "priority_a",
                "priority_m",
                "priority_r",
                "priority_score",
                "queue_level",
                "dynamics_detail",
            ]
        )
    return pack


def queue_sort_key(session: SurveySession) -> tuple:
    """Сортировка очереди специалиста: уровень → P → дата."""
    order = {
        QUEUE_URGENT: 0,
        QUEUE_SOON: 1,
        QUEUE_PLANNED: 2,
        QUEUE_NONE: 3,
        "": 4,
    }
    level = session.queue_level or ""
    score = float(session.priority_score or 0.0)
    completed = session.completed_at or session.started_at or timezone.now()
    return (order.get(level, 4), -score, -completed.timestamp())
