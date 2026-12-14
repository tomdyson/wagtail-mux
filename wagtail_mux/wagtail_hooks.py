from wagtail import hooks

from .viewsets import mux_video_chooser_viewset, mux_video_viewset


@hooks.register("register_admin_viewset")
def register_mux_viewsets():
    return [mux_video_viewset, mux_video_chooser_viewset]
