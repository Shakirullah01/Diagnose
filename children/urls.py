from django.urls import path

from surveys.care_views import exercise_feedback, parent_calendar
from .views import child_profile_create, child_profile_detail, child_profile_edit, parent_dashboard

urlpatterns = [
    path("", parent_dashboard, name="parent_dashboard"),
    path("dashboard/", parent_dashboard, name="parent_dashboard_page"),
    path("calendar/<int:pk>/", parent_calendar, name="parent_calendar"),
    path("calendar/<int:pk>/day/<int:day_id>/", exercise_feedback, name="exercise_feedback"),
    path("create/", child_profile_create, name="child_profile_create"),
    path("<int:pk>/", child_profile_detail, name="child_profile_detail"),
    path("<int:pk>/edit/", child_profile_edit, name="child_profile_edit"),
]
