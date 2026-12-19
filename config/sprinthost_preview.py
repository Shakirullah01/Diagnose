"""Support guest forms on Sprinthost's HTTP-only <site>.xsph.ru preview."""

from django.conf import settings


class SprinthostPreviewMiddleware:
    cookie_name = "sprinthost_preview_csrf"
    cookie_path = "/surveys/"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        site = settings.SPRINTHOST_PREVIEW_SITE
        preview = f"{site}.xsph.ru"
        origin = request.headers.get("Origin")
        if (
            request.is_secure()
            or request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"
            or not request.path_info.startswith(self.cookie_path)
            or request.get_host() not in {site, preview}
            or settings.SESSION_COOKIE_NAME in request.COOKIES
            or settings.CSRF_COOKIE_NAME in request.COOKIES
            or origin not in (None, f"http://{preview}")
        ):
            return self.get_response(request)

        # The preview proxy rewrites Host to the primary site. Restore only this
        # exact origin for guest surveys; Django still checks the form token.
        token = request.COOKIES.get(self.cookie_name)
        if token:
            request.COOKIES[settings.CSRF_COOKIE_NAME] = token
            if origin == f"http://{preview}":
                request.META["HTTP_HOST"] = preview

        response = self.get_response(request)
        cookie = response.cookies.get(settings.CSRF_COOKIE_NAME)
        if cookie:
            # Keep the real cookie Secure. A browser on the primary domain
            # rejects this additional cookie because its Domain doesn't match.
            response.set_cookie(
                self.cookie_name, cookie.value, domain=preview, path=self.cookie_path,
                httponly=True, samesite="Lax",
            )
        return response
