"""Admin views for videos, beyond what Wagtail's generic views give."""

import logging

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView, View
from wagtail.admin import messages
from wagtail.admin.views import generic
from wagtail.admin.views.generic import chooser as chooser_views
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.admin.views.generic.permissions import PermissionCheckedMixin

from . import client, services
from .columns import CaptionsColumn, PreviewColumn, StatusColumn, status_class
from .conf import caption_language_name, get_setting
from .models import VideoStatus, get_video_model
from .widgets import chooser_preview

logger = logging.getLogger(__name__)

MUX_ERRORS = (client.ApiException, ImproperlyConfigured)


def describe_error(error):
    """A sentence for the editor; the detail goes to the log."""
    if isinstance(error, ImproperlyConfigured):
        return str(error)
    status = getattr(error, "status", None)
    if status in (401, 403):
        return _("Mux refused the access token (MUX_TOKEN_ID and MUX_TOKEN_SECRET).")
    return _("Mux could not be reached or returned an error. Try again shortly.")


def cors_origin(request):
    """The origin Mux should accept this video's file from."""
    return get_setting("MUX_UPLOAD_CORS_ORIGIN") or (
        f"{request.scheme}://{request.get_host()}"
    )


def video_state(video):
    """Changes whenever the edit screen would show something different."""
    return "|".join(
        [
            video.status,
            video.caption_status,
            "words" if video.transcript else "",
            video.playback_id,
        ]
    )


def is_unsettled(video):
    """True while Mux is still working on the video or its captions."""
    return video.is_unsettled


def status_payload(video, edit_url):
    return {
        "state": video_state(video),
        # For a chosen video on a page form, which follows it until it is ready.
        "preview": chooser_preview(video),
        "status": video.status,
        "status_display": video.get_status_display(),
        "error": video.error_message,
        "ready": video.is_ready,
        "thumbnail_url": video.get_thumbnail_url(width=640) if video.is_playable else "",
        "edit_url": edit_url,
    }


class CreateView(generic.CreateView):
    """Describe a video and choose its file, on one page.

    The page's script posts the form when a file is chosen, and is told
    where at Mux to send the file. Submitted the ordinary way, the form
    makes a video with no file, to be uploaded later.
    """

    page_title = gettext_lazy("Add a video")
    submit_button_label = gettext_lazy("Save without a file")
    submit_button_active_label = gettext_lazy("Saving…")
    success_message = None
    upload_url_name = None
    status_url_name = None

    @property
    def is_upload_request(self):
        return self.request.headers.get("X-Mux-Upload") == "1"

    def save_instance(self):
        self.form.instance.uploaded_by_user = self.request.user
        return super().save_instance()

    def get_success_url(self):
        return self.get_edit_url()

    def get_edit_url(self):
        return reverse(self.edit_url_name, args=[self.object.pk])

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.is_upload_request:
            return response
        video = self.object
        urls = {
            "edit_url": self.get_edit_url(),
            "status_url": reverse(self.status_url_name, args=[video.pk]),
        }
        try:
            upload_url = services.start_upload(video, cors_origin(self.request))
        except MUX_ERRORS as e:
            logger.exception("Could not start a Mux upload")
            return JsonResponse(
                {
                    "error": _(
                        "The video was added, but its upload could not be "
                        "started. %(reason)s Open the video to try again."
                    )
                    % {"reason": describe_error(e)},
                    **urls,
                },
                status=502,
            )
        return JsonResponse({"upload_url": upload_url, "id": video.pk, **urls})

    def form_invalid(self, form):
        if self.is_upload_request:
            errors = {
                str(form.fields[name].label if name in form.fields else name): messages
                for name, messages in form.errors.items()
            }
            return JsonResponse({"errors": errors}, status=400)
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["uploader_script_url"] = get_setting("MUX_UPLOADER_SCRIPT_URL")
        return context


