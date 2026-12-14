from django.urls import path
from wagtail.admin.ui.tables import Column
from wagtail.admin.views.generic import chooser as chooser_views
from wagtail.admin.viewsets.chooser import ChooserViewSet
from wagtail.admin.viewsets.model import ModelViewSet

from . import views
from .forms import get_video_form
from .models import get_video_model


class MuxVideoViewSet(ModelViewSet):
    model = get_video_model()
    icon = "media"
    menu_label = "Videos"
    menu_order = 350
    add_to_admin_menu = True
    copy_view_enabled = False
    list_display = [
        "title",
        "admin_thumbnail",
        "status",
        Column("duration_display", label="Length"),
        "playback_policy",
        "created_at",
    ]
    list_filter = ["status", "playback_policy", "collection"]
    add_view_class = views.CreateView
    edit_view_class = views.EditView
    delete_view_class = views.DeleteView
    edit_template_name = "wagtail_mux/admin/edit.html"

    def get_form_class(self, for_update=False):
        return get_video_form(for_update=for_update)

    def get_add_view_kwargs(self, **kwargs):
        return super().get_add_view_kwargs(
            upload_url_name=self.get_url_name("upload"), **kwargs
        )

    def get_edit_view_kwargs(self, **kwargs):
        return super().get_edit_view_kwargs(
            upload_url_name=self.get_url_name("upload"),
            refresh_url_name=self.get_url_name("refresh"),
            **kwargs,
        )

    def _action_view(self, view_class, **kwargs):
        return self.construct_view(
            view_class,
            index_url_name=self.get_url_name("index"),
            edit_url_name=self.get_url_name("edit"),
            **kwargs,
        )

    @property
    def upload_view(self):
        return self._action_view(
            views.UploadView, status_url_name=self.get_url_name("status")
        )

    @property
    def status_view(self):
        return self._action_view(views.StatusView)

    @property
    def refresh_view(self):
        return self._action_view(views.RefreshView)

    def get_urlpatterns(self):
        conv = self.pk_path_converter
        return super().get_urlpatterns() + [
            path(f"upload/<{conv}:pk>/", self.upload_view, name="upload"),
            path(f"status/<{conv}:pk>/", self.status_view, name="status"),
            path(f"refresh/<{conv}:pk>/", self.refresh_view, name="refresh"),
        ]


class ChooserColumnsMixin:
    @property
    def columns(self):
        return super().columns + [
            Column("admin_thumbnail", label="Preview"),
            Column("get_status_display", label="Status"),
            Column("duration_display", label="Length"),
        ]


class MuxVideoChooseView(ChooserColumnsMixin, chooser_views.ChooseView):
    pass


class MuxVideoChooseResultsView(ChooserColumnsMixin, chooser_views.ChooseResultsView):
    pass


class MuxVideoChooserViewSet(ChooserViewSet):
    model = get_video_model()
    icon = "media"
    choose_one_text = "Choose a video"
    choose_another_text = "Choose another video"
    edit_item_text = "Edit this video"
    per_page = 20
    choose_view_class = MuxVideoChooseView
    choose_results_view_class = MuxVideoChooseResultsView


mux_video_viewset = MuxVideoViewSet("mux_videos")
mux_video_chooser_viewset = MuxVideoChooserViewSet("mux_video_chooser")
