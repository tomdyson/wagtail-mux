"""The videos routes in Wagtail's API v3, and how videos read in page output.

None of these reach Mux: ``mux_http`` stands in for its replies, and
``mock.patch.object`` for a call that fails.
"""

import json
from unittest import mock

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from wagtail.models import Collection, Page

from wagtail_mux import client as mux_client
from wagtail_mux.models import get_video_model

from .conftest import asset_payload

pytestmark = pytest.mark.skipif(
    not settings.TEST_API, reason="Wagtail's API v3 is not installed"
)

API = "/api/v3-preview"
VIDEOS = f"{API}/mux-videos/"


def video_url(video, action=None):
    url = f"{VIDEOS}{video.pk}/"
    return f"{url}actions/{action}/" if action else url


def make_token(user):
    from wagtail.models import APIToken

    _, plaintext = APIToken.create_token(user=user, name="test")
    return plaintext


class ApiClient:
    """The test client, sending a bearer token and JSON."""

    def __init__(self, client, token=None):
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def get(self, url, **params):
        return self.client.get(url, params, headers=self.headers)

    def post(self, url, data=None):
        return self.client.post(
            url, json.dumps(data or {}), "application/json", headers=self.headers
        )

    def patch(self, url, data):
        return self.client.patch(
            url, json.dumps(data), "application/json", headers=self.headers
        )

    def delete(self, url):
        return self.client.delete(url, headers=self.headers)


@pytest.fixture
def superuser(db):
    return get_user_model().objects.create_superuser("api", "api@example.com", "pw")


@pytest.fixture
def api(client, superuser):
    return ApiClient(client, make_token(superuser))


@pytest.fixture
def user_with(client, db):
    """An API client whose user has only the given video permissions."""

    def make(*actions):
        user = get_user_model().objects.create_user("editor", "e@example.com", "pw")
        model = get_video_model()
        for action in actions:
            codename = f"{action}_{model._meta.model_name}"
            user.user_permissions.add(
                Permission.objects.get(
                    codename=codename, content_type__app_label=model._meta.app_label
                )
            )
        # Admin access, as an editor would have; it grants nothing here.
        user.user_permissions.add(Permission.objects.get(codename="access_admin"))
        return ApiClient(client, make_token(user))

    return make


@pytest.fixture
def waiting_video(make_video):
    return make_video(title="Waiting video")


def upload_reply(**overrides):
    reply = {
        "id": "upload-1",
        "url": "https://storage.example.com/upload-1",
        "status": "waiting",
    }
    reply.update(overrides)
    return reply


# Every route needs a token and the model's permission


def all_routes(video):
    return [
        ("get", VIDEOS, None),
        ("get", video_url(video), None),
        ("post", VIDEOS, {"title": "New"}),
        ("patch", video_url(video), {"title": "Changed"}),
        ("delete", video_url(video), None),
        ("post", video_url(video, "refresh"), None),
        ("post", video_url(video, "upload"), None),
    ]


def call(api, method, url, data):
    if method in ("get", "delete"):
        return getattr(api, method)(url)
    return getattr(api, method)(url, data)


def test_every_route_refuses_a_request_without_a_token(client, ready_video):
    anonymous = ApiClient(client)
    for method, url, data in all_routes(ready_video):
        response = call(anonymous, method, url, data)
        assert response.status_code == 401, (method, url)
        assert response["Content-Type"] == "application/problem+json"
    assert get_video_model().objects.count() == 1


def test_every_route_refuses_a_wrong_or_revoked_token(client, superuser, ready_video):
    from wagtail.models import APIToken

    wrong = ApiClient(client, "wagtail_not_a_real_token")
    token = make_token(superuser)
    APIToken.objects.get(user=superuser).revoke()
    revoked = ApiClient(client, token)
    for api in (wrong, revoked):
        for method, url, data in all_routes(ready_video):
            assert call(api, method, url, data).status_code == 401, (method, url)


def test_an_admin_session_is_not_enough(client, superuser, ready_video):
    client.force_login(superuser)
    for method, url, data in all_routes(ready_video):
        assert call(ApiClient(client), method, url, data).status_code == 401


