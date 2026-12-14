import urllib.error
from unittest import mock
from urllib.parse import parse_qs, urlparse

import jwt
import mux_python
import pytest
from django.urls import reverse

from wagtail_mux import client, services
from wagtail_mux.models import get_video_model

from .conftest import asset_payload, caption_track
from .test_admin import admin, form, url  # noqa: F401
from .test_webhooks import post_event

MuxVideo = get_video_model()

AUDIO = {"type": "audio", "id": "audio-1", "primary": True}
VIDEO = {"type": "video", "id": "video-1"}
WORDS = "This next piece is by Agustín Barrios.\nHe wrote it in 1921."


@pytest.fixture
def mux(monkeypatch):
    """Stand-ins for the calls to Mux that captions use."""
    api = mock.Mock()
    for name in (
        "create_direct_upload",
        "get_direct_upload",
        "get_asset",
        "generate_captions",
        "delete_track",
        "get_transcript",
    ):
        monkeypatch.setattr(client, name, getattr(api, name))
    api.get_asset.return_value = asset_payload(tracks=[VIDEO, AUDIO])
    api.generate_captions.return_value = [caption_track(status="preparing")]
    api.get_transcript.return_value = WORDS
    return api


@pytest.fixture
def captioned_video(ready_video):
    ready_video.caption_language = "en"
    ready_video.caption_track_id = "text-1"
    ready_video.caption_status = "ready"
    ready_video.transcript = WORDS
    ready_video.save()
    return ready_video


def as_json(request):
    """A request object as mux-python would send it."""
    return mux_python.ApiClient().sanitize_for_serialization(request)


# What is sent to Mux


def upload_request(video, monkeypatch):
    uploads_api = mock.Mock()
    uploads_api.create_direct_upload.return_value.data.to_dict.return_value = {}
    monkeypatch.setattr(client, "_uploads_api", lambda: uploads_api)
    client.create_direct_upload(video, "https://cms.example")
    return as_json(uploads_api.create_direct_upload.call_args.args[0])


def test_upload_asks_for_captions_only_when_a_language_is_chosen(
    make_video, monkeypatch
):
    plain = upload_request(make_video(), monkeypatch)
    assert "inputs" not in plain["new_asset_settings"]

    spoken = upload_request(make_video(caption_language="en"), monkeypatch)
    assert spoken["new_asset_settings"]["inputs"] == [
        {"generated_subtitles": [{"language_code": "en", "name": "English"}]}
    ]


def test_upload_can_ask_mux_to_detect_the_language(make_video, monkeypatch):
    # mux-python 5.3's own model refuses "auto", which Mux accepts.
    request = upload_request(make_video(caption_language="auto"), monkeypatch)
    assert request["new_asset_settings"]["inputs"] == [
        {"generated_subtitles": [{"language_code": "auto", "name": "Captions"}]}
    ]


def test_captions_for_an_existing_asset_are_asked_of_its_audio_track(monkeypatch):
    assets_api = mock.Mock()
    track = mock.Mock()
    track.to_dict.return_value = caption_track(status="preparing")
    assets_api.generate_asset_track_subtitles.return_value.data = [track]
    monkeypatch.setattr(client, "_assets_api", lambda: assets_api)

    tracks = client.generate_captions("asset-1", "audio-1", "fr")

    assert tracks == [caption_track(status="preparing")]
    asset_id, track_id, body = assets_api.generate_asset_track_subtitles.call_args.args
    assert (asset_id, track_id) == ("asset-1", "audio-1")
    assert as_json(body) == {
        "generated_subtitles": [{"language_code": "fr", "name": "French"}]
    }


def test_transcript_is_fetched_as_text_with_a_token_if_given(monkeypatch):
    fetched = []

    def get(url, timeout):
        fetched.append(url)
        return (WORDS + "\n").encode()

    monkeypatch.setattr(client, "_http_get", get)
    assert client.get_transcript("public-1", "text-1") == WORDS
    assert client.get_transcript("signed-2", "text-1", token="tok") == WORDS
    assert fetched == [
        "https://stream.mux.com/public-1/text/text-1.txt",
        "https://stream.mux.com/signed-2/text/text-1.txt?token=tok",
    ]


def test_transcript_fetch_failure_has_its_own_error(monkeypatch):
    def get(url, timeout):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(client, "_http_get", get)
    with pytest.raises(client.TranscriptError):
        client.get_transcript("public-1", "text-1")


