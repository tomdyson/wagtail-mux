"""Table columns shared by the videos listing and the chooser."""

from django.utils.translation import gettext as _
from wagtail.admin.ui.tables import Column

from .conf import caption_language_name
from .models import CaptionStatus, VideoStatus


def status_class(video):
    """The CSS class for a video's status tag."""
    if video.status == VideoStatus.READY:
        return "w-status--primary"
    return f"mux-status--{video.status}"


class PreviewColumn(Column):
    """A thumbnail with the length on it, or what the video is waiting for."""

    cell_template_name = "wagtail_mux/admin/columns/preview.html"

    def get_cell_context_data(self, instance, parent_context):
        context = super().get_cell_context_data(instance, parent_context)
        context["video"] = instance
        context["thumbnail_url"] = (
            instance.get_thumbnail_url(width=320) if instance.is_playable else ""
        )
        return context


class StatusColumn(Column):
    cell_template_name = "wagtail_mux/admin/columns/status.html"

    def get_cell_context_data(self, instance, parent_context):
        context = super().get_cell_context_data(instance, parent_context)
        context["video"] = instance
        context["status_class"] = status_class(instance)
        return context


class CaptionsColumn(Column):
    def get_value(self, instance):
        if not instance.caption_language:
            return ""
        name = caption_language_name(instance.caption_language)
        if instance.caption_status == CaptionStatus.READY:
            return name
        if instance.caption_status == CaptionStatus.ERRORED:
            return _("%(language)s (failed)") % {"language": name}
        return _("%(language)s (being written)") % {"language": name}
