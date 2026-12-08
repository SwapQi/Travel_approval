from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import resolve, reverse
from django.urls.exceptions import Resolver404

ALLOWED_URL_NAMES = {"password-change", "logout"}


class ForcePasswordChangeMiddleware:
    """首次登录（初始密码为工号）的账号必须先修改密码才能使用系统。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = getattr(request, "user", None)
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and getattr(user, "must_change_password", False)
        ):
            if not request.path.startswith(("/static/", "/media/")):
                allowed = False
                try:
                    match = resolve(request.path)
                except Resolver404:
                    match = None
                if match and match.app_name == "core" and match.url_name in ALLOWED_URL_NAMES:
                    allowed = True
                if not allowed:
                    return HttpResponseRedirect(reverse("core:password-change"))
        return self.get_response(request)