# Captions chosen before the upload


def test_upload_with_captions_notes_that_they_are_on_their_way(make_video, mux):
    video = make_video(caption_language="en")
    mux.create_direct_upload.return_value = {"id": "upload-1", "url": "https://up/1"}
    services.start_upload(video, "https://cms.example")
    video.refresh_from_db()
    assert video.caption_status == "preparing"


def test_upload_address_is_reused_only_if_it_carries_the_same_choice(make_video, mux):
    video = make_video(upload_id="upload-1", caption_language="en")
    mux.get_direct_upload.return_value = {
        "id": "upload-1",
        "status": "waiting",
        "url": "https://up/1",
    }
    mux.create_direct_upload.return_value = {"id": "upload-2", "url": "https://up/2"}
    # upload-1 was made before captions were chosen, so it won't do…
    assert services.start_upload(video, "https://cms.example") == "https://up/2"
    # …but upload-2, which asked for them, will.
    mux.get_direct_upload.return_value = {
        "id": "upload-2",
        "status": "waiting",
        "url": "https://up/2",
    }
    assert services.start_upload(video, "https://cms.example") == "https://up/2"
    assert mux.create_direct_upload.call_count == 1


def test_ready_asset_with_captions_stores_track_and_transcript(make_video, mux):
    video = make_video(
        asset_id="asset-1", caption_language="en", caption_status="preparing"
    )
    asset = asset_payload(tracks=[VIDEO, AUDIO, caption_track()])
    services.sync_asset(asset)
    video.refresh_from_db()
    assert video.caption_track_id == "text-1"
    assert video.caption_status == "ready"
    assert video.has_captions
    assert video.transcript == WORDS
    mux.get_transcript.assert_called_once_with("public-1", "text-1", None)
    mux.generate_captions.assert_not_called()


def test_captions_still_being_written_wait_without_asking_again(make_video, mux):
    video = make_video(
        asset_id="asset-1", caption_language="en", caption_status="preparing"
    )
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    services.sync_asset(
        asset_payload(tracks=[VIDEO, AUDIO, caption_track(status="preparing")])
    )
    video.refresh_from_db()
    assert video.caption_status == "preparing"
    assert video.caption_track_id == "text-1"
    mux.generate_captions.assert_not_called()
    mux.get_transcript.assert_not_called()


def test_signed_video_fetches_its_transcript_with_a_playback_token(
    signed_video, mux, public_key
):
    signed_video.caption_language = "en"
    signed_video.caption_status = "preparing"
    signed_video.save()
    asset = asset_payload(
        id="asset-2",
        playback_ids=[{"id": "signed-2", "policy": "signed"}],
        tracks=[VIDEO, AUDIO, caption_track()],
    )
    services.sync_asset(asset)
    playback_id, track_id, token = mux.get_transcript.call_args.args
    assert (playback_id, track_id) == ("signed-2", "text-1")
    claims = jwt.decode(token, public_key, algorithms=["RS256"], audience="v")
    assert claims["sub"] == "signed-2"


def test_language_chosen_after_the_upload_began_is_asked_for_when_ready(
    make_video, mux
):
    video = make_video(asset_id="asset-1", status="preparing", caption_language="es")
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    mux.generate_captions.assert_called_once_with("asset-1", "audio-1", "es")
    video.refresh_from_db()
    assert video.caption_status == "preparing"
    assert video.caption_track_id == "text-1"
    # More news of the asset doesn't ask twice.
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    assert mux.generate_captions.call_count == 1


def test_video_without_a_language_never_asks_for_captions(ready_video, mux):
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    services.refresh_video(ready_video)
    mux.generate_captions.assert_not_called()
    mux.get_transcript.assert_not_called()


def test_imported_asset_brings_its_captions_with_it(db, mux):
    asset = asset_payload(
        tracks=[VIDEO, AUDIO, caption_track(language_code="fr", name="Français")]
    )
    video, created = services.sync_asset(asset, allow_import=True)
    assert created
    assert video.caption_language == "fr"
    assert video.caption_status == "ready"
    assert video.transcript == WORDS