def test_a_token_without_video_permissions_is_refused(user_with, ready_video):
    api = user_with()
    for method, url, data in all_routes(ready_video):
        assert call(api, method, url, data).status_code == 403, (method, url)


def test_view_permission_reads_but_cannot_change(user_with, ready_video):
    api = user_with("view")
    assert api.get(VIDEOS).status_code == 200
    assert api.get(video_url(ready_video)).status_code == 200
    assert api.post(VIDEOS, {"title": "New"}).status_code == 403
    assert api.patch(video_url(ready_video), {"title": "New"}).status_code == 403
    assert api.delete(video_url(ready_video)).status_code == 403
    assert api.post(video_url(ready_video, "refresh")).status_code == 403


def test_each_change_needs_its_own_permission(user_with, ready_video, mux_http):
    api = user_with("change")
    assert api.post(VIDEOS, {"title": "New"}).status_code == 403
    assert api.delete(video_url(ready_video)).status_code == 403
    mux_http.replies = [asset_payload()]
    assert api.post(video_url(ready_video, "refresh")).status_code == 200


# Reading


def test_list_gives_count_and_items_newest_first(api, make_video):
    make_video(title="First")
    make_video(title="Second")
    response = api.get(VIDEOS)
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    assert [item["title"] for item in data["items"]] == ["Second", "First"]
    assert "transcript" not in data["items"][0]


def test_list_filters_by_status(api, ready_video, waiting_video):
    data = api.get(VIDEOS, status="ready").json()
    assert [item["id"] for item in data["items"]] == [ready_video.pk]
    data = api.get(VIDEOS, status="waiting").json()
    assert [item["id"] for item in data["items"]] == [waiting_video.pk]
    assert api.get(VIDEOS, status="lost").status_code == 422


def test_list_filters_by_collection(api, make_video):
    root = Collection.get_first_root_node()
    other = root.add_child(name="Concerts")
    make_video(title="Elsewhere")
    inside = make_video(title="Inside", collection=other)
    data = api.get(VIDEOS, collection_id=other.pk).json()
    assert [item["id"] for item in data["items"]] == [inside.pk]


def test_list_searches_titles_and_transcripts(api, make_video):
    make_video(title="Chaconne in G minor")
    make_video(title="Interval", transcript="Welcome back after the break")
    make_video(title="Encore")
    titles = {
        item["title"] for item in api.get(VIDEOS, search="chaconne").json()["items"]
    }
    assert titles == {"Chaconne in G minor"}
    titles = {item["title"] for item in api.get(VIDEOS, search="break").json()["items"]}
    assert titles == {"Interval"}


def test_list_pages(api, make_video):
    for n in range(3):
        make_video(title=f"Video {n}")
    data = api.get(VIDEOS, limit=2, offset=2).json()
    assert data["count"] == 3
    assert len(data["items"]) == 1


def test_detail_describes_the_video(api, ready_video):
    ready_video.transcript = "The words"
    ready_video.save()
    data = api.get(video_url(ready_video)).json()
    assert data["id"] == ready_video.pk
    assert data["status"] == "ready"
    assert data["public_playback_id"] == "public-1"
    assert data["asset_id"] == "asset-1"
    assert data["duration"] == 312.4
    assert data["transcript"] == "The words"
    assert data["collection"]["name"] == "Root"
    meta = data["meta"]
    assert meta["type"] == get_video_model()._meta.label
    assert meta["detail_url"].endswith(video_url(ready_video))
    assert meta["admin_url"].endswith(reverse("mux_videos:edit", args=[ready_video.pk]))
    assert meta["poster_url"] == "https://image.mux.com/public-1/thumbnail.jpg"
    assert meta["warnings"] == []


@pytest.mark.skipif(
    settings.WAGTAIL_MUX_VIDEO_MODEL != "testapp.CustomVideo",
    reason="needs the test project's own video model",
)
def test_a_custom_video_models_own_fields_are_read_and_written(api, ready_video):
    response = api.patch(video_url(ready_video), {"credit": "Filmed by a friend"})
    assert response.status_code == 200
    assert response.json()["credit"] == "Filmed by a friend"


def test_detail_of_a_missing_video_is_404(api, db):
    response = api.get(f"{VIDEOS}999/")
    assert response.status_code == 404


# Creating, with a file to upload


