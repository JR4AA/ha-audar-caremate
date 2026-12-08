# Audar CareMate for Home Assistant

A cloud-polling Home Assistant integration for the **Audar CareMate / AUDAR E2
health watch**, reporting:

- **Battery level** of each watch
- **Whether the watch is being worn**
- **A failed-update counter** you can hang a notification automation off

## Before you start: this needs one piece of information from you

Audar publish no developer API. The E2 has no Bluetooth and no local
interface — it uploads over its own embedded SIM straight to the CareMate
dashboard at `caremate.audarhealth.com`, and that dashboard is the only place
the data can be read from.

So the integration talks to the dashboard's own backend, and the exact request
paths have to be captured from a logged-in session. Everything vendor-specific
lives in **one file**, `custom_components/audar_caremate/api.py`, marked with
`### ADAPT HERE ###`. The rest of the integration does not care what shape the
JSON is.

### Capturing the endpoints

1. Open Chrome, press <kbd>F12</kbd>, and go to the **Network** tab.
2. Tick **Preserve log**, and set the filter to **Fetch/XHR**.
3. Log in at <https://caremate.audarhealth.com/login> and open the page that
   shows your watch's battery and latest readings.
4. Right-click in the request list → **Save all as HAR with content**.

Then look through the captured requests for:

| What you need | Look for |
|---|---|
| The login call | A `POST` made when you submit the login form. Note its path, its JSON field names, and where the token comes back. |
| The device list | A call made as the dashboard loads, returning your watch(es) and their IMEIs. |
| The latest readings | A call returning battery and measurement data, possibly the same one. |

Put the paths into `ENDPOINTS` at the top of `api.py`:

```python
ENDPOINTS: dict[str, tuple[str, str]] = {
    "login": ("POST", "/api/login"),
    "devices": ("GET", "/api/device/list"),
    "device_detail": ("GET", "/api/device/{device_id}/latest"),
}
```

If the device list already contains battery and wear data, set
`FETCH_DEVICE_DETAIL = False` to halve the request count.

You usually do **not** need to touch the parsing. The parsers search the
response recursively for plausible key names (`battery`, `batteryLevel`,
`power`, `electricity`, …), so correcting the paths is often enough. If your
dashboard uses a key that is not in the lists at the bottom of `api.py`, add
it to the front of the relevant tuple.

If the dashboard authenticates by **cookie** rather than a bearer token, it
will work unchanged: the client keeps its own cookie jar and tolerates a login
response with no token in the body.

## Installation

Copy `custom_components/audar_caremate/` into your Home Assistant
`config/custom_components/` directory and restart, then add it from
**Settings → Devices & services → Add integration → Audar CareMate**.

Requires Home Assistant 2024.12 or newer.

## Entities

Each watch gets its own device:

| Entity | Type | Notes |
|---|---|---|
| `sensor.<watch>_battery` | Battery % | As of the watch's last upload, not live |
| `binary_sensor.<watch>_worn` | Worn / Not worn | See below |
| `sensor.<watch>_last_measurement` | Timestamp | When the watch last uploaded |
| `binary_sensor.<watch>_not_reporting` | Problem | Watch has gone quiet entirely |

A second device, **CareMate account**, carries the update health:

| Entity | Type | Notes |
|---|---|---|
| `binary_sensor.caremate_account_update_problem` | Problem | **Use this to notify.** On after N consecutive failures |
| `sensor.caremate_account_consecutive_failed_updates` | Count | Resets on the next success |
| `sensor.caremate_account_failed_updates` | Count | Running total since Home Assistant started |
| `sensor.caremate_account_last_successful_update` | Timestamp | |
| `sensor.caremate_account_last_error` | Text | The reason, for quoting in a message |
| `button.caremate_account_reset_failure_counters` | Button | Acknowledge and re-poll |

### These stay available when things break

The account entities deliberately **do not** go unavailable when the dashboard
is unreachable — that is exactly when you need them. A failure counter that
vanishes during an outage cannot trigger anything.

For the same reason, if Home Assistant restarts while the dashboard is down,
the integration still sets itself up using the watch list cached from the last
successful poll, so the alert can still fire.

### How "worn" is decided

If the dashboard reports a wear flag, that is used directly, and the entity's
`source` attribute reads `reported_by_dashboard`.

If it does not, wear is **inferred from upload recency**: the watch only takes
measurements while it is on a wrist, so a watch that has uploaded within the
wear timeout (default 150 minutes) is treated as worn. The `source` attribute
then reads `inferred_from_last_upload`. Tune the timeout in the integration's
options if your measurement schedule is not hourly.

## Polling

Default every **30 minutes**, configurable from 5 minutes upward. There is
little point going faster: the watch measures at most hourly and batches its
uploads over NB-IoT/LTE-M, so more frequent polling only risks the vendor
rate-limiting you.

## Example: notify when updates fail

```yaml
automation:
  - alias: CareMate watch not updating
    triggers:
      - trigger: state
        entity_id: binary_sensor.caremate_account_update_problem
        to: "on"
        for: "00:10:00"
    actions:
      - action: notify.mobile_app_phone
        data:
          title: CareMate not updating
          message: >-
            {{ states('sensor.caremate_account_consecutive_failed_updates') }}
            failed updates in a row. Last success
            {{ relative_time(states('sensor.caremate_account_last_successful_update') | as_datetime) }}
            ago. Reason: {{ states('sensor.caremate_account_last_error') }}
```

And for the watch itself going flat or being left off:

```yaml
automation:
  - alias: CareMate watch not being worn
    triggers:
      - trigger: state
        entity_id: binary_sensor.mums_watch_worn
        to: "off"
        for: "04:00:00"
    actions:
      - action: notify.mobile_app_phone
        data:
          message: Mum's watch has not been worn for 4 hours.

  - alias: CareMate watch battery low
    triggers:
      - trigger: numeric_state
        entity_id: sensor.mums_watch_battery
        below: 20
    actions:
      - action: notify.mobile_app_phone
        data:
          message: >-
            Mum's watch battery is at
            {{ states('sensor.mums_watch_battery') }}%.
```

## Development

```bash
python3 -m venv .venv
./.venv/bin/pip install aiohttp pytest ruff
./.venv/bin/python -m pytest tests/ -q
./.venv/bin/ruff check custom_components/ tests/
```

The tests cover the response parsing — the part most likely to need adjusting
for your dashboard — and run without Home Assistant installed.

## Status

The integration structure, entity model, failure counting and parsing are
complete and tested. The `ENDPOINTS` paths are placeholders pending a HAR
capture from a real CareMate session.
