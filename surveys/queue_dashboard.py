"""Read-only, child-level projection of the specialist's shared screenings."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isfinite

from .care import identity, waiting_results
from .clustering import (
    CLUSTER_CARD_ORDER,
    CLUSTER_EJS,
    CLUSTER_HINTS,
    CLUSTER_LABELS,
    CLUSTER_MCHAT,
    CLUSTER_OTHER,
    KID_TO_CLUSTER,
    RCDI_TO_CLUSTER,
)
from .constants import STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK
from .models import SurveySession
from .queue_policy import evaluate_child
from .queue_recovery import prepare_queue_sessions
from .queue_state import enrich_decision, states_for


ROUTES = {
    "active": "Основная очередь",
    "review": "Требует решения",
    "speech": "Речевой маршрут",
    "normal": "Вне активной очереди",
    "external": "Получают услуги в другой организации",
}
WORKLIST = ("active", "review")
LEVEL_ORDER = {"urgent": 0, "soon": 1, "planned": 2}
DEVELOPMENT_SLUGS = frozenset({"kdi", "rcdi"})
SCREENING_SLUGS = frozenset({"m-chat", "ezhs"})
SCREENING_METHODS = (
    ("m-chat", "M-CHAT"),
    ("ezhs", "ЕЖС"),
)
# Main queue and clusters stay on developmental spheres; M-CHAT / ЕЖС have their own page.
CLUSTERS = tuple(
    key for key in (*CLUSTER_CARD_ORDER, CLUSTER_OTHER)
    if key not in (CLUSTER_MCHAT, CLUSTER_EJS)
)
SCREENING_RISK_ORDER = {"risk": 0, "borderline": 1, "normal": 2}


def child_decision(sessions, state=None):
    """Same effective decision in the queue and when opening any result."""
    automatic = evaluate_child(sessions, facts=state.facts if state else None)
    return enrich_decision(automatic, state)


@dataclass
class QueueRow:
    key: tuple
    results: list
    decision: dict
    position: int | None = None  # Only the full active queue has numbered places.

    @property
    def latest(self):
        return self.results[0]

    @property
    def has_new(self):
        return any(s.status == SurveySession.STATUS_NEW for s in self.results)

    @property
    def cluster_labels(self):
        return [CLUSTER_LABELS[key] for key in CLUSTERS if key in self.decision["clusters"]]


def _sort_key(row):
    d = row.decision
    return (
        LEVEL_ORDER.get(d["level"], len(LEVEL_ORDER)),
        -int(d["attention"]), -d["high"], -d["affected"], row.key,
    )


def _age_bound(value):
    try:
        age = float(value)
    except (ValueError, TypeError):
        return None
    return age if isfinite(age) and age >= 0 else None


def _result_risks(session):
    """Risk badges and filters describe a result, not a child's queue level."""
    slug = session.survey_type.slug
    if slug == "m-chat":
        return {
            "high": ("risk",), "risk": ("risk",), "medium": ("borderline",), "low": ("normal",),
        }.get(session.risk_level, ())
    if slug == "ezhs":
        n = session.problematic_routines_count
        if n is None:
            return ()
        if n >= 2:
            return ("risk",)
        if n == 1:
            return ("borderline",)
        return ("normal",) if n == 0 and not session.recommended_specialist_consultation else ()
    codes = KID_TO_CLUSTER if slug == "kdi" else RCDI_TO_CLUSTER if slug == "rcdi" else {}
    statuses = getattr(session, "queue_domain_status", session.per_category_status)
    if not codes or not isinstance(statuses, dict):
        return ()
    statuses = {str(k).strip().upper(): str(v).strip().lower() for k, v in statuses.items()}
    values = {statuses.get(k) for k in codes}
    if values == {STATUS_NORMAL}:
        return ("normal",)
    return tuple(key for key, value in (("risk", STATUS_RISK), ("borderline", STATUS_BORDERLINE)) if value in values)


