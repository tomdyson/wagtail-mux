from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from wagtail_mux import client as mux_client
from wagtail_mux import services
from wagtail_mux.models import get_video_model

from .conftest import asset_payload

MuxVideo = get_video_model()


@pytest.fixture
def admin(client, db):
    user = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw")
    client.force_login(user)
    return client


def url(name, *args):
    return reverse(f"mux_videos:{name}", args=args)


def form(**fields):
    """What the add and edit forms post."""
    from wagtail.models import Collection

    data = {
        "title": "Purcell chaconne",
        "playback_policy": "public",
        "thumbnail_time": "",
        "collection": Collection.get_first_root_node().pk,
    }
    data.update(fields)
    return data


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
    response = admin.post(url("add"), form(title="Choros no.1"))
    video = MuxVideo.objects.get()
    assert response.status_code == 302
    assert response.url == url("upload", video.pk)
    assert (video.title, video.status, video.asset_id) == ("Choros no.1", "waiting", "")
    assert video.uploaded_by_user.username == "admin"


def test_signed_policy_needs_a_signing_key(admin, settings):
    settings.MUX_SIGNING_PRIVATE_KEY = None
    response = admin.post(url("add"), form(title="Private", playback_policy="signed"))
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
            url("edit", ready_video.pk), form(playback_policy="signed")
        )
    assert response.status_code == 302
    set_policy.assert_called_once()
    ready_video.refresh_from_db()
    assert ready_video.playback_policy == "signed"


def test_saving_without_changes_calls_mux_for_nothing(admin, ready_video):
    response = admin.post(url("edit", ready_video.pk), form())
    assert response.status_code == 302
    # no_calls_to_mux would have failed this test had anything been sent.


def test_changing_the_title_relabels_the_asset_at_mux(admin, ready_video):
    with (
        mock.patch.object(mux_client, "update_asset_meta") as update_meta,
        mock.patch.object(services, "set_playback_policy") as set_policy,
    ):
        admin.post(url("edit", ready_video.pk), form(title="Chaconne in G minor"))
    set_policy.assert_not_called()
    update_meta.assert_called_once()
    assert update_meta.call_args.args[0].title == "Chaconne in G minor"


def test_title_of_a_video_with_no_asset_stays_local(admin, make_video):
    video = make_video()
    admin.post(url("edit", video.pk), form(title="Renamed before upload"))
    video.refresh_from_db()
    assert video.title == "Renamed before upload"


def test_setting_and_clearing_the_poster_time_tells_mux(admin, ready_video):
    with mock.patch.object(mux_client, "set_thumbnail_time") as set_time:
        admin.post(url("edit", ready_video.pk), form(thumbnail_time="12.5"))
        admin.post(url("edit", ready_video.pk), form(thumbnail_time=""))
    assert set_time.call_args_list == [
        mock.call("asset-1", 12.5),
        mock.call("asset-1", None),
    ]
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time is None


def test_poster_time_must_fall_inside_the_video(admin, ready_video):
    response = admin.post(url("edit", ready_video.pk), form(thumbnail_time="400"))
    assert response.status_code == 200
    assert "must fall inside the video" in response.content.decode()
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time is None


def test_poster_time_is_kept_here_even_if_mux_refuses_it(admin, ready_video):
    with mock.patch.object(
        mux_client, "set_thumbnail_time", side_effect=mux_client.ApiException(status=400)
    ):
        response = admin.post(
            url("edit", ready_video.pk), form(thumbnail_time="12.5"), follow=True
        )
    assert "Mux did not accept it" in response.content.decode()
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time == 12.5


