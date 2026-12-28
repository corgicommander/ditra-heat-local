AI disclosure: This project was developed with the assistance of AI tools (Claude Opus 5.6).

<!-- ha-marketplace:exclude-start -->
<img src="images/icon.png" alt="" width="80" align="right">
<!-- ha-marketplace:exclude-end -->

# DITRA-HEAT Local

Home Assistant integration for the Schluter DITRA-HEAT-E-WiFi floor thermostat, without a cloud or an account. A DNS record
in your router sends the thermostat to Home Assistant instead of its maker's server.

> **Unofficial**, and not affiliated with Schluter or OJ Electronics. It controls a heater, so use it at your own risk.
> It's in use with one thermostat (North America) on Home Assistant OS 2026.12.2. Not tested yet: a change made on the
> thermostat itself, the schedule moving on by itself, and a power cut. The code hasn't had an independent review.

## What you get

- **Auto** follows the thermostat's schedule, **Heat** holds a temperature, and **Off** holds 5 °C / 41 °F (it can't be
  fully switched off).
- Sensors for heating and connection, and a repair notice after 10 minutes offline.
- Actions to read and change the weekly schedule.

<!-- ha-marketplace:exclude-start -->
## Install

[![Open DITRA-HEAT Local in the Home Assistant Marketplace or HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=corgicommander&repository=ditra-heat-local&category=integration)

The button offers to add this as a custom repository in Home Assistant's Marketplace or HACS. Install it there and restart.
<!-- ha-marketplace:exclude-end -->

## Set up

Needs Home Assistant 2026.11 or newer with a fixed address, reachable by the thermostat on TCP port 9533.

1. In your router, point the DNS name `na-thermos.ojelectronics.com` to Home Assistant.
2. **Settings → Devices & services → Add integration → DITRA-HEAT Local**, and enter the thermostat's serial number. If you
   use the `schluter` or schluter-local integration, keep it until this step and the number is filled in for you.
3. Reconnect the thermostat: disconnect it from Wi-Fi in your router, or flip its breaker.

To undo it, delete the DNS record, remove the integration and reconnect the thermostat.

## Limits

- The Schluter app shows the thermostat offline, so there are no firmware updates, energy history or vacation mode. To keep
  the app, use [schluter-local](https://github.com/peskyAdmin/schluter-local).
- One thermostat only. Faults show only on the thermostat itself.
- A change can take over 30 seconds when the thermostat's Wi-Fi sleeps.

[Changelog](CHANGELOG.md) · [Credits and licenses](NOTICE.md) · [MIT](LICENSE)