def test_chapters_and_other_subtitles_are_not_mistaken_for_the_captions(
    make_video, mux
):
    video = make_video(
        asset_id="asset-1", caption_language="en", caption_status="preparing"
    )
    asset = asset_payload(
        tracks=[
            VIDEO,
            AUDIO,
            caption_track(id="chapters-1", text_type="chapters"),
            caption_track(id="uploaded-1", text_source="uploaded"),
        ]
    )
    services.sync_asset(asset)
    video.refresh_from_db()
    assert video.caption_track_id == ""
    assert video.caption_status == "preparing"


def test_captions_removed_at_mux_are_forgotten_here(captioned_video, mux):
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    captioned_video.refresh_from_db()
    assert captioned_video.caption_language == ""
    assert captioned_video.caption_track_id == ""
    assert captioned_video.transcript == ""
    mux.generate_captions.assert_not_called()


def test_transcript_that_could_not_be_fetched_is_tried_again_later(make_video, mux):
    video = make_video(
        asset_id="asset-1", caption_language="en", caption_status="preparing"
    )
    asset = asset_payload(tracks=[VIDEO, AUDIO, caption_track()])
    mux.get_transcript.side_effect = client.TranscriptError("timed out")
    services.sync_asset(asset)
    video.refresh_from_db()
    assert video.caption_status == "ready"
    assert video.transcript == ""

    mux.get_transcript.side_effect = None
    mux.get_asset.return_value = asset
    services.refresh_video(video)
    video.refresh_from_db()
    assert video.transcript == WORDS


# Captions asked for, changed or removed later


def test_set_captions_asks_for_them_from_the_primary_audio_track(ready_video, mux):
    mux.get_asset.return_value = asset_payload(
        tracks=[VIDEO, {"type": "audio", "id": "audio-0"}, AUDIO]
    )
    ready_video.caption_language = "en"
    assert services.set_captions(ready_video) is True
    mux.generate_captions.assert_called_once_with("asset-1", "audio-1", "en")
    mux.delete_track.assert_not_called()
    ready_video.refresh_from_db()
    assert ready_video.caption_status == "preparing"
    assert ready_video.caption_track_id == "text-1"


def test_changing_language_replaces_the_captions(captioned_video, mux):
    mux.generate_captions.return_value = [
        caption_track(id="text-2", status="preparing")
    ]
    captioned_video.caption_language = "de"
    services.set_captions(captioned_video)
    mux.delete_track.assert_called_once_with("asset-1", "text-1")
    mux.generate_captions.assert_called_once_with("asset-1", "audio-1", "de")
    captioned_video.refresh_from_db()
    assert captioned_video.caption_track_id == "text-2"
    assert captioned_video.transcript == ""


def test_choosing_no_captions_deletes_them_at_mux_and_here(captioned_video, mux):
    captioned_video.caption_language = ""
    assert services.set_captions(captioned_video) is False
    mux.delete_track.assert_called_once_with("asset-1", "text-1")
    mux.generate_captions.assert_not_called()
    captioned_video.refresh_from_db()
    assert captioned_video.caption_status == ""
    assert captioned_video.transcript == ""
    assert not captioned_video.has_captions


def test_removing_captions_already_gone_from_mux_is_fine(captioned_video, mux):
    mux.delete_track.side_effect = client.NotFoundException(status=404)
    captioned_video.caption_language = ""
    services.set_captions(captioned_video)
    captioned_video.refresh_from_db()
    assert captioned_video.caption_track_id == ""


def test_video_with_no_sound_cannot_be_captioned(ready_video, mux):
    mux.get_asset.return_value = asset_payload(tracks=[VIDEO])
    ready_video.caption_language = "en"
    assert services.set_captions(ready_video) is False
    mux.generate_captions.assert_not_called()
    ready_video.refresh_from_db()
    assert ready_video.caption_status == "errored"
    assert "no sound" in ready_video.caption_error


def test_mux_refusing_captions_is_recorded_not_retried_forever(make_video, mux):
    video = make_video(asset_id="asset-1", status="preparing", caption_language="en")
    mux.generate_captions.side_effect = client.ApiException(status=400)
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    assert mux.generate_captions.call_count == 1
    video.refresh_from_db()
    assert video.caption_status == "errored"


