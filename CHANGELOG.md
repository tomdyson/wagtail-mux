# Changelog

## 0.2.0 (unreleased)

- **An API for videos, experimental**, on Wagtail's API v3 (a preview, which
  may change; this will change with it). Loaded only when `wagtail.api.v3`
  is installed. Routes at `/mux-videos/`: list (by status, collection or
  search), detail, create, update, delete, a refresh action that asks Mux,
  and an action that gives a waiting video an upload address. Every route
  needs an API token, reads included, and the model permission.
- Create a video from a file, with an upload address to `PUT` it to, or from
  a public URL that Mux fetches (a new Mux call, carrying the same
  passthrough ID, title, playback and captions as an upload).
- API edits go through the admin's form and make the same calls to Mux:
  the edit and delete logic moved out of the admin views into `services`,
  where both share it.
- In page output, `MuxVideoChooserBlock` and foreign keys to the video model
  give a short description: ID, title, status, length, aspect ratio, and for
  a public video only its playback ID and poster address. Also
  `wagtail_mux.api.fields.MuxVideoField`, a `FieldSerializer` giving the
  same, and `video.get_api_summary()`. The block's v2 API output was the
  video's ID; it is now this description.

## 0.1.0 (2026-12-14)

First release as an installable package. The 2021 prototype was a demo
project; this is a rewrite for Wagtail 8.1.

- A Videos section in the Wagtail admin: listing, one-page upload straight
  from the browser to Mux, and an edit screen with a player that follows
  Mux's progress.
- A chooser for foreign keys and a StreamField block, with an Upload tab.
- `{% mux_player %}`, `{% mux_player_script %}` and `{% mux_thumbnail_url %}`.
- Public or signed playback per video, changeable later.
- Poster time per video, set from the player and saved to the asset at Mux.
- Captions written by Mux, per video, with the transcript stored and indexed
  for search.
- Audio-only files, collections, and a swappable video model.
- A webhook endpoint that verifies Mux's signature, and a `mux_sync` command.
- Out-of-order webhooks are ignored, a playback change that Mux refuses is
  not saved, and a collection that holds videos can't be deleted.
- Admin text is marked for translation. BSD 3-clause licence.
