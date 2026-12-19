"""Coverage for KID, RCDI, ЕЖС and M-CHAT."""

from __future__ import annotations

from datetime import date, datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from children.models import ChildProfile
from surveys.age_utils import (
    calculate_age_months_float,
    format_age_months,
    format_ezhs_skill_age_label,
    format_months_from_to,
    format_months_span,
    gender_for_display,
    months_noun,
)
from surveys.constants import (
    KID_CATEGORY_CODES,
    KID_CATEGORY_LABELS,
    RCDI_CATEGORY_CODES,
    RCDI_CATEGORY_LABELS,
    STATUS_BORDERLINE,
    STATUS_NORMAL,
    STATUS_RISK,
)
from surveys.ejs_result import (
    STATUS_ATTENTION,
    STATUS_CALM,
    STATUS_MIXED,
    _status_for_routine,
    build_ejs_result,
)
from surveys.ejs_text import is_ezhs_legacy_change_question, is_ezhs_satisfaction_question
from surveys.mchat_scoring import (
    CRITICAL_QUESTION_NUMBERS,
    RISK_HIGH,
    RISK_LOW,
    RISK_MEDIUM,
    RISK_RESULT_MESSAGES,
    build_mchat_result,
    fail_for_answer,
    infer_answer_from_score,
    normalize_yes_no,
    risk_level_from_total,
    score_for_answer,
)
from surveys.pdf_reports import (
    KID_CATEGORY_LABELS_PDF,
    RCDI_CATEGORY_LABELS_PDF,
    pdf_category_label,
    pdf_ejs_routine_display,
)
from surveys.rcdi_scoring import normalize_child_sex
from surveys.reminders import _result_excerpt, add_calendar_months
from surveys.result_messages import get_parent_explanation_block, resolve_parent_result_status
from surveys.scoring_utils import (
    final_conclusion_from_statuses,
    pick_closest_by_age,
    status_from_thresholds,
)
from surveys.views import _survey_age_allowed


def _bind(cls, name, fn):
    fn.__name__ = name
    setattr(cls, name, fn)


class _Opt:
    def __init__(self, value="", text=""):
        self.value = value
        self.text = text


class _Question:
    def __init__(self, text, category, order=1, qid=1, age_min=None, age_max=None):
        self.text = text
        self.category = category
        self.order = order
        self.id = qid
        self.age_min_months = age_min
        self.age_max_months = age_max


class _Answer:
    def __init__(self, question, option):
        self.question = question
        self.selected_option = option
        self.question_id = question.id


def _skill(category, value, order, qid, text="Ребёнок делает это сам"):
    return _Answer(_Question(text, category, order=order, qid=qid, age_min=order), _Opt(value, value))


def _frozen(year, month, day):
    return patch(
        "children.models.timezone.now",
        return_value=datetime(year, month, day, 12, 0, tzinfo=dt_timezone.utc),
    )


class AgeWordingTests(SimpleTestCase):
    """Russian month names and the labels shown next to a child's age."""


_NOUNS = {
    0: "месяцев",
    1: "месяц",
    2: "месяца",
    3: "месяца",
    4: "месяца",
    5: "месяцев",
    6: "месяцев",
    9: "месяцев",
    10: "месяцев",
    11: "месяцев",
    12: "месяцев",
    13: "месяцев",
    14: "месяцев",
    15: "месяцев",
    20: "месяцев",
    21: "месяц",
    22: "месяца",
    23: "месяца",
    24: "месяца",
    25: "месяцев",
    30: "месяцев",
    100: "месяцев",
    101: "месяц",
    102: "месяца",
    104: "месяца",
    105: "месяцев",
    111: "месяцев",
    112: "месяцев",
    121: "месяц",
    122: "месяца",
}


def _noun_test(number, word):
    def test(self):
        self.assertEqual(months_noun(number), word)

    return test


for _n, _word in _NOUNS.items():
    _bind(AgeWordingTests, f"test_months_noun_{_n}", _noun_test(_n, _word))


