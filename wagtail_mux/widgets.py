"""The chooser widget: what a chosen video looks like on a form."""

from django import forms
from django.utils.functional import cached_property
from wagtail.admin.staticfiles import versioned_static
from wagtail.admin.widgets.chooser import BaseChooser, BaseChooserAdapter

from .models import VideoStatus


def chooser_preview(video):
    """What the chosen state shows beside a video's title."""
    if video.is_playable:
        note = video.duration_display
        if video.audio_only:
            note = f"Audio · {note}" if note else "Audio"
    elif video.status == VideoStatus.ERRORED:
        note = "Failed"
    elif video.status == VideoStatus.PREPARING:
        note = "Processing"
    elif video.status == VideoStatus.WAITING:
        note = "Uploading" if video.upload_id and video.source_filename else "No file yet"
    else:
        note = "Can't be played"
    return {
        "url": video.get_thumbnail_url(width=320) if video.is_playable else "",
        "note": note,
    }


class MuxVideoChooserWidget(BaseChooser):
    template_name = "wagtail_mux/admin/chooser_widget.html"
    classname = "mux-video-chooser"
    js_constructor = "MuxVideoChooser"

    def get_value_data_from_instance(self, instance):
        data = super().get_value_data_from_instance(instance)
        data["preview"] = chooser_preview(instance)
        return data

    def get_context(self, name, value_data, attrs):
        context = super().get_context(name, value_data, attrs)
        context["preview"] = value_data.get("preview", {})
        return context

    @cached_property
    def media(self):
        return forms.Media(
            js=[
                versioned_static("wagtailadmin/js/chooser-widget.js"),
                versioned_static("wagtail_mux/js/chooser.js"),
                # For the chooser's Upload tab.
                versioned_static("wagtail_mux/js/uploader.js"),
            ]
        )


class MuxVideoChooserAdapter(BaseChooserAdapter):
    js_constructor = "wagtail_mux.widgets.MuxVideoChooser"

    @cached_property
    def media(self):
        return forms.Media(
            js=[
                versioned_static("wagtailadmin/js/chooser-widget.js"),
                versioned_static("wagtailadmin/js/chooser-widget-telepath.js"),
                versioned_static("wagtail_mux/js/chooser.js"),
                versioned_static("wagtail_mux/js/uploader.js"),
            ]
        )
