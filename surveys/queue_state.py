"""Specialist decisions and factual corrections, independent of automatic queue rules."""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from .care import identity, shared_results
from .models import CareCase, ChildQueueState, QueueStateEvent


def states_for(sessions):
    """Fetch state once for an already-loaded set of shared results; never create on read."""
    identifiers = defaultdict(set)
    for session in sessions:
        key, value = identity(session)
        identifiers[key].add(value)
    if not identifiers:
        return {}
    query = Q()
    for key, values in identifiers.items():
        query |= Q(**{f"{key}__in": values})
    states = {}
    for state in ChildQueueState.objects.filter(query):
        for key in identifiers:
            value = getattr(state, key)
            if value is not None:
                states[key, value] = state
                break
    return states


def enrich_decision(decision, state):
    """Overlay destination only; leave counts, attention flags and screening evidence intact."""
    if not state or not (state.manual_choice or state.external_services):
        return dict(decision)
    if state.external_services:
        route, level = "external", ""
        label = "Получает услуги в другой организации"
        reason = f"Начало внешних услуг подтверждено: {state.external_reason}"
        code = "external_services"
    else:
        choice = state.manual_choice
        level = choice if choice in ("urgent", "soon", "planned") else ""
        # "normal" is the UI's out-of-queue section; a manual move is not a new screening result.
        route = "active" if level else ("normal" if choice == "outside" else choice)
        label = state.get_manual_choice_display()
        reason = f"Решение специалиста: {state.manual_reason}"
        code = "manual_decision"
    return {
        **decision, "route": route, "level": level, "label": label,
        "reasons": [reason, *decision.get("reasons", ())],
        "codes": [code, *decision.get("codes", ())],
    }


def locked_state_for(session):
    """Obtain the same child lock for queue actions and claims, inside the caller's transaction.

    The first statement is a write, including on SQLite where SELECT FOR UPDATE is a no-op.
    The one-to-one identity also covers concurrent first actions on *different* screenings.
    """
    key, value = identity(session)
    lookup = {key: value}
    ChildQueueState.objects.bulk_create([ChildQueueState(**lookup)], ignore_conflicts=True)
    state = ChildQueueState.objects.select_for_update().get(**lookup)
    current = get_object_or_404(
        shared_results().select_for_update().only("id", "child_id", "child_profile_id"), pk=session.pk,
    )
    if identity(current) != (key, value):
        # A concurrent relink is not consent to modify a different child's state.
        raise Http404
    return state


def requested_change(data):
    action = data.get("action", "")
    reason = data.get("reason", "").strip()
    if not reason or len(reason) > 1000:
        raise ValidationError("Укажите основание или источник сведений (до 1000 символов).")
    if action == QueueStateEvent.Action.MANUAL and data.get("choice") in ChildQueueState.Choice.values:
        fields = {"manual_choice": data["choice"], "manual_reason": reason}
    elif action == QueueStateEvent.Action.RESET:
        fields = {"manual_choice": "", "manual_reason": ""}
    elif action == QueueStateEvent.Action.FACT:
        values = {"yes": True, "no": False, "unknown": None}
        if data.get("fact") not in ChildQueueState.FACT_LABELS or data.get("value") not in values:
            raise ValidationError("Выберите известный признак и одно из предложенных значений.")
        fields = {data["fact"]: values[data["value"]]}
    elif action == QueueStateEvent.Action.EXTERNAL_ON:
        fields = {"external_services": True, "external_reason": reason}
    elif action == QueueStateEvent.Action.EXTERNAL_OFF:
        fields = {"external_services": False, "external_reason": ""}
    else:
        raise ValidationError("Неизвестное действие или недопустимое решение специалиста.")
    return action, reason, fields


@login_required
@user_passes_test(lambda user: user.is_specialist)
@require_POST
def change_queue_state(request, pk):
    session = get_object_or_404(shared_results().only("id", "child_id", "child_profile_id"), pk=pk)
    key, value = identity(session)
    try:
        action, reason, after = requested_change(request.POST)
        with transaction.atomic():
            state = locked_state_for(session)
            case = CareCase.objects.filter(**{key: value}).only("specialist_id").first()
            if case and case.specialist_id != request.user.pk:
                raise PermissionDenied("Этого ребёнка уже сопровождает другой специалист.")
            if case and action == QueueStateEvent.Action.EXTERNAL_ON:
                raise ValidationError("Сопровождение уже начато в Diagnose.")
            before = {field: getattr(state, field) for field in after}
            changed = before != after
            if changed:
                for field, new_value in after.items():
                    setattr(state, field, new_value)
                state.save(update_fields=after)
            elif action == QueueStateEvent.Action.FACT:
                # A new source can confirm an unchanged value (including "unknown").
                # Keep that source while ignoring a double submission of the same form.
                fact = next(iter(after))
                last_source = state.events.filter(action=action, after__has_key=fact).values_list("reason", flat=True).first()
                changed = last_source != reason
            if changed:
                QueueStateEvent.objects.create(
                    state=state, session=session, author=request.user, action=action,
                    reason=reason, before=before, after=after,
                )
    except ValidationError as error:
        return HttpResponseBadRequest(error.messages[0], content_type="text/plain; charset=utf-8")
    messages.success(request, "Сведения для очереди сохранены.")
    return redirect("specialist_case_detail", pk=pk)
