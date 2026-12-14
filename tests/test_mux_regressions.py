"""Regression tests for edits, uploads and asset synchronisation."""

from unittest.mock import patch

from django.urls import reverse
from wagtail.models import Collection

from wagtail_mux import client, services
from wagtail_mux.models import get_video_model

from .conftest import asset_payload
from .test_admin import admin, form, url  # noqa: F401
from .test_webhooks import post_event


def test_retry_signed_after_mux_recovers(admin, ready_video):  # noqa: F811
    edit = url("edit", ready_video.pk)
    with patch.object(client, "get_asset", side_effect=client.ApiException(status=503)):
        response = admin.post(edit, form(playback_policy="signed"))
    assert response.status_code == 200
    assert "Playback could not be changed" in response.content.decode()
    ready_video.refresh_from_db()
    assert not ready_video.is_signed
    assert ready_video.playback_id == "public-1"

    with (
        patch.object(client, "get_asset", return_value=asset_payload()),
        patch.object(
            client, "create_playback_id", return_value={"id": "sig", "policy": "signed"}
        ),
        patch.object(client, "delete_playback_id") as delete_id,
    ):
        admin.post(edit, form(playback_policy="signed"))

    ready_video.refresh_from_db()
    delete_id.assert_called_once_with("asset-1", "public-1")
    assert ready_video.is_signed and ready_video.is_playable
    assert not ready_video.public_playback_id


def test_resume_upload_after_switch_to_signed(admin, make_video, mux_http):  # noqa: F811
    video = make_video(playback_policy="public")
    origin = "https://site.example"
    mux_http.replies = [{"id": "up1", "url": "https://first.example"}]
    services.start_upload(video, origin)
    original = mux_http.calls[0][2]["body"]["new_asset_settings"]
    assert original["playback_policies"] == ["public"]

    waiting = {
        "id": "up1",
        "url": "https://first.example",
        "status": "waiting",
        "new_asset_settings": original,
    }
    fresh = {"id": "up2", "url": "https://second.example"}
    mux_http.replies = [waiting, {"status": "cancelled"}, fresh]
    admin.post(url("edit", video.pk), form(playback_policy="signed"))
    video.refresh_from_db()
    assert video.is_signed and not video.upload_id
    method, path, options = mux_http.calls[-1]
    assert (method, path) == ("PUT", "/video/v1/uploads/{UPLOAD_ID}/cancel")
    assert options["path_params"] == {"UPLOAD_ID": "up1"}
    assert services.start_upload(video, origin) == fresh["url"]
    settings = mux_http.calls[-1][2]["body"]["new_asset_settings"]
    assert settings["playback_policies"] == ["signed"]


def test_failed_cancellation_keeps_policy(admin, make_video):  # noqa: F811
    video = make_video(upload_id="up1", playback_policy="public")
    with (
        patch.object(client, "get_direct_upload", return_value={"status": "waiting"}),
        patch.object(
            client, "cancel_direct_upload", side_effect=client.ApiException(status=409)
        ),
    ):
        response = admin.post(url("edit", video.pk), form(playback_policy="signed"))
    assert response.status_code == 200
    video.refresh_from_db()
    assert video.upload_id == "up1" and not video.is_signed


def test_resume_checks_the_policy_on_the_upload_itself(make_video, mux_http):
    video = make_video(upload_id="up1", playback_policy="signed")
    mux_http.replies = [
        {
            "id": "up1",
            "status": "waiting",
            "url": "https://old.example",
            "new_asset_settings": {"playback_policies": ["public"]},
        },
        {"id": "up1", "status": "cancelled"},
        {"id": "up2", "url": "https://new.example"},
    ]
    assert services.start_upload(video, "https://site.example") == "https://new.example"


def test_collection_with_video_is_not_empty(admin, ready_video):  # noqa: F811
    collection = Collection.get_first_root_node().add_child(name="Concerts")
    ready_video.collection = collection
    ready_video.save()
    delete = reverse("wagtailadmin_collections:delete", args=[collection.pk])
    html = admin.get(delete).content.decode()
    assert "1 video" in html
    assert f"{url('index')}?collection={collection.pk}" in html
    response = admin.post(delete)
    assert get_video_model().objects.filter(pk=ready_video.pk).exists()
    assert response.status_code == 403