def test_mux_being_down_leaves_captions_to_be_asked_for_again(make_video, mux):
    video = make_video(asset_id="asset-1", status="preparing", caption_language="en")
    mux.generate_captions.side_effect = client.ApiException(status=503)
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    video.refresh_from_db()
    assert video.caption_status == ""
    mux.generate_captions.side_effect = None
    services.sync_asset(asset_payload(tracks=[VIDEO, AUDIO]))
    video.refresh_from_db()
    assert video.caption_status == "preparing"


# Webhooks about tracks


def test_track_ready_webhook_stores_the_transcript(client, make_video, mux):
    video = make_video(
        status="ready",
        asset_id="asset-1",
        public_playback_id="public-1",
        caption_language="en",
        caption_status="preparing",
        caption_track_id="text-1",
    )
    response = post_event(client, "video.asset.track.ready", caption_track())
    assert response.json() == {"status": "updated"}
    video.refresh_from_db()
    assert video.caption_status == "ready"
    assert video.transcript == WORDS


def test_track_webhook_for_captions_asked_with_the_upload(client, make_video, mux):
    # No track ID is known yet: the first generated track is the one.
    video = make_video(
        status="ready",
        asset_id="asset-1",
        public_playback_id="public-1",
        caption_language="en",
        caption_status="preparing",
    )
    post_event(client, "video.asset.track.created", caption_track(status="preparing"))
    video.refresh_from_db()
    assert video.caption_track_id == "text-1"
    assert video.caption_status == "preparing"
    mux.get_transcript.assert_not_called()


@pytest.mark.parametrize(
    "event, data, message",
    [
        (
            "video.asset.track.errored",
            {"status": "errored", "error": {"messages": ["Audio too short"]}},
            "Audio too short",
        ),
        ("video.asset.track.skipped", {"status": "skipped"}, "No speech track"),
    ],
)
def test_track_that_failed_or_was_skipped_is_recorded(
    client, captioned_video, mux, event, data, message
):
    post_event(client, event, caption_track(**data))
    captioned_video.refresh_from_db()
    assert captioned_video.caption_status == "errored"
    assert message in captioned_video.caption_error
    assert captioned_video.transcript == ""


def test_track_deleted_webhook_clears_the_captions(client, captioned_video, mux):
    post_event(client, "video.asset.track.deleted", caption_track())
    captioned_video.refresh_from_db()
    assert captioned_video.caption_language == ""
    assert captioned_video.caption_track_id == ""
    assert captioned_video.transcript == ""


def test_webhooks_about_other_tracks_change_nothing(client, captioned_video, mux):
    for data in (
        caption_track(id="text-9", status="errored"),
        {"id": "audio-1", "type": "audio", "status": "ready", "asset_id": "asset-1"},
        caption_track(id="text-9", asset_id="someone-elses-asset"),
    ):
        response = post_event(client, "video.asset.track.ready", data)
        assert response.json() == {"status": "ignored"}
    response = post_event(
        client, "video.asset.track.deleted", caption_track(id="text-9")
    )
    assert response.json() == {"status": "ignored"}
    captioned_video.refresh_from_db()
    assert captioned_video.caption_status == "ready"
    assert captioned_video.transcript == WORDS


# The model


def test_captions_url_public_and_signed(captioned_video, signed_video, public_key):
    assert (
        captioned_video.get_captions_url()
        == "https://stream.mux.com/public-1/text/text-1.vtt"
    )
    assert captioned_video.get_captions_url("txt").endswith("/text-1.txt")

    assert signed_video.get_captions_url() == ""
    signed_video.caption_track_id = "text-2"
    signed_video.caption_status = "ready"
    parsed = urlparse(signed_video.get_captions_url())
    assert parsed.path == "/signed-2/text/text-2.vtt"
    token = parse_qs(parsed.query)["token"][0]
    claims = jwt.decode(token, public_key, algorithms=["RS256"], audience="v")
    assert claims["sub"] == "signed-2"


# The admin


def test_add_form_offers_captions_and_defaults_to_none(admin):  # noqa: F811
    html = admin.get(url("add")).content.decode()
    assert "No captions" in html
    assert "Detect the language" in html
    admin.post(url("add"), form(title="Instrumental"))
    assert MuxVideo.objects.get(title="Instrumental").caption_language == ""


