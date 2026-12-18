"""HomeKit Device owns pairing, credentials, connection and discovery."""
import asyncio
from datetime import timedelta
import logging

from homeassistant.components.homekit_controller.const import KNOWN_DEVICES
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .weather import deliver, endpoint, sample
from .room import Room

DOMAIN = "u_by_moen_local"
PLATFORMS = ["update", "light"]
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry):
    source = entry.data["weather"]
    busy = asyncio.Lock()
    last = None

    async def update(event=None):
        nonlocal last
        if busy.locked():
            return
        async with busy:
            state = hass.states.get(source)
            if not state or state.state in ("unavailable", "unknown"):
                return
            value = sample(state.attributes.get("temperature"), state.attributes.get("temperature_unit"))
            if value is None:
                return
            connection = next((d for d in hass.data.get(KNOWN_DEVICES, {}).values()
                               if d.config_entry.entry_id == entry.data["controller"]), None)
            if not connection or not connection.pairing.is_available:
                return
            try:
                if not endpoint(connection.pairing):
                    return  # Stock firmware has no such characteristic.
                async with asyncio.timeout(12):
                    verified = await deliver(connection.pairing, value)
            except Exception as exc:
                _LOGGER.warning("Outside temperature unavailable (%s)", type(exc).__name__)
                return
            if not verified:
                _LOGGER.warning("Outside temperature readback did not match")
                return
            if last != value:
                _LOGGER.info("HomeKit confirmed outside temperature %.1f C", value)
                last = value
            hass.bus.async_fire("u_by_moen_local_weather_confirmed", {
                "entity_id": source, "temperature_c": value, "entry_id": entry.entry_id})

    entry.async_on_unload(async_track_state_change_event(hass, [source], update))
    # The controller keeps a reading only until it restarts. Send it every minute, and at once
    # when the controller reconnects, so the idle screen is not without it for long.
    entry.async_on_unload(async_track_time_interval(hass, update, timedelta(minutes=1)))
    entry.async_create_task(hass, update(), "Initial Moen outside reading")
    room = Room(hass, entry)
    room.on_reconnect = lambda: entry.async_create_task(hass, update(), "Moen outside reading after reconnect")
    room.start()
    # Local firmware delivery for controller firmware 3.4.7 and later. One offer for all entries.
    from .maintenance import Offer
    from .view import FirmwareView
    shared = hass.data.setdefault(DOMAIN, {})
    if "offer" not in shared:
        shared["offer"] = Offer()
        hass.http.register_view(FirmwareView(shared["offer"]))

        async def to_stock(call):      # a coroutine function, so Home Assistant awaits it on its loop
            await return_to_stock(hass, call)

        hass.services.async_register(DOMAIN, "return_to_stock", to_stock)
    entry.async_on_unload(entry.add_update_listener(reload_options))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def return_to_stock(hass, call):
    """Send Moen's own firmware to the paired controller whose serial number is given.

    Deliberately not an update entity: it must never appear as an update to install. The
    controller restarts on Moen's firmware and this integration then has nothing to talk to.
    """
    from homeassistant.components.network import async_get_source_ip
    from homeassistant.exceptions import HomeAssistantError
    from . import maintenance
    from .clock import identity
    typed = str(call.data.get("serial", "")).strip()
    if not typed.isdigit():
        raise HomeAssistantError("Give the controller's serial number.")

    def read(digest, entry):
        try:
            with open(hass.config.path("u_by_moen_local", entry["file"]), "rb") as handle:
                return handle.read()
        except OSError:
            return None

    refusal = "No paired shower with that serial number is available."
    for entry in hass.config_entries.async_entries(DOMAIN):
        connection = next((d for d in hass.data.get(KNOWN_DEVICES, {}).values()
                           if d.config_entry.entry_id == entry.data["controller"]), None)
        if not connection or not connection.pairing.is_available:
            continue
        try:
            async with asyncio.timeout(30):
                if await maintenance.serial_number(connection.pairing) != typed:
                    continue
                installed = await identity(connection.pairing)
                stock = await hass.async_add_executor_job(maintenance.choose, installed, read, maintenance.STOCK)
                if not stock:
                    raise maintenance.MaintenanceError(
                        f"There is no Moen image for firmware {installed} in the u_by_moen_local folder, "
                        "or the file there is not the expected one.")
                version = await maintenance.return_to_stock(
                    connection.pairing, hass.data[DOMAIN]["offer"], installed, lambda digest, item: stock[2],
                    typed, await async_get_source_ip(hass), hass.http.server_port)
        except maintenance.MaintenanceError as error:
            raise HomeAssistantError(str(error)) from None
        except TimeoutError:
            raise HomeAssistantError("The controller did not answer in time.") from None
        _LOGGER.warning("Controller %s was asked to install Moen firmware %s in place of %s",
                        typed, version, installed)
        return
    raise HomeAssistantError(refusal)


async def reload_options(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
