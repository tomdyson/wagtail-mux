from django.conf.urls import url
from mux.views import handle_mux_webhook

urlpatterns = [url(r"^webhook$", handle_mux_webhook, name="handle_mux_webhook")]