def test_captions_chosen_on_the_add_form_go_with_the_upload(admin, mux):  # noqa: F811
    admin.post(url("add"), form(title="Spoken", caption_language="en"))
    video = MuxVideo.objects.get(title="Spoken")
    assert video.caption_language == "en"
    mux.create_direct_upload.return_value = {"id": "upload-1", "url": "https://up/1"}
    admin.get(url("upload", video.pk))
    assert mux.create_direct_upload.call_args.args[0].caption_language == "en"
    video.refresh_from_db()
    assert video.caption_status == "preparing"


def test_only_offered_languages_are_accepted(admin, settings):  # noqa: F811
    settings.MUX_CAPTION_LANGUAGES = [("en", "English"), ("cy", "Welsh")]
    html = admin.get(url("add")).content.decode()
    assert "Welsh" in html
    assert "Spanish" not in html
    response = admin.post(url("add"), form(title="Hola", caption_language="es"))
    assert response.status_code == 200
    assert not MuxVideo.objects.filter(title="Hola").exists()


def test_choosing_a_language_on_edit_asks_mux_and_says_so(  # noqa: F811
    admin, ready_video, mux
):
    response = admin.post(
        url("edit", ready_video.pk), form(caption_language="en"), follow=True
    )
    mux.generate_captions.assert_called_once_with("asset-1", "audio-1", "en")
    assert "Mux is writing the captions" in response.content.decode()
    ready_video.refresh_from_db()
    assert ready_video.caption_status == "preparing"


def test_saving_a_captioned_video_unchanged_leaves_captions_alone(  # noqa: F811
    admin, captioned_video, mux
):
    admin.post(url("edit", captioned_video.pk), form(caption_language="en"))
    mux.delete_track.assert_not_called()
    mux.generate_captions.assert_not_called()
    captioned_video.refresh_from_db()
    assert captioned_video.transcript == WORDS


def test_choosing_no_captions_on_edit_removes_them(  # noqa: F811
    admin, captioned_video, mux
):
    html = admin.get(url("edit", captioned_video.pk)).content.decode()
    assert "deletes the captions" in html
    admin.post(url("edit", captioned_video.pk), form(caption_language=""))
    mux.delete_track.assert_called_once_with("asset-1", "text-1")
    captioned_video.refresh_from_db()
    assert captioned_video.transcript == ""


def test_captions_setting_is_kept_if_mux_fails(admin, ready_video, mux):  # noqa: F811
    mux.generate_captions.side_effect = client.ApiException(status=500)
    response = admin.post(
        url("edit", ready_video.pk), form(caption_language="en"), follow=True
    )
    assert "not changed at Mux" in response.content.decode()
    ready_video.refresh_from_db()
    assert ready_video.caption_language == "en"
    assert ready_video.caption_status == ""


def test_captions_chosen_before_the_file_is_uploaded_call_nothing(  # noqa: F811
    admin, make_video
):
    video = make_video()
    admin.post(url("edit", video.pk), form(caption_language="en"))
    video.refresh_from_db()
    assert video.caption_language == "en"
    assert video.caption_status == ""


def test_edit_page_shows_caption_state_and_transcript(  # noqa: F811
    admin, captioned_video
):
    html = admin.get(url("edit", captioned_video.pk)).content.decode()
    assert "English:" in html
    assert "Agustín Barrios" in html
    assert "https://stream.mux.com/public-1/text/text-1.vtt" in html


def test_language_of_imported_captions_stays_selectable(  # noqa: F811
    admin, captioned_video, mux
):
    captioned_video.caption_language = "ja"
    captioned_video.save()
    response = admin.post(url("edit", captioned_video.pk), form(caption_language="ja"))
    assert response.status_code == 302
    mux.delete_track.assert_not_called()


def test_admin_search_finds_words_spoken_in_a_video(  # noqa: F811
    admin, captioned_video, make_video
):
    make_video(title="Silent Night")
    html = admin.get(url("index"), {"q": "Barrios"}).content.decode()
    assert "Purcell chaconne" in html
    assert "Silent Night" not in html

    chooser = admin.get(
        reverse("mux_video_chooser:choose_results"), {"q": "Barrios"}
    ).content.decode()
    assert "Purcell chaconne" in chooser


def test_site_search_finds_words_spoken_in_a_video(captioned_video, make_video):
    from wagtail.search.backends import get_search_backend

    make_video(title="Silent Night")
    results = get_search_backend().search("Barrios", MuxVideo)
    assert [video.pk for video in results] == [captioned_video.pk]
