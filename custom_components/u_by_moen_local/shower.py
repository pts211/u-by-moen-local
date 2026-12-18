"""Presets and outlet icons over the paired link, for controller firmware 3.5.7 and later.

One string characteristic. Write `P1`, `P2` or `I` to choose what the next
read reports. Write a whole preset or four icons to store them. The
controller stores them with its own routine, the one that takes the same
settings from its vendor's app, and only while the shower is off.

A preset: `P<n><ttt><ff><ssss><m>|<title>|<greeting>`
    n      1 or 2
    ttt    target temperature, whole degrees Fahrenheit
    ff     hex flags, see FLAGS
    ssss   timer length in seconds, up to 3600
    m      hex digit, the outlets it opens: 1 for outlet 1, 2, 4, 8
Icons: `I<a><b><c><d>`, one digit per outlet, see ICONS. A dash in a write
leaves that outlet's icon as it is.
"""
import asyncio
import re

from .clock import field
from .controls import SERVICE

CONFIG = "E0649CE6-ECCD-4A40-94F4-45DF4E142E0A"
VALVE = "000000D0-0000-1000-8000-0026BB765291"
# The outlet icons in the controller's own order.
ICONS = ("Rain head", "Shower head", "Angled shower head", "Hand shower", "Body spray, left",
         "Body spray, right", "Tub spout")
# Preset options, by bit.
FLAGS = ("ready_pauses_water", "ready_pushes_notification", "ready_sounds_alert", "timer_enabled",
         "timer_ends_shower", "timer_sounds_alert")
NAME = r"[ !#-\[\]-{}~]{0,30}"   # printable ASCII without the double quote, the backslash and the bar
PRESET = re.compile(rf"P([12])([0-9]{{3}})([0-3][0-9a-f])([0-9]{{4}})([0-9a-f])\|({NAME})\|({NAME})")
SETTLE = 0.5    # seconds between looks at what the controller holds after a write
LOOKS = 12


class ShowerError(Exception):
    """A refusal with a message that is safe to show."""


def endpoint(pairing):
    """The characteristic's address, or None on firmware without it."""
    return field(pairing, SERVICE, CONFIG, {"pr", "pw"})


def outlet_count(pairing):
    """How many outlets the paired valve has: 2 or 4."""
    valves = sum(1 for a in pairing.accessories or () if a.aid == 1
                 for s in a.services if s.type.upper() == VALVE)
    return valves if valves in (2, 3, 4) else 4


def decode_preset(value):
    """A preset as a dict from a read, or None."""
    found = PRESET.fullmatch(value) if isinstance(value, str) else None
    if not found:
        return None
    flags, mask = int(found[3], 16), int(found[5], 16)
    return {"position": int(found[1]), "title": found[6], "greeting": found[7],
            "target_temperature": int(found[2]), "timer_length": int(found[4]),
            "outlets": [i+1 for i in range(4) if mask >> i & 1],
            **{name: bool(flags >> bit & 1) for bit, name in enumerate(FLAGS)}}


def encode_preset(preset):
    """The write that stores a whole preset. Raises ShowerError with what is wrong."""
    try:
        position, title, greeting = preset["position"], preset["title"], preset["greeting"]
        target, timer, outlets = preset["target_temperature"], preset["timer_length"], preset["outlets"]
        flags = sum(bool(preset[name]) << bit for bit, name in enumerate(FLAGS))
    except (KeyError, TypeError):
        raise ShowerError("A preset needs every one of its settings.") from None
    if position not in (1, 2):
        raise ShowerError("Presets are numbered 1 and 2.")
    for text in (title, greeting):
        if not isinstance(text, str) or not re.fullmatch(NAME, text):
            raise ShowerError("A name or greeting is up to 30 plain characters, without double quotes, "
                              "backslashes, vertical bars or accented letters.")
    if type(target) is not int or not 60 <= target <= 120:
        raise ShowerError("A preset temperature is from 60 to 120 degrees Fahrenheit.")
    if type(timer) is not int or not 0 <= timer <= 3600 or (preset["timer_enabled"] and not timer):
        raise ShowerError("A timer is from one second to one hour.")
    if (not isinstance(outlets, (list, tuple)) or not outlets or len(set(outlets)) != len(outlets)
            or any(outlet not in (1, 2, 3, 4) for outlet in outlets)):
        raise ShowerError("Choose at least one outlet.")
    mask = sum(1 << outlet-1 for outlet in outlets)
    return f"P{position}{target:03d}{flags:02x}{timer:04d}{mask:x}|{title}|{greeting}"


def decode_icons(value):
    """Four icon numbers from a read, None where the controller holds one this code does not know."""
    if not isinstance(value, str) or not re.fullmatch(r"I[0-6-]{4}", value):
        return None
    return [None if c == "-" else int(c) for c in value[1:]]


def encode_icons(icons):
    """The write that stores outlet icons. `icons`: four entries, an icon number or None to leave one."""
    if (not isinstance(icons, (list, tuple)) or len(icons) != 4
            or any(icon is not None and (type(icon) is not int or not 0 <= icon < len(ICONS)) for icon in icons)):
        raise ShowerError("Choose an icon for each outlet.")
    return "I" + "".join("-" if icon is None else str(icon) for icon in icons)


async def _read(pairing, target, item):
    if await pairing.put_characteristics([(*target, item)]):
        return None
    return (await pairing.get_characteristics([target])).get(target, {}).get("value")


async def read_preset(pairing, position):
    """The preset the controller holds, or None when it cannot be read."""
    target = endpoint(pairing)
    if not target or position not in (1, 2):
        return None
    return decode_preset(await _read(pairing, target, f"P{position}"))


async def read_icons(pairing):
    target = endpoint(pairing)
    return decode_icons(await _read(pairing, target, "I")) if target else None


async def _store(pairing, wanted, item, matches, sleep):
    target = endpoint(pairing)
    if not target:
        raise ShowerError("This shower's firmware cannot take these settings from Home Assistant.")
    if await pairing.put_characteristics([(*target, wanted)]):
        raise ShowerError("The shower did not accept this. It takes these settings only while it is off, and "
                          "a preset's temperature cannot be above the shower's own maximum.")
    # The controller stores on a task of its own. Look until it holds what was sent.
    for _ in range(LOOKS):
        await sleep(SETTLE)
        if matches(await _read(pairing, target, item)):
            return
    raise ShowerError("The shower did not store this. Check that it is off and try again.")


async def write_preset(pairing, preset, sleep=asyncio.sleep):
    """Store a whole preset and see that the controller holds it. Raises ShowerError."""
    wanted = encode_preset(preset)
    await _store(pairing, wanted, wanted[:2], lambda value: value == wanted, sleep)


async def write_icons(pairing, icons, sleep=asyncio.sleep):
    """Store outlet icons and see that the controller holds them. Raises ShowerError."""
    wanted = encode_icons(icons)
    if wanted == "I----":
        return

    def matches(value):
        held = decode_icons(value)
        return held is not None and all(icon is None or icon == now for icon, now in zip(icons, held))

    await _store(pairing, wanted, "I", matches, sleep)
