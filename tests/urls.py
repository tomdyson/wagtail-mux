from django.conf import settings
from django.urls import include, path
from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls

urlpatterns = [
    path("admin/", include(wagtailadmin_urls)),
    path("mux/", include("wagtail_mux.urls")),
]

if settings.TEST_API:
    from wagtail.api.v3.urls import api

    urlpatterns.append(path("api/v3-preview/", api.urls))

urlpatterns.append(path("", include(wagtail_urls)))
