"""The videos routes, mounted at ``/mux-videos/`` under the API's address.

Each one needs a valid API token, reads included, and the model permission
the admin asks for the same thing. Edits go through the admin's own form and
the same calls to Mux (``services.save_edit``), so they behave as the admin
does.
"""

import logging
from typing import Literal, cast

from django.core.validators import URLValidator
from django.db import transaction
from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from ninja import Body, Query, Router, Schema, Status
from ninja.errors import HttpError
from ninja.pagination import paginate
from wagtail.actions import action_registry
from wagtail.api.v3.auth import BearerTokenAuth
from wagtail.api.v3.form_data import build_form_data
from wagtail.api.v3.pagination import WagtailLimitOffsetPagination
from wagtail.api.v3.permissions import require_any_permission
from wagtail.api.v3.schemas.params import OrderingSchema, SearchSchema
from wagtail.models import ReferenceIndex

from ... import services
from ...forms import get_video_form
from ...models import get_video_model
from ...views import cors_origin
from . import registry

logger = logging.getLogger(__name__)

Video = get_video_model()
ItemSchema, DetailSchema, CreatedSchema, CreateSchema, PatchSchema = cast(
    tuple, registry.schemas
)

router = Router(tags=["videos"], auth=BearerTokenAuth())

ANY_PERMISSION = ("add", "change", "delete", "view")
#: As the admin's upload and "Check with Mux" views ask.
ACT_PERMISSION = ("add", "change")
ORDERING_FIELDS = ["id", "title", "created_at", "updated_at"]
validate_url = URLValidator(schemes=["http", "https"])


class VideoFilterSchema(Schema):
    status: Literal["waiting", "preparing", "ready", "errored"] | None = None
    collection_id: int | None = None


def mux_failed(message, error):
    """Mux refused or couldn't be reached: a 502 that says so."""
    logger.exception("%s", message)
    return HttpError(502, f"{message} {services.describe_error(error)}")


def get_video(video_id):
    return get_object_or_404(Video, pk=video_id)


def bound_form(payload, user, *, instance, for_update):
    """The admin's form for the fields in ``payload``, bound to them.

    Fields the request leaves out are left out of the form too, so they keep
    their stored values (or, for a new video, the model's defaults).
    """
    fields = set(payload)
    if not for_update:
        fields.add("title")
    form_class = get_video_form(for_update=for_update, fields=fields)
    data = build_form_data(form_class, payload, instance=instance)
    return form_class(data=data, instance=instance, for_user=user)


@router.get(
    "/",
    response=list[ItemSchema],  # ty: ignore[invalid-type-form]
    url_name="list_mux_videos",
    summary="List videos",
    operation_id="mux_videos_list",
)
@paginate(WagtailLimitOffsetPagination, pass_parameter="pagination_info")  # noqa: S106
@require_any_permission(Video, ANY_PERMISSION)
def list_videos(
    request: HttpRequest,
    filters: VideoFilterSchema = Query(...),  # ty: ignore[call-non-callable]
    ordering: OrderingSchema = Query(...),  # ty: ignore[call-non-callable]
    search: SearchSchema = Query(...),  # ty: ignore[call-non-callable]
    **kwargs,
):
    queryset = Video._default_manager.select_related("collection")
    if filters.status:
        queryset = queryset.filter(status=filters.status)
    if filters.collection_id is not None:
        queryset = queryset.filter(collection_id=filters.collection_id)
    queryset = ordering.order_queryset(
        queryset, kwargs["pagination_info"], base_fields=ORDERING_FIELDS
    )
    return search.search_queryset(request, queryset)


@router.get(
    "/{video_id}/",
    response=DetailSchema,  # ty: ignore[invalid-type-form]
    url_name="detail_mux_video",
    summary="Video detail",
    operation_id="mux_videos_detail",
)
@require_any_permission(Video, ANY_PERMISSION)
def video_detail(request: HttpRequest, video_id: int):
    return get_video(video_id)


