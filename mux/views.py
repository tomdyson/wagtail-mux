import json
from django.core import management
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from mux.models import Video


@csrf_exempt
def handle_mux_webhook(request):
    req = json.loads(request.body)
    type = req["type"]
    if type == "video.asset.deleted":
        asset = req["object"]["id"]
        try:
            v = Video.objects.get(mux_asset_id=asset)
            v.delete()
        except Video.DoesNotExist:
            print("couldn't find this video to delete")
    elif type == "video.asset.ready":
        management.call_command("mux_sync")
    return HttpResponse("wagtail-mux is here")
