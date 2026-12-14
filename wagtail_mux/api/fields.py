"""How a video reads in a page's API output, for Wagtail's API v3.

A page's readers may be anyone, so a video there is described briefly, and
the means to play it are given only for a public video: for a signed one,
the playback ID and poster address are null.

Importing this module needs no API to be installed.
"""

from typing import Literal

from typing_extensions import TypedDict
from wagtail.api.v3.fields import FieldSerializer


class MuxVideoSummary(TypedDict):
    id: int
    title: str
    status: Literal["waiting", "preparing", "ready", "errored"]
    #: In seconds, once Mux knows.
    duration: float | None
    #: Mux's form, such as "16:9"; empty until Mux knows.
    aspect_ratio: str
    playback_policy: Literal["public", "signed"]
    #: For a public video only.
    playback_id: str | None
    #: The still image, for a public video only.
    poster_url: str | None


def public_playback_id(video):
    if video.is_signed:
        return None
    return video.public_playback_id or None


def public_poster_url(video):
    if video.is_signed:
        return None
    return video.get_thumbnail_url() or None


def summarise(video) -> MuxVideoSummary:
    return MuxVideoSummary(
        id=video.pk,
        title=video.title,
        status=video.status,
        duration=video.duration,
        aspect_ratio=video.aspect_ratio,
        playback_policy=video.playback_policy,
        playback_id=public_playback_id(video),
        poster_url=public_poster_url(video),
    )


class MuxVideoField(FieldSerializer):
    """A video as a short description, for ``APIField(serializer=...)``.

    A foreign key to the video model already reads this way without it,
    because the video model's ``api_fields`` say so; use this to show a video
    under another name, or one reached through ``source="row.video"``.
    """

    def to_representation(self, value) -> MuxVideoSummary:
        return summarise(value)


class PublicPlaybackIdField(FieldSerializer):
    """The video's public playback ID, or None for a signed video."""

    def to_representation(self, value) -> str | None:
        return public_playback_id(value)


class PublicPosterUrlField(FieldSerializer):
    """The video's still image, or None for a signed video."""

    def to_representation(self, value) -> str | None:
        return public_poster_url(value)