def _format_age_test(value, expected):
    def test(self):
        self.assertEqual(format_age_months(value), expected)

    return test


for _idx, (_value, _expected) in enumerate(
    (
        (None, "—"),
        ("", "—"),
        ("abc", "—"),
        (0, "0 месяцев"),
        (1, "1 месяц"),
        (2, "2 месяца"),
        (12, "12 месяцев"),
        (21.9, "21 месяц"),
        (22.2, "22 месяца"),
    )
):
    _bind(AgeWordingTests, f"test_format_age_{_idx}", _format_age_test(_value, _expected))


class AgeRangeTests(SimpleTestCase):
    def test_kid_window_phrase(self):
        self.assertEqual(format_months_from_to(2, 16), "от 2 до 16 месяцев")

    def test_rcdi_window_phrase(self):
        self.assertEqual(format_months_from_to(14, 42), "от 14 до 42 месяца")

    def test_mchat_window_phrase(self):
        self.assertEqual(format_months_from_to(16, 30), "от 16 до 30 месяцев")

    def test_single_month_phrase(self):
        self.assertEqual(format_months_from_to(1, 1), "от 1 до 1 месяц")

    def test_kid_span(self):
        self.assertEqual(format_months_span(2, 16), "2–16 месяцев")

    def test_mchat_span(self):
        self.assertEqual(format_months_span(16, 30), "16–30 месяцев")


class AgeMathTests(SimpleTestCase):
    def test_same_day_is_zero(self):
        self.assertEqual(
            calculate_age_months_float(date(2026, 1, 1), today=date(2026, 1, 1)),
            0.0,
        )

    def test_future_birth_is_zero(self):
        self.assertEqual(
            calculate_age_months_float(date(2026, 6, 1), today=date(2026, 1, 1)),
            0.0,
        )

    def test_thirty_days(self):
        self.assertEqual(
            calculate_age_months_float(date(2026, 1, 1), today=date(2026, 1, 31)),
            round(30 / (365.25 / 12), 2),
        )

    def test_one_calendar_year_of_days(self):
        self.assertEqual(
            calculate_age_months_float(date(2025, 3, 1), today=date(2026, 3, 1)),
            round(365 / (365.25 / 12), 2),
        )

    def test_matches_day_count(self):
        birth = date(2024, 5, 17)
        today = date(2026, 10, 18)
        days = (today - birth).days
        self.assertEqual(
            calculate_age_months_float(birth, today=today),
            round(days / (365.25 / 12), 2),
        )


class EzhsAgeLabelTests(SimpleTestCase):
    def test_closed_range(self):
        self.assertEqual(
            format_ezhs_skill_age_label(6, 9),
            "Возраст появления навыка: 6–9 месяцев",
        )

    def test_open_until_next_skill(self):
        self.assertEqual(
            format_ezhs_skill_age_label(6, None, 10),
            "Возраст появления навыка: 6–9 месяцев",
        )

    def test_open_from_age(self):
        self.assertEqual(
            format_ezhs_skill_age_label(18, None, None),
            "Возраст появления навыка: от 18 месяцев",
        )

    def test_until_age(self):
        self.assertEqual(
            format_ezhs_skill_age_label(None, 4),
            "Возраст появления навыка: до 4 месяца",
        )

    def test_one_month_upper(self):
        self.assertEqual(
            format_ezhs_skill_age_label(None, 1),
            "Возраст появления навыка: до 1 месяц",
        )

    def test_missing_bounds(self):
        self.assertEqual(format_ezhs_skill_age_label(None, None), "")

    def test_next_age_not_above_current(self):
        self.assertEqual(
            format_ezhs_skill_age_label(8, None, 8),
            "Возраст появления навыка: от 8 месяцев",
        )


class GenderDisplayTests(SimpleTestCase):
    """Labels that the profile and PDF already print correctly."""


