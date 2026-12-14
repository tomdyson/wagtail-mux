"""The calls this package makes to Mux. Everything returns plain dicts.

Kept in one module so that the rest of the package, and its tests, never
touch Mux directly.

mux-python carries the requests (its authentication and errors), but not
its request and response models: they drop fields they don't know (an
asset's ``thumbnail_time``, in 5.3) and refuse values newer than they are
(the "auto" caption language, a chapters track), so a reply Mux was happy
to send could fail here. Requests and replies are plain JSON instead.
"""

import json
import urllib.error
import urllib.request

import mux_python
from django.conf import settings
from django.utils import translation
from mux_python.exceptions import ApiException, NotFoundException

from .conf import caption_language_name, get_setting, require_setting

__all__ = [
    "ApiException",
    "NotFoundException",
    "create_direct_upload",
    "create_asset_from_url",
    "get_direct_upload",
    "cancel_direct_upload",
    "get_asset",
    "iter_assets",
    "delete_asset",
    "create_playback_id",
    "delete_playback_id",
    "update_asset_meta",
    "set_thumbnail_time",
    "generate_captions",
    "delete_track",
    "get_transcript",
    "TranscriptError",
]

STREAM_HOST = "https://stream.mux.com"


class TranscriptError(Exception):
    """The words of a caption track could not be fetched."""


def _api_client():
    configuration = mux_python.Configuration()
    configuration.username = require_setting("MUX_TOKEN_ID")
    configuration.password = require_setting("MUX_TOKEN_SECRET")
    return mux_python.ApiClient(configuration)


def _call(method, path, path_params=None, body=None, query_params=None):
    """Make one request to the Mux API and return its ``data``, or None.

    Raises ApiException (NotFoundException for a 404) if Mux refuses.
    """
    options = {
        "path_params": path_params or {},
        "query_params": query_params or [],
        "header_params": {"Accept": "application/json"},
        "auth_settings": ["accessToken"],
        "_return_http_data_only": True,
        "_preload_content": False,
    }
    if body is not None:
        options["header_params"]["Content-Type"] = "application/json"
        options["body"] = body
    response = _api_client().call_api(path, method, **options)
    content = getattr(response, "data", None)
    if not content:
        return None
    return json.loads(content).get("data")


def _meta(video):
    # Mux shows these in its dashboard and in Mux Data. They can be read by
    # browsers, so nothing private goes in them.
    return {"title": video.title[:512], "external_id": str(video.uid)}


def _caption_settings(language_code):
    # The name is what the player's captions menu shows to viewers, so it is
    # in the site's language, not that of whoever is using the admin.
    with translation.override(settings.LANGUAGE_CODE):
        if language_code == "auto":
            name = "Captions"
        else:
            name = str(caption_language_name(language_code))
    return {"language_code": language_code, "name": name}


def _new_asset_settings(video, input_url=None):
    """What a new asset for this video starts with, for an upload or a URL."""
    asset_settings = {
        "playback_policies": [video.playback_policy],
        "passthrough": str(video.uid),
        "meta": _meta(video),
    }
    asset_input = {"url": input_url} if input_url else {}
    if video.caption_language:
        asset_input["generated_subtitles"] = [
            _caption_settings(video.caption_language)
        ]
    if asset_input:
        asset_settings["inputs"] = [asset_input]
    quality = get_setting("MUX_VIDEO_QUALITY")
    if quality:
        asset_settings["video_quality"] = quality
    if get_setting("MUX_TEST_ASSETS"):
        asset_settings["test"] = True
    return asset_settings


def create_direct_upload(video, cors_origin):
    """Ask Mux for a URL the browser can send this video's file to."""
    body = {
        "new_asset_settings": _new_asset_settings(video),
        "cors_origin": cors_origin,
        "timeout": 3600,
    }
    if get_setting("MUX_TEST_ASSETS"):
        body["test"] = True
    return _call("POST", "/video/v1/uploads", body=body)


