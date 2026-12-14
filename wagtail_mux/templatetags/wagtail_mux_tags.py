from django import template
from django.utils.html import format_html, format_html_join

from ..conf import get_setting

register = template.Library()


def _attributes(options):
    """accent_color="#fa50b5", autoplay=True → ' accent-color="#fa50b5" autoplay'."""
    pairs = []
    flags = []
    for name, value in options.items():
        name = name.replace("_", "-")
        if value is True:
            flags.append((name,))
        elif value not in (False, None, ""):
            pairs.append((name, value))
    return format_html_join("", ' {}="{}"', pairs) + format_html_join("", " {}", flags)


@register.inclusion_tag("wagtail_mux/player.html")
def mux_player(video, **options):
    """Render <mux-player> for a video; nothing if it can't be played yet.

    Keyword arguments become attributes of the element, with underscores
    turned into hyphens: ``{% mux_player page.video accent_color="#fa50b5" %}``.
    """
    if not video or not video.is_playable:
        return {"video": None}
    tokens = video.get_playback_tokens()
    return {
        "video": video,
        "tokens": tokens,
        # A signed video carries its poster time inside the thumbnail token.
        "thumbnail_time": (
            None if tokens or video.audio_only else video.thumbnail_time
        ),
        "attributes": _attributes(options),
    }


@register.simple_tag
def mux_player_script():
    """The <script> tag that defines <mux-player>. Include it once per page."""
    return format_html(
        '<script src="{}" defer></script>', get_setting("MUX_PLAYER_SCRIPT_URL")
    )


@register.simple_tag
def mux_thumbnail_url(video, width=None, height=None, time=None, fit_mode=None):
    """The address of a still image from a video, or '' if it has none yet."""
    if not video:
        return ""
    return video.get_thumbnail_url(
        width=width, height=height, time=time, fit_mode=fit_mode
    )
