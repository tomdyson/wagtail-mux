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
    assert "No file yet" in html  # where a thumbnail would be
    assert '<span class="mux-thumb__duration">5:12</span>' in html
    assert "w-status--primary" in html  # ready
    assert "mux-status--waiting" in html


def test_index_says_what_each_video_is_waiting_for(admin, make_video):
    make_video(title="Processing", status="preparing", asset_id="a2")
    make_video(
        title="Broken", status="errored", asset_id="a3", error_message="No video track"
    )
    make_video(
        title="Spoken",
        status="ready",
        asset_id="a4",
        public_playback_id="p4",
        caption_language="en",
        caption_status="preparing",
    )
    html = admin.get(url("index")).content.decode()
    assert "mux-thumb--preparing" in html
    assert "mux-status--errored" in html
    assert "No video track" in html
    assert "English (being written)" in html


def test_admin_loads_the_package_stylesheet_everywhere(admin):
    from django.urls import reverse as django_reverse

    html = admin.get(django_reverse("wagtailadmin_home")).content.decode()
    assert "wagtail_mux/css/admin.css" in html


@pytest.mark.parametrize(
    "seconds, shown",
    [(None, ""), (15.1, "0:15"), (312.4, "5:12"), (3765, "1:02:45")],
)
def test_lengths_read_like_a_player(db, seconds, shown):
    assert MuxVideo(duration=seconds).duration_display == shown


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


UPLOAD = {"HTTP_X_MUX_UPLOAD": "1"}  # how the add page's script posts the form


def test_add_page_has_the_form_and_the_upload_box_together(admin):
    html = admin.get(url("add")).content.decode()
    assert "<mux-uploader" in html
    assert "wagtail_mux/js/uploader.js" in html
    assert f'data-create-url="{url("add")}"' in html
    assert "Leave blank to use the file" in html


def test_choosing_a_file_creates_the_video_and_returns_where_to_send_it(admin):
    with mock.patch.object(
        mux_client,
        "create_direct_upload",
        return_value={"id": "upload-1", "url": "https://storage.example/u/1"},
    ) as create:
        response = admin.post(url("add"), form(title="Choros no.1"), **UPLOAD)
    video = MuxVideo.objects.get()
    assert response.status_code == 200
    assert response.json() == {
        "upload_url": "https://storage.example/u/1",
        "id": video.pk,
        "edit_url": url("edit", video.pk),
        "status_url": url("status", video.pk),
    }
    assert (video.title, video.status, video.upload_id) == (
        "Choros no.1",
        "waiting",
        "upload-1",
    )
    assert video.uploaded_by_user.username == "admin"
    # Mux is told to accept the file only from this admin's own origin.
    assert create.call_args.args[1] == "http://testserver"


def test_choosing_a_file_with_a_bad_form_explains_and_creates_nothing(admin, settings):
    settings.MUX_SIGNING_KEY_ID = None
    response = admin.post(
        url("add"), form(title="Private", playback_policy="signed"), **UPLOAD
    )
    assert response.status_code == 400
    errors = response.json()["errors"]
    assert "MUX_SIGNING_KEY_ID" in errors["Playback"][0]
    assert not MuxVideo.objects.exists()


def test_choosing_a_file_when_mux_is_down_keeps_the_video_for_later(admin):
    with mock.patch.object(
        mux_client,
        "create_direct_upload",
        side_effect=mux_client.ApiException(status=500),
    ):
        response = admin.post(url("add"), form(title="Choros no.1"), **UPLOAD)
    video = MuxVideo.objects.get()
    assert response.status_code == 502
    data = response.json()
    assert "could not be started" in data["error"]
    assert data["edit_url"] == url("edit", video.pk)
    assert "upload_url" not in data


def test_saving_the_add_form_without_a_file_goes_to_the_video(admin):
    response = admin.post(url("add"), form(title="Choros no.1"))
    video = MuxVideo.objects.get()
    assert response.status_code == 302
    assert response.url == url("edit", video.pk)
    assert (video.title, video.status, video.asset_id) == ("Choros no.1", "waiting", "")
    assert video.uploaded_by_user.username == "admin"


