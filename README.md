AI disclosure: This project was developed with the assistance of AI tools (Claude Opus 5.6).

<img src="images/icon.png" alt="" width="80" align="right">

# DITRA-HEAT Local

Home Assistant integration for the Schluter DITRA-HEAT-E-WiFi floor thermostat, without any
cloud or account. A DNS record makes the thermostat connect to Home Assistant instead of its
maker's server.

> **Unofficial**, and not affiliated with Schluter or OJ Electronics. It controls a heater:
> use it at your own risk. Tested with one thermostat (North America) on Home Assistant OS
> 2026.12.2; the code has had no independent review.

## Install

Needs Home Assistant 2026.11 or newer with a fixed address, reachable by the thermostat on
TCP port 9533.

1. Add `https://github.com/corgicommander/ditra-heat-local` as a custom repository, type
   **Integration**, in Home Assistant's Marketplace or HACS, and install it. Updates then show
   up in Home Assistant. Restart.
2. In your router, point the DNS name `na-thermos.ojelectronics.com` to Home Assistant.
3. **Settings → Devices & services → Add integration → DITRA-HEAT Local**; enter the
   thermostat's serial number. Coming from the `schluter` or schluter-local integration? Keep
   it until this step, and the number is filled in for you.
4. Reconnect the thermostat: disconnect it from Wi-Fi in your router, or flip its breaker.

To undo it, delete the DNS record, remove the integration and reconnect the thermostat.

## What you get

- **Auto** follows the thermostat's schedule, **Heat** holds a temperature, and **Off** holds
  5 °C / 41 °F (it can't be fully switched off).
- Sensors for heating and connection, and a repair notice after 10 minutes offline.
- Actions `ditra_heat_local.get_schedule` and `ditra_heat_local.set_schedule`.

## Limits

- The Schluter app shows the thermostat offline: no firmware updates, energy history or
  vacation mode. To keep the app, use
  [schluter-local](https://github.com/peskyAdmin/schluter-local).
- One thermostat only. Faults show only on the thermostat itself.
- A change can take over 30 seconds when the thermostat's Wi-Fi sleeps.

[Credits and licenses](NOTICE.md) · [MIT](LICENSE)
