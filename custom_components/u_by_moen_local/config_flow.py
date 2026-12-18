"""Bind a weather entity to an installed HomeKit Device entry, and the shower's own settings."""
import asyncio

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .bindings import allowed, exclusions
from .controls import DEFAULTS, DISABLED, FIXTURES, slots, player, text
from . import DOMAIN, shower


class RoomFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BindingsFlow()

    async def async_step_user(self, user_input=None):
        controllers = {e.entry_id: e.title for e in
                       self.hass.config_entries.async_entries("homekit_controller")}
        weather = self.hass.states.async_entity_ids("weather")
        if not controllers or not weather:
            return self.async_abort(reason="missing_source")
        if user_input and user_input.get("controller") in controllers and user_input.get("weather") in weather:
            await self.async_set_unique_id(user_input["controller"])
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=controllers[user_input["controller"]], data=user_input)
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required("controller"): vol.In(controllers), vol.Required("weather"): vol.In(weather)}))


class BindingsFlow(config_entries.OptionsFlow):
    def _pairing(self):
        """The shower's HomeKit pairing while it is reachable, else None."""
        from homeassistant.components.homekit_controller.const import KNOWN_DEVICES
        connection = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                           if d.config_entry.entry_id == self.config_entry.data["controller"]), None)
        return connection.pairing if connection and connection.pairing.is_available else None

    async def async_step_init(self, user_input=None):
        pairing = self._pairing()
        if not pairing or not shower.endpoint(pairing):
            return await self.async_step_room()     # firmware before 3.5.7, or the shower is away
        return self.async_show_menu(step_id="init", menu_options=["room", "preset_1", "preset_2", "outlets"])

    async def async_step_preset_1(self, user_input=None):
        return await self._preset(1, user_input)

    async def async_step_preset_2(self, user_input=None):
        return await self._preset(2, user_input)

    async def _held(self, read, *args):
        """What the shower holds, or None."""
        pairing = self._pairing()
        if not pairing:
            return None
        try:
            async with asyncio.timeout(15):
                return await read(pairing, *args)
        except Exception:   # the pairing library raises its own errors when the shower is away
            return None

    async def _send(self, write, value):
        """None when the shower stored it, else what to tell the person."""
        pairing = self._pairing()
        if not pairing:
            return "The shower is not reachable."
        try:
            async with asyncio.timeout(30):
                await write(pairing, value)
        except shower.ShowerError as error:
            return str(error)
        except Exception:
            return "The shower did not answer."
        return None

    async def _preset(self, position, user_input):
        held = await self._held(shower.read_preset, position)
        if not held:
            return self.async_abort(reason="unreachable")
        message, shown = "", held
        if user_input is not None:
            minutes = int(user_input["timer_minutes"])
            keep = held["timer_enabled"] and round(held["timer_length"]/60) == minutes
            shown = dict(held, title=user_input["title"].strip(), greeting=user_input.get("greeting", "").strip(),
                         target_temperature=int(user_input["target_temperature"]),
                         outlets=sorted(int(outlet) for outlet in user_input["outlets"]),
                         timer_enabled=minutes > 0,
                         timer_length=held["timer_length"] if keep or not minutes else minutes*60,
                         **{name: bool(user_input[name]) for name in
                            ("ready_pauses_water", "ready_sounds_alert", "timer_ends_shower", "timer_sounds_alert")})
            message = await self._send(shower.write_preset, shown)
            if message is None:
                return self.async_create_entry(title="", data=dict(self.config_entry.options))
        icons = await self._held(shower.read_icons) or [None]*4
        count = shower.outlet_count(self._pairing()) if self._pairing() else 4
        outlets = [{"value": str(i+1), "label": f"Outlet {i+1}" + (f" ({shower.ICONS[icons[i]]})"
                                                                   if icons[i] is not None else "")}
                   for i in range(count)]
        schema = vol.Schema({
            vol.Required("title"): selector.TextSelector(),
            vol.Optional("greeting"): selector.TextSelector(),
            vol.Required("target_temperature"): selector.NumberSelector(
                {"min": 60, "max": 120, "step": 1, "mode": "box", "unit_of_measurement": "°F"}),
            vol.Required("outlets"): selector.SelectSelector({"options": outlets, "multiple": True, "mode": "list"}),
            vol.Required("ready_pauses_water"): selector.BooleanSelector(),
            vol.Required("ready_sounds_alert"): selector.BooleanSelector(),
            vol.Required("timer_minutes"): selector.NumberSelector(
                {"min": 0, "max": 60, "step": 1, "mode": "box", "unit_of_measurement": "min"}),
            vol.Required("timer_ends_shower"): selector.BooleanSelector(),
            vol.Required("timer_sounds_alert"): selector.BooleanSelector()})
        values = dict(shown, outlets=[str(outlet) for outlet in shown["outlets"] if outlet <= count],
                      timer_minutes=max(1, round(shown["timer_length"]/60)) if shown["timer_enabled"] else 0)
        return self.async_show_form(
            step_id=f"preset_{position}", errors={"base": "not_stored"} if message else {},
            description_placeholders={"message": message or ""},
            data_schema=self.add_suggested_values_to_schema(schema, values))

    async def async_step_outlets(self, user_input=None):
        held = await self._held(shower.read_icons)
        if not held:
            return self.async_abort(reason="unreachable")
        count = shower.outlet_count(self._pairing()) if self._pairing() else 4
        message, shown = "", held
        if user_input is not None:
            shown = [int(user_input[f"outlet_{i+1}"]) if f"outlet_{i+1}" in user_input else None for i in range(4)]
            message = await self._send(shower.write_icons,
                                       [icon if icon != now else None for icon, now in zip(shown, held)])
            if message is None:
                return self.async_create_entry(title="", data=dict(self.config_entry.options))
        choices = [{"value": str(i), "label": name} for i, name in enumerate(shower.ICONS)]
        schema = vol.Schema({vol.Required(f"outlet_{i+1}"): selector.SelectSelector(
            {"options": choices, "mode": "dropdown"}) for i in range(count)})
        values = {f"outlet_{i+1}": str(icon) for i, icon in enumerate(shown) if icon is not None}
        return self.async_show_form(
            step_id="outlets", errors={"base": "not_stored"} if message else {},
            description_placeholders={"message": message or ""},
            data_schema=self.add_suggested_values_to_schema(schema, values))

    async def async_step_room(self, user_input=None):
        controller = self.config_entry.data["controller"]
        errors = {}
        if user_input is not None:
            user_input = {k: text(v, 14) if k.startswith("label_") else v
                          for k, v in user_input.items() if v}
            for i in range(1, 5):
                user_input.setdefault(f"slot_{i}", DISABLED)
            try:
                selected = [s for s in slots(user_input) if s != DISABLED]
                media = player(user_input)
                if media:
                    selected.append(media)
                if not all(allowed(self.hass, controller, s) for s in selected):
                    raise ValueError("invalid")
            except ValueError as exc:
                errors["base"] = str(exc)
            else:
                return self.async_create_entry(title="", data=user_input)
        previous = dict(self.config_entry.options if user_input is None else user_input)
        schema = {}
        fixture = selector.EntitySelector({
            "filter": [{"domain": list(FIXTURES)}],
            "exclude_entities": exclusions(self.hass, controller),
        })
        for i, default in enumerate(DEFAULTS, 1):
            key, name = f"slot_{i}", f"label_{i}"
            if previous.setdefault(key, default) == DISABLED:
                previous.pop(key)
            schema[vol.Optional(key)] = fixture
            schema[vol.Optional(name)] = vol.All(str, vol.Length(max=14))
        schema[vol.Optional("media_player")] = selector.EntitySelector(
            {"filter": [{"domain": "media_player"}]})
        return self.async_show_form(
            step_id="room", errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), previous))
