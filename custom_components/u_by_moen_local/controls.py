"""HomeKit room codec and fixed actions for HA entities assigned to this room."""
from datetime import datetime, timezone
import math
import re
import unicodedata

SERVICE = "E0649CE6-ECCD-4A40-94F4-45DF4E142E03"
DISPLAY = "E0649CE6-ECCD-4A40-94F4-45DF4E142E04"
KEY = "E0649CE6-ECCD-4A40-94F4-45DF4E142E05"
LAMPS = ("light.shower_sim_shower", "light.shower_sim_fan_light", "light.shower_sim_vanity")
FAN = "switch.shower_sim_fan"
DEFAULTS = (*LAMPS, FAN)
LABELS = dict(zip(DEFAULTS, ("Shower light", "Fan light", "Vanity", "Exhaust fan")))
MUSIC = "sensor.shower_sim_music"
VOLUME = "number.shower_sim_volume"
BUTTONS = ("button.shower_sim_previous", "button.shower_sim_play", "button.shower_sim_next")
DISABLED = "disabled"
FIXTURES = ("light", "fan", "switch")
BLOCKED = {"switch.plug_01_test_outlet"}


def valid_entity(entity, domains):
    return (isinstance(entity, str) and entity.partition(".")[0] in domains
            and bool(re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity))
            and entity not in BLOCKED and not entity.startswith("switch.u_by_moen_")
            and not (entity.startswith("switch.") and "valve" in entity[7:].split("_")))


def slots(options):
    result = tuple(options.get(f"slot_{i}", default) for i, default in enumerate(DEFAULTS, 1))
    active = [item for item in result if item != DISABLED]
    if any(not valid_entity(item, FIXTURES) for item in active):
        raise ValueError("invalid")
    if len(active) != len(set(active)):
        raise ValueError("duplicate")
    return result


def player(options):
    entity = options.get("media_player")
    if entity is not None and not valid_entity(entity, ("media_player",)):
        raise ValueError("invalid")
    return entity


def watched(options):
    targets = [s for s in slots(options) if s != DISABLED]
    media = player(options)
    return targets + ([media] if media else [MUSIC, VOLUME])


def endpoints(pairing):
    for a in pairing.accessories or ():
        if a.aid != 1:
            continue
        for service in a.services:
            if service.type.upper() != SERVICE:
                continue
            display = [c.iid for c in service.characteristics if c.type.upper() == DISPLAY
                       and c.format == "string" and "pw" in c.perms]
            key = [c.iid for c in service.characteristics if c.type.upper() == KEY
                   and c.format == "float" and {"pr", "ev"} <= set(c.perms)]
            if len(display) == len(key) == 1 and display != key:
                return (1, display[0]), (1, key[0])
    return None


def text(value, limit):
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    value = " ".join("".join(c if " " <= c <= "~" and c not in '"\\|' else " " for c in value).split())
    return value if len(value) <= limit else value[:limit-3].rstrip() + "..."


def bounded(value, maximum=100):
    try:
        n = float(value)
        return max(0, min(maximum, round(n))) if math.isfinite(n) else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def available(s):
    return s and s.state not in ("unavailable", "unknown")


def level(entity, state):
    if not available(state) or state.state != "on":
        return 0
    if not entity.startswith("light.") or state.attributes.get("brightness") is None:
        return 100
    return max(1, round(bounded(state.attributes.get("brightness", 255), 255)*100/255))


