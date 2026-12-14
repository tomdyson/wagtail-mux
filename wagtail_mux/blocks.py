from django.utils.functional import cached_property
from wagtail.blocks import ChooserBlock


class MuxVideoChooserBlock(ChooserBlock):
    """A StreamField block for one Mux video; renders a player.

    The model and widget are looked up lazily, as Wagtail's own image and
    document blocks do, so that this module can be imported from a models.py.
    """

    @cached_property
    def target_model(self):
        from .models import get_video_model

        return get_video_model()

    @cached_property
    def widget(self):
        from .viewsets import mux_video_chooser_viewset

        return mux_video_chooser_viewset.widget_class()

    def get_api_representation(self, value, context=None):
        """A short description of the video; see ``get_api_summary``."""
        if value is None:
            return None
        return value.get_api_summary()

    class Meta:
        icon = "media"
        template = "wagtail_mux/blocks/video.html"
