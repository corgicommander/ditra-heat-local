<img src="images/icon.png" alt="" width="96" align="right">

# DITRA-HEAT Local

A Home Assistant integration for the **Schluter DITRA-HEAT-E-WiFi** floor-heating
thermostat that uses no cloud at all: no account, no password, no relay, and no code
that opens a connection to anything.

The thermostat always calls out to its maker's server (`na-thermos.ojelectronics.com`,
port 9533). With one DNS record on your network it calls Home Assistant instead, which
answers it. Nothing on the thermostat is modified, and deleting the record undoes it.

> **Unofficial.** Not affiliated with, endorsed by or supported by Schluter or OJ
> Electronics. It relies on an undocumented protocol that was worked out by others (see
> [NOTICE.md](NOTICE.md)). It controls a heater: use it at your own risk. "Schluter" and
> "DITRA-HEAT" are trademarks of their owners and are used here only to say which
> thermostat this works with.

If you want to keep the Schluter app, look at
[peskyAdmin/schluter-local](https://github.com/peskyAdmin/schluter-local) instead: it can
pass the connection on to the cloud.

## Tested with

**One thermostat** in one house so far, and nobody but the author has reviewed the code.
Reports are welcome.

| | Tested | Not tested yet |
|---|---|---|
| Thermostat | One DITRA-HEAT-E-WiFi on the North American service | Other regions, more than one thermostat (only one is supported) |
| Home Assistant | Home Assistant OS **2026.12.2** | Container and Core installs |
| Use | Setpoints, auto, off, heating on and off, writing a schedule, reconnecting after a restart | Changes at the wall, faults, weeks of use |

## Requirements

- Home Assistant **2026.11** or newer, with a fixed address on your network.
- A router or DNS server where you can add a local DNS record, and that the thermostat
  uses.
- The thermostat must be able to reach Home Assistant on TCP port 9533.

## Installation

1. **HACS:** ⋮ → **Custom repositories** → add
   `https://github.com/corgicommander/ditra-heat-local` as type **Integration**, install
   **DITRA-HEAT Local** and restart Home Assistant. **Or by hand:** copy
   `custom_components/ditra_heat_local` into your `config/custom_components/` folder and
   restart.
2. In your router, add a DNS record (A) that points `na-thermos.ojelectronics.com` to
   Home Assistant. Only that name.
3. **Settings → Devices & services → Add integration → DITRA-HEAT Local**. Give it a name
   and the thermostat's serial number.
4. Make the thermostat connect again: disconnect it from Wi-Fi in your router, or switch
   it off and on at its breaker.

To undo it, delete the DNS record, remove the integration, and make the thermostat
connect again.

## What it does

| Home Assistant | Thermostat |
| --- | --- |
| Auto | Follows its own weekly schedule |
| Heat, or setting a temperature | Holds that temperature until told otherwise |
| Off | Holds 5 C / 41 F. It can't be switched off over the network |

Also: whether the floor is heating, whether the thermostat is connected, a
notice under Repairs after 10 minutes offline, and the actions
`ditra_heat_local.get_schedule` and `ditra_heat_local.set_schedule`.

If Home Assistant is down, the thermostat keeps running by itself, and can be
set at the wall.

## What you give up

- The Schluter app and website show the thermostat as offline.
- No firmware updates, energy history, or vacation mode from the app.
- Fault codes aren't understood yet, so a broken floor sensor only shows on
  the thermostat itself.

## Good to know

- The thermostat only takes setpoints in whole hundredths of a degree Celsius.
  It confirms anything finer and then stores 5 C, so the integration rounds.
- The thermostat gets its clock from Home Assistant.
- A change is usually confirmed within 3 seconds, but can take over 30, because
  the thermostat's Wi-Fi sleeps. An error after 40 seconds means it was not
  confirmed; if it still comes, Home Assistant shows it.
- Anything on the home network that knows the serial number could pretend to
  be the thermostat. It could show wrong readings, but not control the floor.

## Development

    git clone --depth 1 --branch 2026.12.2 --filter=blob:none --sparse https://github.com/home-assistant/core.git .ha-tests
    git -C .ha-tests sparse-checkout set --no-cone '/packages/pytest-homeassistant/' '/packages/*.py'
    uv venv --python 3.14 .venv
    uv pip install --prerelease=allow ./.ha-tests/packages/pytest-homeassistant homeassistant==2026.12.2 pytest-freezer habluetooth==7.2.1 bluetooth-auto-recovery==1.6.4
    .venv/bin/python -m pytest

See [NOTICE.md](NOTICE.md) for the projects this builds on.
