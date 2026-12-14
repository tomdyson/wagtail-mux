import base64
import json
from unittest import mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import mux_python

from wagtail_mux.models import get_video_model

WEBHOOK_SECRET = "whsec-test"
SIGNING_KEY_ID = "test-key-id"


@pytest.fixture(scope="session")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def private_pem(rsa_key):
    return rsa_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )


@pytest.fixture(scope="session")
def public_key(rsa_key):
    return rsa_key.public_key()


@pytest.fixture(autouse=True)
def mux_settings(settings, private_pem):
    """Every test gets made-up Mux settings; none of them reach Mux."""
    settings.MUX_TOKEN_ID = "token-id"
    settings.MUX_TOKEN_SECRET = "token-secret"
    settings.MUX_WEBHOOK_SECRET = WEBHOOK_SECRET
    settings.MUX_SIGNING_KEY_ID = SIGNING_KEY_ID
    # As Mux supplies it: the PEM, base64-encoded.
    settings.MUX_SIGNING_PRIVATE_KEY = base64.b64encode(private_pem).decode()
    return settings


@pytest.fixture(autouse=True)
def no_calls_to_mux(monkeypatch):
    """A test that forgets to stand in for Mux fails here, not on the network."""

    def refuse(self, resource_path, method, *args, **kwargs):
        raise AssertionError(f"A test tried to reach Mux: {method} {resource_path}")

    def refuse_get(url, timeout):
        raise AssertionError(f"A test tried to fetch {url}")

    monkeypatch.setattr(mux_python.ApiClient, "call_api", refuse)
    monkeypatch.setattr("wagtail_mux.client._http_get", refuse_get)


@pytest.fixture
def make_video(db):
    def make(**kwargs):
        kwargs.setdefault("title", "Purcell chaconne")
        return get_video_model().objects.create(**kwargs)

    return make


@pytest.fixture
def ready_video(make_video):
    return make_video(
        status="ready",
        asset_id="asset-1",
        public_playback_id="public-1",
        duration=312.4,
        aspect_ratio="16:9",
        resolution="1080p",
    )


@pytest.fixture
def signed_video(make_video):
    return make_video(
        title="Signed video",
        status="ready",
        playback_policy="signed",
        asset_id="asset-2",
        signed_playback_id="signed-2",
        duration=60,
        aspect_ratio="4:3",
    )


def asset_payload(**overrides):
    """An asset as Mux describes it, in the API and in webhooks."""
    asset = {
        "id": "asset-1",
        "status": "ready",
        "duration": 312.4,
        "aspect_ratio": "16:9",
        "resolution_tier": "1080p",
        "created_at": "1792350000",
        "tracks": [{"type": "video", "id": "t1"}, {"type": "audio", "id": "t2"}],
        "playback_ids": [{"id": "public-1", "policy": "public"}],
    }
    asset.update(overrides)
    return asset


def caption_track(**overrides):
    """A caption track as Mux describes it, on an asset and in webhooks."""
    track = {
        "id": "text-1",
        "type": "text",
        "text_type": "subtitles",
        "text_source": "generated_vod",
        "language_code": "en",
        "name": "English",
        "status": "ready",
        "asset_id": "asset-1",
    }
    track.update(overrides)
    return track


@pytest.fixture
def mux_http(monkeypatch):
    """Stand in for Mux's HTTP replies.

    ``mux_http.replies`` is the ``data`` of each reply in turn (None for an
    empty reply); ``mux_http.calls`` collects ``(method, path, options)``.
    """
    http = mock.Mock(replies=[], calls=[])

    def call_api(self, path, method, **options):
        # As mux-python would: a body that isn't plain JSON fails here.
        json.dumps(options.get("body"))
        http.calls.append((method, path, options))
        data = http.replies.pop(0) if http.replies else None
        content = b"" if data is None else json.dumps({"data": data}).encode()
        return mock.Mock(data=content)

    monkeypatch.setattr(mux_python.ApiClient, "call_api", call_api)
    return http
