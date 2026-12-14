import hashlib
import hmac
import json
import time

import pytest
from django.urls import reverse

from wagtail_mux.models import get_video_model
from wagtail_mux.webhooks import parse_signature_header, verify_signature

from .conftest import WEBHOOK_SECRET, asset_payload

MuxVideo = get_video_model()


def sign(body, secret=WEBHOOK_SECRET, timestamp=None):
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


def post_event(client, event_type, data, header=None, **extra):
    body = json.dumps({"type": event_type, "data": data, **extra}).encode()
    return client.post(
        reverse("wagtail_mux:webhook"),
        data=body,
        content_type="application/json",
        headers={"Mux-Signature": sign(body) if header is None else header},
    )


# Signatures


def test_parse_signature_header():
    assert parse_signature_header("t=123,v1=abc") == (123, ["abc"])
    assert parse_signature_header("t=123, v1=abc, v1=def") == (123, ["abc", "def"])
    assert parse_signature_header("") == (None, [])
    assert parse_signature_header("t=soon,v1=abc") == (None, [])


def test_verify_signature_accepts_mux_scheme():
    body = b'{"type":"video.asset.ready"}'
    assert verify_signature(body, sign(body), WEBHOOK_SECRET)


def test_verify_signature_rejects_wrong_secret_body_or_age():
    body = b'{"type":"video.asset.ready"}'
    assert not verify_signature(body, sign(body, secret="other"), WEBHOOK_SECRET)
    assert not verify_signature(body + b" ", sign(body), WEBHOOK_SECRET)
    old = sign(body, timestamp=int(time.time()) - 3600)
    assert not verify_signature(body, old, WEBHOOK_SECRET)
    assert not verify_signature(body, None, WEBHOOK_SECRET)
    assert not verify_signature(body, sign(body), "")


@pytest.mark.django_db
def test_unsigned_request_is_refused_and_changes_nothing(client, ready_video):
    response = post_event(
        client, "video.asset.deleted", {"id": "asset-1"}, header="t=1,v1=bad"
    )
    assert response.status_code == 403
    assert MuxVideo.objects.filter(pk=ready_video.pk).exists()


@pytest.mark.django_db
def test_missing_secret_refuses_everything(client, settings):
    settings.MUX_WEBHOOK_SECRET = None
    response = post_event(client, "video.asset.ready", asset_payload())
    assert response.status_code == 503
    assert not MuxVideo.objects.exists()


@pytest.mark.django_db
def test_get_is_not_allowed(client):
    assert client.get(reverse("wagtail_mux:webhook")).status_code == 405


@pytest.mark.django_db
def test_malformed_body_is_a_400(client):
    body = b"not json"
    response = client.post(
        reverse("wagtail_mux:webhook"),
        data=body,
        content_type="application/json",
        headers={"Mux-Signature": sign(body)},
    )
    assert response.status_code == 400


# Matching an asset to the video that was uploaded


@pytest.mark.django_db
def test_asset_is_matched_by_passthrough_and_keeps_its_title(client, make_video):
    video = make_video(title="Lachrimae Pavane")
    response = post_event(
        client,
        "video.asset.created",
        asset_payload(status="preparing", passthrough=str(video.uid), playback_ids=[]),
    )
    assert response.json() == {"status": "updated"}
    video.refresh_from_db()
    assert video.asset_id == "asset-1"
    assert video.status == "preparing"
    assert video.title == "Lachrimae Pavane"
    assert MuxVideo.objects.count() == 1


@pytest.mark.django_db
def test_asset_is_matched_by_upload_id(client, make_video):
    video = make_video(upload_id="upload-9")
    post_event(client, "video.asset.ready", asset_payload(upload_id="upload-9"))
    video.refresh_from_db()
    assert video.asset_id == "asset-1"
    assert video.is_playable
    assert MuxVideo.objects.count() == 1