class ChooserUploadMixin:
    """Turns the chooser's "create" tab into an upload tab."""

    creation_form_template_name = "wagtail_mux/admin/chooser_upload.html"
    add_url_name = "mux_videos:add"

    def get_creation_form_kwargs(self):
        kwargs = super().get_creation_form_kwargs()
        kwargs["for_user"] = self.request.user
        return kwargs

    def get_creation_form_context_data(self, form):
        context = super().get_creation_form_context_data(form)
        context["add_url"] = reverse(self.add_url_name)
        context["uploader_script_url"] = get_setting("MUX_UPLOADER_SCRIPT_URL")
        return context


class ChosenPreviewMixin:
    """Sends the chooser widget what it shows beside a chosen video's title."""

    def get_chosen_response_data(self, item):
        data = super().get_chosen_response_data(item)
        data["preview"] = chooser_preview(item)
        return data


class ChooserCreateView(ChooserUploadMixin, ChosenPreviewMixin, chooser_views.CreateView):
    """Answers the Upload tab's form.

    The tab's upload box has usually created the video already, through the
    add view, and names it in ``uploaded_video``: that video is the choice.
    Submitted without a file, the form makes a video to upload to later.
    """

    def post(self, request):
        uploaded = request.POST.get("uploaded_video")
        if uploaded:
            video = get_object_or_404(self.model_class, pk=uploaded)
            return self.get_chosen_response(video)
        return super().post(request)

    def save_form(self, form):
        form.instance.uploaded_by_user = self.request.user
        return super().save_form(form)


class ChosenView(ChosenPreviewMixin, chooser_views.ChosenView):
    pass


class ChosenMultipleView(ChosenPreviewMixin, chooser_views.ChosenMultipleView):
    pass


class IndexView(generic.IndexView):
    @cached_property
    def columns(self):
        return [
            PreviewColumn("preview", label=_("Preview")),
            self._get_title_column("title"),
            StatusColumn("status", label=_("Status"), sort_key="status"),
            CaptionsColumn("captions", label=_("Captions")),
            self._get_custom_column("playback_policy"),
            self._get_custom_column("created_at"),
        ]


class PlaybackChangeError(Exception):
    """Abort Wagtail's save transaction if Mux cannot apply the policy."""


class EditView(generic.EditView):
    upload_url_name = None
    refresh_url_name = None
    status_url_name = None

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except PlaybackChangeError as e:
            # Wagtail wraps save_instance in a transaction. A failed policy
            # change must roll back before we display the form for a retry.
            form.instance.refresh_from_db()
            self.produced_error_code = "playback_change_failed"
            self.produced_error_message = _(
                "Playback could not be changed. %(reason)s"
            ) % {"reason": str(e)}
            field = "playback_policy" if "playback_policy" in form.fields else None
            form.add_error(field, self.produced_error_message)
            return self.form_invalid(form)

    def save_instance(self):
        # Compare with what is stored, rather than trusting the form's idea of
        # what changed: this decides whether playback IDs are altered at Mux.
        stored = (
            get_video_model()
            ._default_manager.filter(pk=self.form.instance.pk)
            .values("playback_policy", "title", "thumbnail_time", "caption_language")
            .first()
        ) or {}
        video = super().save_instance()
        policy_changed = video.playback_policy != stored.get("playback_policy")
        needs_repair = (video.is_ready and not video.playback_id) or (
            video.is_signed and video.public_playback_id
        )
        if (video.asset_id or video.upload_id) and (
            policy_changed or (needs_repair and "playback_policy" in self.form.fields)
        ):
            try:
                services.set_playback_policy(video)
            except MUX_ERRORS as e:
                logger.exception("Could not change Mux playback")
                raise PlaybackChangeError(describe_error(e)) from e
        if video.caption_language != stored.get("caption_language"):
            # Before the file is uploaded this only resets what is stored
            # here; the upload itself then asks for the captions.
            self.tell_mux(
                self.change_captions,
                video,
                _("The captions setting was saved here but not changed at Mux."),
            )
        if not video.asset_id:
            return video
        if video.title != stored.get("title"):
            self.tell_mux(
                services.push_title,
                video,
                _("The new title was saved here but not sent to Mux."),
            )
        if video.thumbnail_time != stored.get("thumbnail_time"):
            self.tell_mux(
                services.push_thumbnail_time,
                video,
                _("The poster time was saved here but Mux did not accept it."),
            )
        return video

    def change_captions(self, video):
        if services.set_captions(video):
            messages.success(
                self.request,
                _(
                    "Mux is writing the captions, which takes about a tenth of the "
                    "video's length. The transcript appears here when they are done."
                ),
            )

    def tell_mux(self, action, video, failure):
        try:
            action(video)
        except MUX_ERRORS as e:
            logger.exception("%s", failure)
            messages.error(self.request, f"{failure} {describe_error(e)}")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        video = self.object
        context["video"] = video
        context["upload_url"] = reverse(self.upload_url_name, args=[video.pk])
        context["refresh_url"] = reverse(self.refresh_url_name, args=[video.pk])
        context["status_url"] = reverse(self.status_url_name, args=[video.pk])
        context["status_class"] = status_class(video)
        context["state"] = video_state(video)
        context["watch"] = is_unsettled(video)
        context["upload_started"] = (
            video.status == VideoStatus.WAITING
            and bool(video.upload_id)
            and bool(video.source_filename)
        )
        context["player_script_url"] = get_setting("MUX_PLAYER_SCRIPT_URL")
        context["caption_language_name"] = caption_language_name(
            video.caption_language
        )
        return context


