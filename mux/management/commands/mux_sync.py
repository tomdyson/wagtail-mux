import os
from datetime import datetime, timedelta
from dotenv import load_dotenv
from django.core.management.base import BaseCommand
from django.utils.timezone import make_aware
from mux_python import ApiClient, Configuration, AssetsApi
from mux_python.rest import ApiException
from mux.models import Video

load_dotenv()


class Command(BaseCommand):

    help = "Create Video records from unseen Mux assets"

    def convert_seconds(self, seconds):
        return str(timedelta(seconds=seconds))

    def sync_assets(self):
        configuration = Configuration()
        configuration.username = os.environ["MUX_TOKEN_ID"]
        configuration.password = os.environ["MUX_TOKEN_SECRET"]

        assets_api = AssetsApi(ApiClient(configuration))

        # Fetch existing assets
        known_assets = [
            i["mux_asset_id"] for i in Video.objects.all().values("mux_asset_id")
        ]

        try:
            list_assets_response = assets_api.list_assets()
            for asset in list_assets_response.data:
                if asset.id in known_assets:
                    print("this asset exists: " + asset.id)
                elif asset.status == "ready" and bool(asset.duration):
                    print("adding asset " + asset.id)
                    video = Video()
                    video.mux_asset_id = asset.id
                    video.duration = int(asset.duration)
                    video.resolution = asset.max_stored_resolution
                    created_at = datetime.utcfromtimestamp(int(asset.created_at))
                    video.created_at = make_aware(created_at)
                    for playback_id in asset.playback_ids:
                        if playback_id.policy == "public":
                            video.mux_public_playback_id = playback_id.id
                    duration_str = self.convert_seconds(int(asset.duration))
                    video.title = f"{video.resolution} added on {created_at}, duration {duration_str}"
                    video.save()
        except ApiException as e:
            print("Exception when calling AssetsApi->list_assets: %s\n" % e)

    def handle(self, *args, **kwargs):
        self.sync_assets()