def test_create_gives_an_address_to_send_the_file_to(api, superuser, mux_http):
    mux_http.replies = [upload_reply()]
    response = api.post(
        VIDEOS,
        {"title": "Rondo", "playback_policy": "signed", "caption_language": "en"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["upload"] == {"url": "https://storage.example.com/upload-1"}
    assert data["status"] == "waiting"
    video = get_video_model().objects.get(pk=data["id"])
    assert video.upload_id == "upload-1"
    assert video.playback_policy == "signed"
    assert video.caption_status == "preparing"
    assert video.uploaded_by_user == superuser

    method, path, options = mux_http.calls[0]
    assert (method, path) == ("POST", "/video/v1/uploads")
    asset_settings = options["body"]["new_asset_settings"]
    assert asset_settings["passthrough"] == str(video.uid)
    assert asset_settings["meta"]["title"] == "Rondo"
    assert asset_settings["playback_policies"] == ["signed"]
    assert asset_settings["inputs"] == [
        {"generated_subtitles": [{"language_code": "en", "name": "English"}]}
    ]


def test_create_leaves_out_settings_to_their_defaults(api, settings, mux_http):
    settings.MUX_PLAYBACK_POLICY = "signed"
    mux_http.replies = [upload_reply()]
    data = api.post(VIDEOS, {"title": "Rondo"}).json()
    video = get_video_model().objects.get(pk=data["id"])
    assert video.playback_policy == "signed"
    assert video.caption_language == ""
    assert video.collection == Collection.get_first_root_node()


def test_create_validates_with_the_admin_form(api, settings, db):
    response = api.post(VIDEOS, {"title": "   "})
    assert response.status_code == 422
    assert "Give the video a title." in json.dumps(response.json())

    settings.MUX_SIGNING_KEY_ID = None
    response = api.post(VIDEOS, {"title": "Rondo", "playback_policy": "signed"})
    assert response.status_code == 422
    assert "Signed playback needs" in json.dumps(response.json())

    response = api.post(VIDEOS, {"title": "Rondo", "caption_language": "xx"})
    assert response.status_code == 422
    assert get_video_model().objects.count() == 0


def test_create_that_mux_refuses_keeps_nothing(api, db):
    with mock.patch.object(
        mux_client, "create_direct_upload", side_effect=mux_client.ApiException(500)
    ):
        response = api.post(VIDEOS, {"title": "Rondo"})
    assert response.status_code == 502
    assert "Mux could not be reached" in response.json()["detail"]
    assert get_video_model().objects.count() == 0


# Creating, with a URL for Mux to fetch


def test_create_from_a_url_has_mux_fetch_it(api, mux_http):
    mux_http.replies = [
        {
            "id": "asset-9",
            "status": "preparing",
            "playback_ids": [{"id": "public-9", "policy": "public"}],
        }
    ]
    response = api.post(
        VIDEOS,
        {
            "title": "Rondo",
            "caption_language": "en",
            "url": "https://files.example.com/films/rondo.mp4?sig=abc",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["upload"] is None
    assert data["status"] == "preparing"
    video = get_video_model().objects.get(pk=data["id"])
    assert video.asset_id == "asset-9"
    assert video.public_playback_id == "public-9"
    assert video.upload_id == ""
    assert video.source_filename == "rondo.mp4"
    assert video.caption_status == "preparing"

    [(method, path, options)] = mux_http.calls
    assert (method, path) == ("POST", "/video/v1/assets")
    body = options["body"]
    assert body["passthrough"] == str(video.uid)
    assert body["meta"] == {"title": "Rondo", "external_id": str(video.uid)}
    assert body["playback_policies"] == ["public"]
    assert body["inputs"] == [
        {
            "url": "https://files.example.com/films/rondo.mp4?sig=abc",
            "generated_subtitles": [{"language_code": "en", "name": "English"}],
        }
    ]


def test_create_from_a_url_marks_test_assets(api, settings, mux_http):
    settings.MUX_TEST_ASSETS = True
    mux_http.replies = [{"id": "asset-9", "status": "preparing"}]
    api.post(VIDEOS, {"title": "Rondo", "url": "https://files.example.com/a.mp4"})
    body = mux_http.calls[0][2]["body"]
    assert body["test"] is True
    assert body["inputs"] == [{"url": "https://files.example.com/a.mp4"}]


@pytest.mark.parametrize("url", ["ftp://files.example.com/a.mp4", "not a url"])
def test_create_from_a_url_needs_a_web_address(api, url, db):
    response = api.post(VIDEOS, {"title": "Rondo", "url": url})
    assert response.status_code == 422
    assert get_video_model().objects.count() == 0


def test_create_from_a_url_that_mux_refuses_keeps_nothing(api, db):
    with mock.patch.object(
        mux_client, "create_asset_from_url", side_effect=mux_client.ApiException(400)
    ):
        response = api.post(
            VIDEOS, {"title": "Rondo", "url": "https://x.example/a.mp4"}
        )
    assert response.status_code == 502
    assert get_video_model().objects.count() == 0


def test_a_webhook_finds_a_video_made_from_a_url(api, mux_http):
    from wagtail_mux import services

    mux_http.replies = [{"id": "asset-9", "status": "preparing"}]
    data = api.post(VIDEOS, {"title": "Rondo", "url": "https://x.example/a.mp4"}).json()
    video, created = services.sync_asset(asset_payload(id="asset-9"))
    assert not created
    assert video.pk == data["id"]
    assert video.status == "ready"


# A fresh upload address


def test_upload_action_gives_a_waiting_video_an_address(api, waiting_video, mux_http):
    mux_http.replies = [
        upload_reply(id="upload-2", url="https://storage.example.com/2")
    ]
    response = api.post(video_url(waiting_video, "upload"))
    assert response.status_code == 200
    assert response.json()["upload"] == {"url": "https://storage.example.com/2"}
    waiting_video.refresh_from_db()
    assert waiting_video.upload_id == "upload-2"


def test_upload_action_reuses_an_address_mux_still_accepts(
    api, waiting_video, mux_http
):
    waiting_video.upload_id = "upload-1"
    waiting_video.save()
    mux_http.replies = [
        upload_reply(new_asset_settings={"playback_policies": ["public"]})
    ]
    response = api.post(video_url(waiting_video, "upload"))
    assert response.json()["upload"]["url"] == "https://storage.example.com/upload-1"
    assert len(mux_http.calls) == 1


def test_upload_action_is_refused_once_the_video_has_a_file(api, ready_video):
    response = api.post(video_url(ready_video, "upload"))
    assert response.status_code == 409


# Asking Mux


def test_refresh_action_asks_mux(api, make_video, mux_http):
    video = make_video(asset_id="asset-1", status="preparing")
    mux_http.replies = [asset_payload()]
    response = api.post(video_url(video, "refresh"))
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert mux_http.calls[0][:2] == ("GET", "/video/v1/assets/{ASSET_ID}")


def test_refresh_action_says_when_mux_cannot_be_reached(api, ready_video):
    with mock.patch.object(
        mux_client, "get_asset", side_effect=mux_client.ApiException(500)
    ):
        response = api.post(video_url(ready_video, "refresh"))
    assert response.status_code == 502


# Updating, as the admin does


def test_update_sends_the_new_title_to_mux(api, ready_video, mux_http):
    response = api.patch(video_url(ready_video), {"title": "Chaconne, again"})
    assert response.status_code == 200
    assert response.json()["meta"]["warnings"] == []
    ready_video.refresh_from_db()
    assert ready_video.title == "Chaconne, again"
    [(method, path, options)] = mux_http.calls
    assert (method, path) == ("PATCH", "/video/v1/assets/{ASSET_ID}")
    assert options["body"]["meta"]["title"] == "Chaconne, again"


def test_update_leaves_fields_it_does_not_mention(api, ready_video, mux_http):
    ready_video.thumbnail_time = 12
    ready_video.caption_language = "en"
    ready_video.save()
    api.patch(video_url(ready_video), {"title": "New title"})
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time == 12
    assert ready_video.caption_language == "en"
    assert ready_video.playback_policy == "public"


def test_update_sets_the_poster_time_at_mux(api, ready_video, mux_http):
    response = api.patch(video_url(ready_video), {"thumbnail_time": 30})
    assert response.status_code == 200
    [(method, path, options)] = mux_http.calls
    assert options["body"] == {"thumbnail_time": 30.0}


def test_update_validates_with_the_admin_form(api, ready_video):
    response = api.patch(video_url(ready_video), {"thumbnail_time": 400})
    assert response.status_code == 422
    assert "must fall inside the video" in json.dumps(response.json())
    ready_video.refresh_from_db()
    assert ready_video.thumbnail_time is None


def test_update_to_signed_changes_playback_ids_at_mux(api, ready_video, mux_http):
    mux_http.replies = [
        asset_payload(),  # the asset's playback IDs now
        {"id": "signed-1", "policy": "signed"},  # the new signed one
        None,  # the public one deleted
    ]
    response = api.patch(video_url(ready_video), {"playback_policy": "signed"})
    assert response.status_code == 200
    ready_video.refresh_from_db()
    assert ready_video.playback_policy == "signed"
    assert ready_video.signed_playback_id == "signed-1"
    assert ready_video.public_playback_id == ""
    assert [c[0] for c in mux_http.calls] == ["GET", "POST", "DELETE"]


def test_a_playback_change_mux_refuses_saves_nothing(api, ready_video):
    with mock.patch.object(
        mux_client, "get_asset", side_effect=mux_client.ApiException(500)
    ):
        response = api.patch(
            video_url(ready_video), {"playback_policy": "signed", "title": "New"}
        )
    assert response.status_code == 502
    assert "Playback could not be changed" in response.json()["detail"]
    ready_video.refresh_from_db()
    assert ready_video.playback_policy == "public"
    assert ready_video.title == "Purcell chaconne"


def test_other_changes_mux_refuses_are_saved_with_a_warning(api, ready_video):
    with mock.patch.object(
        mux_client, "update_asset_meta", side_effect=mux_client.ApiException(500)
    ):
        response = api.patch(video_url(ready_video), {"title": "New"})
    assert response.status_code == 200
    [warning] = response.json()["meta"]["warnings"]
    assert warning.startswith("The new title was saved here but not sent to Mux.")
    ready_video.refresh_from_db()
    assert ready_video.title == "New"


def test_update_asks_mux_for_captions(api, ready_video, mux_http):
    mux_http.replies = [
        asset_payload(tracks=[{"type": "audio", "id": "audio-1", "primary": True}]),
        [{"id": "text-1", "status": "preparing"}],
    ]
    response = api.patch(video_url(ready_video), {"caption_language": "en"})
    assert response.status_code == 200
    assert response.json()["caption_status"] == "preparing"
    assert mux_http.calls[1][1].endswith("/generate-subtitles")


def test_api_and_admin_make_the_same_calls_to_mux(api, client, superuser, make_video):
    """One edit, through each: the same requests reach Mux."""
    calls = {}
    for route in ("api", "admin"):
        video = make_video(
            status="ready",
            asset_id=f"asset-{route}",
            public_playback_id=f"public-{route}",
            duration=60,
            aspect_ratio="16:9",
        )
        with (
            mock.patch.object(mux_client, "update_asset_meta") as meta,
            mock.patch.object(mux_client, "set_thumbnail_time") as poster,
        ):
            if route == "api":
                api.patch(video_url(video), {"title": "Renamed", "thumbnail_time": 5})
            else:
                client.force_login(superuser)
                client.post(
                    reverse("mux_videos:edit", args=[video.pk]),
                    {
                        "title": "Renamed",
                        "playback_policy": "public",
                        "thumbnail_time": "5",
                        "caption_language": "",
                        "credit": "",
                    },
                )
                client.logout()
        calls[route] = (
            [c.args[0].title for c in meta.call_args_list],
            [c.args[1] for c in poster.call_args_list],
        )
    assert calls["api"] == calls["admin"] == (["Renamed"], [5.0])


# Deleting


def test_delete_removes_the_video_and_its_asset(api, ready_video, mux_http):
    response = api.delete(video_url(ready_video))
    assert response.status_code == 204
    assert not get_video_model().objects.exists()
    [(method, path, options)] = mux_http.calls
    assert (method, options["path_params"]) == ("DELETE", {"ASSET_ID": "asset-1"})


def test_delete_keeps_the_asset_when_set_to(api, settings, ready_video):
    settings.MUX_DELETE_ASSET_ON_DELETE = False
    assert api.delete(video_url(ready_video)).status_code == 204
    assert not get_video_model().objects.exists()


def test_delete_that_mux_refuses_keeps_the_video(api, ready_video):
    with mock.patch.object(
        mux_client, "delete_asset", side_effect=mux_client.ApiException(500)
    ):
        response = api.delete(video_url(ready_video))
    assert response.status_code == 502
    assert get_video_model().objects.exists()


def test_delete_is_refused_while_a_page_uses_the_video(api, ready_video, video_page):
    video_page.video = ready_video
    video_page.save()
    response = api.delete(video_url(ready_video))
    assert response.status_code == 409
    assert get_video_model().objects.exists()


# Videos in a page's API output


@pytest.fixture
def video_page(db):
    from tests.testapp.models import VideoPage

    root = Page.objects.get(depth=1)
    home = root.get_children().first() or root
    page = VideoPage(title="A session", slug="a-session")
    home.add_child(instance=page)
    return page


def page_json(client, page):
    response = client.get(f"{API}/pages/{page.pk}/")
    assert response.status_code == 200
    return response.json()


def test_a_public_video_reads_with_its_playback_id_and_poster(
    client, video_page, ready_video
):
    video_page.video = ready_video
    video_page.body = [("video", ready_video)]
    video_page.save_revision().publish()
    data = page_json(client, video_page)
    summary = {
        "id": ready_video.pk,
        "title": "Purcell chaconne",
        "status": "ready",
        "duration": 312.4,
        "aspect_ratio": "16:9",
        "playback_policy": "public",
        "playback_id": "public-1",
        "poster_url": "https://image.mux.com/public-1/thumbnail.jpg",
    }
    assert data["body"][0]["value"] == summary
    assert data["featured"] == summary
    video = dict(data["video"])
    assert video.pop("meta") == {"type": get_video_model()._meta.label}
    assert video == summary


def test_a_signed_video_reads_without_the_means_to_play_it(
    client, video_page, signed_video
):
    video_page.video = signed_video
    video_page.body = [("video", signed_video)]
    video_page.save_revision().publish()
    data = page_json(client, video_page)
    for value in (data["body"][0]["value"], data["featured"], data["video"]):
        assert value["playback_policy"] == "signed"
        assert value["playback_id"] is None
        assert value["poster_url"] is None
    text = json.dumps(data)
    assert "signed-2" not in text
    assert "token" not in text


def test_a_video_deleted_from_a_block_reads_as_null(client, video_page, ready_video):
    video_page.body = [("video", ready_video)]
    video_page.save_revision().publish()
    ready_video.delete()
    assert page_json(client, video_page)["body"][0]["value"] is None


def test_a_page_is_written_with_video_ids(api, video_page, ready_video, signed_video):
    response = api.patch(
        f"{API}/pages/{video_page.pk}/",
        {
            "meta": {"action": "publish"},
            "video_id": ready_video.pk,
            "body": [{"type": "video", "value": signed_video.pk}],
        },
    )
    assert response.status_code == 200, response.json()
    video_page.refresh_from_db()
    assert video_page.video == ready_video
    assert video_page.body[0].value == signed_video


def test_the_openapi_document_describes_videos(api, superuser):
    from wagtail.api.v3.urls import api as wagtail_api

    schema = wagtail_api.get_openapi_schema()
    paths = schema["paths"]
    assert f"{VIDEOS}{{video_id}}/actions/refresh/" in paths
    components = schema["components"]["schemas"]
    summary = components["MuxVideoSummary"]["properties"]
    assert set(summary) == {
        "id",
        "title",
        "status",
        "duration",
        "aspect_ratio",
        "playback_policy",
        "playback_id",
        "poster_url",
    }
    block = components["VideoPageBodyVideoItem"]["properties"]["value"]
    assert {"$ref": "#/components/schemas/MuxVideoSummary"} in block["anyOf"]
    block_input = components["VideoPageBodyVideoItemInput"]["properties"]["value"]
    assert {"type": "integer"} in block_input["anyOf"]


def test_the_video_model_is_listed_for_schema_discovery(api):
    types = {t["name"] for t in api.get(f"{API}/schema/").json()["types"]}
    assert get_video_model()._meta.label in types
