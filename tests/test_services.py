from io import StringIO
from unittest import mock

import pytest
from django.core.management import call_command

from wagtail_mux import client, services
from wagtail_mux.models import get_video_model

from .conftest import asset_payload

MuxVideo = get_video_model()


@pytest.fixture
def mux(monkeypatch):
    """Stand-ins for every call to Mux, so a stray real call fails loudly."""
    api = mock.Mock()
    for name in (
        "create_direct_upload",
        "get_direct_upload",
        "get_asset",
        "iter_assets",
        "delete_asset",
        "create_playback_id",
        "delete_playback_id",
        "update_asset_meta",
        "set_thumbnail_time",
    ):
        monkeypatch.setattr(client, name, getattr(api, name))
    return api


# The request sent to Mux for a direct upload


def test_direct_upload_request_carries_title_policy_and_passthrough(
    make_video, settings, mux_http
):
    settings.MUX_VIDEO_QUALITY = "plus"
    video = make_video(title="Tango en Skai", playback_policy="signed")
    mux_http.replies = [{"id": "upload-1", "url": "https://storage.example/upload-1"}]

    upload = client.create_direct_upload(video, "https://cms.example")

    assert upload["id"] == "upload-1"
    method, path, options = mux_http.calls[0]
    assert (method, path) == ("POST", "/video/v1/uploads")
    assert options["auth_settings"] == ["accessToken"]
    assert options["body"] == {
        "cors_origin": "https://cms.example",
        "timeout": 3600,
        "new_asset_settings": {
            "playback_policies": ["signed"],
            "passthrough": str(video.uid),
            "meta": {"title": "Tango en Skai", "external_id": str(video.uid)},
            "video_quality": "plus",
        },
    }


def test_test_assets_setting_marks_the_upload_as_a_test(make_video, settings, mux_http):
    settings.MUX_TEST_ASSETS = True
    client.create_direct_upload(make_video(), "https://cms.example")
    body = mux_http.calls[0][2]["body"]
    assert body["test"] is True
    assert body["new_asset_settings"]["test"] is True


def test_reply_the_sdk_would_refuse_is_read_as_sent(make_video, mux_http):
    # Found against real Mux: mux-python 5.3 raised on this reply, because
    # its model of the upload's settings doesn't know the "auto" language.
    reply = {
        "id": "upload-1",
        "url": "https://storage.example/upload-1",
        "new_asset_settings": {
            "inputs": [{"generated_subtitles": [{"language_code": "auto"}]}]
        },
    }
    mux_http.replies = [reply]
    video = make_video(caption_language="auto")
    assert client.create_direct_upload(video, "https://cms.example") == reply


# Starting and resuming uploads


def test_start_upload_creates_one_and_remembers_its_id(make_video, mux):
    video = make_video()
    mux.create_direct_upload.return_value = {"id": "upload-1", "url": "https://up/1"}
    assert services.start_upload(video, "https://cms.example") == "https://up/1"
    mux.create_direct_upload.assert_called_once_with(video, "https://cms.example")
    video.refresh_from_db()
    assert video.upload_id == "upload-1"


