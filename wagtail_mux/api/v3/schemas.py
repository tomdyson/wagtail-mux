"""What the videos API reads and accepts."""

from typing import Any

from django.urls import NoReverseMatch, reverse
from ninja import Schema
from ninja.orm import create_schema
from wagtail.api.utils import get_full_url
from wagtail.api.v3.schemas import create_generator, patch_generator

#: Read from every video, besides its collection and ``meta``.
READ_FIELDS = [
    "id",
    "title",
    "status",
    "error_message",
    "asset_id",
    "playback_policy",
    "public_playback_id",
    "signed_playback_id",
    "duration",
    "aspect_ratio",
    "resolution",
    "audio_only",
    "thumbnail_time",
    "caption_language",
    "caption_status",
    "caption_error",
    "source_filename",
    "created_at",
    "updated_at",
]


class CollectionSchema(Schema):
    id: int
    name: str


class VideoMetaSchema(Schema):
    type: str
    detail_url: str | None = None
    #: The video's page in the Wagtail admin.
    admin_url: str | None = None
    #: The still image. For a signed video it carries a token, and lasts as
    #: long as signed tokens do (``MUX_SIGNED_TOKEN_TTL``).
    poster_url: str | None = None
    #: Changes saved here that Mux did not take (on an update).
    warnings: list[str] = []


class UploadSchema(Schema):
    #: Send the file here with a PUT, in one request or in chunks with
    #: ``Content-Range``. Mux accepts it for an hour.
    url: str


def _url(request, name, pk):
    try:
        path = reverse(name, args=[pk])
    except NoReverseMatch:
        return None
    return get_full_url(request, path) if request else path


class BaseVideoSchema(Schema):
    collection: CollectionSchema
    meta: VideoMetaSchema

    @staticmethod
    def resolve_meta(obj, context: dict) -> dict[str, Any]:
        request = context.get("request")
        detail_url = None
        try:
            path = reverse(
                "wagtailapi_v3:detail_mux_video", kwargs={"video_id": obj.pk}
            )
            detail_url = get_full_url(request, path) if request else path
        except NoReverseMatch:
            pass
        return {
            "type": obj._meta.label,
            "detail_url": detail_url,
            "admin_url": _url(request, "mux_videos:edit", obj.pk),
            "poster_url": obj.get_thumbnail_url() or None,
            "warnings": getattr(obj, "_api_warnings", []),
        }


def _own_fields(model):
    """A custom video model's own fields, from its admin forms."""
    concrete = {f.name for f in model._meta.concrete_fields}
    names = []
    for name in [*model.admin_create_form_fields, *model.admin_edit_form_fields]:
        if name in concrete and name not in READ_FIELDS + ["collection"]:
            if name not in names:
                names.append(name)
    return names


def _extend(schema, name, annotations, defaults=None):
    namespace = {"__annotations__": annotations, **(defaults or {})}
    return type(schema)(name, (schema,), namespace)


def build_schemas(model):
    """``(item, detail, created, create, patch)`` schemas for ``model``."""
    prefix = model._meta.object_name
    item = create_schema(
        model,
        name=f"{prefix}Schema",
        fields=READ_FIELDS + _own_fields(model),
        base_class=BaseVideoSchema,
    )
    detail = _extend(item, f"{prefix}DetailSchema", {"transcript": str})
    created = _extend(
        detail,
        f"{prefix}CreatedSchema",
        {"upload": UploadSchema | None},
        {
            "upload": None,
            "resolve_upload": staticmethod(
                lambda obj: getattr(obj, "_api_upload", None)
            ),
        },
    )
    create = create_generator.generate_schema(
        model,
        base_class=Schema,
        fields=list(model.admin_create_form_fields),
        required_fields=("title",),
    )
    create = _extend(
        create,
        f"{prefix}CreateWithSourceSchema",
        # Set it to have Mux fetch the file; leave it out to upload it.
        {"url": str | None},
        {"url": None},
    )
    patch = patch_generator.generate_schema(
        model,
        base_class=Schema,
        fields=list(model.admin_edit_form_fields),
    )
    return item, detail, created, create, patch