_GENDERS = {
    "male": "Мужской",
    "m": "Мужской",
    "м": "Мужской",
    "мужской": "Мужской",
    "boy": "Мужской",
    "female": "Женский",
    "f": "Женский",
    "ж": "Женский",
    "женский": "Женский",
    "girl": "Женский",
    "девочка": "Женский",
    "": "—",
}


def _gender_test(raw, expected):
    def test(self):
        self.assertEqual(gender_for_display(raw), expected)

    return test


for _raw, _expected in _GENDERS.items():
    _suffix = "blank" if _raw == "" else _raw
    _bind(GenderDisplayTests, f"test_gender_{_suffix}", _gender_test(_raw, _expected))


class MchatAnswerTests(SimpleTestCase):
    def test_critical_items_are_the_reversed_ones(self):
        self.assertEqual(CRITICAL_QUESTION_NUMBERS, {2, 5, 12})


_YES = ("да", " yes ", "Y", "1", "true", "ДА")
_NO = ("нет", " no ", "N", "0", "false", "НЕТ")


def _yes_test(raw):
    def test(self):
        self.assertEqual(normalize_yes_no(raw), "yes")

    return test


def _no_test(raw):
    def test(self):
        self.assertEqual(normalize_yes_no(raw), "no")

    return test


for _i, _raw in enumerate(_YES):
    _bind(MchatAnswerTests, f"test_yes_variant_{_i}", _yes_test(_raw))
for _i, _raw in enumerate(_NO):
    _bind(MchatAnswerTests, f"test_no_variant_{_i}", _no_test(_raw))


def _blank_test(raw):
    def test(self):
        self.assertEqual(normalize_yes_no(raw), "")

    return test


for _i, _raw in enumerate((None, "", "   ", "иногда", "maybe")):
    _bind(MchatAnswerTests, f"test_unrecognized_{_i}", _blank_test(_raw))


def _question_rule_test(order):
    def test(self):
        reversed_item = order in CRITICAL_QUESTION_NUMBERS
        self.assertEqual(fail_for_answer(order, "да"), reversed_item)
        self.assertEqual(fail_for_answer(order, "нет"), not reversed_item)
        self.assertEqual(score_for_answer(order, "да"), int(reversed_item))
        self.assertEqual(score_for_answer(order, "нет"), int(not reversed_item))

    return test


for _order in range(1, 24):
    _bind(MchatAnswerTests, f"test_question_{_order}_yes_no_rule", _question_rule_test(_order))


def _roundtrip_test(order, failed):
    def test(self):
        restored = infer_answer_from_score(order, failed)
        self.assertEqual(fail_for_answer(order, restored), bool(failed))

    return test


for _order in (1, 2, 5, 12, 18, 23):
    for _failed in (0, 1):
        _bind(
            MchatAnswerTests,
            f"test_roundtrip_q{_order}_score_{_failed}",
            _roundtrip_test(_order, _failed),
        )


class MchatRiskTests(SimpleTestCase):
    """Total-score bands used by M-CHAT: 0–2 low, 3–7 medium, 8+ high."""


def _risk_test(score, level):
    def test(self):
        self.assertEqual(risk_level_from_total(score), level)
        result = build_mchat_result(score)
        self.assertEqual(result["risk_level"], level)
        self.assertEqual(result["result_text"], RISK_RESULT_MESSAGES[level])
        self.assertTrue(result["risk_level_text"])

    return test


for _score, _level in (
    (0, RISK_LOW),
    (1, RISK_LOW),
    (2, RISK_LOW),
    (3, RISK_MEDIUM),
    (4, RISK_MEDIUM),
    (7, RISK_MEDIUM),
    (8, RISK_HIGH),
    (9, RISK_HIGH),
    (15, RISK_HIGH),
    (20, RISK_HIGH),
    (23, RISK_HIGH),
):
    _bind(MchatRiskTests, f"test_total_{_score}", _risk_test(_score, _level))


