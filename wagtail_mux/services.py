"""Keeping video records in step with Mux.

Asset data arrives as a dict from two places, the API and webhooks, and both
go through ``apply_asset``.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _

from . import client, signing
from .conf import get_setting
from .models import CaptionStatus, PlaybackPolicy, VideoStatus, get_video_model

logger = logging.getLogger(__name__)

#: What a call to Mux can fail with: Mux refusing, or settings missing.
MUX_ERRORS = (client.ApiException, ImproperlyConfigured)


def describe_error(error):
    """A sentence for the editor; the detail goes to the log."""
    if isinstance(error, ImproperlyConfigured):
        return str(error)
    status = getattr(error, "status", None)
    if status in (401, 403):
        return _("Mux refused the access token (MUX_TOKEN_ID and MUX_TOKEN_SECRET).")
    return _("Mux could not be reached or returned an error. Try again shortly.")

ASSET_STATUSES = {
    "preparing": VideoStatus.PREPARING,
    "ready": VideoStatus.READY,
    "errored": VideoStatus.ERRORED,
}

# "skipped" is Mux declining to write captions, for a video without sound.
TRACK_STATUSES = {
    "preparing": CaptionStatus.PREPARING,
    "ready": CaptionStatus.READY,
    "errored": CaptionStatus.ERRORED,
    "skipped": CaptionStatus.ERRORED,
}


def _videos():
    return get_video_model()._default_manager


def _policy(playback_id):
    # mux-python gives the policy as a string; be tolerant of an enum.
    return str(playback_id.get("policy") or "")


def find_video(asset=None, upload_id=None, *, lock=False):
    """The record for an asset: by asset ID, then upload ID, then passthrough."""
    asset = asset or {}
    videos = _videos().select_for_update() if lock else _videos()
    asset_id = asset.get("id")
    if asset_id:
        video = videos.filter(asset_id=asset_id).first()
        if video:
            return video
    upload_id = upload_id or asset.get("upload_id")
    if upload_id:
        video = videos.filter(upload_id=upload_id, asset_id="").first()
        if video:
            return video
    passthrough = asset.get("passthrough")
    if passthrough:
        try:
            uid = uuid.UUID(str(passthrough))
        except ValueError:
            return None
        return videos.filter(uid=uid, asset_id="").first()
    return None


def _apply_playback_ids(video, playback_ids):
    by_policy = {}
    for playback_id in playback_ids or []:
        by_policy.setdefault(_policy(playback_id), playback_id.get("id") or "")
    video.public_playback_id = by_policy.get("public", "")
    video.signed_playback_id = by_policy.get("signed", "")


def apply_asset(video, asset, save=True, *, event_at=None):
    """Copy what Mux says about an asset onto its record."""
    if event_at and video.last_asset_event_at and event_at < video.last_asset_event_at:
        return video
    # Polls and older webhooks may have no event timestamp. Never roll a
    # finished asset back to its initial snapshot, including its playback IDs.
    if asset.get("status") == "preparing" and video.status in (
        VideoStatus.READY,
        VideoStatus.ERRORED,
    ):
        return video
    if event_at:
        video.last_asset_event_at = event_at
    video.asset_id = asset["id"]
    if asset.get("upload_id") and not video.upload_id:
        video.upload_id = asset["upload_id"]

    status = ASSET_STATUSES.get(asset.get("status"))
    if status:
        video.status = status

    if "playback_ids" in asset:
        _apply_playback_ids(video, asset["playback_ids"])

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
    if tracks:
        _apply_tracks(video, tracks)

    errors = asset.get("errors") or {}
    messages = errors.get("messages") or []
    if video.status == VideoStatus.ERRORED:
        video.error_message = "; ".join(messages) or errors.get("type") or "Unknown"
    else:
        video.error_message = ""

    if save:
        video.save(
            update_fields=[
                "asset_id",
                "upload_id",
                "status",
                "public_playback_id",
                "signed_playback_id",
                "duration",
                "aspect_ratio",
                "resolution",
                "thumbnail_time",
                "audio_only",
                "error_message",
                "last_asset_event_at",
                "updated_at",
                *CAPTION_FIELDS,
            ]
        )
    return video


def _created_at(asset):
    try:
        return datetime.fromtimestamp(int(asset["created_at"]), tz=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return None


def import_asset(asset, *, event_at=None):
    """Make a record for an asset this site did not upload."""
    meta = asset.get("meta") or {}
    model = get_video_model()
    title = meta.get("title") or f"Mux asset {asset['id'][:8]}"
    video = model(title=title[: model._meta.get_field("title").max_length])
    apply_asset(video, asset, save=False, event_at=event_at)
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
        with transaction.atomic():
            video = _videos().select_for_update().get(asset_id=asset["id"])
            apply_asset(video, asset, event_at=event_at)
    return video


def sync_asset(asset, allow_import=None, *, event_at=None):
    """Update the record for an asset, importing it if allowed.

    Returns ``(video, created)``; ``video`` is None when the asset is unknown
    and importing is off.
    """
    if allow_import is None:
        allow_import = get_setting("MUX_IMPORT_UNKNOWN_ASSETS")
    with transaction.atomic():
        video = find_video(asset, lock=True)
        created = video is None
        if video:
            apply_asset(video, asset, event_at=event_at)
        elif allow_import:
            video = import_asset(asset, event_at=event_at)
        else:
            return None, False
    # Caption work may call Mux. Release the row lock first.
    settle_captions(video)
    return video, created


@transaction.atomic
def link_upload(upload):
    """A direct upload has produced an asset: note the asset's ID."""
    asset_id = upload.get("asset_id")
    video = find_video(upload_id=upload.get("id"), lock=True)
    if not (video and asset_id):
        return None
    video.asset_id = asset_id
    if video.status == VideoStatus.WAITING:
        video.status = VideoStatus.PREPARING
    video.save(update_fields=["asset_id", "status", "updated_at"])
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
            # An upload URL carries the policy and captions chosen at creation.
            carries_captions = video.caption_status == CaptionStatus.PREPARING
            settings = upload.get("new_asset_settings") or {}
            policies = settings.get("playback_policies") or settings.get(
                "playback_policy"
            )
            if upload.get("status") == "waiting":
                if policies != [video.playback_policy]:
                    client.cancel_direct_upload(video.upload_id)
                elif upload.get("url") and carries_captions == bool(
                    video.caption_language
                ):
                    return upload["url"]
    upload = client.create_direct_upload(video, cors_origin)
    video.upload_id = upload["id"]
    if video.caption_language:
        # Asked for with the upload, so not to be asked for again.
        video.caption_status = CaptionStatus.PREPARING
    video.save(update_fields=["upload_id", "caption_status", "updated_at"])
    return upload["url"]


