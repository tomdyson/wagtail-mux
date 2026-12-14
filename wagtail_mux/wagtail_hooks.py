from django.templatetags.static import static
from django.utils.html import format_html
from wagtail import hooks

from .viewsets import mux_video_chooser_viewset, mux_video_viewset


@hooks.register("register_admin_viewset")
def register_mux_viewsets():
    return [mux_video_viewset, mux_video_chooser_viewset]


@hooks.register("insert_global_admin_css")
def admin_css():
    # Everywhere in the admin, because the chooser opens on any page editor.
    return format_html(
        '<link rel="stylesheet" href="{}">', static("wagtail_mux/css/admin.css")
    )
