from django.db.models import Q

from .models import CareCase, SurveySession


def identity(session):
    if session.child_profile_id:
        return "profile_id", session.child_profile_id
    if session.child_id:
        return "legacy_child_id", session.child_id
    return "intake_session_id", session.pk


def shared_results():
    return SurveySession.objects.filter(consent_to_send=True, completed_at__isnull=False)


def shared_child_results(session):
    """All and only the submissions behind this child's row, latest first."""
    field, pk = identity(session)
    if field == "profile_id":
        lookup = {"child_profile_id": pk}
    elif field == "legacy_child_id":
        lookup = {"child_profile__isnull": True, "child_id": pk}
    else:
        lookup = {"pk": pk}
    return shared_results().filter(**lookup).select_related(
        "survey_type", "child_profile", "child"
    ).order_by("-completed_at", "-pk")


def waiting_results():
    return shared_results().filter(
        Q(child_profile__isnull=False, child_profile__care_case__isnull=True)
        | Q(child_profile__isnull=True, child__isnull=False, child__care_case__isnull=True)
        | Q(child_profile__isnull=True, child__isnull=True, individual_case__isnull=True)
    )


def group_children(sessions):
    """Keep the first (highest priority) matching result as the child's queue row."""
    groups = {}
    for session in sessions:
        groups.setdefault(identity(session), []).append(session)
    rows = []
    for first, *others in groups.values():
        first.other_shared_results = others
        rows.append(first)
    return rows


def case_results(case):
    if case.profile_id:
        lookup = {"child_profile_id": case.profile_id}
    elif case.legacy_child_id:
        lookup = {"child_profile__isnull": True, "child_id": case.legacy_child_id}
    else:
        lookup = {"pk": case.intake_session_id}
    return shared_results().filter(**lookup).select_related("survey_type").order_by("-completed_at", "-pk")


def cases_with_child():
    return CareCase.objects.select_related("profile", "legacy_child", "intake_session", "specialist")


def parent_cases(user):
    return cases_with_child().filter(
        Q(profile__parent=user) | Q(legacy_child__parent=user) | Q(intake_session__user=user)
    )
