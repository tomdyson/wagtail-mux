"""Thin wrappers around mux-python. Everything returns plain dicts.

Kept in one module so that the rest of the package, and its tests, never
touch the SDK directly.
"""

import mux_python
from mux_python.exceptions import ApiException, NotFoundException

from .conf import get_setting, require_setting

__all__ = [
    "ApiException",
    "NotFoundException",
    "create_direct_upload",
    "get_direct_upload",
    "get_asset",
    "iter_assets",
    "delete_asset",
    "create_playback_id",
    "delete_playback_id",
    "update_asset_meta",
    "set_thumbnail_time",
]


def _api_client():
    configuration = mux_python.Configuration()
    configuration.username = require_setting("MUX_TOKEN_ID")
    configuration.password = require_setting("MUX_TOKEN_SECRET")
    return mux_python.ApiClient(configuration)


def _meta(video):
    # Mux shows these in its dashboard and in Mux Data. They can be read by
    # browsers, so nothing private goes in them.
    return mux_python.AssetMetadata(title=video.title[:512], external_id=str(video.uid))


def _assets_api():
    return mux_python.AssetsApi(_api_client())


def _uploads_api():
    return mux_python.DirectUploadsApi(_api_client())


def create_direct_upload(video, cors_origin):
    """Ask Mux for a URL the browser can send this video's file to."""
    asset_settings = {
        "playback_policies": [video.playback_policy],
        "passthrough": str(video.uid),
        "meta": _meta(video),
    }
    quality = get_setting("MUX_VIDEO_QUALITY")
    if quality:
        asset_settings["video_quality"] = quality
    test = bool(get_setting("MUX_TEST_ASSETS"))
    if test:
        asset_settings["test"] = True
    request = mux_python.CreateUploadRequest(
        new_asset_settings=mux_python.CreateAssetRequest(**asset_settings),
        cors_origin=cors_origin,
        timeout=3600,
        test=test or None,
    )
    return _uploads_api().create_direct_upload(request).data.to_dict()


def get_direct_upload(upload_id):
    return _uploads_api().get_direct_upload(upload_id).data.to_dict()


def get_asset(asset_id):
    return _assets_api().get_asset(asset_id).data.to_dict()


def iter_assets(page_size=100):
    """Every asset in the Mux environment, newest first."""
    api = _assets_api()
    page = 1
    while True:
        assets = api.list_assets(limit=page_size, page=page).data or []
        for asset in assets:
            yield asset.to_dict()
        if len(assets) < page_size:
            return
        page += 1


def delete_asset(asset_id):
    _assets_api().delete_asset(asset_id)


def create_playback_id(asset_id, policy):
    request = mux_python.CreatePlaybackIDRequest(policy=policy)
    return _assets_api().create_asset_playback_id(asset_id, request).data.to_dict()


def delete_playback_id(asset_id, playback_id):
    _assets_api().delete_asset_playback_id(asset_id, playback_id)


def update_asset_meta(video):
    """Send the video's title to Mux, where it labels the asset."""
    request = mux_python.UpdateAssetRequest(meta=_meta(video))
    return _assets_api().update_asset(video.asset_id, request).data.to_dict()


def set_thumbnail_time(asset_id, seconds):
    """Set, or with None clear, the frame Mux uses as the asset's still image.

    Mux accepts this only for a ready asset, and refuses (400) a time outside
    the video. mux-python 5.3 has no method for it, so these are raw calls.
    See https://www.mux.com/docs/guides/set-a-default-thumbnail
    """
    api_client = _api_client()
    options = {
        "path_params": {"ASSET_ID": asset_id},
        "header_params": {"Content-Type": "application/json"},
        "auth_settings": ["accessToken"],
        "_return_http_data_only": True,
        "_preload_content": False,
    }
    if seconds is None:
        api_client.call_api(
            "/video/v1/assets/{ASSET_ID}/thumbnail-time", "DELETE", **options
        )
    else:
        api_client.call_api(
            "/video/v1/assets/{ASSET_ID}",
            "PATCH",
            body={"thumbnail_time": float(seconds)},
            **options,
        )
