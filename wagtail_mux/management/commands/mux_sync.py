from django.core.management.base import BaseCommand, CommandError

from wagtail_mux import client, services
from wagtail_mux.conf import get_setting
from wagtail_mux.models import get_video_model


class Command(BaseCommand):
    help = (
        "Bring video records up to date with the assets in Mux. "
        "Webhooks normally do this; run it to catch up after downtime."
    )

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--import",
            action="store_true",
            dest="import_unknown",
            default=None,
            help="Make records for assets this site doesn't know "
            "(the default follows MUX_IMPORT_UNKNOWN_ASSETS).",
        )
        group.add_argument(
            "--no-import",
            action="store_false",
            dest="import_unknown",
            help="Only update videos this site already has.",
        )

    def handle(self, *args, **options):
        videos = get_video_model()._default_manager
        allow_import = options["import_unknown"]
        if allow_import is None:
            allow_import = get_setting("MUX_IMPORT_UNKNOWN_ASSETS")

        imported = updated = skipped = 0
        seen = set()
        try:
            for asset in client.iter_assets():
                seen.add(asset["id"])
                video, created = services.sync_asset(asset, allow_import=allow_import)
                if video is None:
                    skipped += 1
                elif created:
                    imported += 1
                else:
                    updated += 1

            # Uploads whose asset we haven't heard about yet.
            waiting = videos.filter(asset_id="").exclude(upload_id="")
            for video in waiting:
                services.refresh_video(video)
        except client.ApiException as e:
            raise CommandError(f"Mux returned an error: {e}") from e

        missing = videos.exclude(asset_id="").exclude(asset_id__in=seen)
        self.stdout.write(
            f"{imported} imported, {updated} updated, {skipped} unknown assets left alone."
        )
        if missing.exists():
            self.stdout.write(
                self.style.WARNING(
                    f"{missing.count()} video(s) here have no asset at Mux any more: "
                    + ", ".join(f"{v.pk} ({v.title})" for v in missing[:20])
                )
            )