def start_from_url(video, url):
    """Have Mux fetch a saved video's file from a public URL.

    The asset carries the same passthrough ID, title, playback and captions
    as one made from an upload. Returns the video, now "preparing".
    """
    if video.asset_id or video.upload_id:
        raise ValueError("This video already has a file, or one on its way.")
    asset = client.create_asset_from_url(video, url)
    with transaction.atomic():
        # A webhook may have found the video by its passthrough meanwhile.
        video.refresh_from_db(from_queryset=_videos().select_for_update())
        if video.caption_language and not video.caption_status:
            # Asked for with the asset, so not to be asked for again.
            video.caption_status = CaptionStatus.PREPARING
        if not video.source_filename:
            name = PurePosixPath(urlsplit(url).path).name
            video.source_filename = name[:255]
        apply_asset(video, asset, save=False)
        video.save()
    return video


def refresh_video(video):
    """Ask Mux about one video. For sites, or moments, without webhooks."""
    if not video.asset_id and video.upload_id:
        try:
            upload = client.get_direct_upload(video.upload_id)
        except client.NotFoundException:
            upload = {}
        if upload.get("asset_id"):
            link_upload(upload)
            video.refresh_from_db()
    if video.asset_id:
        # Do not hold a row lock over the network. If an edit or webhook
        # landed meanwhile, the next poll can fetch a fresh snapshot.
        version = video.updated_at
        try:
            asset = client.get_asset(video.asset_id)
        except client.NotFoundException:
            asset = None
        with transaction.atomic():
            video.refresh_from_db(from_queryset=_videos().select_for_update())
            if version != video.updated_at:
                return video
            if asset is None:
                video.status = VideoStatus.ERRORED
                video.error_message = "This asset no longer exists at Mux."
                video.save(update_fields=["status", "error_message", "updated_at"])
                return video
            apply_asset(video, asset)
        settle_captions(video)
    return video


