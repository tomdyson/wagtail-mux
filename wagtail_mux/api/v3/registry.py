from wagtail.api.v3.registry import ContentTypeRegistration, registry

from ...models import get_video_model
from .schemas import build_schemas

#: The schemas of the video model in use, set by ``register_content_types``.
schemas = None


def register_content_types():
    """Make the video model's schemas known to the API's ``/schema/`` routes."""
    global schemas
    model = get_video_model()
    schemas = build_schemas(model)
    item, detail, created, create, patch = schemas
    registry.register(
        ContentTypeRegistration(
            name=model._meta.label,
            label=str(model._meta.verbose_name),
            read_schema=detail,
            create_schema=create,
            patch_schema=patch,
        )
    )
