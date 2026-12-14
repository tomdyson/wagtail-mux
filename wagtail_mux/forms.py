from django.core.exceptions import ValidationError
from django.forms.models import modelform_factory
from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.models import Collection

from .conf import get_setting
from .models import PlaybackPolicy, get_video_model


class BaseMuxVideoForm(WagtailAdminModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # As for images and documents: with only the root collection there is
        # nothing to choose, so the field goes.
        if "collection" in self.fields and Collection.objects.count() < 2:
            del self.fields["collection"]

    def clean_playback_policy(self):
        policy = self.cleaned_data["playback_policy"]
        if policy == PlaybackPolicy.SIGNED and not (
            get_setting("MUX_SIGNING_KEY_ID")
            and get_setting("MUX_SIGNING_PRIVATE_KEY")
        ):
            raise ValidationError(
                "Signed playback needs the MUX_SIGNING_KEY_ID and "
                "MUX_SIGNING_PRIVATE_KEY settings."
            )
        return policy

    def clean_thumbnail_time(self):
        seconds = self.cleaned_data.get("thumbnail_time")
        if seconds is None:
            return seconds
        duration = self.instance.duration
        if seconds < 0 or (duration is not None and seconds >= duration):
            raise ValidationError(
                "The poster time must fall inside the video"
                + (f", which is {duration:g} seconds long." if duration else ".")
            )
        return seconds


def get_video_form(for_update=False):
    """The admin form for the video model in use.

    Its fields come from the model's ``admin_create_form_fields`` and
    ``admin_edit_form_fields``, so a custom model's own fields appear too.
    """
    model = get_video_model()
    fields = (
        model.admin_edit_form_fields if for_update else model.admin_create_form_fields
    )
    return modelform_factory(model, form=BaseMuxVideoForm, fields=list(fields))