class ThresholdTests(SimpleTestCase):
    def test_at_normal_is_normal(self):
        self.assertEqual(status_from_thresholds(10, 10, 7), STATUS_NORMAL)

    def test_above_normal_is_normal(self):
        self.assertEqual(status_from_thresholds(12, 10, 7), STATUS_NORMAL)

    def test_between_warning_and_normal_is_borderline(self):
        self.assertEqual(status_from_thresholds(8, 10, 7), STATUS_BORDERLINE)

    def test_at_warning_is_borderline(self):
        self.assertEqual(status_from_thresholds(7, 10, 7), STATUS_BORDERLINE)

    def test_below_warning_is_risk(self):
        self.assertEqual(status_from_thresholds(6.9, 10, 7), STATUS_RISK)

    def test_zero_is_risk_when_warning_positive(self):
        self.assertEqual(status_from_thresholds(0, 10, 7), STATUS_RISK)


class ConclusionTests(SimpleTestCase):
    def test_all_normal(self):
        statuses = {code: STATUS_NORMAL for code in ("F", "COG", "MOT")}
        self.assertEqual(
            final_conclusion_from_statuses(statuses),
            "Развитие соответствует возрастной норме",
        )

    def test_one_borderline_is_a_partial_deviation(self):
        statuses = {"F": STATUS_NORMAL, "COG": STATUS_BORDERLINE, "MOT": STATUS_NORMAL}
        self.assertEqual(
            final_conclusion_from_statuses(statuses),
            "Обнаружены отклонения в отдельных областях развития",
        )

    def test_one_risk_area_is_a_partial_deviation(self):
        statuses = {code: STATUS_NORMAL for code in ("F", "COG", "MOT", "LAN", "SEL", "SOC")}
        statuses["LAN"] = STATUS_RISK
        self.assertEqual(
            final_conclusion_from_statuses(statuses),
            "Обнаружены отклонения в отдельных областях развития",
        )

    def test_two_risk_areas_are_a_marked_delay(self):
        statuses = {code: STATUS_NORMAL for code in ("F", "COG", "MOT", "LAN", "SEL", "SOC")}
        statuses["LAN"] = STATUS_RISK
        statuses["SOC"] = STATUS_RISK
        self.assertIn("Выраженное отставание", final_conclusion_from_statuses(statuses))

    def test_majority_risk(self):
        statuses = {"COG": STATUS_RISK, "MOT": STATUS_RISK, "LAN": STATUS_NORMAL}
        self.assertIn("Выраженное отставание", final_conclusion_from_statuses(statuses))

    def test_blank_statuses_ask_to_load_norms(self):
        self.assertIn("нормами", final_conclusion_from_statuses({}))

    def test_empty_strings_are_ignored(self):
        self.assertIn("нормами", final_conclusion_from_statuses({"COG": "", "MOT": ""}))


class ClosestNormTests(SimpleTestCase):
    def test_exact_age(self):
        rows = [SimpleNamespace(age_months=10), SimpleNamespace(age_months=12)]
        self.assertEqual(pick_closest_by_age(rows, 12).age_months, 12)

    def test_nearer_younger_band(self):
        rows = [SimpleNamespace(age_months=10), SimpleNamespace(age_months=14)]
        self.assertEqual(pick_closest_by_age(rows, 11).age_months, 10)

    def test_nearer_older_band(self):
        rows = [SimpleNamespace(age_months=10), SimpleNamespace(age_months=14)]
        self.assertEqual(pick_closest_by_age(rows, 13).age_months, 14)

    def test_empty_table(self):
        self.assertIsNone(pick_closest_by_age([], 12))


class RcdiSexTests(SimpleTestCase):
    """Spellings that already map to the male and female norm tables."""


_SEX = {
    "м": "M",
    "m": "M",
    "male": "M",
    "мальчик": "M",
    "boy": "M",
    "муж": "M",
    "мужской": "M",
    "ж": "F",
    "f": "F",
    "female": "F",
    "девочка": "F",
    "girl": "F",
    "жен": "F",
    "женский": "F",
}


