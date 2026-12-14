from django.urls import path

from .webhooks import webhook

app_name = "wagtail_mux"

urlpatterns = [
    path("webhook/", webhook, name="webhook"),
]