def _matching_result(session, survey, risk, status, minimum, maximum):
    age = session.child_age_months
    return (
        (not survey or session.survey_type.slug == survey)
        and (not status or session.status == status)
        and (minimum is None or (age is not None and age >= minimum))
        and (maximum is None or (age is not None and age <= maximum))
        and (not risk or risk in session.queue_risks)
    )


def dashboard_context(request, *, visible_routes=None):
    sessions = list(waiting_results().select_related(
        "child_profile", "child", "user", "survey_type",
    ).order_by("-completed_at", "-pk"))
    prepare_queue_sessions(sessions)
    states = states_for(sessions)
    groups = defaultdict(list)
    for session in sessions:
        session.queue_risks = _result_risks(session)
        if session.survey_type.slug in DEVELOPMENT_SLUGS:
            groups[identity(session)].append(session)

    by_route = {route: [] for route in ROUTES}
    for key, results in groups.items():
        # M-CHAT / ЕЖС live on a separate page and must not move KID/RCDI places.
        decision = child_decision(results, states.get(key))
        by_route[decision["route"]].append(QueueRow(key, results, decision))
    for rows in by_route.values():
        rows.sort(key=_sort_key)
    for position, row in enumerate(by_route["active"], 1):
        row.position = position

    filters = {k: request.GET.get(k, "").strip() for k in (
        "route", "cluster", "survey", "risk", "status", "age_min", "age_max",
    )}
    route, cluster = filters["route"], filters["cluster"]
    if route not in ROUTES:
        route = filters["route"] = ""
    if filters["survey"] not in DEVELOPMENT_SLUGS:
        filters["survey"] = ""
    if cluster not in CLUSTERS:
        cluster = filters["cluster"] = ""
    if visible_routes is None:
        visible_routes = (route,) if route else WORKLIST
    else:
        visible_routes = tuple(key for key in visible_routes if key in ROUTES) or WORKLIST
    minimum, maximum = _age_bound(filters["age_min"]), _age_bound(filters["age_max"])

    # Facets include all the other filters but exclude themselves. A child
    # contributes once to a route and once to each of their current areas.
    route_counts = Counter()
    cluster_counts = Counter()
    visible = {key: [] for key in visible_routes}
    for key, rows in by_route.items():
        for row in rows:
            if not any(_matching_result(
                s, filters["survey"], filters["risk"], filters["status"], minimum, maximum,
            ) for s in row.results):
                continue
            areas = {area for area in row.decision["clusters"] if area in CLUSTERS}
            if key in visible:
                cluster_counts.update(areas)
            if cluster and cluster not in areas:
                continue
            route_counts[key] += 1
            if key in visible:
                visible[key].append(row)

    routes = [{"key": key, "label": label, "count": route_counts[key]} for key, label in ROUTES.items()]
    sections = [{"key": key, "label": ROUTES[key], "rows": rows} for key, rows in visible.items()]
    return {
        "filters": filters,
        "routes": routes,
        "sections": sections,
        "work_count": sum(route_counts[key] for key in WORKLIST),
        "total_cases": sum(len(rows) for rows in visible.values()),
        "pending_cases": sum(row.has_new for rows in visible.values() for row in rows),
        "review_attention": sum(r.decision["attention"] for r in visible.get("review", [])),
        "active_count": request.user.care_cases.count(),
        "cluster_cards": [
            {"key": key, "label": CLUSTER_LABELS[key], "count": cluster_counts[key]}
            for key in CLUSTERS if cluster_counts[key] or key == cluster
        ],
    }


def _screening_rank(session):
    risks = session.queue_risks or ()
    for key in ("risk", "borderline", "normal"):
        if key in risks:
            return SCREENING_RISK_ORDER[key]
    return len(SCREENING_RISK_ORDER)


