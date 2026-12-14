"""Admin views for videos, beyond what Wagtail's generic views give."""

import logging

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.generic import TemplateView, View
from wagtail.admin import messages
from wagtail.admin.views import generic
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.admin.views.generic.permissions import PermissionCheckedMixin

from . import client, services
from .conf import get_setting
from .models import MuxVideo

logger = logging.getLogger(__name__)

MUX_ERRORS = (client.ApiException, ImproperlyConfigured)


def describe_error(error):
    """A sentence for the editor; the detail goes to the log."""
    if isinstance(error, ImproperlyConfigured):
        return str(error)
    status = getattr(error, "status", None)
    if status in (401, 403):
        return "Mux refused the access token (MUX_TOKEN_ID and MUX_TOKEN_SECRET)."
    return "Mux could not be reached or returned an error. Try again shortly."


def status_payload(video, edit_url):
    return {
        "status": video.status,
        "status_display": video.get_status_display(),
        "error": video.error_message,
        "ready": video.is_ready,
        "thumbnail_url": video.get_thumbnail_url(width=640) if video.is_playable else "",
        "edit_url": edit_url,
    }


class CreateView(generic.CreateView):
    """Step one of an upload: name the video. The file comes next."""

    page_title = "Add a video"
    submit_button_label = "Continue"
    submit_button_active_label = "Saving…"
    success_message = None
    upload_url_name = None

    def get_success_url(self):
        return reverse(self.upload_url_name, args=[self.object.pk])


class EditView(generic.EditView):
    upload_url_name = None
    refresh_url_name = None

    def save_instance(self):
        # Compare with what is stored, rather than trusting the form's idea of
        # what changed: this decides whether playback IDs are altered at Mux.
        stored_policy = (
            MuxVideo.objects.filter(pk=self.form.instance.pk)
            .values_list("playback_policy", flat=True)
            .first()
        )
        video = super().save_instance()
        policy_changed = video.playback_policy != stored_policy
        if policy_changed and video.asset_id:
            try:
                services.set_playback_policy(video)
            except MUX_ERRORS as e:
                logger.exception("Could not change playback policy at Mux")
                messages.error(
                    self.request,
                    "The playback setting was saved here but not changed at Mux. "
                    + describe_error(e),
                )
        return video

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        video = self.object
        context["video"] = video
        context["upload_url"] = reverse(self.upload_url_name, args=[video.pk])
        context["refresh_url"] = reverse(self.refresh_url_name, args=[video.pk])
        context["player_script_url"] = get_setting("MUX_PLAYER_SCRIPT_URL")
        return context


class DeleteView(generic.DeleteView):
    @property
    def deletes_asset(self):
        return bool(get_setting("MUX_DELETE_ASSET_ON_DELETE") and self.object.asset_id)

    @property
    def confirmation_message(self):
        if self.deletes_asset:
            return (
                "Are you sure you want to delete this video? "
                "It will also be deleted from Mux, which cannot be undone."
            )
        return super().confirmation_message

    def form_valid(self, form):
        if self.usage and self.usage.is_protected:
            raise PermissionDenied
        if self.deletes_asset:
            try:
                client.delete_asset(self.object.asset_id)
            except client.NotFoundException:
                pass  # Already gone from Mux.
            except MUX_ERRORS as e:
                logger.exception("Could not delete asset at Mux")
                messages.error(
                    self.request, "The video was not deleted. " + describe_error(e)
                )
                return redirect(self.get_success_url())
        return super().form_valid(form)


class VideoActionMixin(PermissionCheckedMixin):
    """Shared by the views below, which act on one existing video."""

    model = MuxVideo
    any_permission_required = ["add", "change"]
    index_url_name = None
    edit_url_name = None

    def get_video(self):
        return get_object_or_404(MuxVideo, pk=self.kwargs["pk"])

    def get_edit_url(self, video):
        return reverse(self.edit_url_name, args=[video.pk])


class UploadView(VideoActionMixin, WagtailAdminTemplateMixin, TemplateView):
    """Step two of an upload: send the file straight from the browser to Mux."""

    template_name = "wagtail_mux/admin/upload.html"
    page_title = "Upload"
    header_icon = "upload"
    status_url_name = None

    def get(self, request, *args, **kwargs):
        self.video = self.get_video()
        self.upload_url = None
        self.error = None
        try:
            self.upload_url = services.start_upload(self.video, self.get_cors_origin())
        except MUX_ERRORS as e:
            logger.exception("Could not start a Mux upload")
            self.error = describe_error(e)
        if self.upload_url is None and self.error is None:
            messages.success(request, "This video already has a file.")
            return redirect(self.get_edit_url(self.video))
        return super().get(request, *args, **kwargs)

    def get_cors_origin(self):
        return get_setting("MUX_UPLOAD_CORS_ORIGIN") or (
            f"{self.request.scheme}://{self.request.get_host()}"
        )

    def get_page_subtitle(self):
        return self.video.title

    def get_breadcrumbs_items(self):
        return self.breadcrumbs_items + [
            {"url": reverse(self.index_url_name), "label": "Videos"},
            {"url": self.get_edit_url(self.video), "label": self.video.title},
            {"url": "", "label": "Upload"},
        ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "video": self.video,
                "upload_url": self.upload_url,
                "error": self.error,
                "status_url": reverse(self.status_url_name, args=[self.video.pk]),
                "edit_url": self.get_edit_url(self.video),
                "index_url": reverse(self.index_url_name),
                "uploader_script_url": get_setting("MUX_UPLOADER_SCRIPT_URL"),
            }
        )
        return context


class StatusView(VideoActionMixin, View):
    """Where a video has got to, as JSON.

    A POST asks Mux first, so the upload page can follow progress on a site
    that webhooks can't reach (a laptop, for one).
    """

    http_method_names = ["get", "post"]

    def get(self, request, *args, **kwargs):
        video = self.get_video()
        return JsonResponse(status_payload(video, self.get_edit_url(video)))

    def post(self, request, *args, **kwargs):
        video = self.get_video()
        if not video.is_ready:
            try:
                services.refresh_video(video)
            except MUX_ERRORS as e:
                logger.exception("Could not refresh a video from Mux")
                payload = status_payload(video, self.get_edit_url(video))
                payload["error"] = describe_error(e)
                return JsonResponse(payload, status=502)
        return JsonResponse(status_payload(video, self.get_edit_url(video)))


class RefreshView(VideoActionMixin, View):
    """The edit page's "Check with Mux" button."""

    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        video = self.get_video()
        try:
            services.refresh_video(video)
        except MUX_ERRORS as e:
            logger.exception("Could not refresh a video from Mux")
            messages.error(request, describe_error(e))
        else:
            messages.success(request, f"Checked with Mux: {video.get_status_display()}.")
        return redirect(self.get_edit_url(video))