def test_poster_time_waits_while_the_video_is_still_processing(admin, make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    with mock.patch.object(mux_client, "set_thumbnail_time") as set_time:
        admin.post(url("edit", video.pk), form(thumbnail_time="3"))
    set_time.assert_not_called()
    video.refresh_from_db()
    assert video.thumbnail_time == 3


def test_edit_page_shows_where_the_video_came_from(admin, ready_video):
    ready_video.source_filename = "03 Lachrimae Pavane - Dowland.mov"
    ready_video.uploaded_by_user = get_user_model().objects.get(username="admin")
    ready_video.save()
    html = admin.get(url("edit", ready_video.pk)).content.decode()
    assert "03 Lachrimae Pavane - Dowland.mov" in html
    assert "by admin" in html


def test_refresh_button_checks_with_mux(admin, ready_video):
    with mock.patch.object(
        mux_client, "get_asset", return_value=asset_payload(duration=400)
    ):
        response = admin.post(url("refresh", ready_video.pk))
    assert response.url == url("edit", ready_video.pk)
    ready_video.refresh_from_db()
    assert ready_video.duration == 400


# Remembering the uploaded file's name


def test_status_post_records_the_file_name_once(admin, make_video):
    video = make_video(upload_id="upload-1")
    waiting = {"id": "upload-1", "status": "waiting"}
    with mock.patch.object(mux_client, "get_direct_upload", return_value=waiting):
        admin.post(url("status", video.pk), {"filename": "01 Choros no.1.mov"})
        admin.post(url("status", video.pk), {"filename": "something-else.mov"})
    video.refresh_from_db()
    assert video.source_filename == "01 Choros no.1.mov"


def test_upload_page_sends_the_file_name(admin, make_video):
    with mock.patch.object(
        mux_client, "create_direct_upload", return_value={"id": "u", "url": "https://up"}
    ):
        html = admin.get(url("upload", make_video().pk)).content.decode()
    assert "uploadstart" in html
    assert "filename: file.name" in html


# A site's own video model


custom_model = pytest.mark.skipif(
    MuxVideo._meta.label != "testapp.CustomVideo",
    reason="needs the test project's custom video model",
)


def test_everything_uses_the_configured_model(admin, settings):
    from wagtail_mux.viewsets import mux_video_chooser_viewset, mux_video_viewset

    assert MuxVideo._meta.label == settings.WAGTAIL_MUX_VIDEO_MODEL
    assert mux_video_viewset.model is MuxVideo
    assert mux_video_chooser_viewset.model is MuxVideo


@custom_model
def test_custom_model_fields_are_on_both_forms(admin, ready_video):
    assert 'name="credit"' in admin.get(url("add")).content.decode()
    assert 'name="credit"' in admin.get(url("edit", ready_video.pk)).content.decode()
    admin.post(url("add"), form(title="With a credit", credit="Filmed by Tom"))
    assert MuxVideo.objects.get(title="With a credit").credit == "Filmed by Tom"


@custom_model
def test_webhooks_import_into_the_custom_model(db):
    video, created = services.sync_asset(asset_payload(id="asset-custom"))
    assert created
    assert type(video).__name__ == "CustomVideo"


# Collections


def test_videos_can_be_filed_and_filtered_by_collection(admin, ready_video, make_video):
    from wagtail.models import Collection

    concerts = Collection.get_first_root_node().add_child(name="Concerts")
    filed = make_video(title="Filed away", collection=concerts)
    html = admin.get(url("index"), {"collection": concerts.pk}).content.decode()
    assert "Filed away" in html
    assert "Purcell chaconne" not in html
    assert 'name="collection"' in admin.get(url("edit", ready_video.pk)).content.decode()
    admin.post(url("edit", ready_video.pk), form(collection=concerts.pk))
    ready_video.refresh_from_db()
    assert ready_video.collection == concerts
    assert filed.collection == concerts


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


def test_collection_field_is_hidden_when_there_is_only_one(admin, ready_video):
    assert 'name="collection"' not in admin.get(url("add")).content.decode()
    response = admin.post(url("add"), {"title": "No collection posted", "playback_policy": "public"})
    assert response.status_code == 302
    assert MuxVideo.objects.get(title="No collection posted").collection.is_root()
