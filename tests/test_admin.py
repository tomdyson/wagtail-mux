from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from wagtail_mux import client as mux_client
from wagtail_mux import services
from wagtail_mux.models import MuxVideo

from .conftest import asset_payload


@pytest.fixture
def admin(client, db):
    user = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    client.force_login(user)
    return client


def url(name, *args):
    return reverse(f"mux_videos:{name}", args=args)


# Listing


def test_index_lists_videos_with_thumbnail_and_status(admin, ready_video, make_video):
    make_video(title="Not uploaded yet")
    response = admin.get(url("index"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Purcell chaconne" in html
    assert "https://image.mux.com/public-1/thumbnail.jpg?width=320" in html
    assert "Waiting for a file" in html
    assert "0:05:12" in html


def test_index_search_finds_by_title(admin, ready_video, make_video):
    make_video(title="Silent Night")
    response = admin.get(url("index"), {"q": "silent"})
    html = response.content.decode()
    assert "Silent Night" in html
    assert "Purcell chaconne" not in html


def test_menu_has_a_videos_item(admin):
    response = admin.get(reverse("wagtailadmin_home"))
    assert url("index") in response.content.decode()


# Adding and uploading


def test_add_creates_a_waiting_video_and_goes_to_the_upload_page(admin):
    response = admin.post(
        url("add"), {"title": "Choros no.1", "playback_policy": "public", "tags": ""}
    )
    video = MuxVideo.objects.get()
    assert response.status_code == 302
    assert response.url == url("upload", video.pk)
    assert (video.title, video.status, video.asset_id) == ("Choros no.1", "waiting", "")


def test_signed_policy_needs_a_signing_key(admin, settings):
    settings.MUX_SIGNING_PRIVATE_KEY = None
    response = admin.post(
        url("add"), {"title": "Private", "playback_policy": "signed", "tags": ""}
    )
    assert response.status_code == 200
    assert "MUX_SIGNING_KEY_ID" in response.content.decode()
    assert not MuxVideo.objects.exists()


def test_new_video_defaults_to_the_policy_setting(admin, settings):
    settings.MUX_PLAYBACK_POLICY = "signed"
    response = admin.get(url("add"))
    assert 'value="signed" selected' in response.content.decode().replace(
        "selected>", "selected"
    )


def test_upload_page_hands_the_browser_a_mux_upload_address(admin, make_video):
    video = make_video()
    with mock.patch.object(
        mux_client,
        "create_direct_upload",
        return_value={"id": "upload-1", "url": "https://storage.example/u/1?token=x"},
    ) as create:
        response = admin.get(url("upload", video.pk))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'endpoint="https://storage.example/u/1?token=x"' in html
    assert url("status", video.pk) in html
    # Mux is told to accept the file only from this admin's own origin.
    assert create.call_args.args[1] == "http://testserver"


def test_upload_page_uses_the_cors_origin_setting(admin, make_video, settings):
    settings.MUX_UPLOAD_CORS_ORIGIN = "https://cms.example"
    with mock.patch.object(
        mux_client, "create_direct_upload", return_value={"id": "u", "url": "https://up"}
    ) as create:
        admin.get(url("upload", make_video().pk))
    assert create.call_args.args[1] == "https://cms.example"


def test_upload_page_explains_a_mux_failure(admin, make_video):
    video = make_video()
    with mock.patch.object(
        mux_client,
        "create_direct_upload",
        side_effect=mux_client.ApiException(status=401, reason="Unauthorized"),
    ):
        response = admin.get(url("upload", video.pk))
    html = response.content.decode()
    assert response.status_code == 200
    assert "could not be started" in html
    assert "refused the access token" in html
    assert "<mux-uploader" not in html


def test_upload_page_explains_missing_credentials(admin, make_video, settings):
    settings.MUX_TOKEN_ID = None
    response = admin.get(url("upload", make_video().pk))
    assert "MUX_TOKEN_ID" in response.content.decode()


def test_upload_page_redirects_when_the_video_already_has_a_file(admin, ready_video):
    response = admin.get(url("upload", ready_video.pk))
    assert response.status_code == 302
    assert response.url == url("edit", ready_video.pk)


# Status polling


def test_status_post_asks_mux_and_reports_ready(admin, make_video):
    video = make_video(upload_id="upload-1")
    with (
        mock.patch.object(
            mux_client,
            "get_direct_upload",
            return_value={"id": "upload-1", "asset_id": "asset-1"},
        ),
        mock.patch.object(mux_client, "get_asset", return_value=asset_payload()),
    ):
        response = admin.post(url("status", video.pk))
    data = response.json()
    assert data["ready"] is True
    assert data["status"] == "ready"
    assert data["thumbnail_url"].startswith("https://image.mux.com/public-1/")
    assert data["edit_url"] == url("edit", video.pk)


def test_status_get_never_calls_mux(admin, make_video):
    video = make_video(upload_id="upload-1")
    with mock.patch.object(services, "refresh_video") as refresh:
        response = admin.get(url("status", video.pk))
    refresh.assert_not_called()
    assert response.json()["status"] == "waiting"


def test_status_reports_a_mux_failure(admin, make_video):
    video = make_video(upload_id="upload-1")
    with mock.patch.object(
        mux_client, "get_direct_upload", side_effect=mux_client.ApiException(status=500)
    ):
        response = admin.post(url("status", video.pk))
    assert response.status_code == 502
    assert "Mux" in response.json()["error"]


# Editing


def test_edit_page_shows_a_player_and_details(admin, ready_video):
    response = admin.get(url("edit", ready_video.pk))
    html = response.content.decode()
    assert response.status_code == 200
    assert 'playback-id="public-1"' in html
    assert "asset-1" in html
    assert "mux-player" in html


def test_edit_page_offers_upload_for_a_waiting_video(admin, make_video):
    video = make_video()
    html = admin.get(url("edit", video.pk)).content.decode()
    assert url("upload", video.pk) in html
    assert "<mux-player" not in html


def test_changing_policy_on_edit_changes_it_at_mux(admin, ready_video):
    with mock.patch.object(services, "set_playback_policy") as set_policy:
        response = admin.post(
            url("edit", ready_video.pk),
            {
                "title": "Purcell chaconne",
                "playback_policy": "signed",
                "thumbnail_time": "",
                "tags": "",
            },
        )
    assert response.status_code == 302
    set_policy.assert_called_once()
    ready_video.refresh_from_db()
    assert ready_video.playback_policy == "signed"


def test_editing_the_title_alone_does_not_call_mux(admin, ready_video):
    with mock.patch.object(services, "set_playback_policy") as set_policy:
        admin.post(
            url("edit", ready_video.pk),
            {
                "title": "Chaconne in G minor",
                "playback_policy": "public",
                "thumbnail_time": "12.5",
                "tags": "purcell, baroque",
            },
        )
    set_policy.assert_not_called()
    ready_video.refresh_from_db()
    assert ready_video.title == "Chaconne in G minor"
    assert ready_video.thumbnail_time == 12.5
    assert sorted(t.name for t in ready_video.tags.all()) == ["baroque", "purcell"]


def test_refresh_button_checks_with_mux(admin, ready_video):
    with mock.patch.object(
        mux_client, "get_asset", return_value=asset_payload(duration=400)
    ):
        response = admin.post(url("refresh", ready_video.pk))
    assert response.url == url("edit", ready_video.pk)
    ready_video.refresh_from_db()
    assert ready_video.duration == 400


# Deleting


def test_delete_warns_then_deletes_the_asset_at_mux(admin, ready_video):
    assert "also be deleted from Mux" in admin.get(
        url("delete", ready_video.pk)
    ).content.decode()
    with mock.patch.object(mux_client, "delete_asset") as delete_asset:
        response = admin.post(url("delete", ready_video.pk))
    assert response.status_code == 302
    delete_asset.assert_called_once_with("asset-1")
    assert not MuxVideo.objects.exists()


def test_delete_leaves_mux_alone_when_the_setting_is_off(admin, ready_video, settings):
    settings.MUX_DELETE_ASSET_ON_DELETE = False
    assert "also be deleted from Mux" not in admin.get(
        url("delete", ready_video.pk)
    ).content.decode()
    with mock.patch.object(mux_client, "delete_asset") as delete_asset:
        admin.post(url("delete", ready_video.pk))
    delete_asset.assert_not_called()
    assert not MuxVideo.objects.exists()


def test_delete_goes_ahead_if_the_asset_is_already_gone(admin, ready_video):
    with mock.patch.object(
        mux_client, "delete_asset", side_effect=mux_client.NotFoundException(status=404)
    ):
        admin.post(url("delete", ready_video.pk))
    assert not MuxVideo.objects.exists()


def test_delete_is_abandoned_if_mux_fails(admin, ready_video):
    with mock.patch.object(
        mux_client, "delete_asset", side_effect=mux_client.ApiException(status=500)
    ):
        response = admin.post(url("delete", ready_video.pk))
    assert response.status_code == 302
    assert MuxVideo.objects.filter(pk=ready_video.pk).exists()


def test_delete_of_a_video_with_no_asset_does_not_call_mux(admin, make_video):
    video = make_video()
    with mock.patch.object(mux_client, "delete_asset") as delete_asset:
        admin.post(url("delete", video.pk))
    delete_asset.assert_not_called()
    assert not MuxVideo.objects.exists()


# Permissions


def test_anonymous_visitors_are_sent_to_log_in(client, ready_video):
    for name in ("index", "add"):
        assert client.get(url(name)).status_code == 302
    for name in ("edit", "upload", "status", "delete"):
        response = client.get(url(name, ready_video.pk))
        assert response.status_code == 302
        assert "login" in response.url


def test_editor_without_video_permissions_is_refused(client, make_video, db):
    user = get_user_model().objects.create_user("editor", "e@example.com", "pw")
    user.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(user)
    video = make_video()
    for response in (
        client.get(url("upload", video.pk)),
        client.post(url("status", video.pk)),
        client.post(url("refresh", video.pk)),
        client.post(url("delete", video.pk)),
    ):
        assert response.status_code in (302, 403)
        if response.status_code == 302:
            assert response.url == reverse("wagtailadmin_home")
    assert MuxVideo.objects.filter(pk=video.pk).exists()


# Chooser


def test_chooser_lists_videos(admin, ready_video):
    response = admin.get(reverse("mux_video_chooser:choose"))
    assert response.status_code == 200
    html = response.json()["html"]
    assert "Purcell chaconne" in html
    assert "image.mux.com/public-1" in html


def test_chooser_search(admin, ready_video, make_video):
    make_video(title="Silent Night")
    response = admin.get(reverse("mux_video_chooser:choose_results"), {"q": "silent"})
    html = response.content.decode()
    assert "Silent Night" in html
    assert "Purcell chaconne" not in html


def test_chosen_returns_the_video(admin, ready_video):
    response = admin.get(reverse("mux_video_chooser:chosen", args=[ready_video.pk]))
    result = response.json()["result"]
    assert result["id"] == str(ready_video.pk)
    assert result["title"] == "Purcell chaconne"
    assert result["edit_url"] == url("edit", ready_video.pk)


def test_page_editor_uses_the_chooser_for_field_and_block(admin):
    from wagtail.models import Page

    root = Page.objects.get(depth=1)
    response = admin.get(
        reverse("wagtailadmin_pages:add", args=["testapp", "videopage", root.pk])
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert reverse("mux_video_chooser:choose") in html
    assert "Choose a video" in html