def test_a_video_needs_a_title_unless_the_file_supplies_one(admin, ready_video):
    response = admin.post(url("add"), form(title=""))
    assert response.status_code == 200
    assert "Give the video a title." in response.content.decode()
    assert MuxVideo.objects.count() == 1
    # On the edit form it is required as usual.
    response = admin.post(url("edit", ready_video.pk), form(title=""))
    assert response.status_code == 200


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
    assert 'data-upload-url="https://storage.example/u/1?token=x"' in html
    assert f'data-status-url="{url("status", video.pk)}"' in html
    assert f'data-edit-url="{url("edit", video.pk)}"' in html
    assert "wagtail_mux/js/uploader.js" in html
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


def test_upload_script_sends_the_file_name_and_fills_a_blank_title():
    from django.contrib.staticfiles import finders

    script = open(finders.find("wagtail_mux/js/uploader.js")).read()
    assert "filename: file.name" in script
    assert "titleFrom(file.name)" in script


# The edit screen following a video Mux is still working on


def edit_root(admin, video):
    html = admin.get(url("edit", video.pk)).content.decode()
    return html[html.index("data-mux-edit") :].split(">", 1)[0], html


def test_edit_page_watches_a_video_that_is_still_processing(admin, make_video):
    video = make_video(status="preparing", asset_id="a1")
    root, html = edit_root(admin, video)
    assert 'data-watch="true"' in root
    assert f'data-status-url="{url("status", video.pk)}"' in root
    assert "Mux is processing this video." in html


def test_edit_page_watches_captions_being_written(admin, ready_video):
    ready_video.caption_language = "en"
    ready_video.caption_status = "preparing"
    ready_video.save()
    root, html = edit_root(admin, ready_video)
    assert 'data-watch="true"' in root


def test_edit_page_of_a_settled_video_does_not_poll(admin, ready_video, make_video):
    root, html = edit_root(admin, ready_video)
    assert 'data-watch="false"' in root
    assert "Use this frame as the poster" in html
    assert f'data-mux-copy="{ready_video.playback_id}"' in html
    root, html = edit_root(admin, make_video())
    assert 'data-watch="false"' in root
    assert "This video has no file yet." in html


def test_edit_page_right_after_an_upload_says_the_file_is_arriving(admin, make_video):
    video = make_video(upload_id="upload-1", source_filename="set-one.mov")
    root, html = edit_root(admin, video)
    assert 'data-watch="true"' in root
    assert "Mux is receiving set-one.mov." in html
    assert "This video has no file yet." not in html


def test_status_changes_its_state_when_the_screen_would_change(admin, ready_video):
    before = admin.get(url("status", ready_video.pk)).json()["state"]
    ready_video.caption_status = "preparing"
    ready_video.caption_language = "en"
    ready_video.save()
    after = admin.get(url("status", ready_video.pk)).json()["state"]
    assert before != after


def test_status_post_asks_mux_while_captions_are_being_written(admin, ready_video):
    ready_video.caption_language = "en"
    ready_video.caption_status = "preparing"
    ready_video.save()
    with mock.patch.object(services, "refresh_video") as refresh:
        admin.post(url("status", ready_video.pk))
    refresh.assert_called_once()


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


# The chooser: what a chosen video looks like, and uploading from inside it


def chooser_url(name, *args):
    return reverse(f"mux_video_chooser:{name}", args=args)


def test_chosen_video_comes_back_with_a_thumbnail_and_its_length(admin, ready_video):
    response = admin.get(chooser_url("chosen", ready_video.pk))
    result = response.json()["result"]
    assert result["title"] == "Purcell chaconne"
    assert result["preview"] == {
        "url": "https://image.mux.com/public-1/thumbnail.jpg?width=320",
        "note": "5:12",
        "status_url": "",
    }


@pytest.mark.parametrize(
    "fields, note",
    [
        ({}, "No file yet"),
        ({"upload_id": "u1", "source_filename": "a.mov"}, "Uploading"),
        ({"status": "preparing", "asset_id": "a1"}, "Processing"),
        ({"status": "errored", "asset_id": "a1"}, "Failed"),
        (
            {
                "status": "ready",
                "asset_id": "a1",
                "public_playback_id": "p1",
                "audio_only": True,
                "duration": 14,
            },
            "Audio · 0:14",
        ),
    ],
)
def test_chosen_video_that_cannot_play_yet_says_why(make_video, fields, note):
    from wagtail_mux.widgets import chooser_preview

    preview = chooser_preview(make_video(**fields))
    assert (preview["url"], preview["note"]) == ("", note)


