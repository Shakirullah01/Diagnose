"""Smoke-test PDF generation for completed survey sessions."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from surveys.models import SurveySession
from surveys.pdf_reports import FULL_REPORT_TEMPLATE, build_full_pdf_context, render_pdf


def main() -> None:
    sessions = SurveySession.objects.filter(completed_at__isnull=False).select_related("survey_type")
    by_slug: dict[str, SurveySession] = {}
    for session in sessions:
        slug = session.survey_type.slug
        if slug not in by_slug:
            by_slug[slug] = session

    print("Found slugs:", sorted(by_slug.keys()))
    for slug, session in sorted(by_slug.items()):
        context = build_full_pdf_context(session, slug)
        answer_count = len(context.get("answer_table_rows", []))
        detail_count = len(context.get("detail_rows", []))
        print(f"{slug}: session={session.id} answers={answer_count} detail={detail_count}")
        if slug == "m-chat":
            print("  mchat_all", len(context.get("mchat_all_answers", [])))
            print("  critical", len(context.get("mchat_critical_answers", [])))
            print("  risk", len(context.get("mchat_risk_answers", [])))
        if slug == "ezhs" and context.get("ezhs_result"):
            names = [r.get("name", "") for r in context["ezhs_result"].get("routines", [])[:3]]
            print("  routines sample:", names)
            cats = {row["category"] for row in context.get("answer_table_rows", [])[:5]}
            print("  answer categories sample:", list(cats))
        if slug in ("kdi", "rcdi") and context.get("answer_table_rows"):
            cats = {row["category"] for row in context["answer_table_rows"][:8]}
            print("  answer categories sample:", list(cats))
        pdf_bytes = render_pdf(FULL_REPORT_TEMPLATE, context)
        print("  PDF bytes:", len(pdf_bytes))


if __name__ == "__main__":
    main()
