from django.urls import path

from . import care_views, queue_state
from .views import (
    specialist_case_detail,
    specialist_case_pdf,
    specialist_clusters,
    specialist_dashboard,
    specialist_screenings,
)

urlpatterns = [
    path("dashboard/", specialist_dashboard, name="specialist_dashboard"),
    path("clusters/", specialist_clusters, name="specialist_clusters"),
    path("screenings/", specialist_screenings, name="specialist_screenings"),
    path("children/", care_views.active_cases, name="care_active"),
    path("children/<int:pk>/", care_views.care_detail, name="care_detail"),
    path("exercises/<int:pk>/change/", care_views.change_day, name="care_change_day"),
    path("case/<int:pk>/claim/", care_views.claim_case, name="care_claim"),
    path("case/<int:pk>/queue/", queue_state.change_queue_state, name="specialist_queue_change"),
    path("case/<int:pk>/pdf/", specialist_case_pdf, name="specialist_case_pdf"),
    path("case/<int:pk>/", specialist_case_detail, name="specialist_case_detail"),
]
