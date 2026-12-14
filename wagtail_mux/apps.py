from django.apps import AppConfig, apps


class WagtailMuxConfig(AppConfig):
    name = "wagtail_mux"
    label = "wagtail_mux"
    verbose_name = "Mux videos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        if apps.is_installed("wagtail.api.v3"):
            from .api.v3 import register

            register()
