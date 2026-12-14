import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from django.core.exceptions import ImproperlyConfigured

from wagtail_mux import signing

from .conftest import SIGNING_KEY_ID


def decode(token, public_key, audience):
    return jwt.decode(token, public_key, algorithms=["RS256"], audience=audience)


def test_playback_token_claims(public_key):
    token = signing.playback_token("playback-abc")
    claims = decode(token, public_key, "v")
    assert claims["sub"] == "playback-abc"
    assert claims["kid"] == SIGNING_KEY_ID
    assert jwt.get_unverified_header(token)["kid"] == SIGNING_KEY_ID
    assert jwt.get_unverified_header(token)["alg"] == "RS256"


def test_token_lifetime_follows_setting(settings, public_key):
    settings.MUX_SIGNED_TOKEN_TTL = 120
    claims = decode(signing.playback_token("p"), public_key, "v")
    assert 100 < claims["exp"] - time.time() <= 120


def test_each_use_has_its_own_audience(public_key):
    assert decode(signing.thumbnail_token("p"), public_key, "t")["aud"] == "t"
    assert decode(signing.storyboard_token("p"), public_key, "s")["aud"] == "s"
    assert decode(signing.gif_token("p"), public_key, "g")["aud"] == "g"
    with pytest.raises(jwt.InvalidAudienceError):
        decode(signing.thumbnail_token("p"), public_key, "v")


def test_thumbnail_options_go_in_the_token(public_key):
    claims = decode(
        signing.thumbnail_token("p", time=12.5, width=640, height=None),
        public_key,
        "t",
    )
    assert claims["time"] == 12.5
    assert claims["width"] == 640
    assert "height" not in claims


def test_pem_key_is_accepted_as_well_as_base64(settings, private_pem, public_key):
    settings.MUX_SIGNING_PRIVATE_KEY = private_pem.decode()
    assert decode(signing.playback_token("p"), public_key, "v")["sub"] == "p"


def test_missing_key_is_a_configuration_error(settings):
    settings.MUX_SIGNING_KEY_ID = None
    with pytest.raises(ImproperlyConfigured, match="MUX_SIGNING_KEY_ID"):
        signing.playback_token("p")


def test_garbage_key_is_a_configuration_error(settings):
    settings.MUX_SIGNING_PRIVATE_KEY = "not base64 at all!"
    with pytest.raises(ImproperlyConfigured):
        signing.playback_token("p")


def test_empty_playback_id_is_refused():
    with pytest.raises(ValueError):
        signing.playback_token("")


def test_public_thumbnail_url_uses_query_parameters(ready_video):
    url = ready_video.get_thumbnail_url(width=320, time=4)
    assert url == "https://image.mux.com/public-1/thumbnail.jpg?width=320&time=4"
    assert ready_video.get_thumbnail_url() == "https://image.mux.com/public-1/thumbnail.jpg"


def test_signed_thumbnail_url_carries_only_a_token(signed_video, public_key):
    signed_video.thumbnail_time = 9
    url = urlparse(signed_video.get_thumbnail_url(width=320))
    assert url.path == "/signed-2/thumbnail.jpg"
    query = parse_qs(url.query)
    assert list(query) == ["token"]
    claims = decode(query["token"][0], public_key, "t")
    assert claims["sub"] == "signed-2"
    assert claims["width"] == 320
    assert claims["time"] == 9


def test_signed_video_gives_three_tokens_public_gives_none(
    signed_video, ready_video, public_key
):
    tokens = signed_video.get_playback_tokens()
    assert set(tokens) == {"playback", "thumbnail", "storyboard"}
    assert decode(tokens["playback"], public_key, "v")["sub"] == "signed-2"
    assert ready_video.get_playback_tokens() == {}


def test_video_without_matching_playback_id_is_not_playable(make_video):
    video = make_video(
        status="ready", playback_policy="signed", public_playback_id="public-only"
    )
    assert video.playback_id == ""
    assert not video.is_playable
    assert video.get_thumbnail_url() == ""
