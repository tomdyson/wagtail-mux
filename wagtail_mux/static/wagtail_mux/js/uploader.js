/* The upload box: on the "Add a video" page, on a video's "Upload" page, and
   in the Upload tab of the video chooser.

   Where the box sits in a form, the video's record is created when a file is
   chosen: the form is posted to the address in data-create-url, and the
   reply carries the address at Mux to send the file to. On the "Upload" page
   that address is already known (data-upload-url). */
(function () {
  if (window.wagtailMuxUploader) return;
  window.wagtailMuxUploader = true;

  const states = new WeakMap();

  function loadComponent(url) {
    if (!url || customElements.get('mux-uploader')) return;
    if (document.querySelector('script[data-mux-uploader-script]')) return;
    const script = document.createElement('script');
    script.src = url;
    script.defer = true;
    script.dataset.muxUploaderScript = '';
    document.head.appendChild(script);
  }

  function titleFrom(filename) {
    return filename
      .replace(/\.[^.]+$/, '')
      .replace(/[_]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function init(root) {
    if (states.has(root)) return;

    const uploader = root.querySelector('mux-uploader');
    const statusBox = root.querySelector('[data-mux-upload-status]');
    const form = root.closest('form');
    const csrfToken = root.querySelector('input[name=csrfmiddlewaretoken]').value;
    const state = {
      createUrl: root.dataset.createUrl || '',
      uploadUrl: root.dataset.uploadUrl || '',
      statusUrl: root.dataset.statusUrl || '',
      editUrl: root.dataset.editUrl || '',
      videoId: '',
      file: null,
      uploading: false,
    };
    states.set(root, state);
    loadComponent(root.dataset.uploaderScript);

    function show(kind, text, errors) {
      statusBox.hidden = false;
      statusBox.className = 'mux-upload__status help-block help-' + kind;
      statusBox.textContent = text;
      if (errors && errors.length) {
        const list = document.createElement('ul');
        list.className = 'mux-upload__errors';
        errors.forEach((error) => {
          const item = document.createElement('li');
          item.textContent = error;
          list.appendChild(item);
        });
        statusBox.appendChild(list);
      }
    }

    function post(url, body) {
      return fetch(url, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken, 'X-Mux-Upload': '1' },
        credentials: 'same-origin',
        body: body,
      });
    }

    function lockForm() {
      if (!form) return;
      root.closest('[data-mux-upload-scope]')?.classList.add('mux-upload-started');
      form.querySelectorAll('input, select, textarea, button').forEach((field) => {
        if (field.type !== 'hidden') field.disabled = true;
      });
      if (form.id === 'w-editor-form') {
        // The record is saved, so Wagtail's "unsaved changes" check has
        // nothing to say.
        form.removeAttribute('data-controller');
        form.removeAttribute('data-action');
      }
    }

    // Creates the video from the form, and returns the address to upload to.
    async function createVideo(file) {
      const title = form.querySelector('[name=title]');
      if (title && !title.value.trim() && file) {
        title.value = titleFrom(file.name);
      }
      const response = await post(state.createUrl, new FormData(form));
      const data = await response.json().catch(() => ({}));
      if (data.status_url) state.statusUrl = data.status_url;
      if (data.edit_url) state.editUrl = data.edit_url;
      if (data.id) state.videoId = String(data.id);
      if (!response.ok || !data.upload_url) {
        const errors = [];
        Object.entries(data.errors || {}).forEach(([field, messages]) => {
          messages.forEach((message) => errors.push(field === '__all__' ? message : field + ': ' + message));
        });
        show(
          'critical',
          data.error || 'The video could not be added. Fix the form and choose the file again.',
          errors
        );
        if (data.edit_url) lockForm();
        throw new Error('The video could not be added.');
      }
      lockForm();
      return data.upload_url;
    }

    // mux-uploader calls this when a file has been chosen. It is set once the
    // element is defined, so that its own property setter receives it.
    customElements.whenDefined('mux-uploader').then(() => {
      uploader.endpoint = async function (file) {
        file = file || state.file;
        if (!state.uploadUrl) {
          state.uploadUrl = await createVideo(file);
        }
        if (file && file.name && state.statusUrl) {
          // Keep the file's name, so the video can be traced to its original.
          post(state.statusUrl, new URLSearchParams({ filename: file.name })).catch(() => {});
        }
        return state.uploadUrl;
      };
    });

    uploader.addEventListener('uploadstart', () => {
      state.uploading = true;
      statusBox.hidden = true;
    });

    uploader.addEventListener('success', async () => {
      state.uploading = false;
      const inChooser = root.dataset.then === 'choose';
      show(
        'info',
        inChooser
          ? 'The upload has finished. Choosing the video…'
          : 'The upload has finished. Taking you to the video while Mux processes it…'
      );
      // Give Mux a moment to tie the file to the video, so that what comes
      // next shows it being processed rather than still waiting.
      for (let attempt = 0; attempt < 5 && state.statusUrl; attempt += 1) {
        try {
          const data = await (await post(state.statusUrl)).json();
          if (data.status !== 'waiting') break;
        } catch (error) {
          break;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1200));
      }
      if (inChooser) {
        // Hand the new video to the chooser, through its own form.
        form.querySelector('[name=uploaded_video]').value = state.videoId;
        form.requestSubmit();
      } else if (state.editUrl) {
        window.location.assign(state.editUrl);
      }
    });

    uploader.addEventListener('uploaderror', (event) => {
      state.uploading = false;
      if (!statusBox.hidden && statusBox.classList.contains('help-critical')) return;
      const detail = event.detail && event.detail.message ? ' (' + event.detail.message + ')' : '';
      show('critical', 'The upload failed' + detail + '. Reload this page to try again.');
    });
  }

  function initAll(context) {
    if (context.matches && context.matches('[data-mux-upload]')) init(context);
    context.querySelectorAll('[data-mux-upload]').forEach(init);
  }

  // Runs before mux-uploader's own handler, for versions that don't hand
  // the file to the endpoint function.
  document.addEventListener(
    'file-ready',
    (event) => {
      const root = event.target.closest ? event.target.closest('[data-mux-upload]') : null;
      const state = root && states.get(root);
      if (state) state.file = event.detail instanceof File ? event.detail : null;
    },
    true
  );

  window.addEventListener('beforeunload', (event) => {
    const uploading = Array.from(document.querySelectorAll('[data-mux-upload]')).some(
      (root) => states.get(root) && states.get(root).uploading
    );
    if (uploading) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  function start() {
    initAll(document);
    // The chooser's Upload tab arrives after the page has loaded.
    new MutationObserver((mutations) => {
      mutations.forEach((mutation) => {
        mutation.addedNodes.forEach((node) => {
          if (node.nodeType === 1) initAll(node);
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
