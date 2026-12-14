# wagtail-mux

[![PyPI](https://img.shields.io/pypi/v/wagtail-mux.svg)](https://pypi.org/project/wagtail-mux/)
[![Tests](https://github.com/tomdyson/wagtail-mux/actions/workflows/test.yml/badge.svg)](https://github.com/tomdyson/wagtail-mux/actions/workflows/test.yml)
[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue.svg)](LICENSE)

Video for [Wagtail](https://wagtail.org/), hosted by [Mux](https://www.mux.com/).
Editors upload from the Wagtail admin, straight from the browser to Mux, and
choose videos in pages the way they choose images. Mux does the encoding,
streaming, thumbnails and captions; your site keeps a small record of each
video.

![The videos listing in the Wagtail admin](https://raw.githubusercontent.com/tomdyson/wagtail-mux/main/docs/images/listing.png)

## What you get

- **A Videos section in the admin.** One page to describe a video and drop
  its file; a listing with thumbnails, lengths and status; and an edit
  screen whose player appears by itself when Mux has finished.
- **A chooser and a StreamField block.** The chooser has an Upload tab, so
  an editor can add a video without leaving the page they are writing.
- **Template tags.** `{% mux_player %}` and `{% mux_thumbnail_url %}`.
- **Public or signed playback**, set per video and changeable later.
- **Captions and transcripts.** Mux writes captions from the speech, per
  video and only if you ask; the transcript is stored and searchable.
- **Poster frames.** Pause the player on the frame you want and press a
  button.
- **Audio too.** A file with no picture gets an audio player.
- **Your own fields.** The video model is swappable, like Wagtail's images.
- **Kept in step with Mux** by a webhook that checks Mux's signature, with
  a `mux_sync` command for catching up.
- **An API, experimental**, on Wagtail's API v3: videos can be listed,
  created (from a file or a URL), edited and deleted without a browser.

Needs Wagtail 8.1 or later, which means Python 3.11 or later. Live streaming is not
covered.

| | |
|---|---|
| ![Adding a video](https://raw.githubusercontent.com/tomdyson/wagtail-mux/main/docs/images/add.png) | ![The edit screen](https://raw.githubusercontent.com/tomdyson/wagtail-mux/main/docs/images/edit.png) |
| ![The chooser](https://raw.githubusercontent.com/tomdyson/wagtail-mux/main/docs/images/chooser.png) | ![Chosen videos in the page editor](https://raw.githubusercontent.com/tomdyson/wagtail-mux/main/docs/images/page-editor.png) |

## Contents

- [Install](#install)
- [Adding a video](#adding-a-video)
- [Captions and transcripts](#captions-and-transcripts)
- [Using videos in pages](#using-videos-in-pages)
- [Public and signed playback](#public-and-signed-playback)
- [Adding your own fields](#adding-your-own-fields)
- [Settings](#settings)
- [Keeping in step with Mux](#keeping-in-step-with-mux)
- [The API (experimental)](#the-api-experimental)
- [What it costs](#what-it-costs)
- [Translations](#translations)
- [Development](#development)

## Install

```bash
pip install wagtail-mux
```

Add the app and its settings:

```python
INSTALLED_APPS = [
    # ...
    "wagtail_mux",
]

MUX_TOKEN_ID = os.environ["MUX_TOKEN_ID"]
MUX_TOKEN_SECRET = os.environ["MUX_TOKEN_SECRET"]
MUX_WEBHOOK_SECRET = os.environ.get("MUX_WEBHOOK_SECRET")

# Only for signed playback:
MUX_SIGNING_KEY_ID = os.environ.get("MUX_SIGNING_KEY_ID")
MUX_SIGNING_PRIVATE_KEY = os.environ.get("MUX_SIGNING_PRIVATE_KEY")
```

Add the webhook URL, then migrate:

```python
urlpatterns = [
    path("mux/", include("wagtail_mux.urls")),
    # ...
]
```

```bash
python manage.py migrate
```

### In the Mux dashboard

1. **Access token** (Settings → Access Tokens): Mux Video, read and write.
   Its ID and secret are `MUX_TOKEN_ID` and `MUX_TOKEN_SECRET`.
2. **Webhook** (Settings → Webhooks): point it at
   `https://your-site.example/mux/webhook/`. Its signing secret is
   `MUX_WEBHOOK_SECRET`.
3. **Signing key** (Settings → Signing Keys), if you want signed playback. Use
   the base64 private key Mux shows you as `MUX_SIGNING_PRIVATE_KEY`.

Use a Mux environment of its own for each site if you can. If an environment
is shared, set `MUX_IMPORT_UNKNOWN_ASSETS = False` so that this site keeps
only the videos uploaded through it.

## Adding a video

**Videos → Add video** is one page: a title, whether playback is public or
signed, captions, and a box to drop the file on. Choosing the file creates
the video and sends the file from the browser directly to Mux. Leave the
title blank to use the file's name.

When the upload finishes you land on the video's edit screen, which follows
Mux's progress by itself and shows the player once the video is ready. With
a webhook the site hears from Mux directly; without one (on a laptop, say)
the screen asks Mux while it is open, and has a **Check with Mux** button.

Each video records the name of the uploaded file and who added it. A file
with no picture is marked audio-only and gets an audio player.

On the edit screen:

- **Title**: changing it also relabels the asset in the Mux dashboard.
- **Poster time**: the second of the video to use as its still image. Pause
  the player where you want it and press **Use this frame as the poster**. It
  is saved to the asset at Mux as well, so the Mux dashboard and players
  elsewhere show the same frame.
- **Captions**: see below.
- **Collection**: for filing and filtering videos. Permissions are for all
  videos, not per collection.

## Captions and transcripts

Mux can write captions from the speech in a video, at no extra charge. They
are off unless you choose a language in the **Captions** field, on the add
form or later on the edit screen. Nothing is captioned automatically.

- Chosen before the upload, the captions are asked for with the file. Chosen
  later, Mux is asked when you save. Either way they take about a tenth of
  the video's length to arrive.
- Viewers turn them on and off in the player. Mux Player shows them when the
  video starts; pass `default_hidden_captions=True` to `{% mux_player %}` to
  start with them off.
- The words are stored on the video as `transcript` and indexed, so the
  admin's search box, the chooser and Wagtail search all find a video by
  what is said in it. Print it with `{{ video.transcript|linebreaks }}`.
  `video.get_captions_url` is the address of the timed WebVTT file.
- Changing the language, or choosing *No captions*, deletes the captions at
  Mux and the transcript here.
- Captions that came with an imported asset are picked up, transcript
  included.

Mux says the captions work well for reasonably clear speech and less well
over music, noise or long silences, and that they should be in the language
spoken, not a translation. The transcript is Mux's and can't be corrected
here. A video has one caption track in this package; other text tracks on
the asset still appear in the player.

`MUX_CAPTION_LANGUAGES` sets which languages are offered. Mux calls English,
Spanish, Italian, Portuguese, German and French stable and the rest beta.

## Using videos in pages

A foreign key gets the chooser automatically. The chooser lists videos with
their thumbnails, and has an **Upload** tab, so an editor can add a video
without leaving the page they are writing. A chosen video shows its
thumbnail and length, or what it is waiting for.

```python
from wagtail.admin.panels import FieldPanel
from wagtail.fields import StreamField
from wagtail.models import Page
from wagtail_mux.blocks import MuxVideoChooserBlock
from wagtail_mux.models import get_video_model_string


class ConcertPage(Page):
    video = models.ForeignKey(
        get_video_model_string(),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    body = StreamField([("video", MuxVideoChooserBlock())], blank=True)

    content_panels = Page.content_panels + [FieldPanel("video"), FieldPanel("body")]
```

In the template:

```html
{% load wagtailcore_tags wagtail_mux_tags %}

<head>
  {% mux_player_script %}
</head>

{% mux_player page.video %}
{% mux_player page.video accent_color="#4f46e5" autoplay=True %}

{% include_block page.body %}

<img src="{% mux_thumbnail_url page.video width=640 %}" alt="">
```

`{% mux_player %}` renders nothing until the video is ready. Extra arguments
become attributes of `<mux-player>`, with underscores turned into hyphens. To
change the markup, override `wagtail_mux/player.html`; for the block,
`wagtail_mux/blocks/video.html`.

Mux describes Mux Player as in maintenance mode and points new projects to
Video.js. The player template is the only place that would need to change.

## Public and signed playback

- **Public**: anyone who has the video's address can play it.
- **Signed**: the video plays only with a short-lived token, which
  `{% mux_player %}` and `{% mux_thumbnail_url %}` add for you. Tokens last 12
  hours by default (`MUX_SIGNED_TOKEN_TTL`), so a cached page must not be
  kept longer than that.

Changing a video from public to signed on its edit screen removes the public
playback ID at Mux, so copies of the old address stop working. Changing from
signed to public adds a public ID. If Mux cannot apply the change, the form
shows an error and keeps the previous setting until you save successfully.
Changing playback while an upload is pending cancels that upload. Upload the
file again to use the new playback setting.

Signed playback controls who can fetch the video; it is the page that decides
who gets a token. Put the page behind Wagtail's page privacy, or your own
check, if only some people should watch.

## Adding your own fields

The built-in model holds what Mux needs and little else. What a video means
on a page (a caption, who is in it, whether to show it) usually belongs on
the page. For fields that belong to the video itself, make your own model:

```python
# myapp/models.py
from wagtail_mux.models import AbstractMuxVideo


class Video(AbstractMuxVideo):
    credit = models.CharField(max_length=255, blank=True)

    admin_create_form_fields = AbstractMuxVideo.admin_create_form_fields + ["credit"]
    admin_edit_form_fields = AbstractMuxVideo.admin_edit_form_fields + ["credit"]
```

```python
# settings.py
WAGTAIL_MUX_VIDEO_MODEL = "myapp.Video"
```

Decide this before you have videos: changing the setting later does not move
existing records. Everywhere else, refer to the model with
`get_video_model()` or, in foreign keys, `get_video_model_string()`, both
from `wagtail_mux.models`. The built-in model's table is still created, and
stays empty.

## Settings

| Setting | Default | |
|---|---|---|
| `WAGTAIL_MUX_VIDEO_MODEL` | `"wagtail_mux.MuxVideo"` | Your own video model, if you have one. |
| `MUX_TOKEN_ID`, `MUX_TOKEN_SECRET` | | API access token. |
| `MUX_WEBHOOK_SECRET` | | Webhooks are refused (503) without it. |
| `MUX_SIGNING_KEY_ID`, `MUX_SIGNING_PRIVATE_KEY` | | For signed playback. The key may be base64 or PEM. |
| `MUX_PLAYBACK_POLICY` | `"public"` | What a new video starts as: `"public"` or `"signed"`. |
| `MUX_VIDEO_QUALITY` | `None` | `"basic"`, `"plus"` or `"premium"`; `None` uses the Mux environment's default. |
| `MUX_SIGNED_TOKEN_TTL` | `43200` | Seconds a signed token lasts. |
| `MUX_WEBHOOK_TOLERANCE` | `300` | Seconds a webhook's timestamp may be out by. |
| `MUX_IMPORT_UNKNOWN_ASSETS` | `True` | Make records for assets created outside this site. |
| `MUX_DELETE_ASSET_ON_DELETE` | `True` | Deleting a video in the admin deletes the asset at Mux. |
| `MUX_UPLOAD_CORS_ORIGIN` | `None` | Origin allowed to upload; defaults to the admin's own. |
| `MUX_CAPTION_LANGUAGES` | `None` | `(code, name)` pairs to offer for captions; `None` offers every language Mux can transcribe. |
| `MUX_TEST_ASSETS` | `False` | Create Mux test assets (free, watermarked, short-lived). |
| `MUX_PLAYER_SCRIPT_URL`, `MUX_UPLOADER_SCRIPT_URL` | jsDelivr | Where the two web components load from. |

The admin loads `<mux-uploader>` and `<mux-player>` from jsDelivr. If your
admin has a Content Security Policy, allow those scripts, `https://*.mux.com`
and the upload host, or point the two URL settings at copies you host.

## Keeping in step with Mux

Webhooks do the work: `video.asset.created`, `ready`, `updated`, `errored` and
`deleted`, `video.upload.asset_created`, and for captions
`video.asset.track.created`, `ready`, `errored`, `skipped` and `deleted`. Each request's `Mux-Signature`
is checked against `MUX_WEBHOOK_SECRET`; anything unsigned, wrongly signed or
more than five minutes old gets a 403.

An uploaded file is matched to its record by the upload's ID, and by a random
ID sent to Mux as the asset's `passthrough`, so the title you typed stays on
the video.

To catch up after downtime:

```bash
python manage.py mux_sync              # follows MUX_IMPORT_UNKNOWN_ASSETS
python manage.py mux_sync --no-import  # only videos this site already has
```

It lists any video whose asset has gone from Mux, and deletes nothing.

## The API (experimental)

> **Experimental.** This is built on Wagtail's API v3, which is a preview
> in Wagtail 8.0 and 8.1 and may change, and this part of wagtail-mux will
> change with it. Pin your versions if you depend on it.

Install Wagtail's API v3 and the video routes come with it; without it,
nothing here is loaded:

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "wagtail.api.v3",
]

# urls.py
from wagtail.api.v3.urls import api

urlpatterns = [
    # ...
    path("api/v3-preview/", api.urls),
]
```

Requests send a Wagtail API token (Settings › API tokens in the admin, or
`manage.py api_tokens create`) and act as its user:
`Authorization: Bearer wagtail_…`.

### Videos

Mounted at `/mux-videos/` under the API's address. **Every route needs a
token, reads included**, and the same model permission the admin asks for:
any video permission to read, `add` to create, `change` to edit, `delete` to
delete, and `add` or `change` for the two actions.

| Route | |
|---|---|
| `GET /mux-videos/` | List: `{"count": …, "items": […]}`. Filter with `status` (`waiting`, `preparing`, `ready`, `errored`) and `collection_id`; `search` finds words in titles and transcripts; `order`, `limit`, `offset` |
| `GET /mux-videos/{id}/` | One video, with its transcript |
| `POST /mux-videos/` | Create a video, from a file or a URL (below) |
| `PATCH /mux-videos/{id}/` | Edit `title`, `playback_policy`, `thumbnail_time`, `caption_language`, `collection_id` and your own model's fields |
| `DELETE /mux-videos/{id}/` | Delete it, and its asset at Mux (`MUX_DELETE_ASSET_ON_DELETE`), which can't be undone. Refused with 409 while anything on the site uses the video |
| `POST /mux-videos/{id}/actions/refresh/` | Ask Mux how the video is getting on, as "Check with Mux" does |
| `POST /mux-videos/{id}/actions/upload/` | A new address to send the file to, for a video still waiting for one; 409 once it has a file |

A video reads as its fields (`id`, `title`, `status`, `asset_id`,
`playback_policy`, both playback IDs, `duration`, `aspect_ratio`,
`thumbnail_time`, `caption_language`, `caption_status`, …), its
`collection`, and `meta` with `type`, `detail_url`, `admin_url` and
`poster_url`.

**From a file.** Create the video, then `PUT` the file to the address in the
reply. Mux takes it for an hour, and the webhook (or the refresh action)
follows it from there:

```bash
curl -s -X POST https://example.com/api/v3-preview/mux-videos/ \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Spring concert, first half", "caption_language": "en"}'
# {"id": 12, "status": "waiting", ..., "upload": {"url": "https://storage.googleapis.com/..."}}

curl -X PUT -T first-half.mp4 "https://storage.googleapis.com/..."
```

**From a URL.** Give `url` and Mux fetches the file itself; the video comes
back `preparing`, with its asset already made. The asset carries the same
passthrough ID, title, playback and captions as an upload would:

```bash
curl -s -X POST https://example.com/api/v3-preview/mux-videos/ \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Rehearsal", "url": "https://files.example.com/rehearsal.mp4"}'
```

If Mux refuses or can't be reached, nothing is created and the reply is a
502.

**Edits behave as the admin's edit form.** They are checked by the same
form, and the new title, poster time, playback and captions are sent to Mux
in the same way. A change Mux won't take is saved here and listed in
`meta.warnings`, as the admin shows a message, except a change of playback:
if Mux refuses that, nothing is saved and the reply is a 502. Fields you
leave out of a `PATCH` keep their values.

Errors are `application/problem+json`, as everywhere in Wagtail's API v3: 401
without a valid token, 403 without the permission, 422 for what the form
refuses.

### Videos in pages

A page's API output describes a chosen video briefly, in a
`MuxVideoChooserBlock` and in a foreign key to the video model alike:

```json
{
  "id": 12,
  "title": "Spring concert, first half",
  "status": "ready",
  "duration": 2712.4,
  "aspect_ratio": "16:9",
  "playback_policy": "public",
  "playback_id": "a1b2c3",
  "poster_url": "https://image.mux.com/a1b2c3/thumbnail.jpg"
}
```

`playback_id` and `poster_url` are given only for a **public** video; for a
signed one they are `null`, so the output never lets a reader play a signed
video. (A foreign key also has `meta.type`.) Pages write a video by its ID:
`"video_id": 12` for a foreign key, `{"type": "video", "value": 12}` in a
StreamField. Mark the field writable as usual:

```python
from wagtail.api import APIField

class FilmPage(Page):
    video = models.ForeignKey(get_video_model_string(), ...)

    api_fields = [APIField("video", writable=True)]
```

To show the description under another name, or for a video reached through
another object, use the serializer:

```python
from wagtail_mux.api.fields import MuxVideoField

api_fields = [APIField("featured", serializer=MuxVideoField(source="video"))]
```

Python code can get the same description from `video.get_api_summary()`.
The block's output in Wagtail's v2 API changes too: it was the video's ID.

## What it costs

Mux charges for the minutes of video you store and the minutes people watch;
this package adds nothing to that. Captions written by Mux are free. See
[Mux's pricing](https://www.mux.com/pricing) for current figures.

Setting `MUX_TEST_ASSETS = True` makes every upload a Mux test asset: free,
watermarked, cut to ten seconds and deleted after a day. It is useful while
you are setting a site up.

## Translations

The admin's text is marked for translation, and the source catalogue is in
`wagtail_mux/locale`. To add a language:

```bash
cd wagtail_mux
django-admin makemessages -l fr
# translate locale/fr/LC_MESSAGES/django.po, then
django-admin compilemessages
```

Pull requests with translations are welcome.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[testing]"
pytest
```

The tests never contact Mux. The test project uses a video model of its own;
to run against the built-in one as well:

```bash
WAGTAIL_MUX_TEST_MODEL=wagtail_mux.MuxVideo pytest
```

They run with Wagtail's API v3 installed; to check the package without it:

```bash
WAGTAIL_MUX_TEST_API=off pytest
```

`tests/` is also a small Wagtail project for trying the admin by hand:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

It reads Mux credentials from the environment, or from a `.env` file beside
`manage.py` with `MUX_TOKEN_ID=...` lines, which git ignores.

To receive webhooks on a laptop, Mux's CLI can forward them, signed:

```bash
npx @mux/cli webhooks listen --forward-to http://localhost:8000/mux/webhook/
```

It prints the signing secret to use as `MUX_WEBHOOK_SECRET`.

The chooser and the upload box are small scripts in
`wagtail_mux/static/wagtail_mux/js`, with no build step.

## Licence

BSD 3-Clause. See [LICENSE](LICENSE).
