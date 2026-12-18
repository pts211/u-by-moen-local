"""The controller's screen over the paired link, for controller firmware 3.4.9 and later.

One string characteristic: read `S<1 awake | 0 asleep><3 digits>`, write
`S0` to sleep, `S1` to wake and `B<3 digits>` for a backlight level from 1
to 100 percent. `B000` hands the level back to the controller's own
setting. The controller keeps a level only until it restarts.
See images/cfw-3.4.9-display/README.md.
"""
import re

from .clock import field
from .controls import SERVICE

SCREEN = "E0649CE6-ECCD-4A40-94F4-45DF4E142E09"


def endpoint(pairing):
    """The characteristic's address, or None on firmware without it."""
    return field(pairing, SERVICE, SCREEN, {"pr", "pw"})


def decode(value):
    """(awake, percent) from a read, or None. Percent 0 means the controller's own setting."""
    if not isinstance(value, str) or not re.fullmatch(r"S[01][0-9]{3}", value):
        return None
    percent = int(value[2:])
    return (value[1] == "1", percent) if percent <= 100 else None


def percent(brightness):
    """Home Assistant's 1 to 255 as the controller's 1 to 100."""
    return max(1, min(100, round(int(brightness)*100/255)))


def brightness(level):
    """The controller's percent as Home Assistant's 1 to 255. None when the controller decides."""
    return max(1, round(level*255/100)) if level else None


async def read(pairing):
    target = endpoint(pairing)
    if not target:
        return None
    return decode((await pairing.get_characteristics([target])).get(target, {}).get("value"))


async def write(pairing, value):
    """True when the controller accepted the write."""
    target = endpoint(pairing)
    if not target or not re.fullmatch(r"S[01]|B(0[0-9]{2}|100)", value):
        return False
    return not await pairing.put_characteristics([(*target, value)])
