"""Routes for videos in Wagtail's API v3, which is a preview and may change.

``register()`` is called from the app's ``ready()`` when ``wagtail.api.v3``
is installed. Every route needs an API token, and the model permission.
"""

#: Where the routes go, under the API's own address.
MOUNT_PATH = "/mux-videos/"


def register():
    from wagtail.api.v3.api import api
    from wagtail.api.v3.schemas.generators.read import block_schema_builder

    from ..fields import MuxVideoSummary
    from .registry import register_content_types

    from ...blocks import MuxVideoChooserBlock

    # Must come before the router, which reads its schemas from the registry.
    register_content_types()
    block_schema_builder.register_block_schema(
        MuxVideoChooserBlock, lambda builder, block, name: MuxVideoSummary | None
    )

    from .router import router

    api.add_router(MOUNT_PATH, router)