def set_playback_policy(video):
    """Make the asset's playback IDs match the video's policy.

    Going signed removes the public playback ID, so copies of the public
    address stop working. Going public keeps the signed ID, which does no harm.
    """
    if not video.asset_id and video.upload_id:
        # An outstanding URL can still create an asset with the old policy.
        # If it has finished already, change that asset's IDs instead.
        try:
            upload = client.get_direct_upload(video.upload_id)
        except client.NotFoundException:
            upload = {}
        if upload.get("asset_id"):
            video.asset_id = upload["asset_id"]
            video.status = VideoStatus.PREPARING
            video.save(update_fields=["asset_id", "status", "updated_at"])
        else:
            if upload.get("status") == "waiting":
                client.cancel_direct_upload(video.upload_id)
            video.upload_id = ""
            video.source_filename = ""
            video.caption_status = ""
            video.save(
                update_fields=[
                    "upload_id",
                    "source_filename",
                    "caption_status",
                    "updated_at",
                ]
            )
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
    # The snapshot predates any other changes made on this same form.
    _apply_playback_ids(video, playback_ids)
    video.save(
        update_fields=[
            "playback_policy",
            "public_playback_id",
            "signed_playback_id",
            "updated_at",
        ]
    )
    return video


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


# Editing and deleting, for the admin and the API alike


class PlaybackChangeError(Exception):
    """Mux could not apply a new playback policy: the edit must roll back."""


#: The stored values that decide what an edit has to tell Mux.
SYNCED_FIELDS = ("playback_policy", "title", "thumbnail_time", "caption_language")


@dataclass
class EditResult:
    """What happened at Mux after an edit was saved."""

    #: Mux has been asked to write captions now.
    captions_requested: bool = False
    #: Changes saved here that Mux did not take, as sentences for the editor.
    warnings: list[str] = field(default_factory=list)


def save_edit(video, save, *, playback_editable=True):
    """Save an edit to a video, then bring its asset at Mux into line.

    ``save`` saves the edited video and returns it: a form's save, say. The
    edit is compared with what is stored, not with what a form thinks has
    changed, since that decides whether playback IDs are altered at Mux.
    ``playback_editable`` says whether the edit could have set the policy,
    and so may repair playback IDs that don't match it.

    Call inside a transaction. ``PlaybackChangeError`` means Mux refused the
    new playback policy and the transaction must roll back, saving nothing.
    Any other step that Mux refuses leaves the edit saved, with a warning.
    Returns ``(video, EditResult)``.
    """
    stored = {}
    if video.pk is not None:
        stored = (
            _videos().filter(pk=video.pk).values(*SYNCED_FIELDS).first() or {}
        )
    video = save()
    result = EditResult()
    policy_changed = video.playback_policy != stored.get("playback_policy")
    needs_repair = (video.is_ready and not video.playback_id) or (
        video.is_signed and video.public_playback_id
    )
    if (video.asset_id or video.upload_id) and (
        policy_changed or (needs_repair and playback_editable)
    ):
        try:
            set_playback_policy(video)
        except MUX_ERRORS as e:
            logger.exception("Could not change Mux playback")
            raise PlaybackChangeError(describe_error(e)) from e

    def tell_mux(action, failure):
        try:
            return action(video)
        except MUX_ERRORS as e:
            logger.exception("%s", failure)
            result.warnings.append(f"{failure} {describe_error(e)}")

    if video.caption_language != stored.get("caption_language"):
        # Before the file is uploaded this only resets what is stored here;
        # the upload itself then asks for the captions.
        result.captions_requested = bool(
            tell_mux(
                set_captions,
                _("The captions setting was saved here but not changed at Mux."),
            )
        )
    if not video.asset_id:
        return video, result
    if video.title != stored.get("title"):
        tell_mux(push_title, _("The new title was saved here but not sent to Mux."))
    if video.thumbnail_time != stored.get("thumbnail_time"):
        tell_mux(
            push_thumbnail_time,
            _("The poster time was saved here but Mux did not accept it."),
        )
    return video, result


