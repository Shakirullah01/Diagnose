from django.contrib import admin
from django.urls import include, path

from surveys.views import home

admin.site.site_header = "Администрирование системы диагностики"
admin.site.site_title = "Панель управления"
admin.site.index_title = "Панель управления системой"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", home, name="home"),
    path("accounts/", include("accounts.urls")),
    path("parent/", include("children.urls")),
    path("child/", include("children.urls")),
    path("surveys/", include("surveys.urls")),
    path("specialist/", include("surveys.specialist_urls")),
]

