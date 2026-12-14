from django.templatetags.static import static
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import ngettext
from wagtail import hooks

from .models import get_video_model
from .viewsets import mux_video_chooser_viewset, mux_video_viewset


@hooks.register("register_admin_viewset")
def register_mux_viewsets():
    return [mux_video_viewset, mux_video_chooser_viewset]


@hooks.register("describe_collection_contents")
def describe_collection_videos(collection):
    count = get_video_model()._default_manager.filter(collection=collection).count()
    if count:
        return {
            "count": count,
            "count_text": ngettext("%(count)s video", "%(count)s videos", count)
            % {"count": count},
            "url": reverse("mux_videos:index", query={"collection": collection.pk}),
        }


@hooks.register("insert_global_admin_css")
def admin_css():
    # Everywhere in the admin, because the chooser opens on any page editor.
    return format_html(
        '<link rel="stylesheet" href="{}">', static("wagtail_mux/css/admin.css")
    )
