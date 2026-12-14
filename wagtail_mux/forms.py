from django.core.exceptions import ValidationError
from wagtail.admin.forms import WagtailAdminModelForm

from .conf import get_setting
from .models import MuxVideo


class BaseMuxVideoForm(WagtailAdminModelForm):
    def clean_playback_policy(self):
        policy = self.cleaned_data["playback_policy"]
        if policy == MuxVideo.PlaybackPolicy.SIGNED and not (
            get_setting("MUX_SIGNING_KEY_ID")
            and get_setting("MUX_SIGNING_PRIVATE_KEY")
        ):
            raise ValidationError(
                "Signed playback needs the MUX_SIGNING_KEY_ID and "
                "MUX_SIGNING_PRIVATE_KEY settings."
            )
        return policy


class MuxVideoCreateForm(BaseMuxVideoForm):
    class Meta:
        model = MuxVideo
        fields = ["title", "playback_policy", "tags"]


class MuxVideoEditForm(BaseMuxVideoForm):
    class Meta:
        model = MuxVideo
        fields = ["title", "playback_policy", "thumbnail_time", "tags"]
