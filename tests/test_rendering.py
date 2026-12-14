import jwt
import pytest
from django.template import Context, Template
from wagtail.models import Page

from tests.testapp.models import VideoPage
from wagtail_mux.blocks import MuxVideoChooserBlock


def render(source, **context):
    return Template("{% load wagtail_mux_tags %}" + source).render(Context(context))


def test_public_video_renders_a_player_without_tokens(ready_video):
    html = render("{% mux_player video %}", video=ready_video)
    assert "<mux-player" in html
    assert 'playback-id="public-1"' in html
    assert "playback-token" not in html
    assert 'metadata-video-title="Purcell chaconne"' in html
    assert "aspect-ratio: 16 / 9" in html


def test_signed_video_renders_tokens_for_video_poster_and_storyboard(
    signed_video, public_key
):
    signed_video.thumbnail_time = 30
    html = render("{% mux_player video %}", video=signed_video)
    assert 'playback-id="signed-2"' in html
    assert "aspect-ratio: 4 / 3" in html
    for attribute, audience in (
        ("playback-token", "v"),
        ("thumbnail-token", "t"),
        ("storyboard-token", "s"),
    ):
        token = html.split(f'{attribute}="')[1].split('"')[0]
        claims = jwt.decode(token, public_key, algorithms=["RS256"], audience=audience)
        assert claims["sub"] == "signed-2"
    # The poster time travels inside the thumbnail token, not as an attribute.
    assert "thumbnail-time" not in html
    thumbnail = html.split('thumbnail-token="')[1].split('"')[0]
    assert jwt.decode(thumbnail, public_key, algorithms=["RS256"], audience="t")["time"] == 30


def test_audio_only_video_renders_an_audio_player(ready_video, signed_video):
    ready_video.audio_only = True
    ready_video.thumbnail_time = 5
    html = render("{% mux_player video %}", video=ready_video)
    assert " audio " in html
    assert "aspect-ratio" not in html
    assert "thumbnail-time" not in html

    signed_video.audio_only = True
    html = render("{% mux_player video %}", video=signed_video)
    assert "playback-token=" in html
    assert "thumbnail-token" not in html
    assert "storyboard-token" not in html


def test_public_video_poster_time_is_an_attribute(ready_video):
    ready_video.thumbnail_time = 12.5
    html = render("{% mux_player video %}", video=ready_video)
    assert 'thumbnail-time="12.5"' in html


def test_options_become_attributes(ready_video):
    html = render(
        '{% mux_player video accent_color="#4f46e5" autoplay=True loop=False %}',
        video=ready_video,
    )
    assert 'accent-color="#4f46e5"' in html
    assert " autoplay" in html
    assert "loop" not in html


def test_titles_and_options_are_escaped(ready_video):
    ready_video.title = 'A "quoted" <title>'
    html = render('{% mux_player video title=evil %}', video=ready_video, evil='"><script>')
    assert "<script>" not in html
    assert "&quot;quoted&quot; &lt;title&gt;" in html


def test_nothing_is_rendered_until_the_video_is_ready(make_video):
    assert render("{% mux_player video %}", video=make_video()).strip() == ""
    assert render("{% mux_player video %}", video=None).strip() == ""


def test_player_script_tag(settings):
    assert (
        render("{% mux_player_script %}")
        == '<script src="https://cdn.jsdelivr.net/npm/@mux/mux-player@3" defer></script>'
    )
    settings.MUX_PLAYER_SCRIPT_URL = "/static/mux-player.js"
    assert 'src="/static/mux-player.js"' in render("{% mux_player_script %}")


def test_thumbnail_url_tag(ready_video):
    assert (
        render("{% mux_thumbnail_url video width=640 %}", video=ready_video)
        == "https://image.mux.com/public-1/thumbnail.jpg?width=640"
    )
    assert render("{% mux_thumbnail_url video %}", video=None) == ""


def test_block_renders_a_player(ready_video):
    block = MuxVideoChooserBlock()
    html = block.render(block.to_python(ready_video.pk))
    assert 'playback-id="public-1"' in html


def test_block_is_described_by_its_own_path_in_migrations():
    path, args, kwargs = MuxVideoChooserBlock().deconstruct()
    assert path == "wagtail_mux.blocks.MuxVideoChooserBlock"


@pytest.mark.django_db
def test_page_with_a_video_field_and_a_video_block(client, ready_video, signed_video):
    root = Page.objects.get(depth=1)
    page = VideoPage(
        title="Sounds Historical",
        slug="sounds-historical",
        video=ready_video,
        body=[("video", signed_video)],
    )
    root.add_child(instance=page)
    html = page.serve(client.get("/").wsgi_request).rendered_content
    assert html.count("<mux-player") == 2
    assert 'playback-id="public-1"' in html
    assert 'playback-id="signed-2"' in html
    assert "@mux/mux-player" in html


@pytest.mark.django_db
def test_deleting_a_video_leaves_the_page_standing(ready_video):
    root = Page.objects.get(depth=1)
    page = root.add_child(
        instance=VideoPage(title="Gone", slug="gone", video=ready_video)
    )
    ready_video.delete()
    page.refresh_from_db()
    assert page.video is None
