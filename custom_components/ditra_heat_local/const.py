"""Constants for DITRA-HEAT Local."""

DOMAIN = "ditra_heat_local"

CONF_SERIAL = "serial"
CONF_MAX_TEMP = "max_temp"  # degrees Celsius

# The name and port the thermostat's firmware dials. A DNS record on the home
# network points the name at Home Assistant. Nothing here ever dials it.
GATEWAY_HOST = "na-thermos.ojelectronics.com"
GATEWAY_PORT = 9533

MIN_TEMP = 5.0  # "off": the thermostat's own frost protection setting
MAX_TEMP = 40.0  # the highest the thermostat takes

# Say so under Repairs when the thermostat has been away this long (seconds).
OFFLINE_NOTICE = 600
