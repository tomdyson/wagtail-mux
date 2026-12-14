"""Receiving Mux webhooks.

Mux signs each request with the webhook's secret; an unsigned or stale
request is refused. See https://www.mux.com/docs/core/verify-webhook-signatures
"""

import hashlib
import hmac
import json
import logging
import time
from datetime import timezone

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import services
from .conf import get_setting

logger = logging.getLogger(__name__)

ASSET_EVENTS = {
    "video.asset.created",
    "video.asset.ready",
    "video.asset.updated",
    "video.asset.errored",
}

TRACK_EVENTS = {
    "video.asset.track.created",
    "video.asset.track.ready",
    "video.asset.track.errored",
    "video.asset.track.skipped",
    "video.asset.track.deleted",
}


def parse_signature_header(header):
    """'t=1565220904,v1=20c75c…' → (1565220904, ['20c75c…'])."""
    timestamp = None
    signatures = []
    for part in (header or "").split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                return None, []
        elif key == "v1" and value:
            signatures.append(value)
    return timestamp, signatures


def verify_signature(body, header, secret, tolerance=None, now=None):
    """True if ``header`` is Mux's signature of ``body`` and is recent."""
    timestamp, signatures = parse_signature_header(header)
    if timestamp is None or not signatures or not secret:
        return False
    if tolerance is None:
        tolerance = get_setting("MUX_WEBHOOK_TOLERANCE")
    if now is None:
        now = time.time()
    if abs(now - timestamp) > tolerance:
        return False
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(expected, s) for s in signatures)


def _event_time(value):
    """Parse Mux's UTC timestamp in the same form as the database field."""
    if not isinstance(value, str):
        return None
    try:
        timestamp = parse_datetime(value)
    except ValueError:
        return None
    if timestamp is None:
        return None
    if django_timezone.is_naive(timestamp):
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    if not settings.USE_TZ:
        return django_timezone.make_naive(timestamp, timezone.utc)
    return timestamp


def handle_event(event_type, data, obj=None, *, created_at=None):
    """Act on one webhook event. Returns a short word saying what happened."""
    data = data or {}
    if event_type in ASSET_EVENTS:
        if not data.get("id"):
            return "ignored"
        # The envelope dates the event. data.created_at dates the asset.
        event_at = _event_time(created_at)
        video, created = services.sync_asset(data, event_at=event_at)
        if video is None:
            return "ignored"
        return "imported" if created else "updated"
    if event_type == "video.asset.deleted":
        asset_id = data.get("id") or (obj or {}).get("id")
        return "deleted" if services.delete_for_asset(asset_id) else "ignored"
    if event_type in TRACK_EVENTS:
        deleted = event_type == "video.asset.track.deleted"
        return "updated" if services.sync_track(data, deleted=deleted) else "ignored"
    if event_type == "video.upload.asset_created":
        return "linked" if services.link_upload(data) else "ignored"
    return "ignored"


@csrf_exempt
@require_POST
def webhook(request):
    secret = get_setting("MUX_WEBHOOK_SECRET")
    if not secret:
        logger.error("Mux webhook received but MUX_WEBHOOK_SECRET is not set.")
        return HttpResponse("Webhook secret is not configured.", status=503)
    if not verify_signature(request.body, request.headers.get("Mux-Signature"), secret):
        logger.warning("Mux webhook refused: bad or stale signature.")
        return HttpResponse("Invalid signature.", status=403)
    try:
        payload = json.loads(request.body)
        event_type = payload["type"]
    except (ValueError, KeyError, TypeError):
        return HttpResponse("Malformed payload.", status=400)
    result = handle_event(
        event_type,
        payload.get("data"),
        payload.get("object"),
        created_at=payload.get("created_at"),
    )
    logger.info("Mux webhook %s: %s", event_type, result)
    return JsonResponse({"status": result})
