"""Keeping video records in step with Mux.

Asset data arrives as a dict from two places, the API and webhooks, and both
go through ``apply_asset``.
"""

import logging
import uuid
from datetime import datetime, timezone

from django.db import IntegrityError, transaction

from . import client
from .conf import get_setting
from .models import PlaybackPolicy, VideoStatus, get_video_model

logger = logging.getLogger(__name__)

ASSET_STATUSES = {
    "preparing": VideoStatus.PREPARING,
    "ready": VideoStatus.READY,
    "errored": VideoStatus.ERRORED,
}


def _videos():
    return get_video_model()._default_manager


def _policy(playback_id):
    # mux-python gives the policy as a string; be tolerant of an enum.
    return str(playback_id.get("policy") or "")


def find_video(asset=None, upload_id=None):
    """The record for an asset: by asset ID, then upload ID, then passthrough."""
    asset = asset or {}
    asset_id = asset.get("id")
    if asset_id:
        video = _videos().filter(asset_id=asset_id).first()
        if video:
            return video
    upload_id = upload_id or asset.get("upload_id")
    if upload_id:
        video = _videos().filter(upload_id=upload_id, asset_id="").first()
        if video:
            return video
    passthrough = asset.get("passthrough")
    if passthrough:
        try:
            uid = uuid.UUID(str(passthrough))
        except ValueError:
            return None
        return _videos().filter(uid=uid, asset_id="").first()
    return None


def apply_asset(video, asset, save=True):
    """Copy what Mux says about an asset onto its record."""
    video.asset_id = asset["id"]
    if asset.get("upload_id") and not video.upload_id:
        video.upload_id = asset["upload_id"]

    status = ASSET_STATUSES.get(asset.get("status"))
    if status:
        video.status = status

    if "playback_ids" in asset:
        by_policy = {}
        for playback_id in asset.get("playback_ids") or []:
            by_policy.setdefault(_policy(playback_id), playback_id.get("id") or "")
        video.public_playback_id = by_policy.get("public", "")
        video.signed_playback_id = by_policy.get("signed", "")

    if asset.get("duration") is not None:
        video.duration = float(asset["duration"])
    if asset.get("aspect_ratio"):
        video.aspect_ratio = asset["aspect_ratio"]
    if asset.get("resolution_tier"):
        video.resolution = asset["resolution_tier"]
    if asset.get("thumbnail_time") is not None:
        # Set in the Mux dashboard, or by a Mux Robots job.
        video.thumbnail_time = float(asset["thumbnail_time"])
    tracks = asset.get("tracks")
    if tracks and video.status == VideoStatus.READY:
        video.audio_only = not any(t.get("type") == "video" for t in tracks)

    errors = asset.get("errors") or {}
    messages = errors.get("messages") or []
    if video.status == VideoStatus.ERRORED:
        video.error_message = "; ".join(messages) or errors.get("type") or "Unknown"
    else:
        video.error_message = ""

    if save:
        video.save()
    return video


