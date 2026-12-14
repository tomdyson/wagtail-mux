"""How a video describes itself to a page's readers. Needs no API installed."""

import sys

import pytest
from django.conf import settings
from django.urls import NoReverseMatch, reverse

from wagtail_mux.api.fields import MuxVideoField
from wagtail_mux.blocks import MuxVideoChooserBlock


def test_a_public_video_gives_its_playback_id_and_poster(ready_video):
    ready_video.thumbnail_time = 12
    assert ready_video.get_api_summary() == {
        "id": ready_video.pk,
        "title": "Purcell chaconne",
        "status": "ready",
        "duration": 312.4,
        "aspect_ratio": "16:9",
        "playback_policy": "public",
        "playback_id": "public-1",
        "poster_url": "https://image.mux.com/public-1/thumbnail.jpg?time=12",
    }


def test_a_signed_video_gives_neither(signed_video):
    summary = signed_video.get_api_summary()
    assert summary["playback_policy"] == "signed"
    assert summary["playback_id"] is None
    assert summary["poster_url"] is None


def test_a_public_video_without_a_playback_id_yet(make_video):
    summary = make_video().get_api_summary()
    assert summary["status"] == "waiting"
    assert summary["playback_id"] is None
    assert summary["poster_url"] is None


def test_an_audio_file_has_no_poster(ready_video):
    ready_video.audio_only = True
    summary = ready_video.get_api_summary()
    assert summary["playback_id"] == "public-1"
    assert summary["poster_url"] is None


def test_the_block_and_the_serializer_give_the_summary(ready_video):
    block = MuxVideoChooserBlock()
    assert block.get_api_representation(ready_video) == ready_video.get_api_summary()
    assert block.get_api_representation(None) is None
    field = MuxVideoField(source="video")
    field.bind("featured")
    assert field.to_representation(ready_video) == ready_video.get_api_summary()


@pytest.mark.skipif(settings.TEST_API, reason="Wagtail's API v3 is installed")
def test_without_the_api_installed_no_routes_are_loaded(db):
    assert "wagtail_mux.api.v3.router" not in sys.modules
    with pytest.raises(NoReverseMatch):
        reverse("wagtailapi_v3:list_mux_videos")
