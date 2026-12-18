"""The controller's firmware version, and its update over the pairing when a newer image is at hand."""
import asyncio
from datetime import timedelta
import logging
import time

from homeassistant.components.homekit_controller.const import KNOWN_DEVICES
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature

from . import maintenance
from .clock import identity, supported_release

SCAN_INTERVAL = timedelta(minutes=1)
WAIT = 300  # seconds to wait for the controller to report the installed version
POLL = 5
_LOG = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ControllerFirmware(entry)], True)


class ControllerFirmware(UpdateEntity):
    """Install is offered only for an image named in maintenance.IMAGES whose file the owner
    has placed in <config>/u_by_moen_local/, on a controller that has the local update (3.4.7 and later).
    A release is added to that list only after it has run on a controller."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = UpdateEntityFeature(0)
    _attr_available = False

    def __init__(self, entry):
        self.controller = entry.data["controller"]
        self._choice = None
        self._started = 0  # monotonic time an install was asked for, or 0
        self._attr_unique_id = f"{entry.entry_id}_controller_firmware"
        self._attr_name = f"{entry.title} custom firmware"

    @property
    def in_progress(self):
        """True from the request until the controller reports the new version, or the wait ends.

        Home Assistant sets its own stored flag to False whenever an install call returns,
        including a refused second one. This does not depend on that flag."""
        return bool(self._started)

    async def async_update(self):
        if self._started:
            return  # an install is waiting for the controller to restart. Leave the state as it is.
        self._attr_available = False
        connection = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                           if d.config_entry.entry_id == self.controller), None)
        if not connection or not connection.pairing.is_available:
            return
        try:
            async with asyncio.timeout(8):
                installed = await identity(connection.pairing)
        except Exception as exc:
            _LOG.debug("Firmware read unavailable (%s)", type(exc).__name__)
            return
        latest = supported_release(installed)
        self._choice = None
        if maintenance.IMAGES and maintenance.endpoints(connection.pairing):
            def read(digest, entry):
                try:
                    with open(self.hass.config.path("u_by_moen_local", entry["file"]), "rb") as handle:
                        return handle.read()
                except OSError:
                    return None
            self._choice = await self.hass.async_add_executor_job(maintenance.choose, installed, read)
        if self._choice:
            latest = self._choice[1]["version"]
        # With PROGRESS, Home Assistant shows this entity's own in-progress state during an install.
        self._attr_supported_features = (UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
                                         if self._choice else UpdateEntityFeature(0))
        if latest is None:
            return
        self._attr_installed_version = installed
        self._attr_latest_version = latest
        self._attr_available = True

    async def async_install(self, version, backup, **kwargs):
        """Ask the controller to fetch and install. It restarts by itself and reports the new version."""
        from homeassistant.components.network import async_get_source_ip
        from homeassistant.exceptions import HomeAssistantError
        from . import DOMAIN
        connection = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                           if d.config_entry.entry_id == self.controller), None)
        if self._started:
            # One request per update. The controller is fetching or about to restart.
            raise HomeAssistantError("An update is already running on this controller.")
        if not self._choice or not connection or not connection.pairing.is_available:
            raise HomeAssistantError("The controller is not available for an update.")
        _, entry, image = self._choice
        self._started = time.monotonic()
        self._attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
        self.async_write_ha_state()
        try:
            async with asyncio.timeout(20):
                await maintenance.start(connection.pairing, self.hass.data[DOMAIN]["offer"], image, entry["version"],
                                        self._attr_installed_version, await async_get_source_ip(self.hass),
                                        self.hass.http.server_port)
            # Stay in this call until the controller reports the new version. Home Assistant
            # clears an update's progress as soon as the install call returns, so returning
            # after the request would show nothing and leave Install pressable.
            if not await self._arrived(entry["version"]):
                raise HomeAssistantError("The controller did not report the new version. Check it before trying again.")
            self._attr_installed_version = entry["version"]
        except maintenance.MaintenanceError as error:
            raise HomeAssistantError(str(error)) from None
        finally:
            self._started = 0

    async def _arrived(self, version):
        """Wait for the controller to restart and report `version`. It is unreachable for a while."""
        deadline = time.monotonic()+WAIT
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL)
            connection = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                               if d.config_entry.entry_id == self.controller), None)
            if not connection or not connection.pairing.is_available:
                continue
            try:
                async with asyncio.timeout(8):
                    if await identity(connection.pairing) == version:
                        return True
            except Exception as exc:
                _LOG.debug("Waiting for the controller (%s)", type(exc).__name__)
        return False
