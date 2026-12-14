"""Tags for the package's own admin templates."""

import json

from django import template
from django.utils.translation import gettext as _

register = template.Library()


def _messages(name):
    if name == "uploader":
        return {
            "addFailed": _(
                "The video could not be added. Fix the form and choose the file again."
            ),
            "finishedChoose": _("The upload has finished. Choosing the video…"),
            "finishedGo": _(
                "The upload has finished. Taking you to the video while Mux "
                "processes it…"
            ),
            "uploadFailed": _("The upload failed. Reload this page to try again."),
            "uploadFailedDetail": _(
                "The upload failed (%(detail)s). Reload this page to try again."
            ),
        }
    if name == "edit":
        return {
            "copied": _("Copied"),
            "posterSet": _(
                "Poster time set to %(seconds)s seconds. Save to keep it."
            ),
        }
    raise ValueError(f"No messages called {name!r}")


@register.simple_tag
def mux_messages(name):
    """The text a script shows, as JSON for a data attribute.

    The package's scripts take their wording from the page, so that it is
    translated with everything else.
    """
    return json.dumps(_messages(name))