def deletes_asset(video):
    """Whether deleting this video deletes its asset at Mux too."""
    return bool(get_setting("MUX_DELETE_ASSET_ON_DELETE") and video.asset_id)


def delete_asset(video):
    """Delete a video's asset at Mux, before the video itself is deleted.

    Does nothing if ``MUX_DELETE_ASSET_ON_DELETE`` is off. Raises one of
    ``MUX_ERRORS`` if Mux refuses, in which case keep the video.
    """
    if not deletes_asset(video):
        return
    try:
        client.delete_asset(video.asset_id)
    except client.NotFoundException:
        pass  # Already gone from Mux.


# Captions
#
# A video has at most one caption track here: the one Mux writes from its
# speech. Any others on the asset still show in the player's captions menu.

CAPTION_FIELDS = (
    "caption_language",
    "caption_status",
    "caption_track_id",
    "caption_error",
    "transcript",
)


def _is_caption_track(track):
    return (
        track.get("type") == "text"
        and (track.get("text_type") or "subtitles") == "subtitles"
    )


def _is_generated(track):
    return str(track.get("text_source") or "").startswith("generated")


def _clear_captions(video):
    video.caption_track_id = ""
    video.caption_status = ""
    video.caption_error = ""
    video.transcript = ""


def _apply_tracks(video, tracks):
    """Find the video's caption track among an asset's tracks."""
    captions = [
        t for t in tracks if _is_caption_track(t) and t.get("status") != "deleted"
    ]
    if video.caption_track_id:
        for track in captions:
            if track.get("id") == video.caption_track_id:
                apply_track(video, track)
                return
        if video.caption_status != CaptionStatus.PREPARING:
            # Someone removed the captions at Mux.
            _clear_captions(video)
            video.caption_language = ""
        return
    generated = [t for t in captions if _is_generated(t)]
    if video.caption_language:
        # Waiting for the captions this site asked for.
        candidates = generated
    else:
        # An asset that arrived with captions, however they were made.
        candidates = generated or captions
    if candidates:
        apply_track(video, candidates[0])


def apply_track(video, track, deleted=False):
    """Copy what Mux says about a caption track onto its video.

    Returns False, having changed nothing, if the track is not this video's
    caption track. Does not save.
    """
    if not _is_caption_track(track):
        return False
    track_id = track.get("id") or ""
    if not track_id:
        return False
    status = "deleted" if deleted else track.get("status")
    if video.caption_track_id:
        if track_id != video.caption_track_id:
            return False
    elif status == "deleted" or (video.caption_language and not _is_generated(track)):
        return False

    if status == "deleted":
        _clear_captions(video)
        video.caption_language = ""
        return True
    if status not in TRACK_STATUSES:
        return False

    if track_id != video.caption_track_id:
        video.caption_track_id = track_id
        video.transcript = ""
    video.caption_status = TRACK_STATUSES[status]
    if not video.caption_language:
        video.caption_language = track.get("language_code") or "auto"
    if video.caption_status == CaptionStatus.ERRORED:
        error = track.get("error") or {}
        video.caption_error = (
            "; ".join(error.get("messages") or [])
            or error.get("type")
            or ("No speech track to caption" if status == "skipped" else "Unknown")
        )
        video.transcript = ""
    else:
        video.caption_error = ""
    return True


