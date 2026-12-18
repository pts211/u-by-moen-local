"""Paired HomeKit clock and live accessory identification, independent of cloud state."""
from datetime import timezone
import re

from .controls import SERVICE

CLOCK = "E0649CE6-ECCD-4A40-94F4-45DF4E142E06"
INFO = "0000003E-0000-1000-8000-0026BB765291"
MODEL = "00000021-0000-1000-8000-0026BB765291"
FIRMWARE = "00000052-0000-1000-8000-0026BB765291"

# Explicit compatibility list shipped with this integration. Never infer
# eligibility from a higher version or a similar-looking Moen model.
RELEASES = {"3.4.5": "3.4.5", "3.4.6": "3.4.6", "3.4.7": "3.4.7", "3.4.8": "3.4.8", "3.4.9": "3.4.9", "3.5.0": "3.5.0", "3.5.1": "3.5.1", "3.5.2": "3.5.2", "3.5.3": "3.5.3",
            "3.5.4": "3.5.4", "3.5.5": "3.5.5", "3.5.6": "3.5.6", "3.5.7": "3.5.7"}


def supported_release(installed):
    return RELEASES.get(installed) if isinstance(installed, str) else None


def field(pairing, service, kind, permissions):
    matches = [(a.aid, c.iid) for a in pairing.accessories or () if a.aid == 1
               for s in a.services if s.type.upper() == service
               for c in s.characteristics if c.type.upper() == kind
               and c.format == "string" and permissions <= set(c.perms)]
    return matches[0] if len(matches) == 1 else None


async def identity(pairing):
    model = field(pairing, INFO, MODEL, {"pr"})
    firmware = field(pairing, INFO, FIRMWARE, {"pr"})
    clock = field(pairing, SERVICE, CLOCK, {"pr", "pw"})
    if not model or not firmware or not clock:
        return None
    data = await pairing.get_characteristics([model, firmware])
    if data.get(model, {}).get("value") != "TS3304":
        return None
    return data.get(firmware, {}).get("value")


def packet(now):
    offset = now.utcoffset()
    if offset is None:
        raise ValueError("Time zone required")
    minutes = int(offset.total_seconds() // 60)
    utc = int(now.astimezone(timezone.utc).timestamp())
    if not (-720 <= minutes <= 840 and 1704067200 <= utc <= 2147400000):
        raise ValueError("Time outside controller range")
    return f"T{utc:08x}{1440+minutes:04x}"


async def synchronize(pairing, now):
    target = field(pairing, SERVICE, CLOCK, {"pr", "pw"})
    if not target:
        return None
    async def read():
        result = await pairing.get_characteristics([target])
        value = result.get(target, {}).get("value")
        if isinstance(value, str) and re.fullmatch(r"[LM][0-9a-f]{12}", value):
            return value
        return None

    before = await read()
    if not before or before[0] != 'L':
        return None  # Stock internet time remains authoritative in Moen mode.
    wanted = packet(now())
    if field(pairing, SERVICE, CLOCK, {"pr", "pw"}) != target:
        return None
    if await pairing.put_characteristics([(*target, wanted)]):
        return None
    after = await read()
    if not after or after[0] != 'L' or after[9:] != wanted[9:]:
        return None
    utc = int(after[1:9], 16)
    if abs(utc - int(now().timestamp())) > 4:
        return None
    return {"utc": utc, "offset_minutes": int(after[9:], 16) - 1440}
