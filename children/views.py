from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from config.date_parse import format_user_date, parse_user_date

from .forms import ChildProfileForm
from .models import ChildProfile
from surveys.care import parent_cases
from surveys.models import ExerciseDay, SurveySession
from surveys.reminders import build_reminder_cards_for_dashboard


def _parent_only(request):
    if not request.user.is_authenticated:
        return None
    if getattr(request.user, "is_specialist", False):
        return redirect("specialist_dashboard")
    if getattr(request.user, "role", "") != "parent":
        return redirect("home")
    return None


@login_required
def parent_dashboard(request):
    """Мои дети — список анкет и кнопки для прохождения тестов."""
    redirect_response = _parent_only(request)
    if redirect_response:
        return redirect_response
    profiles = ChildProfile.objects.filter(parent=request.user).select_related("care_case").order_by("-created_at")
    profile_cards = []
    for p in profiles:
        age = p.age_months()
        profile_cards.append(
            {
                "profile": p,
                "age_months": age,
                "show_kdi": age is not None and 2 <= age <= 16,
                "show_rcdi": age is not None and 14 <= age <= 42,
                "show_mchat": age is not None and 16 <= age <= 30,
                "show_ezhs": age is not None and 0 <= age <= 36,
            }
        )

    history_qs = (
        SurveySession.objects.select_related("survey_type", "child_profile")
        .prefetch_related("notes")
        .filter(child_profile__parent=request.user)
        .order_by("-started_at")
    )
    filter_child = (request.GET.get("history_child") or "").strip()
    filter_survey = (request.GET.get("history_survey") or "").strip()
    filter_date_raw = (request.GET.get("history_date") or "").strip()
    filter_date_parsed = parse_user_date(filter_date_raw)
    if filter_child.isdigit():
        history_qs = history_qs.filter(child_profile_id=int(filter_child))
    if filter_survey:
        history_qs = history_qs.filter(survey_type__slug=filter_survey)
    if filter_date_parsed:
        history_qs = history_qs.filter(completed_at__date=filter_date_parsed)

    history_rows = []
    for s in history_qs[:100]:
        if s.completed_at is None:
            progress_status = "черновик"
        elif s.consent_to_send and s.status == SurveySession.STATUS_VIEWED:
            progress_status = "просмотрен специалистом"
        elif s.consent_to_send:
            progress_status = "отправлен специалисту"
        else:
            progress_status = "завершен"
        history_rows.append(
            {
                "session": s,
                "progress_status": progress_status,
            }
        )

    reminder_cards = build_reminder_cards_for_dashboard(request.user)

    return render(
        request,
        "children/parent_dashboard.html",
        {
            "profiles": profiles,
            "profile_cards": profile_cards,
            "other_care_cases": parent_cases(request.user).filter(profile__isnull=True),
            "history_rows": history_rows,
            "history_filter_child": filter_child,
            "history_filter_survey": filter_survey,
            "history_filter_date": format_user_date(filter_date_parsed) if filter_date_parsed else filter_date_raw,
            "reminder_cards": reminder_cards,
        },
    )


@login_required
def child_profile_create(request):
    """Создание анкеты ребёнка."""
    redirect_response = _parent_only(request)
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        form = ChildProfileForm(request.POST)
        if form.is_valid():
            profile = form.save(commit=False)
            profile.parent = request.user
            profile.save()
            return redirect(f"{reverse('parent_dashboard')}?ym_goal=child_profile_created")
    else:
        form = ChildProfileForm()
    return render(request, "children/child_profile_form.html", {"form": form, "title": "Анкета ребёнка"})


@login_required
def child_profile_detail(request, pk: int):
    """Карточка ребёнка: история опросов, динамика, повторное прохождение."""
    redirect_response = _parent_only(request)
    if redirect_response:
        return redirect_response
    profile = get_object_or_404(ChildProfile.objects.select_related("care_case__specialist"), pk=pk, parent=request.user)
    care_case = getattr(profile, "care_case", None)
    next_day = (ExerciseDay.objects.filter(assignment__case=care_case, date__gte=timezone.localdate(),
                                           status=ExerciseDay.Status.PLANNED).select_related("assignment").first()
                if care_case else None)
    age = profile.age_months()
    age_f = profile.age_months_float()

    sessions = list(
        SurveySession.objects.filter(child_profile=profile)
        .select_related("survey_type", "previous_session")
        .order_by("-started_at")
    )

    history_rows = []
    last_completed_by_slug: dict[str, SurveySession] = {}
    for s in sessions:
        if s.completed_at is None:
            progress_status = "черновик"
        elif s.consent_to_send and s.status == SurveySession.STATUS_VIEWED:
            progress_status = "просмотрен специалистом"
        elif s.consent_to_send:
            progress_status = "отправлен специалисту"
        else:
            progress_status = "завершен"
        slug = s.survey_type.slug if s.survey_type_id else ""
        if s.completed_at and slug and slug not in last_completed_by_slug:
            last_completed_by_slug[slug] = s
        history_rows.append(
            {
                "session": s,
                "progress_status": progress_status,
                "retest_url": (
                    f"{reverse('survey_start', args=[slug])}?child_profile={profile.pk}&retest_of={s.pk}"
                    if s.completed_at and slug
                    else ""
                ),
            }
        )

    def _allowed(slug: str) -> bool:
        if age is None:
            return False
        ranges = {
            "kdi": (2, 16),
            "rcdi": (14, 42),
            "m-chat": (16, 30),
            "ezhs": (0, 36),
        }
        lo, hi = ranges[slug]
        return lo <= age <= hi

    retest_actions = []
    for slug, label in (("kdi", "KID"), ("rcdi", "RCDI"), ("m-chat", "M-CHAT"), ("ezhs", "ЕЖС")):
        if not _allowed(slug):
            continue
        last = last_completed_by_slug.get(slug)
        url = f"{reverse('survey_start', args=[slug])}?child_profile={profile.pk}"
        if last:
            url += f"&retest_of={last.pk}"
        retest_actions.append(
            {
                "slug": slug,
                "label": label,
                "url": url,
                "is_retest": last is not None,
                "last": last,
            }
        )

    return render(
        request,
        "children/child_profile_detail.html",
        {
            "profile": profile,
            "age_months": age,
            "age_months_float": age_f,
            "care_case": care_case,
            "next_day": next_day,
            "history_rows": history_rows,
            "retest_actions": retest_actions,
            "show_kdi": _allowed("kdi"),
            "show_rcdi": _allowed("rcdi"),
            "show_mchat": _allowed("m-chat"),
            "show_ezhs": _allowed("ezhs"),
        },
    )


@login_required
def child_profile_edit(request, pk: int):
    """Редактирование анкеты ребёнка."""
    redirect_response = _parent_only(request)
    if redirect_response:
        return redirect_response
    profile = get_object_or_404(ChildProfile, pk=pk, parent=request.user)
    if request.method == "POST":
        form = ChildProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            return redirect("parent_dashboard")
    else:
        form = ChildProfileForm(instance=profile)
    return render(
        request,
        "children/child_profile_form.html",
        {"form": form, "title": "Редактирование анкеты", "profile": profile},
    )
