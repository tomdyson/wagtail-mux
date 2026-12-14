import uuid
from datetime import timedelta
from urllib.parse import urlencode

from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.html import format_html
from modelcluster.contrib.taggit import ClusterTaggableManager
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from taggit.models import TaggedItemBase
from wagtail.search import index

from . import signing
from .conf import default_playback_policy

IMAGE_HOST = "https://image.mux.com"


class MuxVideoTag(TaggedItemBase):
    content_object = ParentalKey(
        "wagtail_mux.MuxVideo", on_delete=models.CASCADE, related_name="tagged_items"
    )


class MuxVideo(index.Indexed, ClusterableModel):
    """A local record of one Mux asset."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for a file"
        PREPARING = "preparing", "Processing"
        READY = "ready", "Ready"
        ERRORED = "errored", "Failed"

    class PlaybackPolicy(models.TextChoices):
        PUBLIC = "public", "Public"
        SIGNED = "signed", "Signed"

    # Sent to Mux as the asset's passthrough, so the asset can be matched to
    # this record even when several sites share one Mux environment.
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    title = models.CharField(max_length=255)
    playback_policy = models.CharField(
        max_length=10,
        choices=PlaybackPolicy.choices,
        default=default_playback_policy,
        verbose_name="Playback",
        help_text="Public: anyone who has the video's address can play it. "
        "Signed: it plays only on pages of this site.",
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.WAITING, editable=False
    )
    upload_id = models.CharField(max_length=255, blank=True, editable=False)
    asset_id = models.CharField(
        max_length=255, blank=True, db_index=True, editable=False
    )
    public_playback_id = models.CharField(max_length=255, blank=True, editable=False)
    signed_playback_id = models.CharField(max_length=255, blank=True, editable=False)
    duration = models.FloatField(
        null=True, blank=True, editable=False, help_text="Length in seconds"
    )
    aspect_ratio = models.CharField(max_length=20, blank=True, editable=False)
    resolution = models.CharField(max_length=20, blank=True, editable=False)
    video_quality = models.CharField(max_length=20, blank=True, editable=False)
    thumbnail_time = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Poster time",
        help_text="The second of the video to use as its still image. "
        "Leave blank for the middle of the video.",
    )
    error_message = models.TextField(blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    tags = ClusterTaggableManager(through=MuxVideoTag, blank=True)

    search_fields = [
        index.SearchField("title"),
        index.AutocompleteField("title"),
    ]

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "video"
        verbose_name_plural = "videos"
        constraints = [
            models.UniqueConstraint(
                fields=["asset_id"],
                condition=~Q(asset_id=""),
                name="wagtail_mux_unique_asset_id",
            )
        ]

    def __str__(self):
        return self.title

    # Playback

    @property
    def is_signed(self):
        return self.playback_policy == self.PlaybackPolicy.SIGNED

    @property
    def playback_id(self):
        """The playback ID that matches the video's policy, or ''."""
        return self.signed_playback_id if self.is_signed else self.public_playback_id

    @property
    def is_ready(self):
        return self.status == self.Status.READY

    @property
    def is_playable(self):
        return self.is_ready and bool(self.playback_id)

    def get_playback_tokens(self):
        """Tokens for <mux-player>, or {} for a public video."""
        if not (self.is_signed and self.playback_id):
            return {}
        return {
            "playback": signing.playback_token(self.playback_id),
            "thumbnail": signing.thumbnail_token(
                self.playback_id, time=self.thumbnail_time
            ),
            "storyboard": signing.storyboard_token(self.playback_id),
        }

    def get_thumbnail_url(self, width=None, height=None, time=None, fit_mode=None):
        """URL of a still image from the video, or '' if there isn't one yet."""
        if not self.playback_id:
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
        if self.duration is None:
            return ""
        return str(timedelta(seconds=round(self.duration)))

    def admin_thumbnail(self, width=160):
        if not self.is_playable:
            return ""
        return format_html(
            '<img src="{}" width="{}" alt="" loading="lazy" style="border-radius:3px">',
            self.get_thumbnail_url(width=width * 2),
            width,
        )

    admin_thumbnail.short_description = "Preview"
