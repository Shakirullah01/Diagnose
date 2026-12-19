from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from surveys.models import SurveySession, SurveyType
from surveys.parent_llm_summary import build_user_prompt, get_or_create_parent_llm_summary

User = get_user_model()


class BuildUserPromptTests(SimpleTestCase):
    def test_includes_domain_statuses(self):
        text = build_user_prompt(
            survey_slug="kdi",
            age_months=18.0,
            parent_result_status="delayed",
            final_conclusion="Есть отставание",
            result_rows=[
                {
                    "label": "Двигательное развитие",
                    "score": 10,
                    "normal_display": 20,
                    "status": "зона риска",
                }
            ],
        )
        self.assertIn("KID", text)
        self.assertIn("зона риска", text)
        self.assertIn("Двигательное развитие", text)


@override_settings(
    GIGACHAT_ENABLED=True,
    GIGACHAT_CREDENTIALS="dummy",
    GIGACHAT_SCOPE="GIGACHAT_API_PERS",
    GIGACHAT_MODEL="GigaChat",
    GIGACHAT_VERIFY_SSL=False,
)
class ParentLlmSummaryTests(TestCase):
    def setUp(self):
        self.parent = User.objects.create_user(
            email="llm-parent@example.com",
            password="testpass123",
            role=User.ROLE_PARENT,
        )
        self.kdi, _ = SurveyType.objects.get_or_create(slug="kdi", defaults={"name": "KID"})

    def _session(self):
        return SurveySession.objects.create(
            user=self.parent,
            survey_type=self.kdi,
            child_age_months=18.0,
            completed_at=timezone.now(),
            result_text="Норма",
            per_category_status={"COG": "норма"},
            per_category_scores={"COG": 30},
        )

    @patch("surveys.parent_llm_summary.chat_completion", return_value="Краткий текст для родителей.")
    def test_generates_and_caches_summary(self, mock_chat):
        session = self._session()
        context = {
            "development_result": True,
            "parent_result_status": "normal",
            "final_conclusion_text": "Норма",
            "result_rows": [
                {
                    "label": "Когнитивная сфера",
                    "score": 30,
                    "normal_display": 25,
                    "status": "норма",
                }
            ],
        }
        text = get_or_create_parent_llm_summary(session, context)
        self.assertEqual(text, "Краткий текст для родителей.")
        session.refresh_from_db()
        self.assertEqual(session.parent_llm_summary, text)
        self.assertEqual(mock_chat.call_count, 1)

        again = get_or_create_parent_llm_summary(session, context)
        self.assertEqual(again, text)
        self.assertEqual(mock_chat.call_count, 1)

    @override_settings(GIGACHAT_ENABLED=False)
    def test_disabled_returns_none(self):
        session = self._session()
        self.assertIsNone(
            get_or_create_parent_llm_summary(
                session,
                {
                    "development_result": True,
                    "parent_result_status": "normal",
                    "final_conclusion_text": "Норма",
                    "result_rows": [],
                },
            )
        )
