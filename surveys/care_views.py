from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .care import case_results, cases_with_child, identity, parent_cases, shared_results
from .care_forms import AssignmentForm, ChangeDayForm, FeedbackForm, ReviewForm
from .models import CareCase, ExerciseDay, SurveySession
from .queue_state import locked_state_for


specialist_only = user_passes_test(lambda user: user.is_specialist)
parent_only = user_passes_test(lambda user: user.role == "parent" and not user.is_specialist)


def week_url(route, case, day):
    return f"{reverse(route, args=[case.pk])}?week={day.isoformat()}#calendar"


def calendar_context(case, week):
    today = timezone.localdate()
    try:
        anchor = date.fromisoformat(week or "")
        if not 1 < anchor.year < 9999:
            anchor = today
    except ValueError:
        anchor = today
    monday = anchor - timedelta(days=anchor.weekday())
    sunday = monday + timedelta(days=6)
    days = ExerciseDay.objects.filter(assignment__case=case).select_related("assignment")
    return {
        "case": case, "today": today, "monday": monday, "sunday": sunday,
        "previous_week": monday - timedelta(days=7), "next_week": monday + timedelta(days=7),
        "days": days.filter(date__range=(monday, sunday)),
        "next_date": days.filter(status=ExerciseDay.Status.PLANNED, date__gte=today).values_list("date", flat=True).first(),
    }


@login_required
@specialist_only
@require_POST
def claim_case(request, pk):
    session = get_object_or_404(shared_results(), pk=pk)
    key, value = identity(session)
    lookup = {key: value}
    with transaction.atomic():
        if locked_state_for(session).external_services:
            messages.info(request, "Подтверждены услуги в другой организации. Сначала уточните эту отметку в карточке.")
            return redirect("specialist_case_detail", pk=session.pk)
        CareCase.objects.bulk_create([CareCase(specialist=request.user, **lookup)], ignore_conflicts=True)
        case = CareCase.objects.get(**lookup)
        if case.specialist_id != request.user.pk:
            messages.info(request, "Другой специалист уже взял этого ребёнка на сопровождение.")
            return redirect("specialist_dashboard")
        SurveySession.objects.filter(pk=session.pk).update(status=SurveySession.STATUS_VIEWED)
    return redirect("care_detail", case.pk)


@login_required
@specialist_only
def active_cases(request):
    unread = shared_results().filter(status=SurveySession.STATUS_NEW).filter(
        Q(child_profile_id=OuterRef("profile_id"))
        | Q(child_profile__isnull=True, child_id=OuterRef("legacy_child_id"))
        | Q(pk=OuterRef("intake_session_id"))
    )
    reported_days = ExerciseDay.objects.filter(assignment__case_id=OuterRef("pk")).exclude(
        status=ExerciseDay.Status.PLANNED,
    ).order_by("-date", "-pk")
    cases = cases_with_child().filter(specialist=request.user).annotate(
        has_new_result=Exists(unread),
        last_reported_date=Subquery(reported_days.values("date")[:1]),
    ).order_by("-has_new_result", "-started_at")
    return render(request, "specialist/active_cases.html", {"cases": cases})


@login_required
@specialist_only
def care_detail(request, pk):
    case = get_object_or_404(cases_with_child(), pk=pk, specialist=request.user)
    assignment = AssignmentForm(initial={"first_date": timezone.localdate()})
    review = ReviewForm(initial={"review_date": case.review_date, "specialist_memo": case.specialist_memo})
    action = request.POST.get("action")
    if request.method == "POST":
        if action == "assign" and case.has_parent_account:
            assignment = AssignmentForm(request.POST)
            if assignment.is_valid():
                assignment.save(case)
                messages.success(request, "Занятие добавлено в календарь ребёнка. Родитель уже может его открыть.")
                return redirect(week_url("care_detail", case, assignment.cleaned_data["dates"][0]))
        elif action == "review":
            review = ReviewForm(request.POST)
            if review.is_valid():
                case.review_date = review.cleaned_data["review_date"]
                case.specialist_memo = review.cleaned_data["specialist_memo"]
                case.save(update_fields=["review_date", "specialist_memo"])
                messages.success(request, "Ваша заметка и дата просмотра сохранены.")
                return redirect("care_detail", pk=case.pk)
        else:
            raise Http404
    context = calendar_context(case, request.GET.get("week"))
    context.update(results=case_results(case), assignment_form=assignment, review_form=review, specialist_view=True)
    return render(request, "specialist/care_detail.html", context)


@login_required
@specialist_only
def change_day(request, pk):
    day = get_object_or_404(
        ExerciseDay.objects.select_related("assignment__case"), pk=pk,
        assignment__case__specialist=request.user, status=ExerciseDay.Status.PLANNED, date__gte=timezone.localdate(),
    )
    case = day.assignment.case
    form = ChangeDayForm(request.POST if request.method == "POST" else None,
                         initial={"date": day.date, "instructions_override": day.instructions_override})
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                changed = ExerciseDay.objects.filter(pk=day.pk, status=ExerciseDay.Status.PLANNED,
                                                     date__gte=timezone.localdate()).update(**form.cleaned_data)
        except IntegrityError:
            form.add_error("date", "Это занятие уже есть в календаре на выбранную дату.")
        else:
            if changed:
                messages.success(request, "Изменения видны родителю. Остальные дни остались без изменений.")
            else:
                messages.info(request, "Родитель уже отметил занятие. Его запись сохранена без изменений.")
            return redirect(week_url("care_detail", case, form.cleaned_data["date"]))
    return render(request, "specialist/change_day.html", {"form": form, "day": day, "case": case})


@login_required
@parent_only
def parent_calendar(request, pk):
    case = get_object_or_404(parent_cases(request.user), pk=pk)
    return render(request, "children/care_calendar.html", calendar_context(case, request.GET.get("week")))


@login_required
@parent_only
@require_POST
def exercise_feedback(request, pk, day_id):
    case = get_object_or_404(parent_cases(request.user), pk=pk)
    day = get_object_or_404(ExerciseDay, pk=day_id, assignment__case=case)
    form = FeedbackForm(request.POST)
    if form.is_valid():
        changed = ExerciseDay.objects.filter(pk=day.pk, date=form.cleaned_data["scheduled_for"]).update(
            status=form.cleaned_data["status"], parent_note=form.cleaned_data["parent_note"],
        )
        if changed:
            messages.success(request, "Спасибо! Специалист увидит вашу отметку и комментарий.")
        else:
            messages.info(request, "Дата занятия изменилась. Откройте его в обновлённом календаре.")
    else:
        messages.error(request, "Выберите отметку и напишите комментарий не длиннее 2000 символов.")
    return redirect(week_url("parent_calendar", case, day.date))
