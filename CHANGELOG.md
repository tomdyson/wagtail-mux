# Changelog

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