def _sex_test(raw, expected):
    def test(self):
        self.assertEqual(normalize_child_sex(raw), expected)

    return test


for _raw, _expected in _SEX.items():
    _bind(RcdiSexTests, f"test_sex_{_raw}", _sex_test(_raw, _expected))


class EzhsQuestionTypeTests(SimpleTestCase):
    def test_satisfaction_long_form(self):
        self.assertTrue(is_ezhs_satisfaction_question("Насколько вы удовлетворены тем, как проходит сон"))

    def test_satisfaction_short_form(self):
        self.assertTrue(is_ezhs_satisfaction_question("Удовлетворены ли вы тем, как ребёнок ест"))

    def test_satisfaction_with_number_prefix(self):
        self.assertTrue(is_ezhs_satisfaction_question("12. Насколько вы удовлетворены купанием"))

    def test_skill_is_not_satisfaction(self):
        self.assertFalse(is_ezhs_satisfaction_question("Спокойно реагирует, когда достают из кроватки"))

    def test_legacy_change_question(self):
        self.assertTrue(is_ezhs_legacy_change_question("Хотите ли вы изменить рутину укладывания"))

    def test_legacy_change_with_number(self):
        self.assertTrue(is_ezhs_legacy_change_question("4) хотите ли вы изменить рутину еды"))

    def test_skill_is_not_legacy_change(self):
        self.assertFalse(is_ezhs_legacy_change_question("Интересуется игрушками в кроватке"))

    def test_empty_text(self):
        self.assertFalse(is_ezhs_satisfaction_question(""))
        self.assertFalse(is_ezhs_legacy_change_question(None))


class EzhsStatusTests(SimpleTestCase):
    def _counts(self, **kwargs):
        base = {"often": 0, "rare": 0, "not_yet": 0, "not_anymore": 0}
        base.update(kwargs)
        return base

    def test_regular_skills_are_calm(self):
        self.assertEqual(_status_for_routine(self._counts(often=5)), STATUS_CALM)

    def test_mostly_not_yet_needs_attention(self):
        self.assertEqual(_status_for_routine(self._counts(not_yet=5)), STATUS_ATTENTION)

    def test_outgrown_skills_are_not_a_problem(self):
        self.assertEqual(_status_for_routine(self._counts(not_anymore=4)), STATUS_CALM)

    def test_rarely_seen_skills_need_attention(self):
        self.assertEqual(_status_for_routine(self._counts(rare=10)), STATUS_ATTENTION)

    def test_mixed_often_and_rare(self):
        self.assertEqual(
            _status_for_routine(self._counts(often=4, rare=4, not_yet=1, not_anymore=1)),
            STATUS_MIXED,
        )


class EzhsResultTests(SimpleTestCase):
    def test_two_attention_routines_recommend_a_specialist(self):
        answers = []
        qid = 1
        for category in ("СОН", "ЕДА"):
            for order in range(1, 5):
                answers.append(_skill(category, "not_yet", order, qid))
                qid += 1
        result = build_ejs_result(answers)
        self.assertEqual(result["problematic_routines_count"], 2)
        self.assertIn("специалист", result["final_recommendation"])

    def test_all_often_matches_age(self):
        answers = [_skill("ИГРА", "often", order, order) for order in range(1, 5)]
        result = build_ejs_result(answers)
        self.assertEqual(result["problematic_routines_count"], 0)
        self.assertIn("соответствует возрасту", result["final_recommendation"])

    def test_routine_with_no_questions_for_this_age_is_empty(self):
        result = build_ejs_result([], routine_question_counts={"ПРОГУЛКА": 0})
        self.assertTrue(result["routines"][0]["is_empty"])
        self.assertIn("отсутствуют", result["routines"][0]["empty_text"])

    def test_satisfaction_score_is_kept(self):
        question = _Question("Насколько вы удовлетворены сном", "СОН", qid=1)
        skill = _skill("СОН", "often", 1, 2)
        result = build_ejs_result([skill, _Answer(question, _Opt("4", "4"))])
        self.assertEqual(result["routines"][0]["satisfaction_score"], 4)

    def test_parent_discussion_request_is_kept(self):
        answers = [_skill("СОН", "often", 1, 1)]
        result = build_ejs_result(answers, parent_discussion_requests={"СОН": "да"})
        self.assertIn("СОН", result["key_signals"]["parent_requests_discussion"])

    def test_discussion_no_is_not_a_request(self):
        answers = [_skill("СОН", "often", 1, 1)]
        result = build_ejs_result(answers, parent_discussion_requests={"СОН": "нет"})
        self.assertEqual(result["key_signals"]["parent_requests_discussion"], [])

    def test_skill_row_has_an_age_label(self):
        result = build_ejs_result([_skill("СОН", "often", 1, 1)])
        self.assertNotEqual(result["routines"][0]["questions"][0]["age_label"], "—")


