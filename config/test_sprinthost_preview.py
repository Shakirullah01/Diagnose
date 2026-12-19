from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.test import Client, SimpleTestCase, override_settings
from django.urls import path


def form(request):
    return HttpResponse(get_token(request))


urlpatterns = [path("surveys/kdi/start/", form), path("accounts/login/", form)]


@override_settings(
    ROOT_URLCONF=__name__,
    MIDDLEWARE=[
        "config.sprinthost_preview.SprinthostPreviewMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
    ],
    SPRINTHOST_PREVIEW_SITE="example.org",
    ALLOWED_HOSTS=["example.org", "example.org.xsph.ru"],
    CSRF_COOKIE_SECURE=True,
    SESSION_COOKIE_SECURE=True,
)
class PreviewFormTests(SimpleTestCase):
    url = "/surveys/kdi/start/"
    host = {"HTTP_HOST": "example.org"}
    origin = "http://example.org.xsph.ru"
    preview_cookie = "sprinthost_preview_csrf"

    def test_guest_form_survives_proxy_but_still_requires_matching_csrf(self):
        response = Client(enforce_csrf_checks=True).get(self.url, **self.host)
        self.assertTrue(response.cookies["csrftoken"]["secure"])
        preview = response.cookies[self.preview_cookie]
        self.assertEqual(preview["domain"], "example.org.xsph.ru")
        self.assertEqual(preview["path"], "/surveys/")
        self.assertFalse(preview["secure"])
        client = Client(enforce_csrf_checks=True)
        client.cookies[self.preview_cookie] = preview.value
        token = response.content.decode()
        for origin, value, status in (
            (self.origin, token, 200),
            (self.origin, "", 403),
            ("http://unrelated.example", token, 403),
        ):
            with self.subTest(origin=origin, has_token=bool(value)):
                response = client.post(self.url, {"csrfmiddlewaretoken": value},
                                       HTTP_ORIGIN=origin, **self.host)
                self.assertEqual(response.status_code, status)
                client.cookies.pop("csrftoken", None)  # Browsers don't return Secure cookies on HTTP.

    def test_https_accounts_and_sessions_keep_original_cookie_policy(self):
        for url, options in (
            (self.url, {"secure": True}),
            (self.url, {"HTTP_X_FORWARDED_PROTO": "https"}),
            (self.url, {"HTTP_COOKIE": "sessionid=test"}),
            ("/accounts/login/", {}),
        ):
            with self.subTest(url=url, options=options):
                response = Client(enforce_csrf_checks=True).get(url, **self.host, **options)
                self.assertNotIn(self.preview_cookie, response.cookies)
                self.assertTrue(response.cookies["csrftoken"]["secure"])
