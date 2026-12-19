from datetime import date, timedelta
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from children.models import Child, ChildProfile
from surveys.models import CareCase, ExerciseAssignment, ExerciseDay, SurveySession, SurveyType


class CareCalendarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.parent = User.objects.create_user("family@example.com")
        cls.other_parent = User.objects.create_user("another@example.com")
        cls.specialist = User.objects.create_user("specialist@example.com", role="specialist")
        cls.colleague = User.objects.create_user("colleague@example.com", role="specialist")
        cls.profile = ChildProfile.objects.create(parent=cls.parent, child_name="Тестовый Саша", birth_date=date(2025, 1, 1))
        cls.survey, _ = SurveyType.objects.get_or_create(slug="m-chat", defaults={"name": "M-CHAT"})

    def setUp(self):
        self.session = self.result()
        self.today = timezone.localdate()
        self.client.force_login(self.specialist)

    def result(self, **kwargs):
        values = dict(user=self.parent, child_profile=self.profile, survey_type=self.survey,
                      consent_to_send=True, completed_at=timezone.now(), risk_level="medium")
        return SurveySession.objects.create(**(values | kwargs))

    def claim(self, session=None):
        response = self.client.post(reverse("care_claim", args=[(session or self.session).pk]))
        self.assertEqual(response.status_code, 302)
        return CareCase.objects.get()

    def assign(self, case, **kwargs):
        data = dict(action="assign", submission_key=str(uuid4()), title="Выбираем игрушку", goal="Общение",
                    instructions="Предложите две игрушки.", first_date=self.today.isoformat())
        return self.client.post(reverse("care_detail", args=[case.pk]), data | kwargs)

    def test_queue_counts_children_and_keeps_each_shared_result_accessible(self):
        second = self.result()
        hidden = self.result(consent_to_send=False)
        # M-CHAT lives on the screening page, not the KID/RCDI queue.
        page = self.client.get(reverse("specialist_screenings"))
        self.assertContains(page, self.profile.child_name, count=1)
        for result in (self.session, second):
            self.assertContains(page, reverse("specialist_case_detail", args=[result.pk]))
        self.assertNotContains(page, reverse("specialist_case_detail", args=[hidden.pk]))
        self.assertContains(page, "Взять на сопровождение</button>", count=1)

    def test_review_and_claim_are_different_and_claim_is_exclusive(self):
        self.client.post(reverse("specialist_case_detail", args=[self.session.pk]), {"action": "mark_viewed"})
        self.assertFalse(CareCase.objects.exists())
        self.assertContains(self.client.get(reverse("specialist_screenings")), self.profile.child_name)
        case = self.claim()
        self.assertNotContains(self.client.get(reverse("specialist_screenings")), self.profile.child_name)
        self.assertContains(self.client.get(reverse("care_active")), self.profile.child_name)
        self.assertEqual(self.claim().pk, case.pk)
        self.client.force_login(self.colleague)
        self.assertNotContains(self.client.get(reverse("specialist_screenings")), self.profile.child_name)
        self.assertRedirects(self.client.post(reverse("care_claim", args=[self.session.pk])), reverse("specialist_dashboard"))
        self.assertNotContains(self.client.get(reverse("care_active")), self.profile.child_name)
        self.assertEqual(CareCase.objects.get().specialist, self.specialist)
        self.assertEqual(self.assign(case).status_code, 404)
        retest = self.result()
        self.assertEqual(self.client.post(reverse("specialist_case_detail", args=[retest.pk]),
                                          {"action": "mark_viewed", "recommendation": "Чужая запись"}).status_code, 403)
        retest.refresh_from_db()
        self.assertEqual(retest.status, SurveySession.STATUS_NEW)
        self.assertFalse(retest.notes.exists())

    def test_later_shared_result_goes_to_active_case_not_new_queue(self):
        case = self.claim()
        retest = self.result()
        hidden = self.result(consent_to_send=False)
        self.assertContains(self.client.get(reverse("care_active")), "Новый результат")
        self.assertNotContains(self.client.get(reverse("specialist_screenings")), self.profile.child_name)
        page = self.client.get(reverse("care_detail", args=[case.pk]))
        self.assertContains(page, reverse("specialist_case_detail", args=[retest.pk]))
        self.assertNotContains(page, reverse("specialist_case_detail", args=[hidden.pk]))
        self.client.post(reverse("specialist_case_detail", args=[retest.pk]), {"action": "mark_viewed"})
        self.assertNotContains(self.client.get(reverse("care_active")), "Новый результат")

    def test_unshared_or_unfinished_surveys_cannot_be_claimed(self):
        for result in (self.result(consent_to_send=False), self.result(completed_at=None)):
            self.assertEqual(self.client.post(reverse("care_claim", args=[result.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("care_claim", args=[self.session.pk])).status_code, 405)
        self.client.force_login(self.parent)
        self.assertEqual(self.client.post(reverse("care_claim", args=[self.session.pk])).status_code, 302)
        self.assertFalse(CareCase.objects.exists())

    def test_assign_repeat_and_parent_feedback_work_for_individual_dates(self):
        case = self.claim()
        key = str(uuid4())
        week_later = self.today + timedelta(days=7)
        options = dict(submission_key=key, until=week_later.isoformat(), weekdays=[str(self.today.weekday())],
                       duration_minutes=5, development_area="Речь", materials="Две игрушки", observation="Как ребёнок выбирает?",
                       easier_version="Начните с одной.", resource_url="https://example.org/demo")
        for _ in range(2):
            self.assertEqual(self.assign(case, **options).status_code, 302)
        self.assertEqual(ExerciseAssignment.objects.count(), 1)
        first, later = ExerciseDay.objects.all()
        self.assertEqual([first.date, later.date], [self.today, week_later])
        case_url = reverse("care_detail", args=[case.pk])
        self.client.post(case_url, {"action": "review", "review_date": week_later, "specialist_memo": "Личная запись"})
        self.client.force_login(self.parent)
        calendar = reverse("parent_calendar", args=[case.pk])
        self.assertContains(self.client.get(reverse("parent_dashboard")), calendar)
        self.assertContains(self.client.get(reverse("child_profile_detail", args=[self.profile.pk])), first.assignment.title)
        page = self.client.get(calendar)
        for text in ("Речь", "Две игрушки", "Начните с одной.", "Как ребёнок выбирает?", "5 мин.", "https://example.org/demo"):
            self.assertContains(page, text)
        self.assertNotContains(page, "Личная запись")
        self.assertContains(page, first.assignment.title, count=1)
        feedback = reverse("exercise_feedback", args=[case.pk, first.pk])
        self.client.post(feedback, {"status": "done", "parent_note": "Выбрал мяч.", "scheduled_for": first.date})
        first.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual((first.status, later.status), ("done", "planned"))
        self.client.force_login(self.specialist)
        self.assertContains(self.client.get(reverse("care_active")), "Отметка семьи за")
        page = self.client.get(case_url)
        self.assertContains(page, "Выбрал мяч.")
        self.assertContains(page, "Личная запись")
        self.assertEqual(self.client.get(reverse("care_change_day", args=[first.pk])).status_code, 404)
        self.client.post(reverse("care_change_day", args=[later.pk]),
                         {"date": week_later.isoformat(), "instructions_override": "Теперь предложите мяч."})
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(calendar, {"week": week_later.isoformat()}), "Теперь предложите мяч.")
        self.assertNotContains(self.client.get(calendar), "Теперь предложите мяч.")

    def test_move_one_day_and_reject_feedback_for_the_old_date(self):
        case = self.claim()
        tomorrow = self.today + timedelta(days=1)
        self.assign(case, weekdays=[str(self.today.weekday()), str(tomorrow.weekday())], until=tomorrow)
        first, second = ExerciseDay.objects.all()
        change = reverse("care_change_day", args=[first.pk])
        self.assertContains(self.client.post(change, {"date": tomorrow}), "уже есть в календаре")
        moved_date = tomorrow + timedelta(days=1)
        self.assertEqual(self.client.post(change, {"date": moved_date}).status_code, 302)
        self.client.force_login(self.parent)
        feedback = reverse("exercise_feedback", args=[case.pk, first.pk])
        self.client.post(feedback, {"scheduled_for": self.today, "status": "done"})
        first.refresh_from_db()
        self.assertEqual((first.date, first.status), (moved_date, "planned"))
        self.client.post(feedback, {"scheduled_for": moved_date, "status": "skipped", "parent_note": "Были в дороге."})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.date, second.status), ("skipped", tomorrow, "planned"))

    def test_parent_cannot_read_or_change_another_family_or_another_childs_entry(self):
        case = self.claim()
        self.assign(case)
        day = ExerciseDay.objects.get()
        sibling = ChildProfile.objects.create(parent=self.parent, child_name="Сестра", birth_date=self.profile.birth_date)
        other_case = CareCase.objects.create(profile=sibling, specialist=self.specialist)
        calendar = reverse("parent_calendar", args=[case.pk])
        feedback = reverse("exercise_feedback", args=[case.pk, day.pk])
        self.client.force_login(self.other_parent)
        self.assertEqual(self.client.get(calendar).status_code, 404)
        self.assertEqual(self.client.post(feedback, {"status": "done"}).status_code, 404)
        self.client.force_login(self.parent)
        self.assertEqual(self.client.post(reverse("exercise_feedback", args=[other_case.pk, day.pk]),
                                          {"status": "skipped"}).status_code, 404)
        self.assertNotContains(self.client.get(reverse("parent_calendar", args=[other_case.pk])), day.assignment.title)
        self.client.logout()
        self.assertEqual(self.client.get(calendar).status_code, 302)
        day.refresh_from_db()
        self.assertEqual(day.status, "planned")

    def test_invalid_assignments_write_nothing_and_show_the_problem(self):
        case = self.claim()
        for options, message in (
            ({"weekdays": ["1"]}, "Укажите, когда закончить повторения"),
            ({"until": self.today.isoformat()}, "Выберите хотя бы один день недели"),
            ({"until": self.today.isoformat(), "weekdays": [str((self.today.weekday()+1) % 7)]}, "таких дней недели нет"),
            ({"first_date": (self.today-timedelta(days=1)).isoformat()}, "Выберите сегодня"),
        ):
            self.assertContains(self.assign(case, **options), message)
        self.assertFalse(ExerciseAssignment.objects.exists())

    def test_guests_remain_separate_and_do_not_get_an_inaccessible_assignment(self):
        guest_data = dict(user=None, child_profile=None, guest_child_profile_data={"child_name": "Гость"})
        first, second = self.result(**guest_data), self.result(**guest_data)
        case = self.claim(first)
        self.assertEqual(case.intake_session, first)
        self.assertContains(self.client.get(reverse("specialist_screenings")), reverse("care_claim", args=[second.pk]))
        self.assertContains(self.client.get(reverse("care_detail", args=[case.pk])), "без личного кабинета")
        self.assertEqual(self.assign(case).status_code, 404)

    def test_legacy_child_gets_one_case_and_a_calendar_in_its_parents_dashboard(self):
        child = Child.objects.create(parent=self.parent, first_name="Аня")
        first = self.result(child=child, child_profile=None)
        second = self.result(child=child, child_profile=None)
        case = self.claim(first)
        self.assertEqual(case.legacy_child, child)
        self.assertNotContains(self.client.get(reverse("specialist_screenings")), reverse("care_claim", args=[second.pk]))
        self.assign(case)
        self.client.force_login(self.parent)
        calendar = reverse("parent_calendar", args=[case.pk])
        self.assertContains(self.client.get(reverse("parent_dashboard")), calendar)
        self.assertContains(self.client.get(calendar), "Выбираем игрушку")
