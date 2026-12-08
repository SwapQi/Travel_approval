from importlib import import_module
from importlib.util import find_spec

from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="core:home", permanent=False)),
    path(settings.ADMIN_PATH, admin.site.urls),
]
for name in settings.APP_NAMES:
    module = f"apps.{name}.urls"
    if find_spec(module):
        urlpatterns.append(path(f"{name}/", include(import_module(module))))

handler403 = "apps.core.views.permission_denied"
handler404 = "apps.core.views.not_found"
handler500 = "apps.core.views.server_error"
