from django.db import models
from wagtail import blocks
from wagtail.admin.panels import FieldPanel
from wagtail.api import APIField
from wagtail.fields import StreamField
from wagtail.models import Page

from wagtail_mux.api.fields import MuxVideoField
from wagtail_mux.blocks import MuxVideoChooserBlock
from wagtail_mux.models import AbstractMuxVideo, get_video_model_string


class CustomVideo(AbstractMuxVideo):
    """A site's own video model: the package's fields plus a credit."""

    credit = models.CharField(max_length=255, blank=True)

    admin_create_form_fields = AbstractMuxVideo.admin_create_form_fields + ["credit"]
    admin_edit_form_fields = AbstractMuxVideo.admin_edit_form_fields + ["credit"]


class VideoPage(Page):
    """A page with one featured video and more in a StreamField."""

    video = models.ForeignKey(
        get_video_model_string(),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    body = StreamField(
        [
            ("paragraph", blocks.RichTextBlock()),
            ("video", MuxVideoChooserBlock()),
        ],
        blank=True,
    )

    content_panels = Page.content_panels + [
        FieldPanel("video"),
        FieldPanel("body"),
    ]

    api_fields = [
        APIField("video", writable=True),
        APIField("body", writable=True),
        # The same description under another name, through the serializer.
        APIField("featured", serializer=MuxVideoField(source="video")),
    ]