def screening_context(request):
    """Separate worklist for M-CHAT and ЕЖС — does not use the KID/RCDI queue map."""
    sessions = list(waiting_results().filter(
        survey_type__slug__in=SCREENING_SLUGS,
    ).select_related(
        "child_profile", "child", "user", "survey_type",
    ).order_by("-completed_at", "-pk"))
    for session in sessions:
        session.queue_risks = _result_risks(session)

    filters = {k: request.GET.get(k, "").strip() for k in ("survey", "risk", "status")}
    if filters["survey"] not in SCREENING_SLUGS:
        filters["survey"] = ""
    if filters["risk"] not in SCREENING_RISK_ORDER:
        filters["risk"] = ""
    if filters["status"] not in {SurveySession.STATUS_NEW, SurveySession.STATUS_VIEWED}:
        filters["status"] = ""

    groups = defaultdict(list)
    for session in sessions:
        if _matching_result(session, filters["survey"], filters["risk"], filters["status"], None, None):
            groups[identity(session)].append(session)

    rows = [
        QueueRow(key=key, results=results, decision={
            "route": "screening",
            "level": "",
            "label": "Скрининг",
            "reasons": (),
            "attention": any("risk" in (s.queue_risks or ()) for s in results),
            "clusters": [
                CLUSTER_MCHAT if s.survey_type.slug == "m-chat" else CLUSTER_EJS
                for s in results
            ],
        })
        for key, results in groups.items()
    ]
    rows.sort(key=lambda row: (
        min(_screening_rank(s) for s in row.results),
        -int(row.has_new),
        row.key,
    ))

    method_counts = Counter(s.survey_type.slug for row in rows for s in row.results)
    return {
        "filters": filters,
        "methods": [
            {"key": key, "label": label, "count": method_counts[key]}
            for key, label in SCREENING_METHODS
        ],
        "rows": rows,
        "total_cases": len(rows),
        "pending_cases": sum(row.has_new for row in rows),
        "attention_cases": sum(row.decision["attention"] for row in rows),
        "active_count": request.user.care_cases.count(),
    }


def clustering_context(request):
    """Children grouped by developmental area — same shared results as the queue."""
    selected = request.GET.get("cluster", "").strip()
    if selected not in CLUSTERS:
        selected = ""

    # Card counts must ignore the selected cluster, otherwise other areas go to zero.
    params = request.GET.copy()
    params.pop("cluster", None)

    class _ClusterRequest:
        def __init__(self, user, get):
            self.user = user
            self.GET = get

    # Include the speech route: weak language often lands there, not in the main queue.
    context = dashboard_context(
        _ClusterRequest(request.user, params),
        visible_routes=("active", "review", "speech"),
    )
    context["filters"]["cluster"] = selected

    totals = Counter()
    by_cluster = {key: [] for key in CLUSTERS}
    for section in context["sections"]:
        for row in section["rows"]:
            areas = [key for key in CLUSTERS if key in row.decision["clusters"]]
            totals.update(areas)
            for key in areas:
                by_cluster[key].append(row)

    cards = [
        {
            "key": key,
            "label": CLUSTER_LABELS[key],
            "hint": CLUSTER_HINTS.get(key, ""),
            "count": totals[key],
        }
        for key in CLUSTERS
        if totals[key] or key == selected
    ]
    if any(totals.values()) or selected:
        known = {card["key"] for card in cards}
        for key in CLUSTER_CARD_ORDER:
            if key not in known and key != CLUSTER_OTHER:
                cards.append({
                    "key": key,
                    "label": CLUSTER_LABELS[key],
                    "hint": CLUSTER_HINTS.get(key, ""),
                    "count": 0,
                })
        order = {key: index for index, key in enumerate(CLUSTERS)}
        cards.sort(key=lambda card: order.get(card["key"], 99))

    return {
        **context,
        "cluster_cards": cards,
        "selected_cluster": selected,
        "selected_label": CLUSTER_LABELS.get(selected, ""),
        "selected_hint": CLUSTER_HINTS.get(selected, ""),
        "cluster_rows": by_cluster.get(selected, []) if selected else [],
        "cluster_total_children": context["total_cases"],
    }