class ParentMessageTests(SimpleTestCase):
    def test_every_area_normal_is_normal(self):
        statuses = {code: STATUS_NORMAL for code in KID_CATEGORY_CODES}
        self.assertEqual(resolve_parent_result_status(statuses), "normal")

    def test_a_risk_area_is_delayed(self):
        statuses = {code: STATUS_NORMAL for code in KID_CATEGORY_CODES}
        statuses["LAN"] = STATUS_RISK
        self.assertEqual(resolve_parent_result_status(statuses), "delayed")

    def test_kid_normal_text_does_not_say_the_child_is_behind(self):
        block = get_parent_explanation_block("kdi", "normal")
        self.assertIsNotNone(block)
        self.assertIn("KID", block["intro"])
        self.assertNotIn("отстает", " ".join(block["paragraphs"]))

    def test_rcdi_normal_text_mentions_rcdi(self):
        block = get_parent_explanation_block("rcdi", "normal")
        self.assertIn("RCDI", block["intro"])
        self.assertGreaterEqual(len(block["areas"]), 4)

    def test_kid_delay_text_recommends_early_help(self):
        block = get_parent_explanation_block("kdi", "delayed")
        self.assertIn("ранней помощи", " ".join(block["paragraphs"]))

    def test_rcdi_delay_text_recommends_kid_next(self):
        block = get_parent_explanation_block("rcdi", "delayed")
        self.assertIn("KID", " ".join(block["paragraphs"]))

    def test_mchat_has_no_kid_style_block(self):
        self.assertIsNone(get_parent_explanation_block("m-chat", "delayed"))

    def test_unknown_survey_has_no_block(self):
        self.assertIsNone(get_parent_explanation_block("other", "normal"))


class PdfLabelTests(SimpleTestCase):
    def test_every_kid_code_has_a_pdf_label(self):
        for code in KID_CATEGORY_CODES:
            self.assertIn(code, KID_CATEGORY_LABELS_PDF)
            self.assertEqual(pdf_category_label("kdi", code), KID_CATEGORY_LABELS_PDF[code])

    def test_every_rcdi_code_has_a_pdf_label(self):
        for code in RCDI_CATEGORY_CODES:
            self.assertIn(code, RCDI_CATEGORY_LABELS_PDF)
            self.assertEqual(pdf_category_label("rcdi", code), RCDI_CATEGORY_LABELS_PDF[code])

    def test_unknown_code_is_kept(self):
        self.assertEqual(pdf_category_label("kdi", "XYZ"), "XYZ")

    def test_blank_code_is_a_dash(self):
        self.assertEqual(pdf_category_label("rcdi", ""), "—")
        self.assertEqual(pdf_category_label("rcdi", None), "—")

    def test_lowercase_code_is_recognized(self):
        self.assertEqual(pdf_category_label("kdi", "cog"), "Когнитивное развитие")

    def test_exact_routine_name_is_unchanged(self):
        self.assertEqual(pdf_ejs_routine_display("ПРОГУЛКА"), "ПРОГУЛКА")

    def test_blank_routine_is_a_dash(self):
        self.assertEqual(pdf_ejs_routine_display(""), "—")
        self.assertEqual(pdf_ejs_routine_display(None), "—")