def test_ready_survives_delayed_created_event(client, make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    post_event(
        client, "video.asset.ready", asset_payload(), created_at="2026-12-13T15:02:00Z"
    )
    post_event(
        client,
        "video.asset.created",
        asset_payload(status="preparing", playback_ids=[]),
        created_at="2026-12-13T15:01:00Z",
    )
    video.refresh_from_db()
    assert video.is_playable and video.playback_id == "public-1"


def test_imported_asset_ignores_older_updates_after_reload(client, db):
    post_event(
        client, "video.asset.ready", asset_payload(), created_at="2026-12-13T15:02:00Z"
    )
    post_event(
        client,
        "video.asset.updated",
        asset_payload(playback_ids=[]),
        created_at="2026-12-13T15:01:00Z",
    )
    assert get_video_model().objects.get().is_playable
    post_event(
        client,
        "video.asset.updated",
        asset_payload(playback_ids=[]),
        created_at="2026-12-13T15:03:00Z",
    )
    assert not get_video_model().objects.get().is_playable


def test_ready_survives_delayed_created_event_without_timestamp(client, ready_video):
    post_event(
        client,
        "video.asset.created",
        asset_payload(status="preparing", playback_ids=[]),
    )
    ready_video.refresh_from_db()
    assert ready_video.is_playable


def test_poll_preserves_an_edit_made_while_fetching(make_video):
    video = make_video(asset_id="asset-1", status="preparing")

    def edit_during_fetch(asset_id):
        get_video_model().objects.filter(pk=video.pk).update(title="New title")
        return asset_payload(id=asset_id)

    with patch.object(client, "get_asset", side_effect=edit_during_fetch):
        services.refresh_video(video)
    video.refresh_from_db()
    assert video.title == "New title"
    assert video.is_playable


def test_signed_import_without_keys_preserves_listing(admin, settings):  # noqa: F811
    settings.MUX_SIGNING_KEY_ID = None
    settings.MUX_SIGNING_PRIVATE_KEY = None
    video, _ = services.sync_asset(
        asset_payload(playback_ids=[{"policy": "signed", "id": "sig"}])
    )
    assert "Preview unavailable" in admin.get(url("index")).content.decode()
    assert (
        "Preview unavailable"
        in admin.get(reverse("mux_video_chooser:choose")).json()["html"]
    )
    assert "MUX_SIGNING_KEY_ID" in admin.get(url("edit", video.pk)).content.decode()
    assert not video.get_thumbnail_url()


def test_save_repairs_missing_playback_id(admin, make_video):  # noqa: F811
    # The edit screen directs the editor to save the form with the desired policy.
    video = make_video(asset_id="asset-1", status="ready", playback_policy="public")
    with (
        patch.object(client, "get_asset", return_value=asset_payload(playback_ids=[])),
        patch.object(
            client,
            "create_playback_id",
            return_value={"id": "new-public", "policy": "public"},
        ),
    ):
        admin.post(url("edit", video.pk), form(playback_policy="public"))
    video.refresh_from_db()
    assert video.is_playable


def test_save_poster_and_policy_together(admin, ready_video):  # noqa: F811
    ready_video.thumbnail_time = 1.0
    ready_video.save()
    with (
        patch.object(
            client, "get_asset", return_value=asset_payload(thumbnail_time=1.0)
        ),
        patch.object(
            client, "create_playback_id", return_value={"id": "sig", "policy": "signed"}
        ),
        patch.object(client, "delete_playback_id"),
        patch.object(client, "set_thumbnail_time") as push,
    ):
        admin.post(
            url("edit", ready_video.pk),
            form(playback_policy="signed", thumbnail_time=5.0),
        )
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time == 5.0
    push.assert_called_once_with("asset-1", 5.0)


def test_import_valid_mux_title_fits_video_model(db):
    video, _ = services.sync_asset(asset_payload(meta={"title": "T" * 512}))
    assert video.title == "T" * video._meta.get_field("title").max_length
    video.full_clean()


def test_retry_removes_remaining_public_id(admin, signed_video, mux_http):  # noqa: F811
    signed_video.public_playback_id = "still-public"
    signed_video.save()
    mux_http.replies = [
        asset_payload(
            id=signed_video.asset_id,
            playback_ids=[
                {"policy": "signed", "id": signed_video.signed_playback_id},
                {"policy": "public", "id": signed_video.public_playback_id},
            ],
        ),
        None,
    ]
    admin.post(
        url("edit", signed_video.pk),
        form(title=signed_video.title, playback_policy="signed"),
    )
    signed_video.refresh_from_db()
    assert [method for method, _, _ in mux_http.calls] == ["GET", "DELETE"]
    assert signed_video.is_playable and not signed_video.public_playback_id


def test_policy_change_when_upload_just_finished(admin, make_video, mux_http):  # noqa: F811
    video = make_video(upload_id="up1")
    mux_http.replies = [
        {"id": "up1", "asset_id": "asset-1", "status": "asset_created"},
        asset_payload(),
        {"id": "sig", "policy": "signed"},
        None,
    ]
    admin.post(url("edit", video.pk), form(playback_policy="signed"))
    video.refresh_from_db()
    assert video.asset_id == "asset-1"
    assert video.playback_id == "sig"
    assert not video.public_playback_id
    assert [method for method, _, _ in mux_http.calls] == [
        "GET",
        "GET",
        "POST",
        "DELETE",
    ]


def test_poll_does_not_undo_a_simultaneous_poster_edit(ready_video):
    def edit_during_fetch(asset_id):
        changed = get_video_model().objects.get(asset_id=asset_id)
        changed.thumbnail_time = 9
        changed.save()
        return asset_payload(thumbnail_time=1)

    with patch.object(client, "get_asset", side_effect=edit_during_fetch):
        services.refresh_video(ready_video)
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time == 9
