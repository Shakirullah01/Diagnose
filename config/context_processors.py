from django.conf import settings


def feedback_form(request):
    return {
        "feedback_form_url": getattr(
            settings,
            "FEEDBACK_FORM_URL",
            "",
        ),
    }