def sync_track(track, deleted=False):
    """News of one track, from a webhook. Returns its video, or None."""
    video = None
    if track.get("asset_id"):
        video = _videos().filter(asset_id=track["asset_id"]).first()
    if video is None and track.get("id"):
        video = _videos().filter(caption_track_id=track["id"]).first()
    if video is None or not apply_track(video, track, deleted=deleted):
        return None
    video.save(update_fields=[*CAPTION_FIELDS, "updated_at"])
    settle_captions(video)
    return video


def request_captions(video):
    """Ask Mux to write captions for a video whose asset is ready.

    Returns True if it was asked. A video that isn't ready yet is asked for
    when it is, by ``settle_captions``.
    """
    if not (video.caption_language and video.asset_id and video.is_ready):
        return False
    asset = client.get_asset(video.asset_id)
    audio = [t for t in asset.get("tracks") or [] if t.get("type") == "audio"]
    if not audio:
        video.caption_status = CaptionStatus.ERRORED
        video.caption_error = "This video has no sound to caption."
        video.save(update_fields=["caption_status", "caption_error", "updated_at"])
        return False
    audio_track = next((t for t in audio if t.get("primary")), audio[0])
    tracks = client.generate_captions(
        video.asset_id, audio_track["id"], video.caption_language
    )
    video.caption_track_id = (tracks[0].get("id") or "") if tracks else ""
    video.caption_status = CaptionStatus.PREPARING
    video.caption_error = ""
    video.transcript = ""
    video.save(
        update_fields=[
            "caption_track_id",
            "caption_status",
            "caption_error",
            "transcript",
            "updated_at",
        ]
    )
    return True


def fetch_transcript(video):
    """Store the words of a video's captions. Returns True if it did."""
    playback_id = (
        video.playback_id or video.public_playback_id or video.signed_playback_id
    )
    if not (video.has_captions and playback_id):
        return False
    token = None
    if playback_id == video.signed_playback_id:
        token = signing.playback_token(playback_id)
    video.transcript = client.get_transcript(
        playback_id, video.caption_track_id, token
    )
    video.save(update_fields=["transcript", "updated_at"])
    return True


def settle_captions(video):
    """Do whatever a video's captions are waiting for.

    Called whenever news of the asset arrives: it asks for captions that were
    chosen before the asset was ready, and fetches the words of captions that
    are. A failure is logged rather than raised, because the news itself has
    been dealt with; the next news, or "Check with Mux", tries again.
    """
    try:
        if (
            video.is_ready
            and video.caption_language
            and not video.caption_status
            and not video.caption_track_id
        ):
            request_captions(video)
        elif video.has_captions and not video.transcript:
            fetch_transcript(video)
    except client.ApiException as e:
        logger.warning("Could not ask Mux for captions for video %s: %s", video.pk, e)
        status = getattr(e, "status", None) or 0
        if 400 <= status < 500 and status not in (401, 403, 429):
            # Mux won't do it for this asset, so don't keep asking.
            video.caption_status = CaptionStatus.ERRORED
            video.caption_error = "Mux refused to write captions for this video."
            video.save(update_fields=["caption_status", "caption_error", "updated_at"])
    except (client.TranscriptError, ImproperlyConfigured) as e:
        logger.warning("Could not fetch the transcript of video %s: %s", video.pk, e)


def set_captions(video):
    """Make the asset's captions match the video's caption language.

    For when the language has changed: the old captions and their transcript
    go, and new ones are asked for. Returns True if Mux was asked to write
    captions now, rather than later or not at all.
    """
    if video.caption_track_id and video.asset_id:
        try:
            client.delete_track(video.asset_id, video.caption_track_id)
        except client.NotFoundException:
            pass  # Already gone from Mux.
    _clear_captions(video)
    video.save(update_fields=[*CAPTION_FIELDS, "updated_at"])
    return request_captions(video)