class DeleteView(generic.DeleteView):
    @property
    def deletes_asset(self):
        return bool(get_setting("MUX_DELETE_ASSET_ON_DELETE") and self.object.asset_id)

    @property
    def confirmation_message(self):
        if self.deletes_asset:
            return _(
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
                    self.request,
                    _("The video was not deleted. %(reason)s")
                    % {"reason": describe_error(e)},
                )
                return redirect(self.get_success_url())
        return super().form_valid(form)


class VideoActionMixin(PermissionCheckedMixin):
    """Shared by the views below, which act on one existing video."""

    model = None  # Supplied by the viewset: the video model in use.
    any_permission_required = ["add", "change"]
    index_url_name = None
    edit_url_name = None

    def get_video(self):
        return get_object_or_404(self.model, pk=self.kwargs["pk"])

    def get_edit_url(self, video):
        return reverse(self.edit_url_name, args=[video.pk])


class UploadView(VideoActionMixin, WagtailAdminTemplateMixin, TemplateView):
    """Step two of an upload: send the file straight from the browser to Mux."""

    template_name = "wagtail_mux/admin/upload.html"
    page_title = gettext_lazy("Upload")
    header_icon = "upload"
    status_url_name = None

    def get(self, request, *args, **kwargs):
        self.video = self.get_video()
        self.upload_url = None
        self.error = None
        try:
            self.upload_url = services.start_upload(self.video, cors_origin(request))
        except MUX_ERRORS as e:
            logger.exception("Could not start a Mux upload")
            self.error = describe_error(e)
        if self.upload_url is None and self.error is None:
            messages.success(request, _("This video already has a file."))
            return redirect(self.get_edit_url(self.video))
        return super().get(request, *args, **kwargs)

    def get_page_subtitle(self):
        return self.video.title

    def get_breadcrumbs_items(self):
        return self.breadcrumbs_items + [
            {"url": reverse(self.index_url_name), "label": _("Videos")},
            {"url": self.get_edit_url(self.video), "label": self.video.title},
            {"url": "", "label": _("Upload")},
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
        filename = request.POST.get("filename", "").strip()
        if filename and not video.source_filename:
            video.source_filename = filename[:255]
            video.save(update_fields=["source_filename", "updated_at"])
        if is_unsettled(video) or not video.is_ready:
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
            messages.success(
                request,
                _("Checked with Mux: %(status)s.")
                % {"status": video.get_status_display()},
            )
        return redirect(self.get_edit_url(video))
