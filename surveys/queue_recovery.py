"""Batch, read-only recovery of historical domain statuses for the specialist queue.

The public adapter annotates ordinary (non-deferred) SurveySession instances.
It never changes model fields. The completion scorers also use pick_closest_by_age
and status_from_thresholds; here the norm tables are read once for the whole queue.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from functools import lru_cache
from itertools import groupby
from operator import itemgetter

from django.db.models import prefetch_related_objects

from surveys.constants import (
    KID_CATEGORY_CODES, RCDI_CATEGORY_CODES, STATUS_BORDERLINE, STATUS_NORMAL, STATUS_RISK,
)
from surveys.models import Answer, KidNorm, Question, RCDINorm, SurveySession
from surveys.rcdi_scoring import normalize_child_sex
from surveys.scoring_utils import pick_closest_by_age, status_from_thresholds


DOMAINS = {"kdi": tuple(c for c in KID_CATEGORY_CODES if c != "F"), "rcdi": RCDI_CATEGORY_CODES}
AGE_RANGE = {"kdi": (2, 16), "rcdi": (14, 42)}
# Both instruments award 0 or 1 point per item. These are the questionnaire
# lengths, not thresholds; all clinical thresholds come from the norm tables.
ITEM_LIMIT = {"kdi": 252, "rcdi": 216}
SOURCE_REASONS = {
    "saved_scores": "Оценки сфер восстановлены по сохранённым баллам и нормам опроса.",
    "answers": "Оценки сфер восстановлены по полному набору ответов и нормам опроса.",
}
AUDIT_KEY = "queue_domain_recovery_v1"
_ANNOTATIONS = ("queue_domain_status", "queue_recovery_source", "queue_recovery_reason")
_VALID_SEX = {
    "м", "m", "male", "мальчик", "boy", "муж", "мужской",
    "ж", "f", "female", "девочка", "girl", "жен", "женский",
}


def _show_recorded_recovery(session, slug):
    detail = session.dynamics_detail
    audit = detail.get(AUDIT_KEY) if isinstance(detail, dict) else None
    if not isinstance(audit, dict):
        return
    source, recorded = audit.get("source"), audit.get("statuses")
    statuses = session.per_category_status
    if (isinstance(source, str) and source in SOURCE_REASONS and isinstance(statuses, dict)
            and isinstance(recorded, dict) and set(recorded) == set(DOMAINS[slug])
            and all(statuses.get(c) == v and v in (STATUS_NORMAL, STATUS_BORDERLINE, STATUS_RISK)
                    for c, v in recorded.items())):
        session.queue_domain_status = statuses.copy()
        session.queue_recovery_source = source
        session.queue_recovery_reason = SOURCE_REASONS[source]


def _absent_domain_status(raw, slug):
    """Do not replace partially classified, unrecognised, or malformed results."""
    if raw is None:
        return True
    if not isinstance(raw, dict):
        return False
    for code, value in raw.items():
        if code not in DOMAINS[slug] and not (slug == "kdi" and code == "F"):
            return False
        if value is None or value == "":
            continue
        if code != "F" or value not in (STATUS_NORMAL, STATUS_BORDERLINE, STATUS_RISK):
            return False
    return True


def _historical_sex(session):
    # Never substitute a mutable profile, another visit's sex or the live
    # scorer's default of M. Guest data is not evidence for a linked child.
    intake = getattr(session, "queue_intake", None)
    if intake is not None and not isinstance(intake, dict):
        return None
    values = [(intake or {}).get("gender")]
    if not session.child_profile_id and not session.child_id:
        guest = session.guest_child_profile_data
        if guest is not None and not isinstance(guest, dict):
            return None
        values.extend([session.guest_gender, (guest or {}).get("gender")])
    sexes = set()
    for value in values:
        if value is None or value == "":
            continue
        if not isinstance(value, str) or value.strip().lower() not in _VALID_SEX:
            return None
        sexes.add(normalize_child_sex(value))
    return sexes.pop() if len(sexes) == 1 else None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _saved_scores(raw, slug):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    result = {}
    allowed = KID_CATEGORY_CODES if slug == "kdi" else RCDI_CATEGORY_CODES
    for code, value in raw.items():
        n = _number(value)
        if code not in allowed or n is None or not n.is_integer() or not 0 <= n <= ITEM_LIMIT[slug]:
            return None
        result[code] = int(n)
    return result


def _question_index(candidates):
    """Map each eligible question id to its expected logical item and domain."""
    by_type = defaultdict(lambda: defaultdict(list))
    types = {s.survey_type_id: s.survey_type.slug for s in candidates}
    for tid, qid, order, category in Question.objects.filter(
        survey_type_id__in=types, is_active=True,
    ).exclude(category="").order_by("order", "pk").values_list("survey_type_id", "pk", "order", "category"):
        by_type[tid][order].append((qid, category.strip().upper()))

    indexes = {}
    for tid, orders in by_type.items():
        slug = types[tid]
        index, item_counts = {}, Counter()
        for order, rows in orders.items():
            # KID's F-row and domain-row are two representations of ONE item.
            # Do not silently choose a domain when the mapping is ambiguous.
            codes = {c for _, c in rows if not (slug == "kdi" and c == "F")}
            if len(codes) != 1 or (slug == "rcdi" and len(rows) != 1):
                break
            code = codes.pop()
            if code not in DOMAINS[slug]:
                break
            for qid, _ in rows:
                index[qid] = (order, code)
            item_counts[code] += 1
        else:
            if set(item_counts) == set(DOMAINS[slug]):
                indexes[tid] = (index, item_counts)
    return indexes


def _answer_scores(session, rows, saved, index, item_counts):
    seen, answered, sums = set(), Counter(), Counter()
    for _, qid, score, option_id, option_type, option_value, option_score, legacy_option in rows:
        if qid not in index or legacy_option is not None:
            return None
        order, code = index[qid]
        if order in seen:  # Both sides of a KID F/domain pair answered.
            return None
        seen.add(order)
        if option_id is not None:
            if (option_type != session.survey_type_id or option_value not in (1, 2, 3)
                    or option_score != int(option_value != 3)
                    or (score is not None and score != option_score)):
                return None
            score = option_score
        if score not in (0, 1):
            return None
        answered[code] += 1
        sums[code] += int(score)
    # Detect conflict with saved scores even when only some answers survive.
    for code, count in item_counts.items():
        if code in saved and not sums[code] <= saved[code] <= sums[code] + count - answered[code]:
            return None
    # Recover *from answers* only when every logical item has been answered.
    # An independently complete set of saved scores need not have every answer.
    if len(seen) != sum(item_counts.values()):
        return {c: saved[c] for c in item_counts} if item_counts.keys() <= saved.keys() else None
    return dict(sums)


def _norm_lookup(slugs):
    grouped = defaultdict(list)
    if "kdi" in slugs:
        for row in KidNorm.objects.filter(category__in=DOMAINS["kdi"]):
            grouped["kdi", None, row.category].append(row)
    if "rcdi" in slugs:
        for row in RCDINorm.objects.filter(category__in=DOMAINS["rcdi"]):
            grouped["rcdi", row.sex, row.category].append(row)

    @lru_cache(maxsize=2048)
    def thresholds(slug, sex, code, age):
        rows = grouped[slug, sex, code]
        closest = pick_closest_by_age(rows, age)
        if closest is None:
            return None
        triple = (closest.normal, closest.warning, closest.low)
        if not all(_number(v) is not None for v in (*triple, closest.age_months)):
            return None
        if not closest.normal >= closest.warning >= closest.low >= 0:
            return None
        # There is no unique constraint on norm age/category(/sex).
        if any((r.normal, r.warning, r.low) != triple for r in rows if r.age_months == closest.age_months):
            return None
        return closest.normal, closest.warning

    return thresholds


def prepare_queue_sessions(sessions: Iterable[SurveySession]) -> None:
    """Attach queue_domain_status, queue_recovery_source and queue_recovery_reason.

    Pass all completed, consented sessions before grouping, filtering or paging.
    Nonrecoverable rows retain their original clinical data and no annotations.
    For a previously applied repair, re-expose the recorded provenance. No writes.
    """
    sessions = list(sessions)
    for s in sessions:
        for key in _ANNOTATIONS:
            s.__dict__.pop(key, None)
    eligible = [s for s in sessions if s.pk and s.consent_to_send and s.completed_at is not None]
    prefetch_related_objects(eligible, "survey_type")
    candidates = []
    for s in eligible:
        slug = s.survey_type.slug
        if slug not in DOMAINS:
            continue
        if not _absent_domain_status(s.per_category_status, slug):
            _show_recorded_recovery(s, slug)
            continue
        lo, hi = AGE_RANGE[slug]
        age = _number(s.child_age_months)
        if age is None or not lo <= age <= hi:
            continue
        sex = _historical_sex(s) if slug == "rcdi" else None
        if slug == "rcdi" and sex is None:
            continue
        saved = _saved_scores(s.per_category_scores, slug)
        if saved is not None:
            candidates.append((s, slug, sex, saved))
    if not candidates:
        return

    indexes = _question_index([s for s, *_ in candidates])
    by_id = {s.pk: (s, saved) for s, _, _, saved in candidates if s.survey_type_id in indexes}
    verified = {}
    if by_id:
        rows = Answer.objects.filter(session_id__in=by_id).order_by("session_id").values_list(
            "session_id", "question_id", "score", "selected_scale_option_id",
            "selected_scale_option__survey_type_id", "selected_scale_option__value",
            "selected_scale_option__score", "selected_option_id",
        ).iterator()
        # Don't materialise every raw answer for the entire waiting list.
        for sid, group in groupby(rows, key=itemgetter(0)):
            s, saved = by_id[sid]
            verified[sid] = _answer_scores(s, group, saved, *indexes[s.survey_type_id])
    thresholds = _norm_lookup({slug for _, slug, _, _ in candidates})
    for s, slug, sex, saved in candidates:
        domains = DOMAINS[slug]
        catalogue = indexes.get(s.survey_type_id)
        complete_scores = all(c in saved for c in domains)
        if s.pk in verified:
            scores = verified[s.pk]
            if scores is None:
                continue
        elif complete_scores:
            scores = {c: saved[c] for c in domains}
            if catalogue and any(scores[c] > catalogue[1][c] for c in domains):
                continue
        else:
            continue
        source = "saved_scores" if complete_scores else "answers"
        total = sum(scores.values())
        if total > ITEM_LIMIT[slug] or saved.get("F", total) != total:
            continue
        if s.total_score is not None and _number(s.total_score) != total:
            continue
        statuses = dict(s.per_category_status or {})
        for code in domains:
            pair = thresholds(slug, sex, code, s.child_age_months)
            if pair is None:
                break
            statuses[code] = status_from_thresholds(scores[code], *pair)
        else:
            s.queue_domain_status = statuses
            s.queue_recovery_source = source
            s.queue_recovery_reason = SOURCE_REASONS[source]
