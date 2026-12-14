/* The video edit screen: follows a video that Mux is still working on,
   sets the poster time from the player, and copies IDs. */
(function () {
  const root = document.querySelector('[data-mux-edit]');
  if (!root) return;

  const form = document.getElementById('w-editor-form');
  const player = root.querySelector('mux-player');
  const csrfToken = root.querySelector('input[name=csrfmiddlewaretoken]').value;
  const messages = JSON.parse(root.dataset.messages || '{}');

  // Copy buttons
  root.querySelectorAll('[data-mux-copy]').forEach((button) => {
    button.addEventListener('click', () => {
      navigator.clipboard.writeText(button.dataset.muxCopy).then(() => {
        const label = button.textContent;
        button.textContent = messages.copied;
        window.setTimeout(() => (button.textContent = label), 1500);
      });
    });
  });

  // "Use this frame as the poster"
  const posterButton = root.querySelector('[data-mux-poster]');
  const posterField = form && form.querySelector('[name=thumbnail_time]');
  const posterNote = root.querySelector('[data-mux-poster-note]');
  if (posterButton && posterField && player) {
    posterButton.hidden = false;
    posterButton.addEventListener('click', () => {
      const seconds = Math.max(0, player.currentTime || 0).toFixed(1);
      posterField.value = seconds;
      posterField.dispatchEvent(new Event('input', { bubbles: true }));
      posterField.dispatchEvent(new Event('change', { bubbles: true }));
      player.setAttribute('thumbnail-time', seconds);
      if (posterNote) {
        posterNote.textContent = messages.posterSet.replace('%(seconds)s', seconds);
      }
    });
  }

  // Follow a video, or its captions, that Mux hasn't finished with.
  if (root.dataset.watch !== 'true') return;

  const POLL_EVERY = 5000;
  const GIVE_UP_AFTER = 20 * 60 * 1000;
  const startedAt = Date.now();
  const initialState = root.dataset.state;
  const initialForm = form ? new URLSearchParams(new FormData(form)).toString() : '';
  const changed = root.querySelector('[data-mux-changed]');

  function formIsDirty() {
    return form && new URLSearchParams(new FormData(form)).toString() !== initialForm;
  }

  function check() {
    fetch(root.dataset.statusUrl, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrfToken },
      credentials: 'same-origin',
    })
      .then((response) => response.json())
      .then((data) => {
        if (data.state && data.state !== initialState) {
          if (formIsDirty()) {
            changed.hidden = false;
          } else {
            window.location.reload();
          }
          return;
        }
        again();
      })
      .catch(again);
  }

  function again() {
    if (Date.now() - startedAt < GIVE_UP_AFTER) {
      window.setTimeout(check, POLL_EVERY);
    }
  }

  again();
})();
