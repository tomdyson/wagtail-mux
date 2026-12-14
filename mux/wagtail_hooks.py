import os
import mux_python
from wagtail.contrib.modeladmin.options import ModelAdmin, modeladmin_register
from wagtail.contrib.modeladmin.views import CreateView
from .models import Video
from dotenv import load_dotenv


def get_upload_url():
    # Create an authenticated Mux URL for direct uploads
    # https://docs.mux.com/guides/video/upload-files-directly
    load_dotenv()
    configuration = mux_python.Configuration()
    configuration.username = os.environ["MUX_TOKEN_ID"]
    configuration.password = os.environ["MUX_TOKEN_SECRET"]

    uploads_api = mux_python.DirectUploadsApi(mux_python.ApiClient(configuration))

    create_asset_request = mux_python.CreateAssetRequest(
        playback_policy=[mux_python.PlaybackPolicy.PUBLIC]
    )
    create_upload_request = mux_python.CreateUploadRequest(
        timeout=3600, new_asset_settings=create_asset_request, cors_origin="*"
    )
    create_upload_response = uploads_api.create_direct_upload(create_upload_request)
    return create_upload_response.data.url


class MuxCreateView(CreateView):
    page_title = "Upload"

    def get_context_data(self, **kwargs):
        # Provide the upload template with the direct upload URL
        context = {"upload_url": get_upload_url()}
        context.update(kwargs)
        return super().get_context_data(**context)


class VideoAdmin(ModelAdmin):
    model = Video
    menu_label = "Videos"
    menu_icon = "media"
    menu_order = 200
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_display = ("title", "thumbnail", "created_at")
    list_filter = ("created_at", "resolution")
    search_fields = ("title",)

    ModelAdmin.edit_template_name = "mux/admin_video_edit.html"
    ModelAdmin.create_template_name = "mux/upload_video.html"
    create_view_class = MuxCreateView


modeladmin_register(VideoAdmin)
