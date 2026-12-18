"""Bind a weather entity to an installed HomeKit Device entry."""
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .bindings import allowed, exclusions
from .controls import DEFAULTS, DISABLED, FIXTURES, slots, player, text
from . import DOMAIN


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
    async def async_step_init(self, user_input=None):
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
            step_id="init", errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), previous))