def _created_at(asset):
    try:
        return datetime.fromtimestamp(int(asset["created_at"]), tz=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return None


def import_asset(asset):
    """Make a record for an asset this site did not upload."""
    meta = asset.get("meta") or {}
    video = get_video_model()(
        title=meta.get("title") or f"Mux asset {asset['id'][:8]}"
    )
    apply_asset(video, asset, save=False)
    # Follow the asset: a signed-only asset can't be played as public.
    if video.signed_playback_id and not video.public_playback_id:
        video.playback_policy = PlaybackPolicy.SIGNED
    elif video.public_playback_id:
        video.playback_policy = PlaybackPolicy.PUBLIC
    created_at = _created_at(asset)
    if created_at:
        video.created_at = created_at
    try:
        with transaction.atomic():
            video.save()
    except IntegrityError:
        # Another request imported the same asset a moment ago.
        video = _videos().get(asset_id=asset["id"])
        apply_asset(video, asset)
    return video


def sync_asset(asset, allow_import=None):
    """Update the record for an asset, importing it if allowed.

    Returns ``(video, created)``; ``video`` is None when the asset is unknown
    and importing is off.
    """
    video = find_video(asset)
    if video:
        apply_asset(video, asset)
        return video, False
    if allow_import is None:
        allow_import = get_setting("MUX_IMPORT_UNKNOWN_ASSETS")
    if not allow_import:
        return None, False
    return import_asset(asset), True


def link_upload(upload):
    """A direct upload has produced an asset: note the asset's ID."""
    asset_id = upload.get("asset_id")
    video = find_video(upload_id=upload.get("id"))
    if not (video and asset_id):
        return None
    video.asset_id = asset_id
    if video.status == VideoStatus.WAITING:
        video.status = VideoStatus.PREPARING
    video.save()
    return video


def delete_for_asset(asset_id):
    """The asset has gone from Mux: remove its record. Returns how many went."""
    if not asset_id:
        return 0
    videos = list(_videos().filter(asset_id=asset_id))
    for video in videos:
        video.delete()
    return len(videos)


def start_upload(video, cors_origin):
    """Return a URL to send this video's file to, or None if it already has one.

    An earlier upload URL is reused while Mux still accepts it.
    """
    if video.asset_id:
        return None
    if video.upload_id:
        try:
            upload = client.get_direct_upload(video.upload_id)
        except client.NotFoundException:
            upload = None
        if upload:
            if upload.get("asset_id"):
                link_upload(upload)
                video.refresh_from_db()
                return None
            if upload.get("status") == "waiting" and upload.get("url"):
                return upload["url"]
    upload = client.create_direct_upload(video, cors_origin)
    video.upload_id = upload["id"]
    video.save(update_fields=["upload_id", "updated_at"])
    return upload["url"]


def refresh_video(video):
    """Ask Mux about one video. For sites, or moments, without webhooks."""
    if not video.asset_id and video.upload_id:
        try:
            upload = client.get_direct_upload(video.upload_id)
        except client.NotFoundException:
            upload = {}
        if upload.get("asset_id"):
            video.asset_id = upload["asset_id"]
            video.status = VideoStatus.PREPARING
            video.save()
    if video.asset_id:
        try:
            asset = client.get_asset(video.asset_id)
        except client.NotFoundException:
            video.status = VideoStatus.ERRORED
            video.error_message = "This asset no longer exists at Mux."
            video.save()
            return video
        apply_asset(video, asset)
    return video


def set_playback_policy(video):
    """Make the asset's playback IDs match the video's policy.

    Going signed removes the public playback ID, so copies of the public
    address stop working. Going public keeps the signed ID, which does no harm.
    """
    if not video.asset_id:
        return video
    wanted = video.playback_policy
    asset = client.get_asset(video.asset_id)
    playback_ids = list(asset.get("playback_ids") or [])
    if not any(_policy(p) == wanted for p in playback_ids):
        playback_ids.append(client.create_playback_id(video.asset_id, wanted))
    if wanted == PlaybackPolicy.SIGNED:
        for playback_id in [p for p in playback_ids if _policy(p) == "public"]:
            client.delete_playback_id(video.asset_id, playback_id["id"])
            playback_ids.remove(playback_id)
    asset["playback_ids"] = playback_ids
    return apply_asset(video, asset)


def push_title(video):
    """Label the asset at Mux with the video's title."""
    if video.asset_id:
        client.update_asset_meta(video)


def push_thumbnail_time(video):
    """Make the video's poster time the asset's default still at Mux.

    Thumbnails made by this package ask for the time themselves, so this is
    for everything else: the Mux dashboard, and players elsewhere.
    Returns False, having done nothing, if the asset isn't ready to take it.
    """
    if not (video.asset_id and video.is_ready) or video.audio_only:
        return False
    client.set_thumbnail_time(video.asset_id, video.thumbnail_time)
    return True