def media_state(get, options, now):
    entity = player(options)
    if not entity:
        music, volume = get(MUSIC), get(VOLUME)
        if not available(music) or not available(volume):
            return 0, 0, 0, 0, "", ""
        attrs = music.attributes
        duration = bounded(attrs.get("duration"), 5999)
        return (2 if music.state == "Playing" else 1, bounded(volume.state),
                bounded(attrs.get("position"), duration), duration, attrs.get("title"), attrs.get("artist"))
    state = get(entity)
    if not available(state):
        return 0, 0, 0, 0, "", ""
    attrs = state.attributes
    playing = state.state == "playing"
    title = attrs.get("media_title") or attrs.get("friendly_name") or "Music"
    artist = attrs.get("media_artist") or attrs.get("media_album_name")
    duration = bounded(attrs.get("media_duration"), 5999)
    pos = attrs.get("media_position")
    stamp = attrs.get("media_position_updated_at")
    if playing and stamp and pos is not None:
        try:
            if isinstance(stamp, str):
                stamp = datetime.fromisoformat(stamp)
            pos = float(pos) + max(0, ((now or datetime.now(timezone.utc)) - stamp).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    volume = attrs.get("volume_level")
    vol = bounded(volume * 100) if type(volume) in (float, int) else 0
    return 2 if playing else 1, vol, bounded(pos, duration), duration, title, artist


def frame(get, options, session, now=None):
    header = f"R{session:03x}"
    labels = []
    for i, entity in enumerate(slots(options), 1):
        state = get(entity) if entity != DISABLED else None
        kind = ("-" if entity == DISABLED else "X" if not available(state)
                else "L" if entity.startswith("light.") else "F")
        header += f"{kind}{level(entity, state):02x}"
        friendly = state.attributes.get("friendly_name") if state else None
        fallback = entity.partition(".")[2].replace("_", " ").title()
        label = text(options.get(f"label_{i}"), 14) or text(LABELS.get(entity) or friendly or fallback, 14)
        labels.append(label if entity != DISABLED else "")
    playing, vol, elapsed, duration, title, artist = media_state(get, options, now)
    header += f"{playing}{vol:02x}{elapsed:04x}{duration:04x}"
    return "|".join([header, *labels, text(title, 82), text(artist, 59)])


def player_action(entity, state, code):
    """Use HA MediaPlayerEntityFeature flags. Never turn a player on by selecting it."""
    if not available(state):
        return
    features = state.attributes.get("supported_features", 0)
    data = {"entity_id": entity}
    if code in (16, 17):
        volume = state.attributes.get("volume_level")
        if features & 4 and type(volume) in (int, float) and math.isfinite(volume):
            data["volume_level"] = bounded(volume * 100 + (5 if code == 16 else -5)) / 100
            return "media_player", "volume_set", data
        if features & 1024:
            return "media_player", "volume_up" if code == 16 else "volume_down", data
        return
    transport = {
        13: (16, "media_previous_track"),
        14: (1, "media_pause") if state.state == "playing" else (16384, "media_play"),
        15: (32, "media_next_track"),
    }
    if code in transport:
        flag, service = transport[code]
        if features & flag:
            return "media_player", service, data


def action(get, options, code):
    """1–4 toggle, 5–12 dim up/down, 13–15 transport, 16–17 volume."""
    if 1 <= code <= 12:
        entity = slots(options)[code-1 if code <= 4 else (code-5)//2]
        if entity == DISABLED:
            return
        state = get(entity)
        if not available(state):
            return
        if code <= 4:
            return entity.split(".")[0], "toggle", {"entity_id": entity}
        if entity.startswith("light."):
            modes = state.attributes.get("supported_color_modes") or ()
            if modes and not set(modes).difference({"onoff", "unknown"}):
                return
            value = max(0, min(100, level(entity, state) + (10 if code % 2 else -10)))
            if not value:
                return "light", "turn_off", {"entity_id": entity}
            return "light", "turn_on", {"entity_id": entity, "brightness_pct": value}
    elif player(options):
        entity = player(options)
        return player_action(entity, get(entity), code)
    elif 13 <= code <= 15 and available(get(MUSIC)):
        return "button", "press", {"entity_id": BUTTONS[code-13]}
    elif code in (16, 17) and available(get(VOLUME)) and available(get(MUSIC)):
        value = bounded(get(VOLUME).state) + (5 if code == 16 else -5)
        return "number", "set_value", {"entity_id": VOLUME, "value": bounded(value)}


class KeyEvents:
    """Session-bound sequence, accept only forward progress modulo 128."""
    def __init__(self, session):
        self.session, self.last = session, None

    def accept(self, value):
        if type(value) not in (float, int) or not math.isfinite(value) or value != int(value):
            return
        packet = int(value)
        sequence, code = packet >> 5 & 127, packet & 31
        if packet >> 12 != self.session or not 1 <= code <= 17:
            return
        if self.last is not None and not 0 < (sequence-self.last) % 128 < 64:
            return
        self.last = sequence
        return code
