/* The chosen state of the video chooser: a thumbnail, and the video's
   length or what it is waiting for, beside its title. */
(function () {
  if (!window.Chooser || window.MuxVideoChooser) return;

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
        };
      }
      return state;
    }

    renderState(newState) {
      super.renderState(newState);
      const preview = newState.preview || {};
      if (preview.url) {
        this.thumbnail.setAttribute('src', preview.url);
        this.thumbnail.hidden = false;
      } else {
        this.thumbnail.removeAttribute('src');
        this.thumbnail.hidden = true;
      }
      this.note.textContent = preview.note || '';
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
