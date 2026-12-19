"""Specialist queue policy. A child, not a screening session, is the unit of decision.

``evaluate_child`` replays already shared results in (completion, pk) order. It reads
no mutable child profile, previous_session, legacy priority or raw score dynamics.
Load survey_type with select_related. For historic results the caller first calls
``queue_recovery.prepare_queue_sessions`` on the entire collection, before grouping.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from math import isfinite

from .clustering import CLUSTER_LABELS, KID_TO_CLUSTER, RCDI_TO_CLUSTER
from .constants import (
    KID_CATEGORY_LABELS,
    RCDI_CATEGORY_LABELS,
    STATUS_BORDERLINE,
    STATUS_NORMAL,
    STATUS_RISK,
)


DOMAINS = {"kdi": KID_TO_CLUSTER, "rcdi": RCDI_TO_CLUSTER}
METHOD = {"kdi": "КИД", "rcdi": "RCDI", "m-chat": "M-CHAT", "ezhs": "ЕЖС"}
DOMAIN_LABELS = {**KID_CATEGORY_LABELS, **RCDI_CATEGORY_LABELS}
RANK = {STATUS_NORMAL: 0, STATUS_BORDERLINE: 1, STATUS_RISK: 2}
LABELS = {
    "urgent": "Срочно", "soon": "Скоро", "planned": "Планово",
    "review": "Требует решения", "speech": "Специалист по развитию речи",
    "normal": "Вне активной очереди",
}
FACT_LABEL = {
    "birth_diagnosis": "Указан диагноз с рождения",
    "birth_consequences": "Подтверждены последствия осложнений при родах для ребёнка",
    "skill_loss": "Подтверждена утрата навыков",
}


def _domain_label(code):
    return DOMAIN_LABELS.get(code, code)


def _reading_line(code, status):
    return f"{_domain_label(code)} — {status}"


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value.strip().lower() if isinstance(value, str) else ""


def _number(value):
    if not isinstance(value, (str, float, int)) or isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (ValueError, OverflowError):
        return None
    return n if isfinite(n) and n >= 0 else None


def _snapshot(s):
    guest = not s.child_profile_id and not s.child_id
    intake = _dict(getattr(s, "queue_intake", None))
    if guest and not intake:
        return _dict(s.guest_child_profile_data), f"Общая анкета гостя №{s.pk}"
    return intake, f"Общая анкета при отправке №{s.pk}"


@dataclass(frozen=True)
class Reading:
    status: str
    source: str


@dataclass
class MethodHistory:
    # Latest *valid* reading for each original code, not the maximum over time.
    readings: dict[str, Reading] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    worsened: bool = False
    comparable: bool = False
    source: str = ""

    def update(self, s, slug):
        self.source = f"{METHOD[slug]} №{s.pk}"
        raw = getattr(s, "queue_domain_status", s.per_category_status)
        valid = {
            code.strip().upper(): _text(value) for code, value in _dict(raw).items()
            if isinstance(code, str) and _text(value) in RANK
        }
        self.missing = []
        self.changes = []
        self.worsened = self.comparable = False
        recovery = getattr(s, "queue_recovery_reason", "")
        source = f"{self.source} ({recovery})" if recovery else self.source
        for code in DOMAINS[slug]:
            if code not in valid:
                self.missing.append(code)
                continue
            new = valid[code]
            previous = self.readings.get(code)
            if previous:
                self.comparable = True
                if new != previous.status:
                    label = _domain_label(code)
                    self.changes.append(
                        f"{label}: {previous.source} ({previous.status}) → {source} ({new})"
                    )
                    self.worsened |= RANK[new] > RANK[previous.status]
            self.readings[code] = Reading(new, source)

    def spheres(self, slug):
        # RCDI GR/FI are one motor domain; EX/LA are one communication domain.
        # Within each method the most severe known component describes that sphere.
        domains = {}
        for code, obs in self.readings.items():
            domain = DOMAINS[slug][code]
            domains[domain] = max(domains.get(domain, 0), RANK[obs.status])
        return domains


def _extra_signal(s, slug):
    """True/False are interpreted. None means this result is incomplete."""
    if slug == "m-chat":
        risk = _text(s.risk_level)
        if risk in {"medium", "high", "risk"}:
            return True
        return False if risk == "low" else None
    if slug == "ezhs":
        n = s.problematic_routines_count
        if s.recommended_specialist_consultation is True:
            return True
        if type(n) is int and n >= 0:
            return n > 0
    return None


def _intake_facts(s, intake):
    snapshot, source = _snapshot(s)
    week = _number(snapshot.get("birth_week"))
    # A legacy form inserts 40 on empty input. It never proves or disproves a flag.
    if week is not None and week.is_integer() and 20 <= week <= 45 and week != 40:
        intake.setdefault("weeks", {})[week < 37] = (int(week), source)
    conditions = _text(snapshot.get("birth_conditions"))
    if conditions in {"normal", "mother_complications", "child_complications", "both_complications"}:
        child_affected = conditions in {"child_complications", "both_complications"}
        intake.setdefault("conditions", {})[child_affected] = source


def _decision(methods, extras, intake, facts):
    evidence = {}
    sources = []
    significant = incomplete = False
    clusters = set()
    ranks = defaultdict(set)
    for slug, history in methods.items():
        per_source = defaultdict(list)
        for code, obs in history.readings.items():
            per_source[obs.source].append(_reading_line(code, obs.status))
        sources.extend(f"{src}: {', '.join(entries)}" for src, entries in per_source.items())
        sources.extend(history.changes)
        if history.missing:
            incomplete = True
            missing = ", ".join(_domain_label(code) for code in history.missing)
            evidence[f"incomplete_{slug}"] = f"{history.source}: нет интерпретации для {missing}"
            sources.append(f"{history.source}: неполный результат")
        if history.worsened:
            significant = True
            evidence[f"worsened_{slug}"] = f"Ухудшение по сопоставимым сферам {METHOD[slug]}"
        for domain, rank in history.spheres(slug).items():
            ranks[domain].add(rank)
        if slug == "rcdi" and any(o.status == STATUS_RISK for o in history.readings.values()):
            evidence["consider_kid"] = "Высокий риск по RCDI: рассмотрите КИД с учётом возрастных ограничений"

    for slug, (known, known_source, latest_source, latest_valid) in extras.items():
        if not latest_valid:
            incomplete = True
            evidence[f"incomplete_{slug}"] = f"{latest_source}: нет интерпретируемого результата"
            sources.append(latest_source)
        if known is not None:
            sources.append(known_source)
        if known:
            significant = True
            if slug == "m-chat":
                evidence["mchat"] = "Повышенный риск по M-CHAT"
                clusters.add("mchat")
            elif slug == "ezhs":
                evidence["ejs"] = "ЕЖС: проблемные рутины или рекомендована консультация"
                clusters.add("ejs")

    weeks = intake.get("weeks", {})
    if True in weeks:
        week, source = weeks[True]
        significant = True
        evidence["preterm"] = f"Преждевременные роды: {week} нед."
        sources.append(f"{source}: неделя рождения {week}")
    if len(weeks) > 1:
        incomplete = True
        week, source = weeks[False]
        evidence["birth_week_conflict"] = "В отправленных анкетах разные сведения о преждевременных родах"
        sources.append(f"{source}: неделя рождения {week}")
    conditions = intake.get("conditions", {})
    if True in conditions and type(facts.get("birth_consequences")) is not bool:
        evidence["unknown_consequences"] = "Указаны осложнения при родах; последствия для ребёнка не уточнены"
        sources.append(f"{conditions[True]}: условия рождения")
        if False in conditions:
            incomplete = True
            evidence["birth_conditions_conflict"] = "Сведения об осложнениях для ребёнка расходятся"
            sources.append(f"{conditions[False]}: осложнения для ребёнка не указаны")
    for key, label in FACT_LABEL.items():
        if facts.get(key) is True:
            significant = True
            evidence[key] = label
            sources.append(f"Отметка специалиста: {label.lower()} (см. историю решения)")

    # A disagreement across instruments may change the route or the majority.
    # Keep the significant findings for review; do not break ties by method/date.
    conflicts = [CLUSTER_LABELS[d] for d, vals in ranks.items() if len(vals) > 1]
    if conflicts:
        evidence["conflict"] = "КИД и RCDI расходятся: " + ", ".join(conflicts)
    weak = {d for d, vals in ranks.items() if max(vals) > 0}
    affected = len(weak)
    high = sum(max(vals) == 2 for vals in ranks.values())
    clusters.update(weak)
    if affected >= 2:
        clusters.add("multi")
    combined = all(d in ranks and min(ranks[d]) > 0 for d in ("social", "speech"))
    if combined:
        clusters.add("soc_speech")
        evidence["soc_speech"] = "Одновременно затронуты социальная сфера и речь"
    if not methods:
        evidence["no_domains"] = "Нет отправленного профиля сфер КИД или RCDI"
    unreliable = not methods or incomplete or bool(conflicts)
    route, level = "review", ""
    if unreliable:
        branch = ("review_evidence", "Нужна проверка данных")
    elif "unknown_consequences" in evidence and (not affected or weak == {"speech"}):
        # Not a confirmed red flag or a reason to move ahead. Before routing
        # this child out of early-help review, clarify the reported complication.
        branch = ("clarify_intake", "Нужно уточнить последствия осложнений при родах")
    elif not affected and not significant:
        route = "normal"
        branch = ("normal", "Все проверенные сферы в норме. Повторный скрининг через 3–6 месяцев")
    elif not affected:
        branch = ("normal_with_signal", "Сферы в норме, но есть отдельный сигнал для рассмотрения")
    elif high >= 2 and 2 * high > affected:
        route, level = "active", "urgent"
        branch = ("high_majority", f"Высокий риск в {high} из {affected} затронутых сфер")
    elif high == 0 and affected >= 2:
        route, level = "active", "soon"
        branch = ("multiple_borderline", f"Пограничные результаты в {affected} сферах")
    elif weak == {"speech"} and not significant:
        route = "speech"
        branch = ("isolated_speech", "Затронута только речь")
    elif weak == {"speech"}:
        branch = ("speech_with_signal", "Речевой профиль с дополнительным сигналом — нужна проверка")
    elif high == affected == 1:
        branch = ("possibly_planned", "Одна неречевая сфера с высоким риском. Возможно планово")
    elif affected == 1:
        branch = ("one_borderline", "Одна сфера с пограничным результатом")
    else:
        branch = ("mixed", "Смешанный профиль без однозначного уровня")

    if not clusters:
        clusters.add("ok" if route == "normal" else "other")
    if methods and not any(h.comparable for h in methods.values()):
        sources.append("Динамика неизвестна: нет сопоставимых предыдущих статусов")
    reasons = dict([branch, *evidence.items()])
    return {
        "route": route, "level": level, "label": LABELS[level or route],
        "reasons": list(reasons.values()), "codes": list(reasons), "sources": list(dict.fromkeys(sources)),
        "attention": significant or combined, "high": high, "affected": affected,
        "clusters": sorted(clusters),
    }, unreliable


def evaluate_child(sessions, facts=None):
    """Pure decision for one care.identity; overrides and service status are external.

    The input is normally an authorized, preloaded group. Fail closed on a mixed
    group, ignore unshared/incomplete sessions and never follow previous_session.
    """
    from .care import identity

    ordered = sorted((s for s in sessions if s.completed_at is not None and s.consent_to_send),
                     key=lambda s: (s.completed_at, s.pk))
    if len({identity(s) for s in ordered}) > 1:
        raise ValueError("Для расчёта очереди нужны результаты одного ребёнка")
    methods, extras, intake = {}, {}, {}
    facts = _dict(facts)
    result, _ = _decision(methods, extras, intake, facts)
    # Anchor a potential downgrade to an actual earlier eligible decision. Do not
    # admit a conflict/incomplete profile just because it has an older active level.
    anchor_level, anchor_source, anchor_status = "", "", {}
    strength = {"": 0, "soon": 1, "urgent": 2}
    seen = set()
    for s in ordered:
        if s.pk in seen:
            continue
        seen.add(s.pk)
        slug = s.survey_type.slug
        _intake_facts(s, intake)
        if slug in DOMAINS:
            history = methods.setdefault(slug, MethodHistory())
            history.update(s, slug)
        else:
            signal = _extra_signal(s, slug)
            source = f"{METHOD.get(slug, 'Другая методика')} №{s.pk}"
            known, known_source = extras[slug][:2] if slug in extras else (None, "")
            extras[slug] = (signal if signal is not None else known,
                            source if signal is not None else known_source, source, signal is not None)
        result, unreliable = _decision(methods, extras, intake, facts)
        if unreliable:
            continue
        current = {(m, c): RANK[o.status] for m, h in methods.items() for c, o in h.readings.items()}
        improved = any(current.get(key, old) < old for key, old in anchor_status.items())
        if (result["affected"] and improved
                and strength[result["level"]] < strength[anchor_level]):
            result.update(route="active", level=anchor_level, label=LABELS[anchor_level])
            result["codes"].insert(0, "retained_level")
            result["reasons"].insert(0, f"Есть улучшение, но отклонения сохраняются: "
                                     f"прежний уровень «{LABELS[anchor_level]}» до пересмотра")
            result["sources"].append(f"Предыдущий уровень по карте: {anchor_source}")
        else:
            anchor_level = result["level"]
            anchor_source = ", ".join(h.source for h in methods.values())
            anchor_status = current if anchor_level else {}
    return result
