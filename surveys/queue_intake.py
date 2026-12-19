"""Freeze only the queue inputs shared with this completed result."""

from .models import SurveySession


def share_screening(session, *, guest_fields=None):
    if not session.completed_at:
        raise ValueError("Нельзя отправить незавершённый результат.")
    if session.child_profile_id:
        profile = session.child_profile
        intake = {"birth_week": profile.birth_week, "birth_conditions": profile.birth_conditions,
                  "gender": profile.gender}
    else:
        profile = (guest_fields or {}).get("guest_child_profile_data", session.guest_child_profile_data)
        intake = {k: profile.get(k) for k in ("birth_week", "birth_conditions", "gender")} if isinstance(profile, dict) else {}
    # One conditional write: a double click cannot replace the original consent snapshot.
    return SurveySession.objects.filter(pk=session.pk, completed_at__isnull=False, consent_to_send=False).update(
        consent_to_send=True, queue_intake=intake, **(guest_fields or {})
    )