@router.post(
    "/",
    response={201: CreatedSchema},  # ty: ignore[invalid-type-form]
    url_name="create_mux_video",
    summary="Create video",
    description=(
        "Without `url`, the reply's `upload.url` is where to PUT the file. "
        "With `url`, Mux fetches the file from that public address itself."
    ),
    operation_id="mux_videos_create",
)
@require_any_permission(Video, ("add",))
def create_video(
    request: HttpRequest,
    data: CreateSchema = Body(...),  # ty: ignore[call-non-callable, invalid-type-form]
):
    source_url = data.url
    if source_url:
        validate_url(source_url)
    payload = data.model_dump(exclude={"url"}, exclude_unset=True)
    instance = Video(uploaded_by_user=request.user)
    form = bound_form(payload, request.user, instance=instance, for_update=False)
    action_class = action_registry.get_action_class(Video, "create")
    try:
        # A video that Mux can't start is not kept.
        with transaction.atomic():
            action_class(form.instance, user=request.user, form=form).execute()
            video = form.instance
            if source_url:
                video = services.start_from_url(video, source_url)
            else:
                upload_url = services.start_upload(video, cors_origin(request))
                video._api_upload = {"url": upload_url}
    except services.MUX_ERRORS as e:
        raise mux_failed("The video was not created.", e) from e
    return Status(201, video)


@router.patch(
    "/{video_id}/",
    response=DetailSchema,  # ty: ignore[invalid-type-form]
    url_name="update_mux_video",
    summary="Update video",
    description=(
        "As the admin's edit form: the title, poster time, playback and "
        "captions are changed at Mux too. A change Mux refuses, other than "
        "playback, is saved here and listed in `meta.warnings`; a playback "
        "change Mux refuses saves nothing (502)."
    ),
    operation_id="mux_videos_update",
)
@require_any_permission(Video, ("change",))
def update_video(
    request: HttpRequest,
    video_id: int,
    data: PatchSchema = Body(...),  # ty: ignore[call-non-callable, invalid-type-form]
):
    video = get_video(video_id)
    payload = data.model_dump(exclude_unset=True)
    form = bound_form(payload, request.user, instance=video, for_update=True)
    action_class = action_registry.get_action_class(Video, "edit")

    def save():
        action_class(form.instance, user=request.user, form=form).execute()
        return form.instance

    try:
        with transaction.atomic():
            video, result = services.save_edit(
                video, save, playback_editable="playback_policy" in form.fields
            )
    except services.PlaybackChangeError as e:
        raise HttpError(502, f"Playback could not be changed. {e}") from e
    video._api_warnings = result.warnings
    return video


@router.delete(
    "/{video_id}/",
    response={204: None},
    url_name="delete_mux_video",
    summary="Delete video",
    description=(
        "Deletes the video, and its asset at Mux if `MUX_DELETE_ASSET_ON_DELETE` "
        "is on, which can't be undone. Refused (409) while anything uses it."
    ),
    operation_id="mux_videos_delete",
)
@require_any_permission(Video, ("delete",))
def delete_video(request: HttpRequest, video_id: int):
    video = get_video(video_id)
    if ReferenceIndex.get_references_to(video).exists():
        raise HttpError(
            409, "This video is used elsewhere on the site. Remove it there first."
        )
    try:
        services.delete_asset(video)
    except services.MUX_ERRORS as e:
        raise mux_failed("The video was not deleted.", e) from e
    action_class = action_registry.get_action_class(Video, "delete")
    action_class(video, user=request.user).execute()
    return Status(204, None)


@router.post(
    "/{video_id}/actions/refresh/",
    response=DetailSchema,  # ty: ignore[invalid-type-form]
    url_name="refresh_mux_video",
    summary="Ask Mux about the video",
    description="For a site that Mux's webhooks can't reach.",
    operation_id="mux_videos_refresh",
)
@require_any_permission(Video, ACT_PERMISSION)
def refresh_video(request: HttpRequest, video_id: int):
    video = get_video(video_id)
    try:
        return services.refresh_video(video)
    except services.MUX_ERRORS as e:
        raise mux_failed("Mux could not be asked about the video.", e) from e


@router.post(
    "/{video_id}/actions/upload/",
    response=CreatedSchema,  # ty: ignore[invalid-type-form]
    url_name="upload_mux_video",
    summary="Get an upload address",
    description=(
        "For a video waiting for its file: where to PUT it. An earlier "
        "address is given again while Mux still accepts it. Refused (409) "
        "once the video has a file."
    ),
    operation_id="mux_videos_upload",
)
@require_any_permission(Video, ACT_PERMISSION)
def upload_video(request: HttpRequest, video_id: int):
    video = get_video(video_id)
    try:
        upload_url = services.start_upload(video, cors_origin(request))
    except services.MUX_ERRORS as e:
        raise mux_failed("The upload could not be started.", e) from e
    if upload_url is None:
        raise HttpError(409, "This video already has a file.")
    video._api_upload = {"url": upload_url}
    return video
