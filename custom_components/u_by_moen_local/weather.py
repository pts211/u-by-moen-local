"""Write one custom scalar through an already paired accessory. Never use a fixed IID."""
import math

SERVICE = "E0649CE6-ECCD-4A40-94F4-45DF4E142E01"
OUTSIDE = "E0649CE6-ECCD-4A40-94F4-45DF4E142E02"


def sample(value, unit):
    if unit not in ("°F", "°C") or type(value) not in (int, float):
        return None
    c = (value - 32) * 5 / 9 if unit == "°F" else value
    if math.isfinite(c) and abs(c) <= 63.5:
        return round(c * 2) / 2
    return None


def endpoint(pairing):
    matches = [(a.aid, c.iid) for a in pairing.accessories or () if a.aid == 1
               for s in a.services if s.type.upper() == SERVICE
               for c in s.characteristics if c.type.upper() == OUTSIDE
               and c.format == "float" and c.unit == "celsius" and {"pr", "pw"} <= set(c.perms)]
    return matches[0] if len(matches) == 1 else None


async def deliver(pairing, celsius):
    target = endpoint(pairing)
    if target is None or sample(celsius, "°C") != celsius or celsius is None:
        return False
    if await pairing.put_characteristics([(*target, celsius)]):
        return False
    if endpoint(pairing) != target:
        return False
    result = await pairing.get_characteristics([target])
    return result.get(target, {}).get("value") == celsius