def create_asset_from_url(video, url):
    """Ask Mux to fetch this video's file from a public URL.

    The asset carries the same settings as one made from an upload. Mux
    replies at once with the new asset, "preparing", and fetches the file
    afterwards; a URL it can't fetch makes the asset "errored".
    """
    return _call(
        "POST", "/video/v1/assets", body=_new_asset_settings(video, input_url=url)
    )


def get_direct_upload(upload_id):
    return _call("GET", "/video/v1/uploads/{UPLOAD_ID}", {"UPLOAD_ID": upload_id})


def cancel_direct_upload(upload_id):
    return _call(
        "PUT", "/video/v1/uploads/{UPLOAD_ID}/cancel", {"UPLOAD_ID": upload_id}
    )


def get_asset(asset_id):
    return _call("GET", "/video/v1/assets/{ASSET_ID}", {"ASSET_ID": asset_id})


def iter_assets(page_size=100):
    """Every asset in the Mux environment, newest first."""
    page = 1
    while True:
        assets = _call(
            "GET",
            "/video/v1/assets",
            query_params=[("limit", page_size), ("page", page)],
        )
        assets = assets or []
        yield from assets
        if len(assets) < page_size:
            return
        page += 1


def delete_asset(asset_id):
    _call("DELETE", "/video/v1/assets/{ASSET_ID}", {"ASSET_ID": asset_id})


def create_playback_id(asset_id, policy):
    return _call(
        "POST",
        "/video/v1/assets/{ASSET_ID}/playback-ids",
        {"ASSET_ID": asset_id},
        body={"policy": policy},
    )


def delete_playback_id(asset_id, playback_id):
    _call(
        "DELETE",
        "/video/v1/assets/{ASSET_ID}/playback-ids/{PLAYBACK_ID}",
        {"ASSET_ID": asset_id, "PLAYBACK_ID": playback_id},
    )


def update_asset_meta(video):
    """Send the video's title to Mux, where it labels the asset."""
    return _call(
        "PATCH",
        "/video/v1/assets/{ASSET_ID}",
        {"ASSET_ID": video.asset_id},
        body={"meta": _meta(video)},
    )


def set_thumbnail_time(asset_id, seconds):
    """Set, or with None clear, the frame Mux uses as the asset's still image.

    Mux accepts this only for a ready asset, and refuses (400) a time outside
    the video. See https://www.mux.com/docs/guides/set-a-default-thumbnail
    """
    if seconds is None:
        _call(
            "DELETE",
            "/video/v1/assets/{ASSET_ID}/thumbnail-time",
            {"ASSET_ID": asset_id},
        )
    else:
        _call(
            "PATCH",
            "/video/v1/assets/{ASSET_ID}",
            {"ASSET_ID": asset_id},
            body={"thumbnail_time": float(seconds)},
        )


def generate_captions(asset_id, audio_track_id, language_code):
    """Ask Mux to write captions for an asset it already has.

    Returns the new text tracks, which start out "preparing".
    """
    tracks = _call(
        "POST",
        "/video/v1/assets/{ASSET_ID}/tracks/{TRACK_ID}/generate-subtitles",
        {"ASSET_ID": asset_id, "TRACK_ID": audio_track_id},
        body={"generated_subtitles": [_caption_settings(language_code)]},
    )
    return tracks or []


def delete_track(asset_id, track_id):
    _call(
        "DELETE",
        "/video/v1/assets/{ASSET_ID}/tracks/{TRACK_ID}",
        {"ASSET_ID": asset_id, "TRACK_ID": track_id},
    )


def _http_get(url, timeout):
    request = urllib.request.Request(url, headers={"User-Agent": "wagtail-mux"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def get_transcript(playback_id, track_id, token=None, timeout=4):
    """The words of a ready caption track, as plain text.

    A signed playback ID needs a playback token. The timeout is short because
    this is called while answering a webhook, which Mux gives five seconds.
    """
    url = f"{STREAM_HOST}/{playback_id}/text/{track_id}.txt"
    if token:
        url += f"?token={token}"
    try:
        return _http_get(url, timeout).decode("utf-8", errors="replace").strip()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TranscriptError(f"Could not fetch the transcript: {e}") from e
