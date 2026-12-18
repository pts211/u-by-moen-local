# U by Moen Local

Unofficial. Not affiliated with, authorized by or endorsed by Moen.
"Moen" and "U by Moen" are trademarks of their owner.

A Home Assistant integration for a U by Moen smart shower controller
(TS3304) that has been converted to local firmware with
[Local Control for U by Moen](https://github.com/pts211/ha-u-by-moen-local).
It is the everyday half of that project. It does nothing for a shower
on Moen's own firmware.

**Status: in development.** It runs on the author's shower. Nobody
else has installed it yet.

## What it adds

The shower itself is paired with Home Assistant's built-in
**HomeKit Device** integration, which gives the shower's own entities:
on and off, temperature, each outlet. This integration builds on that
pairing and adds:

| | |
|---|---|
| Clock | Home Assistant's time and time zone on the shower's screen, sent when it connects and every minute. |
| Outside temperature | From a weather entity you choose, shown on the idle screen. |
| Screen | A light entity: on is awake, off is asleep, brightness is the backlight. |
| Room controls | The shower's side keys can switch up to four lights, fans or switches of your choice. |
| Firmware | An update entity that shows the installed firmware version. See *Firmware updates* below. |

No cloud service is contacted. The integration asks for no pairing
code, token or password: Home Assistant's HomeKit Device integration
holds the pairing.

**The shower's switches run real water.** Think before putting them in
automations, dashboards or voice assistants.

## Requirements

- Home Assistant 2026.12 or later. Earlier versions have not been tried.
- A TS3304 controller on this project's firmware 3.5.5 or later,
  paired with Home Assistant as a HomeKit Device.

## Install

1. In Home Assistant, add this repository as a custom repository of
   type *integration*, then install **U by Moen Local** and restart
   Home Assistant.
2. **Settings → Devices & services → Add integration → U by Moen
   Local.** Choose the paired shower and a weather entity.
3. Open the integration's options to pick the lights, fans or
   switches for the shower's Controls screen.
4. On the shower, turn on what you want shown: at the clock hold the
   bottom side key, press **Settings**, and turn on *Outdoor
   temperature* and *Room controls*. They start off.

## Firmware updates

The update entity reports the installed version. It offers **Install**
only when a firmware file for a newer version is in the
`u_by_moen_local` folder of your Home Assistant configuration. This
project does not distribute firmware files, so today that means
updates are not yet available to anyone but the author. Updates as
small patches, the way the converter installs the firmware in the
first place, are planned.

When an update is installed, the controller checks it, writes it
beside the running version and restarts. It returns to the previous
version by itself if Home Assistant does not hear from the new one
within ten minutes.

## Going back to Moen's firmware

The action `u_by_moen_local.return_to_stock` sends Moen's unmodified
3.3.0 firmware to a paired controller on local firmware. It needs the
controller's serial number, typed to confirm, and the file
`cfw-3.3.0.decrypted.bin` in the `u_by_moen_local` folder of your
configuration. Afterwards this integration cannot reach the shower.
It never appears as an update.

## Known limits

- It relies on internals of Home Assistant's HomeKit Device
  integration and may need a fix after a Home Assistant release.
- Only the four-outlet TS3304 has been run.
- No licence has been chosen yet.

## Reporting problems

Open an issue on this repository. Say which firmware version the
update entity shows and which Home Assistant version you run.