@pytest.mark.django_db
def test_passthrough_from_another_system_is_not_mistaken_for_ours(
    client, make_video, settings
):
    settings.MUX_IMPORT_UNKNOWN_ASSETS = False
    video = make_video()
    response = post_event(
        client, "video.asset.ready", asset_payload(passthrough=str(video.pk))
    )
    assert response.json() == {"status": "ignored"}
    video.refresh_from_db()
    assert video.asset_id == ""


@pytest.mark.django_db
def test_passthrough_does_not_overwrite_a_video_that_has_an_asset(client, ready_video):
    post_event(
        client,
        "video.asset.ready",
        asset_payload(id="asset-other", passthrough=str(ready_video.uid)),
    )
    ready_video.refresh_from_db()
    assert ready_video.asset_id == "asset-1"


@pytest.mark.django_db
def test_upload_event_links_the_asset(client, make_video):
    video = make_video(upload_id="upload-9")
    response = post_event(
        client,
        "video.upload.asset_created",
        {"id": "upload-9", "asset_id": "asset-7", "status": "asset_created"},
    )
    assert response.json() == {"status": "linked"}
    video.refresh_from_db()
    assert (video.asset_id, video.status) == ("asset-7", "preparing")


# What each event does


@pytest.mark.django_db
def test_ready_event_fills_in_the_details(client, make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    post_event(client, "video.asset.ready", asset_payload())
    video.refresh_from_db()
    assert video.status == "ready"
    assert video.public_playback_id == "public-1"
    assert video.duration == 312.4
    assert video.aspect_ratio == "16:9"
    assert video.resolution == "1080p"
    assert video.audio_only is False


@pytest.mark.django_db
def test_errored_event_records_the_reason(client, make_video):
    video = make_video(asset_id="asset-1", status="preparing")
    post_event(
        client,
        "video.asset.errored",
        asset_payload(
            status="errored",
            playback_ids=[],
            errors={"type": "invalid_input", "messages": ["Input file is not a video"]},
        ),
    )
    video.refresh_from_db()
    assert video.status == "errored"
    assert video.error_message == "Input file is not a video"
    assert not video.is_playable


@pytest.mark.django_db
def test_updated_event_follows_playback_id_changes(client, ready_video):
    post_event(
        client,
        "video.asset.updated",
        asset_payload(playback_ids=[{"id": "signed-9", "policy": "signed"}]),
    )
    ready_video.refresh_from_db()
    assert ready_video.public_playback_id == ""
    assert ready_video.signed_playback_id == "signed-9"


@pytest.mark.django_db
def test_deleted_event_removes_the_record(client, ready_video):
    response = post_event(client, "video.asset.deleted", {"id": "asset-1"})
    assert response.json() == {"status": "deleted"}
    assert not MuxVideo.objects.exists()


@pytest.mark.django_db
def test_deleted_event_reads_the_id_from_object_too(client, ready_video):
    post_event(client, "video.asset.deleted", {}, object={"type": "asset", "id": "asset-1"})
    assert not MuxVideo.objects.exists()


@pytest.mark.django_db
def test_unknown_asset_is_imported_by_default(client):
    response = post_event(
        client,
        "video.asset.ready",
        asset_payload(
            id="asset-from-dashboard",
            meta={"title": "Uploaded in the Mux dashboard"},
            playback_ids=[{"id": "signed-3", "policy": "signed"}],
        ),
    )
    assert response.json() == {"status": "imported"}
    video = MuxVideo.objects.get()
    assert video.title == "Uploaded in the Mux dashboard"
    assert video.playback_policy == "signed"
    assert video.is_playable
    assert video.created_at.year == 2026


@pytest.mark.django_db
def test_unknown_asset_is_left_alone_when_importing_is_off(client, settings):
    settings.MUX_IMPORT_UNKNOWN_ASSETS = False
    response = post_event(client, "video.asset.ready", asset_payload())
    assert response.json() == {"status": "ignored"}
    assert not MuxVideo.objects.exists()


@pytest.mark.django_db
def test_other_events_are_acknowledged_and_ignored(client, ready_video):
    response = post_event(client, "video.live_stream.active", {"id": "stream-1"})
    assert response.status_code == 200
    assert response.json() == {"status": "ignored"}
