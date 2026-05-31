"""Tests for PDF report display helpers (no scoring/submission changes)."""

from django.test import SimpleTestCase

from surveys.mchat_scoring import CRITICAL_QUESTION_NUMBERS
from surveys.pdf_reports import (
    KID_CATEGORY_LABELS_PDF,
    RCDI_CATEGORY_LABELS_PDF,
    pdf_category_label,
    pdf_ejs_routine_display,
)


class PdfCategoryLabelTests(SimpleTestCase):
    def test_kid_labels(self):
        self.assertEqual(pdf_category_label("kdi", "F"), "Сводный показатель")
        self.assertEqual(pdf_category_label("kdi", "COG"), "Когнитивное развитие")
        self.assertEqual(pdf_category_label("kdi", "MOT"), "Двигательное развитие")

    def test_rcdi_labels(self):
        self.assertEqual(pdf_category_label("rcdi", "GR"), "Крупная моторика")
        self.assertEqual(pdf_category_label("rcdi", "LA"), "Понимание речи")

    def test_unknown_code_fallback(self):
        self.assertEqual(pdf_category_label("kdi", "XYZ"), "XYZ")

    def test_all_required_kid_codes_mapped(self):
        for code in ("F", "COG", "MOT", "LAN", "SEL", "SOC"):
            self.assertIn(code, KID_CATEGORY_LABELS_PDF)

    def test_all_required_rcdi_codes_mapped(self):
        for code in ("SO", "SE", "GR", "FI", "EX", "LA"):
            self.assertIn(code, RCDI_CATEGORY_LABELS_PDF)


class PdfEjsRoutineDisplayTests(SimpleTestCase):
    def test_full_name_unchanged(self):
        full = "КАК РЕБЕНОК ПРОСЫПАЕТСЯ"
        self.assertEqual(pdf_ejs_routine_display(full), full)

    def test_truncated_prefix_resolved(self):
        resolved = pdf_ejs_routine_display("КАК РЕБЕНО")
        self.assertTrue(resolved.startswith("КАК РЕБЕНО"))
        self.assertGreater(len(resolved), len("КАК РЕБЕНО"))


class MchatCriticalQuestionsTests(SimpleTestCase):
    def test_critical_list_unchanged(self):
        self.assertEqual(CRITICAL_QUESTION_NUMBERS, {2, 5, 12})
