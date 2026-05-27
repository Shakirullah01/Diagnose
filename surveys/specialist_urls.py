from django.urls import path

from .views import specialist_case_detail, specialist_case_pdf, specialist_dashboard

urlpatterns = [
    path("dashboard/", specialist_dashboard, name="specialist_dashboard"),
    path("case/<int:pk>/pdf/", specialist_case_pdf, name="specialist_case_pdf"),
    path("case/<int:pk>/", specialist_case_detail, name="specialist_case_detail"),
]
