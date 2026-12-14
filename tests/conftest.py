import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from wagtail_mux.models import MuxVideo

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


@pytest.fixture
def make_video(db):
    def make(**kwargs):
        kwargs.setdefault("title", "Purcell chaconne")
        return MuxVideo.objects.create(**kwargs)

    return make


@pytest.fixture
def ready_video(make_video):
    return make_video(
        status=MuxVideo.Status.READY,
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
        status=MuxVideo.Status.READY,
        playback_policy=MuxVideo.PlaybackPolicy.SIGNED,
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
        "max_stored_resolution": "HD",
        "video_quality": "basic",
        "created_at": "1792350000",
        "playback_ids": [{"id": "public-1", "policy": "public"}],
    }
    asset.update(overrides)
    return asset
