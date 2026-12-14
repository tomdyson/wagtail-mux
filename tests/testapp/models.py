from django.db import models
from wagtail import blocks
from wagtail.admin.panels import FieldPanel
from wagtail.fields import StreamField
from wagtail.models import Page

from wagtail_mux.blocks import MuxVideoChooserBlock


class VideoPage(Page):
    """A page with one featured video and more in a StreamField."""

    video = models.ForeignKey(
        "wagtail_mux.MuxVideo",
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
