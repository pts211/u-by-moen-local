"""Restrict selectable entities and guard dispatch against renamed shower controls."""
from homeassistant.helpers import entity_registry as er

from .controls import BLOCKED, FIXTURES, valid_entity


def protected_entries(hass, controller):
    return {controller} | {
        entry.entry_id for entry in hass.config_entries.async_entries("homekit_controller")
        if "moen" in entry.title.lower()
    }


def allowed(hass, controller, entity_id):
    """Apply at save time and again on each command. Never target groups of switches."""
    if not valid_entity(entity_id, (*FIXTURES, "media_player")):
        return False
    entry = er.async_get(hass).async_get(entity_id)
    if entry and entry.config_entry_id in protected_entries(hass, controller):
        return False
    state = hass.states.get(entity_id)
    if not state:
        return False
    if entity_id.startswith("switch.") and (
        state.attributes.get("entity_id") or (entry and entry.platform == "group")
    ):
        return False
    return True


def exclusions(hass, controller):
    protected = protected_entries(hass, controller)
    excluded = set(BLOCKED)
    for entry in er.async_get(hass).entities.values():
        domain = entry.entity_id.partition(".")[0]
        if domain in FIXTURES and (
            entry.config_entry_id in protected or
            not valid_entity(entry.entity_id, FIXTURES) or
            (domain == "switch" and entry.platform == "group")
        ):
            excluded.add(entry.entity_id)
    return sorted(excluded)
