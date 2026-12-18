"""The controller's screen as a light: on is awake, off is asleep, brightness is the backlight."""
import asyncio
from datetime import timedelta
import logging

from homeassistant.components.homekit_controller.const import KNOWN_DEVICES
from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.exceptions import HomeAssistantError

from . import screen

SCAN_INTERVAL = timedelta(seconds=30)
_LOG = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ControllerScreen(entry)], True)


class ControllerScreen(LightEntity):
    """Unavailable on firmware before 3.4.9. A key press on the controller always wakes the
    screen, and the controller refuses to sleep while a shower is on.

    The controller keeps a level from here only until it restarts, then uses its own (from
    3.5.0 the one saved on its setup screen). This entity does not send the level again by
    itself: a level set at the controller would be overwritten. An automation that wants a
    level sets it when it runs."""

    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_available = False
    _attr_icon = "mdi:tablet"

    def __init__(self, entry):
        self.controller = entry.data["controller"]
        self._attr_unique_id = f"{entry.entry_id}_controller_screen"
        self._attr_name = f"{entry.title} screen"

    def _pairing(self):
        connection = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                           if d.config_entry.entry_id == self.controller), None)
        if not connection or not connection.pairing.is_available:
            return None
        return connection.pairing if screen.endpoint(connection.pairing) else None

    def _apply(self, state):
        awake, level = state
        self._attr_is_on = awake
        self._attr_brightness = screen.brightness(level)
        self._attr_available = True

    async def async_update(self):
        self._attr_available = False
        pairing = self._pairing()
        if not pairing:
            return
        try:
            async with asyncio.timeout(8):
                state = await screen.read(pairing)
        except Exception as exc:
            _LOG.debug("Screen state unavailable (%s)", type(exc).__name__)
            return
        if state:
            self._apply(state)

    async def _send(self, *values):
        pairing = self._pairing()
        if not pairing:
            raise HomeAssistantError("The controller is not available.")
        try:
            async with asyncio.timeout(8):
                for value in values:
                    if not await screen.write(pairing, value):
                        return False
                state = await screen.read(pairing)
        except HomeAssistantError:
            raise
        except Exception as exc:
            raise HomeAssistantError(f"The controller did not answer ({type(exc).__name__}).") from None
        if state:
            self._apply(state)
        return True

    async def async_turn_on(self, **kwargs):
        values = []
        if ATTR_BRIGHTNESS in kwargs:
            values.append(f"B{screen.percent(kwargs[ATTR_BRIGHTNESS]):03d}")
        if not await self._send(*values, "S1"):
            raise HomeAssistantError("The controller refused the request.")
        self._attr_is_on = True  # the wake message is handled a moment later

    async def async_turn_off(self, **kwargs):
        if not await self._send("S0"):
            raise HomeAssistantError("The screen stays awake while the shower is on.")
        self._attr_is_on = False  # the sleep message is handled a moment later
