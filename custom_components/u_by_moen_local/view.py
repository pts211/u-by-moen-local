"""The one HTTP route the controller fetches its package from. No sign-in: the controller has none.

It answers only the exact path on offer, once, to a device on a private
network. What it serves is encrypted to that controller and signed with
its key. See maintenance.py.
"""
from aiohttp import web
from homeassistant.components.http import HomeAssistantView

from .maintenance import ROUTE


class FirmwareView(HomeAssistantView):
    url = ROUTE + "/v3/firmware_versions/cfw/{version}/{name}"
    name = "api:u_by_moen_local:firmware"
    requires_auth = False

    def __init__(self, offer):
        self.offer = offer

    async def get(self, request, version, name):
        package = self.offer.take(request.path, request.remote)
        if package is None:
            return web.Response(status=404)
        return web.Response(body=package, content_type="application/octet-stream")
