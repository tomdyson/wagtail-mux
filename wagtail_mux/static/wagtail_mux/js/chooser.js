/* The chosen state of the video chooser: a thumbnail, and the video's
   length or what it is waiting for, beside its title. */
(function () {
  if (!window.Chooser || window.MuxVideoChooser) return;

  const FOLLOW_EVERY = 10 * 1000;
  const FOLLOW_FOR = 30 * 60 * 1000;

  class MuxVideoChooser extends window.Chooser {
    initHTMLElements(id) {
      super.initHTMLElements(id);
      this.thumbnail = this.chooserElement.querySelector('[data-mux-chooser-thumb]');
      this.note = this.chooserElement.querySelector('[data-mux-chooser-note]');
    }

    getStateFromHTML() {
      const state = super.getStateFromHTML();
      if (state) {
        state.preview = {
          url: this.thumbnail.getAttribute('src') || '',
          note: this.note.textContent,
          status_url: this.note.dataset.statusUrl || '',
        };
        this.follow(state.id, state.preview);
      }
      return state;
    }

    renderState(newState) {
      super.renderState(newState);
      this.showPreview(newState.preview || {});
      this.follow(newState.id, newState.preview || {});
    }

    renderEmptyState() {
      super.renderEmptyState();
      this.follow(null, {});
    }

    showPreview(preview) {
      if (preview.url) {
        this.thumbnail.setAttribute('src', preview.url);
        this.thumbnail.hidden = false;
      } else {
        this.thumbnail.removeAttribute('src');
        this.thumbnail.hidden = true;
      }
      this.note.textContent = preview.note || '';
      this.note.dataset.statusUrl = preview.status_url || '';
    }

    // A video chosen while Mux is still working on it: ask how it is getting
    // on every few seconds, and show its thumbnail and length when it is ready.
    follow(id, preview) {
      window.clearTimeout(this.followTimer);
      this.following = id;
      if (!id || !preview.status_url) return;
      const startedAt = Date.now();
      const csrf = document.querySelector('input[name=csrfmiddlewaretoken]');
      const check = () => {
        fetch(preview.status_url, {
          method: 'POST',
          headers: { 'X-CSRFToken': csrf ? csrf.value : '' },
          credentials: 'same-origin',
        })
          .then((response) => (response.ok ? response.json() : Promise.reject(response)))
          .then((data) => {
            if (String(this.following) !== String(id) || !data.preview) return;
            this.showPreview(data.preview);
            if (data.preview.status_url && Date.now() - startedAt < FOLLOW_FOR) {
              this.followTimer = window.setTimeout(check, FOLLOW_EVERY);
            }
          })
          // No permission to ask, or the site is unreachable: leave it be.
          .catch(() => {});
      };
      this.followTimer = window.setTimeout(check, FOLLOW_EVERY);
    }
  }

  window.MuxVideoChooser = MuxVideoChooser;

  // For StreamField blocks, which build their widgets through telepath.
  const telepath = window.telepath;
  const BaseFactory = telepath && telepath.constructors
    ? telepath.constructors['wagtail.admin.widgets.Chooser']
    : null;
  if (BaseFactory) {
    class MuxVideoChooserFactory extends BaseFactory {
      widgetClass = MuxVideoChooser;
    }
    telepath.register('wagtail_mux.widgets.MuxVideoChooser', MuxVideoChooserFactory);
  }
})();