def test_start_upload_reuses_an_upload_that_is_still_waiting(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.get_direct_upload.return_value = {
        "id": "upload-1",
        "status": "waiting",
        "new_asset_settings": {"playback_policies": ["public"]},
        "url": "https://up/1",
    }
    assert services.start_upload(video, "https://cms.example") == "https://up/1"
    mux.create_direct_upload.assert_not_called()


def test_start_upload_replaces_one_that_timed_out(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.get_direct_upload.return_value = {"id": "upload-1", "status": "timed_out"}
    mux.create_direct_upload.return_value = {"id": "upload-2", "url": "https://up/2"}
    assert services.start_upload(video, "https://cms.example") == "https://up/2"
    video.refresh_from_db()
    assert video.upload_id == "upload-2"


def test_start_upload_notices_the_file_already_arrived(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.get_direct_upload.return_value = {
        "id": "upload-1",
        "status": "asset_created",
        "asset_id": "asset-5",
    }
    assert services.start_upload(video, "https://cms.example") is None
    assert video.asset_id == "asset-5"
    mux.create_direct_upload.assert_not_called()


def test_start_upload_does_nothing_for_a_video_with_an_asset(ready_video, mux):
    assert services.start_upload(ready_video, "https://cms.example") is None
    mux.get_direct_upload.assert_not_called()


# Refreshing without webhooks


def test_refresh_follows_upload_to_asset_to_ready(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.get_direct_upload.return_value = {"id": "upload-1", "asset_id": "asset-1"}
    mux.get_asset.return_value = asset_payload()
    services.refresh_video(video)
    video.refresh_from_db()
    assert video.status == "ready"
    assert video.public_playback_id == "public-1"


def test_refresh_before_the_file_arrives_leaves_it_waiting(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.get_direct_upload.return_value = {"id": "upload-1", "status": "waiting"}
    services.refresh_video(video)
    assert video.status == "waiting"
    mux.get_asset.assert_not_called()


def test_refresh_marks_a_video_whose_asset_has_gone(ready_video, mux):
    mux.get_asset.side_effect = client.NotFoundException(status=404)
    services.refresh_video(ready_video)
    ready_video.refresh_from_db()
    assert ready_video.status == "errored"
    assert "no longer exists" in ready_video.error_message


# Changing the playback policy


def test_going_signed_adds_a_signed_id_and_removes_the_public_one(ready_video, mux):
    ready_video.playback_policy = "signed"
    mux.get_asset.return_value = asset_payload()
    mux.create_playback_id.return_value = {"id": "signed-1", "policy": "signed"}

    services.set_playback_policy(ready_video)

    mux.create_playback_id.assert_called_once_with("asset-1", "signed")
    mux.delete_playback_id.assert_called_once_with("asset-1", "public-1")
    ready_video.refresh_from_db()
    assert ready_video.signed_playback_id == "signed-1"
    assert ready_video.public_playback_id == ""
    assert ready_video.playback_id == "signed-1"


def test_going_public_adds_a_public_id_and_keeps_the_signed_one(signed_video, mux):
    signed_video.playback_policy = "public"
    mux.get_asset.return_value = asset_payload(
        id="asset-2", playback_ids=[{"id": "signed-2", "policy": "signed"}]
    )
    mux.create_playback_id.return_value = {"id": "public-2", "policy": "public"}

    services.set_playback_policy(signed_video)

    mux.delete_playback_id.assert_not_called()
    signed_video.refresh_from_db()
    assert signed_video.public_playback_id == "public-2"
    assert signed_video.signed_playback_id == "signed-2"
    assert signed_video.playback_id == "public-2"


def test_policy_that_already_matches_makes_no_changes_at_mux(ready_video, mux):
    mux.get_asset.return_value = asset_payload()
    services.set_playback_policy(ready_video)
    mux.create_playback_id.assert_not_called()
    mux.delete_playback_id.assert_not_called()


# Title and poster time at Mux


def test_title_is_sent_as_asset_metadata(ready_video, mux_http):
    ready_video.title = "Chaconne in G minor"
    services.push_title(ready_video)
    method, path, options = mux_http.calls[0]
    assert (method, path) == ("PATCH", "/video/v1/assets/{ASSET_ID}")
    assert options["path_params"] == {"ASSET_ID": "asset-1"}
    assert options["body"] == {
        "meta": {"title": "Chaconne in G minor", "external_id": str(ready_video.uid)}
    }


def test_poster_time_is_set_with_a_patch_and_cleared_with_a_delete(mux_http):
    client.set_thumbnail_time("asset-1", 12.5)
    method, path, options = mux_http.calls[0]
    assert (method, path) == ("PATCH", "/video/v1/assets/{ASSET_ID}")
    assert options["path_params"] == {"ASSET_ID": "asset-1"}
    assert options["body"] == {"thumbnail_time": 12.5}
    assert options["auth_settings"] == ["accessToken"]

    client.set_thumbnail_time("asset-1", None)
    method, path, options = mux_http.calls[1]
    assert (method, path) == ("DELETE", "/video/v1/assets/{ASSET_ID}/thumbnail-time")
    assert "body" not in options


def test_playback_ids_and_deletes_use_the_documented_paths(mux_http):
    mux_http.replies = [{"id": "signed-9", "policy": "signed"}]
    assert client.create_playback_id("asset-1", "signed")["id"] == "signed-9"
    client.delete_playback_id("asset-1", "public-1")
    client.delete_track("asset-1", "text-1")
    client.delete_asset("asset-1")
    assert [(m, p, o["path_params"], o.get("body")) for m, p, o in mux_http.calls] == [
        (
            "POST",
            "/video/v1/assets/{ASSET_ID}/playback-ids",
            {"ASSET_ID": "asset-1"},
            {"policy": "signed"},
        ),
        (
            "DELETE",
            "/video/v1/assets/{ASSET_ID}/playback-ids/{PLAYBACK_ID}",
            {"ASSET_ID": "asset-1", "PLAYBACK_ID": "public-1"},
            None,
        ),
        (
            "DELETE",
            "/video/v1/assets/{ASSET_ID}/tracks/{TRACK_ID}",
            {"ASSET_ID": "asset-1", "TRACK_ID": "text-1"},
            None,
        ),
        ("DELETE", "/video/v1/assets/{ASSET_ID}", {"ASSET_ID": "asset-1"}, None),
    ]


def test_poster_time_is_only_pushed_for_a_ready_video(make_video, ready_video, mux):
    assert services.push_thumbnail_time(make_video(asset_id="a", status="preparing")) is False
    assert services.push_thumbnail_time(make_video(title="No asset")) is False
    mux.set_thumbnail_time.assert_not_called()
    ready_video.thumbnail_time = 4
    assert services.push_thumbnail_time(ready_video) is True
    mux.set_thumbnail_time.assert_called_once_with("asset-1", 4)


def test_poster_time_set_at_mux_is_copied_here(ready_video):
    services.apply_asset(ready_video, asset_payload(thumbnail_time=12.67))
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time == 12.67
    # Mux leaves the field out when it is unset; that must not wipe ours.
    services.apply_asset(ready_video, asset_payload())
    assert ready_video.thumbnail_time == 12.67


# Audio-only assets


def test_asset_with_no_video_track_is_marked_audio_only(make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    services.apply_asset(
        video, asset_payload(tracks=[{"type": "audio", "id": "t1"}], aspect_ratio=None)
    )
    assert video.audio_only is True
    assert video.get_thumbnail_url() == ""
    assert video.admin_thumbnail() == "Audio"


def test_audio_only_is_not_guessed_before_the_asset_is_ready(make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    services.apply_asset(
        video, asset_payload(status="preparing", tracks=[{"type": "audio"}])
    )
    assert video.audio_only is False


# Importing


def test_importing_the_same_asset_twice_makes_one_record(db):
    first = services.import_asset(asset_payload(status="preparing", playback_ids=[]))
    second, created = services.sync_asset(asset_payload())
    assert not created
    assert second.pk == first.pk
    assert MuxVideo.objects.count() == 1
    assert second.status == "ready"


# The mux_sync command


def run_sync(*args):
    out = StringIO()
    call_command("mux_sync", *args, stdout=out)
    return out.getvalue()


def test_mux_sync_updates_imports_and_reports(ready_video, make_video, mux):
    ready_video.status = "preparing"
    ready_video.save()
    gone = make_video(title="Deleted at Mux", asset_id="asset-gone", status="ready")
    mux.iter_assets.return_value = iter(
        [
            asset_payload(),
            asset_payload(id="asset-new", meta={"title": "From the dashboard"}),
        ]
    )

    output = run_sync()

    assert "1 imported, 1 updated, 0 unknown assets left alone" in output
    assert f"{gone.pk} (Deleted at Mux)" in output
    ready_video.refresh_from_db()
    assert ready_video.status == "ready"
    assert MuxVideo.objects.get(asset_id="asset-new").title == "From the dashboard"
    # A record whose asset has gone is reported, never deleted.
    assert MuxVideo.objects.filter(pk=gone.pk).exists()


def test_mux_sync_no_import_leaves_unknown_assets(db, mux):
    mux.iter_assets.return_value = iter([asset_payload()])
    output = run_sync("--no-import")
    assert "0 imported, 0 updated, 1 unknown assets left alone" in output
    assert not MuxVideo.objects.exists()


def test_mux_sync_chases_uploads_it_has_not_heard_about(make_video, mux):
    video = make_video(upload_id="upload-1")
    mux.iter_assets.return_value = iter([])
    mux.get_direct_upload.return_value = {"id": "upload-1", "asset_id": "asset-1"}
    mux.get_asset.return_value = asset_payload()
    run_sync()
    video.refresh_from_db()
    assert video.status == "ready"


def test_iter_assets_pages_until_a_short_page(mux_http):
    mux_http.replies = [[{"id": "asset-0"}, {"id": "asset-1"}], [{"id": "asset-2"}]]
    assert [a["id"] for a in client.iter_assets(page_size=2)] == [
        "asset-0",
        "asset-1",
        "asset-2",
    ]
    assert [(path, options["query_params"]) for _, path, options in mux_http.calls] == [
        ("/video/v1/assets", [("limit", 2), ("page", 1)]),
        ("/video/v1/assets", [("limit", 2), ("page", 2)]),
    ]


def test_assets_are_read_as_mux_sent_them(mux_http):
    # mux-python 5.3's models drop thumbnail_time and refuse a chapters track.
    asset = asset_payload(
        thumbnail_time=7.5,
        tracks=[{"id": "t9", "type": "text", "text_type": "chapters"}],
    )
    mux_http.replies = [asset]
    assert client.get_asset("asset-1") == asset
    method, path, options = mux_http.calls[0]
    assert (method, path) == ("GET", "/video/v1/assets/{ASSET_ID}")
    assert options["path_params"] == {"ASSET_ID": "asset-1"}
    assert options["auth_settings"] == ["accessToken"]
