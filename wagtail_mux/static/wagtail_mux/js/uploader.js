/* The upload box on the "Add a video" and "Upload" pages.

   On the add page the video's record is created when a file is chosen: the
   form is posted here, and the reply carries the address at Mux to send the
   file to. On the upload page that address is already known. */
(function () {
  const root = document.querySelector('[data-mux-upload]');
  if (!root) return;

  const uploader = root.querySelector('mux-uploader');
  const statusBox = root.querySelector('[data-mux-upload-status]');
  const form = document.getElementById(root.dataset.form || '');
  const csrfToken = root.querySelector('input[name=csrfmiddlewaretoken]').value;
  const state = {
    uploadUrl: root.dataset.uploadUrl || '',
    statusUrl: root.dataset.statusUrl || '',
    editUrl: root.dataset.editUrl || '',
    file: null,
    uploading: false,
  };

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

  function titleFrom(filename) {
    return filename
      .replace(/\.[^.]+$/, '')
      .replace(/[_]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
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
    document.body.classList.add('mux-upload-started');
    form.querySelectorAll('input, select, textarea, button').forEach((field) => {
      if (field.type !== 'hidden') field.disabled = true;
    });
    // The record is saved, so Wagtail's "unsaved changes" check has nothing to say.
    form.removeAttribute('data-controller');
    form.removeAttribute('data-action');
  }

  // Creates the video from the form, and returns the address to upload to.
  async function createVideo(file) {
    const title = form.querySelector('[name=title]');
    if (title && !title.value.trim() && file) {
      title.value = titleFrom(file.name);
    }
    const response = await post(form.action, new FormData(form));
    const data = await response.json().catch(() => ({}));
    if (data.status_url) state.statusUrl = data.status_url;
    if (data.edit_url) state.editUrl = data.edit_url;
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

  // mux-uploader calls this when a file has been chosen.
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

  // Runs before mux-uploader's own handler, for versions that don't hand
  // the file to the endpoint function.
  document.addEventListener(
    'file-ready',
    (event) => {
      state.file = event.detail instanceof File ? event.detail : null;
    },
    true
  );

  uploader.addEventListener('uploadstart', () => {
    state.uploading = true;
    statusBox.hidden = true;
  });

  uploader.addEventListener('success', async () => {
    state.uploading = false;
    show('info', 'The upload has finished. Taking you to the video while Mux processes it…');
    if (!state.editUrl) return;
    // Give Mux a moment to tie the file to the video, so that the next page
    // shows it being processed rather than still waiting.
    for (let attempt = 0; attempt < 5 && state.statusUrl; attempt += 1) {
      try {
        const data = await (await post(state.statusUrl)).json();
        if (data.status !== 'waiting') break;
      } catch (error) {
        break;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1200));
    }
    window.location.assign(state.editUrl);
  });

  uploader.addEventListener('uploaderror', (event) => {
    state.uploading = false;
    if (!statusBox.hidden && statusBox.classList.contains('help-critical')) return;
    const detail = event.detail && event.detail.message ? ' (' + event.detail.message + ')' : '';
    show('critical', 'The upload failed' + detail + '. Reload this page to try again.');
  });

  window.addEventListener('beforeunload', (event) => {
    if (state.uploading) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
})();
