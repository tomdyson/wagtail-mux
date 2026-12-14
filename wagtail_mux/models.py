import uuid
from urllib.parse import urlencode

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from wagtail.api import APIField
from wagtail.models import CollectionMember
from wagtail.search import index

from . import signing
from .api.fields import PublicPlaybackIdField, PublicPosterUrlField, summarise
from .conf import default_playback_policy

IMAGE_HOST = "https://image.mux.com"
STREAM_HOST = "https://stream.mux.com"


class VideoStatus(models.TextChoices):
    WAITING = "waiting", _("Waiting for a file")
    PREPARING = "preparing", _("Processing")
    READY = "ready", _("Ready")
    ERRORED = "errored", _("Failed")


class PlaybackPolicy(models.TextChoices):
    PUBLIC = "public", _("Public")
    SIGNED = "signed", _("Signed")


class CaptionStatus(models.TextChoices):
    # '' means no captions have been asked for.
    PREPARING = "preparing", _("Being written")
    READY = "ready", _("Ready")
    ERRORED = "errored", _("Failed")


class AbstractMuxVideo(CollectionMember, index.Indexed, models.Model):
    """A local record of one Mux asset.

    Subclass this, and point ``WAGTAIL_MUX_VIDEO_MODEL`` at the subclass, to
    add fields of your own; see the README. What a video *means* on a page (a
    caption, who is in it, whether to show it) usually belongs on the page.
    """

    Status = VideoStatus
    PlaybackPolicy = PlaybackPolicy
    CaptionStatus = CaptionStatus

    # Sent to Mux as the asset's passthrough and external_id, so the asset can
    # be matched to this record even when sites share one Mux environment.
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    title = models.CharField(max_length=255)
    playback_policy = models.CharField(
        max_length=10,
        choices=PlaybackPolicy.choices,
        default=default_playback_policy,
        verbose_name=_("Playback"),
        help_text=_(
            "Public: anyone who has the video's address can play it. "
            "Signed: it plays only on pages of this site."
        ),
    )
    thumbnail_time = models.FloatField(
        null=True,
        blank=True,
        verbose_name=_("Poster time"),
        help_text=_(
            "The second of the video to use as its still image. "
            "Leave blank for the middle of the video."
        ),
    )
    # A language code Mux can transcribe ("en"), "auto", or '' for no captions.
    # The admin form offers the languages in MUX_CAPTION_LANGUAGES.
    caption_language = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_("Captions"),
        help_text=_(
            "Mux writes captions from the speech in the video, for viewers "
            "to turn on in the player. Their words are kept here as a transcript, "
            "which search can find. They are less accurate over music."
        ),
    )

    # Where it came from
    source_filename = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        help_text=_("The name of the file that was uploaded"),
    )
    uploaded_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Uploaded by"),
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    last_asset_event_at = models.DateTimeField(null=True, editable=False)

    # What Mux says about it; never edited by hand
    status = models.CharField(
        max_length=10,
        choices=VideoStatus.choices,
        default=VideoStatus.WAITING,
        editable=False,
    )
    upload_id = models.CharField(max_length=255, blank=True, editable=False)
    asset_id = models.CharField(
        max_length=255, blank=True, db_index=True, editable=False
    )
    public_playback_id = models.CharField(max_length=255, blank=True, editable=False)
    signed_playback_id = models.CharField(max_length=255, blank=True, editable=False)
    duration = models.FloatField(
        null=True, blank=True, editable=False, help_text=_("Length in seconds")
    )
    aspect_ratio = models.CharField(max_length=20, blank=True, editable=False)
    resolution = models.CharField(max_length=20, blank=True, editable=False)
    audio_only = models.BooleanField(default=False, editable=False)
    error_message = models.TextField(blank=True, editable=False)
    caption_track_id = models.CharField(max_length=255, blank=True, editable=False)
    caption_status = models.CharField(
        max_length=10, choices=CaptionStatus.choices, blank=True, editable=False
    )
    caption_error = models.TextField(blank=True, editable=False)
    transcript = models.TextField(
        blank=True, editable=False, help_text=_("The words of the captions")
    )

    # The fields on the admin's two forms. A subclass adds its own to both.
    admin_create_form_fields = [
        "title",
        "playback_policy",
        "caption_language",
        "collection",
    ]
    admin_edit_form_fields = [
        "title",
        "playback_policy",
        "thumbnail_time",
        "caption_language",
        "collection",
    ]

    # How a foreign key to a video reads in a page's API output: briefly,
    # and playable only if public. The videos API itself says more.
    api_fields = [
        "title",
        "status",
        "duration",
        "aspect_ratio",
        "playback_policy",
        APIField("playback_id", serializer=PublicPlaybackIdField(source="*")),
        APIField("poster_url", serializer=PublicPosterUrlField(source="*")),
    ]

    search_fields = CollectionMember.search_fields + [
        index.SearchField("title"),
        index.AutocompleteField("title"),
        # Both kinds, so that the admin's search box, which matches as you
        # type, finds spoken words too.
        index.SearchField("transcript"),
        index.AutocompleteField("transcript"),
        index.FilterField("status"),
    ]

    class Meta:
        abstract = True
        ordering = ["-created_at"]
        verbose_name = _("video")
        verbose_name_plural = _("videos")
        constraints = [
            models.UniqueConstraint(
                fields=["asset_id"],
                condition=~Q(asset_id=""),
                name="%(app_label)s_%(class)s_unique_asset_id",
            )
        ]

    def __str__(self):
        return self.title

    # Playback

    @property
    def is_signed(self):
        return self.playback_policy == PlaybackPolicy.SIGNED

    @property
    def playback_id(self):
        """The playback ID that matches the video's policy, or ''."""
        return self.signed_playback_id if self.is_signed else self.public_playback_id

    @property
    def is_ready(self):
        return self.status == VideoStatus.READY

    @property
    def needs_signing_keys(self):
        return self.is_signed and not signing.is_configured()

    @property
    def is_playable(self):
        return self.is_ready and bool(self.playback_id) and not self.needs_signing_keys

    @property
    def is_unsettled(self):
        """True while Mux is still working on the video or its captions."""
        return (
            self.status == VideoStatus.PREPARING
            or (self.status == VideoStatus.WAITING and bool(self.upload_id))
            or self.caption_status == CaptionStatus.PREPARING
        )

    def get_playback_tokens(self):
        """Tokens for <mux-player>, or {} for a public video."""
        if not (self.is_signed and self.playback_id):
            return {}
        tokens = {"playback": signing.playback_token(self.playback_id)}
        if not self.audio_only:
            tokens["thumbnail"] = signing.thumbnail_token(
                self.playback_id, time=self.thumbnail_time
            )
            tokens["storyboard"] = signing.storyboard_token(self.playback_id)
        return tokens

    def get_thumbnail_url(self, width=None, height=None, time=None, fit_mode=None):
        """URL of a still image from the video, or '' if it has none."""
        if not self.playback_id or self.audio_only or self.needs_signing_keys:
            return ""
        if time is None:
            time = self.thumbnail_time
        params = {"width": width, "height": height, "time": time, "fit_mode": fit_mode}
        params = {k: v for k, v in params.items() if v is not None}
        base = f"{IMAGE_HOST}/{self.playback_id}/thumbnail.jpg"
        if self.is_signed:
            # For a signed playback ID the options go inside the token.
            token = signing.thumbnail_token(self.playback_id, **params)
            return f"{base}?token={token}"
        return f"{base}?{urlencode(params)}" if params else base

    @property
    def poster_url(self):
        return self.get_thumbnail_url()

    def get_api_summary(self):
        """A short description, safe for anyone who can read the page it is on.

        A public video's playback ID and poster address are included; a signed
        video's are not.
        """
        return summarise(self)

    # Captions

    @property
    def has_captions(self):
        return self.caption_status == CaptionStatus.READY and bool(
            self.caption_track_id
        )

    def get_captions_url(self, extension="vtt"):
        """URL of the captions at Mux: 'vtt' with timings, 'txt' without. Or ''."""
        playback_id = (
            self.playback_id or self.public_playback_id or self.signed_playback_id
        )
        if not (self.has_captions and playback_id):
            return ""
        url = f"{STREAM_HOST}/{playback_id}/text/{self.caption_track_id}.{extension}"
        if playback_id == self.signed_playback_id:
            if not signing.is_configured():
                return ""
            # The same kind of token as for playing the video.
            url += "?token=" + signing.playback_token(playback_id)
        return url

    @property
    def css_aspect_ratio(self):
        """'16:9' as CSS: '16 / 9'."""
        width, _, height = self.aspect_ratio.partition(":")
        if width.isdigit() and height.isdigit() and int(height):
            return f"{width} / {height}"
        return "16 / 9"

    # Admin display

    @property
    def duration_display(self):
        """'5:12', or '1:02:45' for an hour or more."""
        if self.duration is None:
            return ""
        minutes, seconds = divmod(round(self.duration), 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    def admin_thumbnail(self, width=160):
        if not self.is_playable:
            return ""
        if self.audio_only:
            return _("Audio")
        return format_html(
            '<img src="{}" width="{}" alt="" loading="lazy" style="border-radius:3px">',
            self.get_thumbnail_url(width=width * 2),
            width,
        )

    admin_thumbnail.short_description = _("Preview")


class MuxVideo(AbstractMuxVideo):
    """The video model used unless ``WAGTAIL_MUX_VIDEO_MODEL`` names another."""

    class Meta(AbstractMuxVideo.Meta):
        abstract = False


def get_video_model_string():
    """'app_label.ModelName' of the video model, for foreign keys."""
    return getattr(settings, "WAGTAIL_MUX_VIDEO_MODEL", "wagtail_mux.MuxVideo")


def get_video_model():
    """The video model in use. Call it once the app registry is ready."""
    from django.apps import apps
    from django.core.exceptions import ImproperlyConfigured

    model_string = get_video_model_string()
    try:
        return apps.get_model(model_string, require_ready=False)
    except ValueError as e:
        raise ImproperlyConfigured(
            "WAGTAIL_MUX_VIDEO_MODEL must be of the form 'app_label.ModelName'."
        ) from e
    except LookupError as e:
        raise ImproperlyConfigured(
            "WAGTAIL_MUX_VIDEO_MODEL refers to model '%s' that has not been installed."
            % model_string
        ) from e
