"""Bind one HomeKit event stream to the selected room entities."""
import asyncio
from datetime import timedelta
import logging
import secrets
import time

from homeassistant.components.homekit_controller.const import KNOWN_DEVICES
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

from .bindings import allowed
from .clock import synchronize
from .controls import KeyEvents, action, frame, endpoints, watched

_LOG = logging.getLogger(__name__)


class Room:
    def __init__(self, hass, entry):
        self.hass, self.entry = hass, entry
        self.options = dict(entry.options)
        self.keys = None
        self.connection = self.handles = self.remove = None
        self.running = True
        self.lock = asyncio.Lock()
        self.dirty = False
        self.last_sent = 0
        self.last_frame = None
        self.last_clock = None
        self.on_reconnect = None  # called when the controller opens a new session

    def start(self):
        off = self.entry.async_on_unload
        off(self.stop)
        off(async_track_state_change_event(self.hass, watched(self.options), self.schedule))
        off(async_track_time_interval(self.hass, self.schedule, timedelta(seconds=15)))
        self.schedule()

    @callback
    def detach(self):
        if self.remove:
            self.remove()
            self.connection.remove_watchable_characteristics([self.handles[1]])
        self.connection = self.remove = self.keys = self.handles = None
        self.last_sent = 0
        self.last_clock = None

    @callback
    def stop(self):
        self.running = False
        self.detach()

    @callback
    def schedule(self, event=None):
        if self.running and not self.dirty:
            self.dirty = True
            self.entry.async_create_task(self.hass, self.update(), "Send shower room state")

    @callback
    def received(self, updates):
        if not self.running or not self.keys or not self.handles:
            return
        if not updates:
            # A new transport session gets a new nonce. Never replay the previous key.
            self.last_sent = 0
            self.hass.loop.call_soon(self.reconnect)
            return
        if time.monotonic()-self.last_sent > 35:
            return
        data = updates.get(self.handles[1], {})
        key = self.keys.accept(data.get("value"))
        if key:
            self.entry.async_create_task(self.hass, self.dispatch(self.keys, key), "Shower room key")

    @callback
    def reconnect(self):
        if self.running:
            self.detach()
            self.schedule()
            if self.on_reconnect:
                self.on_reconnect()

    async def dispatch(self, keys, code):
        if not self.running or keys is not self.keys or not self.connection.pairing.is_available:
            return
        if self.options != self.entry.options:
            return  # Never dispatch an old key against a new binding.
        call = action(self.hass.states.get, self.options, code)
        if call:
            domain, service, data = call
            if domain not in ("button", "number") and not allowed(
                self.hass, self.entry.data["controller"], data["entity_id"]
            ):
                return
            try:
                await self.hass.services.async_call(domain, service, data, blocking=True)
            except Exception as exc:
                _LOG.warning("Room action %s.%s failed (%s)", domain, service, type(exc).__name__)
                return
            self.hass.bus.async_fire("u_by_moen_local_key", {"code": code, "entity_id": data["entity_id"]})

    async def update(self):
        async with self.lock:
            await asyncio.sleep(.12)  # coalesce related MQTT changes
            self.dirty = False
            if not self.running:
                return
            conn = next((d for d in self.hass.data.get(KNOWN_DEVICES, {}).values()
                         if d.config_entry.entry_id == self.entry.data["controller"]), None)
            if not conn or not conn.pairing.is_available:
                self.detach()
                return
            endpoints_now = endpoints(conn.pairing)
            if conn is not self.connection or endpoints_now != self.handles:
                self.detach()
                if not endpoints_now:
                    return
                self.connection, self.handles = conn, endpoints_now
                self.keys = KeyEvents(secrets.randbelow(4095)+1)
                self.remove = conn.pairing.dispatcher_connect(self.received)
                conn.add_watchable_characteristics([endpoints_now[1]])
            if not self.handles:
                return
            # Check the configured HA zone every minute, also on reconnect.
            now = dt_util.now()
            clock_key = (int(now.timestamp()) // 60, now.utcoffset())
            if self.last_clock != clock_key:
                self.last_clock = clock_key
                try:
                    async with asyncio.timeout(6):
                        confirmed = await synchronize(conn.pairing, dt_util.now)
                    if confirmed:
                        self.hass.bus.async_fire("u_by_moen_local_clock_confirmed",
                            {"entry_id": self.entry.entry_id, **confirmed})
                except Exception as exc:
                    _LOG.warning("HomeKit clock unavailable (%s)", type(exc).__name__)
                if not self.running or conn is not self.connection or not self.handles:
                    return
            body = frame(self.hass.states.get, self.options, self.keys.session)
            if self.last_frame == body and time.monotonic()-self.last_sent < 12:
                return
            try:
                async with asyncio.timeout(6):
                    errors = await conn.pairing.put_characteristics([(*self.handles[0], body)])
            except Exception as exc:
                _LOG.warning("Room state unavailable (%s)", type(exc).__name__)
                return
            if errors:
                _LOG.warning("Controller rejected room state")
                return
            self.last_sent, self.last_frame = time.monotonic(), body
            self.hass.bus.async_fire("u_by_moen_local_state_sent", {"entry_id": self.entry.entry_id,
                                                              "bytes": len(body)})