def test_chosen_video_still_at_mux_says_where_to_ask_about_it(make_video, admin):
    from wagtail_mux.widgets import chooser_preview

    video = make_video(status="preparing", asset_id="a1")
    assert chooser_preview(video)["status_url"] == url("status", video.pk)
    # Nothing to follow for one with no file, or one that has failed.
    assert chooser_preview(make_video())["status_url"] == ""
    failed = make_video(status="errored", asset_id="a2")
    assert chooser_preview(failed)["status_url"] == ""

    # The answer carries what the widget should now show.
    with mock.patch.object(services, "refresh_video"):
        data = admin.post(url("status", video.pk)).json()
    assert data["preview"]["note"] == "Processing"
    video.status = "ready"
    video.public_playback_id = "p1"
    video.duration = 61
    video.save()
    data = admin.get(url("status", video.pk)).json()
    assert data["preview"] == {
        "url": "https://image.mux.com/p1/thumbnail.jpg?width=320",
        "note": "1:01",
        "status_url": "",
    }


def test_chooser_widget_marks_a_video_to_follow(make_video):
    from wagtail_mux.viewsets import mux_video_chooser_viewset

    video = make_video(status="preparing", asset_id="a1")
    widget = mux_video_chooser_viewset.widget_class()
    html = widget.render("video", video.pk, attrs={"id": "id_video"})
    assert f'data-status-url="{url("status", video.pk)}"' in html


def test_chooser_widget_renders_the_chosen_video_with_its_thumbnail(ready_video):
    from wagtail_mux.viewsets import mux_video_chooser_viewset

    widget = mux_video_chooser_viewset.widget_class()
    html = widget.render("video", ready_video.pk, attrs={"id": "id_video"})
    assert 'src="https://image.mux.com/public-1/thumbnail.jpg?width=320"' in html
    assert '<div class="mux-chooser__note" data-mux-chooser-note data-status-url="">5:12</div>' in html
    assert 'new MuxVideoChooser("id_video"' in html
    media = str(widget.media)
    assert "wagtail_mux/js/chooser.js" in media
    assert "wagtail_mux/js/uploader.js" in media


def test_chooser_block_uses_the_same_widget_through_telepath():
    from wagtail.admin.telepath import JSContext

    from wagtail_mux.blocks import MuxVideoChooserBlock

    context = JSContext()
    packed = context.pack(MuxVideoChooserBlock().widget)
    assert packed["_type"] == "wagtail_mux.widgets.MuxVideoChooser"
    assert "wagtail_mux/js/chooser.js" in str(context.media)


def test_chooser_has_an_upload_tab_with_the_upload_box(admin):
    html = admin.get(chooser_url("choose")).json()["html"]
    assert "Upload" in html
    assert "<mux-uploader" in html
    assert 'data-then="choose"' in html
    assert f'data-create-url="{url("add")}"' in html
    assert 'name="uploaded_video"' in html


def test_upload_tab_chooses_the_video_its_upload_box_created(admin, make_video):
    video = make_video(title="Just uploaded", upload_id="u1", source_filename="a.mov")
    response = admin.post(chooser_url("create"), {"uploaded_video": video.pk})
    data = response.json()
    assert data["step"] == "chosen"
    assert data["result"]["id"] == str(video.pk)
    assert data["result"]["preview"]["note"] == "Uploading"
    assert MuxVideo.objects.count() == 1


def test_upload_tab_without_a_file_makes_a_video_to_upload_to_later(admin):
    response = admin.post(chooser_url("create"), form(title="For later"))
    data = response.json()
    assert data["step"] == "chosen"
    video = MuxVideo.objects.get()
    assert (video.title, video.status) == ("For later", "waiting")
    assert video.uploaded_by_user.username == "admin"
    assert data["result"]["preview"]["note"] == "No file yet"


def test_upload_tab_shows_the_form_again_when_it_is_wrong(admin):
    response = admin.post(chooser_url("create"), form(title=""))
    data = response.json()
    assert data["step"] == "reshow_creation_form"
    assert "Give the video a title." in data["htmlFragment"]
    assert "<mux-uploader" in data["htmlFragment"]
