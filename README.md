# Audar CareMate for Home Assistant

A cloud-polling Home Assistant integration for the **Audar CareMate / AUDAR E2
health watch**, reporting:

- **Battery level** of each watch
- **Whether the watch is being worn**
- **A failed-update counter** you can hang a notification automation off

## How it works

Audar publish no developer API. The E2 has no Bluetooth and no local
interface — it uploads over its own embedded SIM to Audar's servers, and the
CareMate dashboard is the only way to read the data back.

So this integration speaks the same protocol the dashboard's own web app does.
The endpoints were recovered from the dashboard's JavaScript bundle, and there
is nothing left for you to fill in.

A few things worth knowing, because they are unusual:

- **The API host is not the dashboard host.** The web app is served from
  `caremate.audarhealth.com` but calls `https://www.audartechnology.cn`
  (the Global/AWS region, which UK and EU accounts use) or
  `https://www.audarhealthcare.cn` (China). You pick the region at setup.
- **Every call is a form-encoded POST**, authenticated with a bare `Token`
  header — not `Authorization: Bearer`.
- **The server answers HTTP 200 for everything, including failures.** The real
  outcome is the `status` field of the JSON body: `"1"` success, `"403"`
  expired token, `"-1"` no rows. The client checks the body, not the status
  code, and re-authenticates by itself on a `403`.

| Endpoint | Used for |
|---|---|
| `/caremate/login/loginAct` | Token |
| `/caremate/user/getUserImeiinfo` | Watch list, wearer names, battery |
| `/caremate/Healthdata/getWatchBattery` | Battery and power state |
| `/caremate/Healthdata/getHeartrate` | Measurements carrying `is_wear` |

Since this is an undocumented private API, Audar could change it without
notice. That is exactly what the failure counter below is for.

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
| `sensor.<watch>_last_measurement` | Timestamp | Newest **captured** reading — ignores rows the watch sends while on charge |
| `binary_sensor.<watch>_not_reporting` | Problem | Watch has stopped contacting Audar at all |

A second device, **CareMate account**, carries the update health:

| Entity | Type | Notes |
|---|---|---|
| `binary_sensor.caremate_account_update_problem` | Problem | **Use this to notify.** On after N consecutive failures |
| `sensor.caremate_account_consecutive_failed_updates` | Count | Resets on the next success |
| `sensor.caremate_account_failed_updates` | Count | Running total since Home Assistant started |
| `sensor.caremate_account_last_successful_update` | Timestamp | |
| `sensor.caremate_account_last_error` | Text | The reason, for quoting in a message |
| `button.caremate_account_update_now` | Button | **Poll immediately** — for testing, or an on-demand check |
| `button.caremate_account_reset_failure_counters` | Button | Acknowledge and re-poll |

### These stay available when things break

The account entities deliberately **do not** go unavailable when the dashboard
is unreachable — that is exactly when you need them. A failure counter that
vanishes during an outage cannot trigger anything.

For the same reason, if Home Assistant restarts while the dashboard is down,
the integration still sets itself up using the watch list cached from the last
successful poll, so the alert can still fire.

### How "worn" is decided

Every measurement the watch uploads carries an `is_wear` flag, and the
integration reads it from the most recent reading. The dashboard itself plots
readings with `is_wear == "0"` on a separate "not worn" series, so that value —
and only that value — means the watch was off the wrist. The entity's `source`
attribute reads `reported_by_dashboard` in this case.

If a watch has uploaded nothing carrying the flag, wear falls back to **upload
recency**: the watch only measures while it is on a wrist, so a watch that has
uploaded within the wear timeout is treated as worn. The `source` attribute
then reads `inferred_from_last_upload`. The default of 90 minutes allows three
half-hourly measurements to be missed; tune it in the integration's options if
the watch's measurement interval is set differently.

## Polling

Default every **30 minutes**, adjustable from **30 minutes to 6 hours** in the
integration's options (**Settings → Devices & services → Audar CareMate →
Configure**). Changes take effect immediately — the entry is not reloaded, so
the failure counters survive a change of interval.

Thirty minutes is the floor because that matches the watch's fastest
measurement interval: polling faster can only re-read a reading you already
have, while risking the vendor rate-limiting you. Six hours is the ceiling
because beyond that a flat battery could go unnoticed for most of a day.

### The watch's own schedule drives the cadence

The integration reads `/caremate/Deviceconfig/getWatchConfig`, which exposes
the watch's `measurement_interval` (per metric, in minutes) and
`health_upload_interval`. It uses the slowest of those, because polling faster
than the slowest contributor only re-reads values already held.

The configured option then acts as a floor, not a target: the cadence is the
**slower** of the two. The option is the user saying "no more often than
this"; the watch's schedule is the data saying "nothing new before this". So
on a watch set to 60-minute measurement, a 30-minute setting still polls
hourly — there is simply nothing to gain from the extra request.

`sensor.caremate_account_last_successful_update` exposes both as
`configured_interval_minutes` and `watch_reported_interval_minutes`.

### Polls are phase-aligned to the readings

The cadence above sets the spacing; the integration chooses the *phase*. After
each poll it works out when the next reading is due — last contact plus one
cadence plus a short upload lag — and schedules itself to land just after it.

A free-running timer drifts anywhere within the measurement cycle, so a
reading can sit unseen for nearly a whole interval. Aligning costs exactly the
same number of requests and cuts that latency to the upload lag. If the watch
goes quiet the schedule steps forward in whole cadences, and never waits more
than two, so the failure and staleness sensors keep being fed.

`next_poll_at` and `poll_aligned_to_readings` are exposed on the same sensor
so you can see what it has chosen.

Press **Update now** on the CareMate account device to poll immediately
without changing the interval.

### Captured readings vs contact

A watch sitting on its charger keeps uploading rows marked `is_wear: "0"`.
Those prove it is still communicating but contain no measurement, and the
CareMate dashboard does not plot them — which is why a charging watch looks
like "no data since 4pm" there. The integration keeps the two ideas apart:

- `sensor.<watch>_last_measurement` tracks the newest **captured** reading, so
  it agrees with the dashboard.
- `binary_sensor.<watch>_not_reporting` tracks the newest contact **of any
  kind**, so putting the watch on charge does not raise a false alarm.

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

Complete and ready to install. The endpoints are the dashboard's real ones,
and the response parsing is covered by tests. Not yet verified against a live
account — the first setup will confirm the login payload and response shapes.
