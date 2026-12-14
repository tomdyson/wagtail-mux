"""Settings used by wagtail-mux, all read from Django settings."""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

DEFAULTS = {
    # Mux API access token (Settings > Access Tokens in the Mux dashboard).
    "MUX_TOKEN_ID": None,
    "MUX_TOKEN_SECRET": None,
    # The signing secret of the webhook that points at this site.
    "MUX_WEBHOOK_SECRET": None,
    # A signing key (Settings > Signing Keys), needed for signed playback.
    # The private key may be the base64 text Mux gives you, or the PEM itself.
    "MUX_SIGNING_KEY_ID": None,
    "MUX_SIGNING_PRIVATE_KEY": None,
    # "public" or "signed": the policy a new video starts with.
    "MUX_PLAYBACK_POLICY": "public",
    # "basic", "plus" or "premium"; None leaves it to the Mux environment's default.
    "MUX_VIDEO_QUALITY": None,
    # How long a signed playback or thumbnail token lasts, in seconds.
    "MUX_SIGNED_TOKEN_TTL": 12 * 60 * 60,
    # How old a webhook's timestamp may be, in seconds, before it is refused.
    "MUX_WEBHOOK_TOLERANCE": 5 * 60,
    # Make a record for assets that were not uploaded through this site
    # (webhooks and mux_sync). Turn off if the Mux environment is shared.
    "MUX_IMPORT_UNKNOWN_ASSETS": True,
    # Deleting a video in the admin also deletes its asset at Mux.
    "MUX_DELETE_ASSET_ON_DELETE": True,
    # The origin allowed to send the file to Mux; None means the admin's own origin.
    "MUX_UPLOAD_CORS_ORIGIN": None,
    # Create Mux test assets: free, watermarked, 10 seconds, deleted after a day.
    "MUX_TEST_ASSETS": False,
    "MUX_PLAYER_SCRIPT_URL": "https://cdn.jsdelivr.net/npm/@mux/mux-player@3",
    "MUX_UPLOADER_SCRIPT_URL": "https://cdn.jsdelivr.net/npm/@mux/mux-uploader@1",
}

PLAYBACK_POLICIES = ("public", "signed")


def get_setting(name):
    return getattr(settings, name, DEFAULTS[name])


def require_setting(name):
    value = get_setting(name)
    if not value:
        raise ImproperlyConfigured(f"wagtail-mux needs the {name} setting.")
    return value


def default_playback_policy():
    policy = get_setting("MUX_PLAYBACK_POLICY")
    if policy not in PLAYBACK_POLICIES:
        raise ImproperlyConfigured(
            "MUX_PLAYBACK_POLICY must be 'public' or 'signed', not %r." % (policy,)
        )
    return policy