class SurveyAgeGateTests(SimpleTestCase):
    """Whole-month boundaries. Fractional ages that disagree with the cabinet are separate defect tests."""


_GATES = (
    ("kdi", 2, True),
    ("kdi", 8, True),
    ("kdi", 16, True),
    ("kdi", 1.5, False),
    ("kdi", 17, False),
    ("rcdi", 14, True),
    ("rcdi", 20, True),
    ("rcdi", 42, True),
    ("rcdi", 13, False),
    ("rcdi", 43, False),
    ("m-chat", 16, True),
    ("m-chat", 24, True),
    ("m-chat", 30, True),
    ("m-chat", 15, False),
    ("m-chat", 31, False),
    ("ezhs", 0, True),
    ("ezhs", 10, True),
    ("ezhs", 36, True),
    ("ezhs", 37, False),
)


def _gate_test(slug, age, allowed):
    def test(self):
        ok, message = _survey_age_allowed(slug, age)
        self.assertEqual(ok, allowed)
        if not allowed:
            self.assertTrue(message)

    return test


for _slug, _age, _allowed in _GATES:
    _age_label = str(_age).replace(".", "_")
    _bind(SurveyAgeGateTests, f"test_{_slug}_{_age_label}_{'in' if _allowed else 'out'}", _gate_test(_slug, _age, _allowed))


def _missing_age_test(slug):
    def test(self):
        ok, message = _survey_age_allowed(slug, None)
        self.assertFalse(ok)
        self.assertIn("возраст", message)

    return test


for _slug in ("kdi", "rcdi", "m-chat", "ezhs"):
    _bind(SurveyAgeGateTests, f"test_{_slug}_without_age", _missing_age_test(_slug))


class ReminderDateTests(SimpleTestCase):
    def test_add_zero_months(self):
        self.assertEqual(add_calendar_months(date(2026, 5, 18), 0), date(2026, 5, 18))

    def test_three_months_after_completion(self):
        self.assertEqual(add_calendar_months(date(2026, 1, 15), 3), date(2026, 4, 15))

    def test_year_wrap(self):
        self.assertEqual(add_calendar_months(date(2026, 11, 20), 3), date(2027, 2, 20))

    def test_twelve_months(self):
        self.assertEqual(add_calendar_months(date(2025, 8, 9), 12), date(2026, 8, 9))

    def test_january_31_in_leap_year(self):
        self.assertEqual(add_calendar_months(date(2024, 1, 31), 1), date(2024, 2, 29))

    def test_january_31_in_common_year(self):
        self.assertEqual(add_calendar_months(date(2025, 1, 31), 1), date(2025, 2, 28))

    def test_may_31_lands_on_june_30(self):
        self.assertEqual(add_calendar_months(date(2026, 5, 31), 1), date(2026, 6, 30))

    def test_subtract_one_month(self):
        self.assertEqual(add_calendar_months(date(2026, 3, 31), -1), date(2026, 2, 28))


class ReminderTextTests(SimpleTestCase):
    def test_short_result_is_kept(self):
        session = SimpleNamespace(result_text="  Низкий риск  ")
        self.assertEqual(_result_excerpt(session), "Низкий риск")

    def test_blank_result(self):
        self.assertEqual(_result_excerpt(SimpleNamespace(result_text=None)), "")

    def test_long_result_is_cut(self):
        session = SimpleNamespace(result_text="а" * 600)
        excerpt = _result_excerpt(session)
        self.assertLessEqual(len(excerpt), 500)
        self.assertTrue(excerpt.endswith("..."))


class CompletedMonthTests(SimpleTestCase):
    def test_age_after_the_day_of_birth_in_the_month(self):
        with _frozen(2026, 7, 20):
            profile = ChildProfile(birth_date=date(2025, 3, 10))
            self.assertEqual(profile.age_months(), 16)
