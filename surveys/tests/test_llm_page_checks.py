"""Проверки страниц сайта, отдельно от автотестов подсчёта баллов.

Ожидание берётся из правила для родителя, а не из текущего поведения страницы.
Команда: python manage.py test surveys.tests.test_llm_page_checks --verbosity 2
"""

from datetime import date, datetime
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from children.models import ChildProfile
from surveys.models import SurveySession, SurveyType


class LlmPageCheckTests(TestCase):
    """Сценарии кабинета, доступа к результатам и прохождения опроса."""

    def setUp(self):
        self.parent = User.objects.create_user(
            "parent@example.com", "pass-12345", role=User.ROLE_PARENT
        )
        self.other = User.objects.create_user(
            "other@example.com", "pass-12345", role=User.ROLE_PARENT
        )
        self.specialist = User.objects.create_user(
            "spec@example.com", "pass-12345", role=User.ROLE_SPECIALIST
        )
        self.survey_type = SurveyType.objects.create(name="M-CHAT", slug="m-chat")
        self.profile = ChildProfile.objects.create(
            parent=self.parent,
            child_name="Секретный Малыш",
            birth_date=date(2024, 11, 10),
            gender="M",
        )

    def _finished(self, **extra):
        data = dict(
            user=self.parent,
            child_profile=self.profile,
            survey_type=self.survey_type,
            child_age_months=20,
            completed_at=timezone.now(),
            total_score=1,
            risk_level="low",
            result_text="Секретный итог семьи",
        )
        data.update(extra)
        return SurveySession.objects.create(**data)

    def test_llm01_home_opens_without_login(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)

    def test_llm02_dashboard_requires_login(self):
        response = self.client.get(reverse("parent_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_llm03_specialist_is_sent_away_from_parent_office(self):
        self.client.force_login(self.specialist)
        response = self.client.get(reverse("parent_dashboard"))
        self.assertRedirects(response, reverse("specialist_dashboard"), fetch_redirect_response=False)

    def test_llm04_parent_cannot_open_specialist_office(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("specialist_dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_llm05_parent_cannot_open_another_child_card(self):
        self.client.force_login(self.other)
        response = self.client.get(reverse("child_profile_detail", args=[self.profile.pk]))
        self.assertEqual(response.status_code, 404)

    def test_llm06_other_parent_cannot_open_finished_result(self):
        session = self._finished()
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("survey_result", kwargs={"slug": "m-chat", "session_id": session.pk})
        )
        self.assertEqual(response.status_code, 403)

    def test_llm07_owner_sees_own_finished_result(self):
        session = self._finished()
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("survey_result", kwargs={"slug": "m-chat", "session_id": session.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Секретный Малыш")

    def test_llm08_guest_link_still_opens_guest_result(self):
        session = self._finished(
            user=None,
            child_profile=None,
            guest_child_profile_data={"child_name": "Гостевой ребёнок"},
        )
        response = self.client.get(
            reverse("survey_result", kwargs={"slug": "m-chat", "session_id": session.pk})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Гостевой ребёнок")

    def test_llm09_stranger_without_login_cannot_open_parent_result(self):
        """Чужой человек без входа не должен видеть итог семьи по прямой ссылке."""
        session = self._finished()
        response = self.client.get(
            reverse("survey_result", kwargs={"slug": "m-chat", "session_id": session.pk})
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "Секретный итог семьи", status_code=403)

    def test_llm10_other_parent_cannot_open_unfinished_survey(self):
        """Черновик опроса виден только родителю этого ребёнка."""
        session = SurveySession.objects.create(
            user=self.parent,
            child_profile=self.profile,
            survey_type=self.survey_type,
            child_age_months=20,
        )
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("survey_page", args=["m-chat"]) + f"?session_id={session.pk}"
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "Секретный Малыш", status_code=403)

    def test_llm11_owner_can_continue_own_draft(self):
        session = SurveySession.objects.create(
            user=self.parent,
            child_profile=self.profile,
            survey_type=self.survey_type,
            child_age_months=20,
        )
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("survey_page", args=["m-chat"]) + f"?session_id={session.pk}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Секретный Малыш")

    def test_llm12_unfinished_result_sends_owner_back_to_questions(self):
        session = SurveySession.objects.create(
            user=self.parent,
            child_profile=self.profile,
            survey_type=self.survey_type,
            child_age_months=20,
        )
        self.client.force_login(self.parent)
        response = self.client.get(
            reverse("survey_result", kwargs={"slug": "m-chat", "session_id": session.pk})
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"session_id={session.pk}", response.url)

    def test_llm13_survey_start_needs_a_child(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("survey_start", args=["m-chat"]))
        self.assertRedirects(response, reverse("parent_dashboard"), fetch_redirect_response=False)

    def test_llm14_too_young_child_has_no_mchat_button(self):
        young = ChildProfile.objects.create(
            parent=self.parent,
            child_name="Младший",
            birth_date=date(2025, 9, 10),
            gender="F",
        )
        frozen = timezone.make_aware(datetime(2026, 7, 10, 12, 0, 0))
        self.client.force_login(self.parent)
        with patch("children.models.timezone.now", return_value=frozen):
            dashboard = self.client.get(reverse("parent_dashboard"))
            start = self.client.get(
                reverse("survey_start", args=["m-chat"]) + f"?child_profile={young.pk}"
            )
        young_link = reverse("survey_start", args=["m-chat"]) + f"?child_profile={young.pk}"
        self.assertNotContains(dashboard, young_link)
        self.assertEqual(start.status_code, 302)

    def test_llm15_child_in_range_can_start_mchat(self):
        frozen = timezone.make_aware(datetime(2026, 7, 10, 12, 0, 0))
        self.client.force_login(self.parent)
        with patch("children.models.timezone.now", return_value=frozen):
            dashboard = self.client.get(reverse("parent_dashboard"))
            start = self.client.get(
                reverse("survey_start", args=["m-chat"]) + f"?child_profile={self.profile.pk}"
            )
        self.assertContains(dashboard, "Пройти тест M-CHAT")
        self.assertEqual(start.status_code, 200)
        self.assertContains(start, "Скрининговый тест M-CHAT")

    def test_llm16_guest_sees_mchat_instruction(self):
        response = self.client.get(reverse("survey_start", args=["m-chat"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Скрининговый тест M-CHAT")
