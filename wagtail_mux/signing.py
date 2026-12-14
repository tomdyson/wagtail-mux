"""JSON Web Tokens for Mux signed playback.

A video with the "signed" playback policy can only be played, or have its
thumbnail fetched, with a token made from one of the environment's signing
keys. See https://www.mux.com/docs/guides/secure-video-playback
"""

import base64
import binascii
import time
from functools import lru_cache

import jwt
from django.core.exceptions import ImproperlyConfigured

from .conf import get_setting, require_setting

# The "aud" claim says what a token may be used for.
AUDIENCE_VIDEO = "v"
AUDIENCE_THUMBNAIL = "t"
AUDIENCE_GIF = "g"
AUDIENCE_STORYBOARD = "s"


def is_configured():
    return bool(
        get_setting("MUX_SIGNING_KEY_ID") and get_setting("MUX_SIGNING_PRIVATE_KEY")
    )


@lru_cache(maxsize=4)
def _load_private_key(text):
    """Return PEM bytes from MUX_SIGNING_PRIVATE_KEY.

    Mux hands out the key base64-encoded; a pasted PEM works too.
    """
    text = text.strip()
    if text.startswith("-----BEGIN"):
        return text.encode()
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ImproperlyConfigured(
            "MUX_SIGNING_PRIVATE_KEY is neither a PEM key nor base64 text."
        ) from e
    if not decoded.strip().startswith(b"-----BEGIN"):
        raise ImproperlyConfigured(
            "MUX_SIGNING_PRIVATE_KEY decoded from base64 is not a PEM key."
        )
    return decoded


def sign(playback_id, audience, ttl=None, **params):
    """Return a token for one playback ID and one use.

    Extra keyword arguments become claims: Mux reads thumbnail options such
    as ``time`` and ``width`` from the token, not from the query string, when
    the playback ID is signed. ``None`` values are left out.
    """
    if not playback_id:
        raise ValueError("A playback ID is needed to sign a token.")
    key_id = require_setting("MUX_SIGNING_KEY_ID")
    private_key = _load_private_key(require_setting("MUX_SIGNING_PRIVATE_KEY"))
    if ttl is None:
        ttl = get_setting("MUX_SIGNED_TOKEN_TTL")
    claims = {
        "sub": playback_id,
        "aud": audience,
        "exp": int(time.time()) + int(ttl),
        "kid": key_id,
    }
    claims.update({k: v for k, v in params.items() if v is not None})
    try:
        return jwt.encode(
            claims, private_key, algorithm="RS256", headers={"kid": key_id}
        )
    except (jwt.InvalidKeyError, ValueError, TypeError) as e:
        raise ImproperlyConfigured(
            "MUX_SIGNING_PRIVATE_KEY could not be used to sign."
        ) from e


def playback_token(playback_id, ttl=None, **params):
    return sign(playback_id, AUDIENCE_VIDEO, ttl=ttl, **params)


def thumbnail_token(playback_id, ttl=None, **params):
    return sign(playback_id, AUDIENCE_THUMBNAIL, ttl=ttl, **params)


def storyboard_token(playback_id, ttl=None, **params):
    return sign(playback_id, AUDIENCE_STORYBOARD, ttl=ttl, **params)


def gif_token(playback_id, ttl=None, **params):
    return sign(playback_id, AUDIENCE_GIF, ttl=ttl, **params)
