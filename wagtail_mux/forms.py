from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import modelform_factory
from django.utils.translation import gettext_lazy as _
from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.models import Collection

from . import signing
from .conf import caption_language_name, caption_languages
from .models import PlaybackPolicy, get_video_model


class BaseMuxVideoForm(WagtailAdminModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # As for images and documents: with only the root collection there is
        # nothing to choose, so the field goes.
        if "collection" in self.fields and Collection.objects.count() < 2:
            del self.fields["collection"]
        if "caption_language" in self.fields:
            self.fields["caption_language"] = self.caption_language_field()
        if (
            "playback_policy" in self.fields
            and self.instance.upload_id
            and not self.instance.asset_id
        ):
            self.fields["playback_policy"].help_text = _(
                "Changing playback cancels the pending upload. You will need to upload the file again."
            )
        if self.instance.pk is None and "title" in self.fields:
            # On the add page the title can come from the file's name.
            self.fields["title"].required = False
            self.fields["title"].help_text = _("Leave blank to use the file's name.")

    def clean_title(self):
        title = self.cleaned_data.get("title", "").strip()
        if not title:
            raise ValidationError(_("Give the video a title."))
        return title

    def caption_language_field(self):
        """A choice of the languages Mux can write captions in."""
        model_field = self.fields["caption_language"]
        choices = [("", _("No captions"))] + caption_languages()
        current = self.instance.caption_language
        if current and current not in dict(choices):
            # Captions that came with an imported asset, in another language.
            choices.append((current, caption_language_name(current)))
        help_text = model_field.help_text
        if self.instance.caption_track_id:
            help_text = _(
                "%(help)s Choosing another language, or none, deletes the "
                "captions this video has now."
            ) % {"help": help_text}
        return forms.ChoiceField(
            choices=choices,
            required=False,
            label=model_field.label,
            help_text=help_text,
        )

    def clean_playback_policy(self):
        policy = self.cleaned_data["playback_policy"]
        if policy == PlaybackPolicy.SIGNED and not signing.is_configured():
            raise ValidationError(
                _(
                    "Signed playback needs the MUX_SIGNING_KEY_ID and "
                    "MUX_SIGNING_PRIVATE_KEY settings."
                )
            )
        return policy

    def clean_thumbnail_time(self):
        seconds = self.cleaned_data.get("thumbnail_time")
        if seconds is None:
            return seconds
        duration = self.instance.duration
        if seconds < 0 or (duration is not None and seconds >= duration):
            if duration:
                raise ValidationError(
                    _(
                        "The poster time must fall inside the video, "
                        "which is %(seconds)s seconds long."
                    )
                    % {"seconds": f"{duration:g}"}
                )
            raise ValidationError(_("The poster time must fall inside the video."))
        return seconds


def get_video_form(for_update=False, fields=None):
    """The admin form for the video model in use.

    Its fields come from the model's ``admin_create_form_fields`` and
    ``admin_edit_form_fields``, so a custom model's own fields appear too.
    ``fields``, if given, narrows it to those of them, as the API does for a
    partial update.
    """
    model = get_video_model()
    form_fields = list(
        model.admin_edit_form_fields if for_update else model.admin_create_form_fields
    )
    if fields is not None:
        form_fields = [name for name in form_fields if name in fields]
    return modelform_factory(model, form=BaseMuxVideoForm, fields=form_fields)


def get_chooser_upload_form():
    """The form in the chooser's Upload tab: the add form, plus the ID of the
    video that the tab's upload box has just created."""
    return type(
        "MuxVideoChooserUploadForm",
        (get_video_form(),),
        {
            "uploaded_video": forms.CharField(
                required=False, widget=forms.HiddenInput
            )
        },
    )
