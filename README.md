# Volvo Wallbox for Home Assistant

Custom integration for Volvo-branded wallboxes using the official
[Volvo Energy Device API](https://developer.volvocars.com/apis/energy-device-api/v1/overview/).

## Features

- Consumption sensors: current session, today, this month, this year,
  last session (Energy-dashboard compatible)
- Charging state sensor
- Start / pause charging buttons
- Charging and discharging (V2G/V2H) amp limit controls
- Services: charging schedules, session queries, RFID ID token management

## What gets added to Home Assistant

One **device** per configured wallbox (named *Volvo Wallbox*, serial = wallbox
ID) with the following entities and services.

### Sensors

| Entity | Description |
|---|---|
| `sensor.volvo_wallbox_charging_state` | `charging` / `idle`, derived from whether a charging session is open |
| `sensor.volvo_wallbox_current_session_energy` | Energy of the ongoing charging session (kWh); `0.0` when idle |
| `sensor.volvo_wallbox_energy_today` | Energy charged today (kWh, local-day boundary) — usable in the Energy dashboard |
| `sensor.volvo_wallbox_energy_this_month` | Energy charged this month (kWh) — usable in the Energy dashboard |
| `sensor.volvo_wallbox_energy_this_year` | Energy charged this year (kWh) — usable in the Energy dashboard |
| `sensor.volvo_wallbox_last_session_energy` | Energy of the last completed session (kWh); carries `transaction_id`, `start`, and `end` as attributes so one state change fully describes the session — handy for exporting a per-session point to InfluxDB/Grafana |
| `sensor.volvo_wallbox_last_session_start` | Start of the last completed session (timestamp, diagnostic) |
| `sensor.volvo_wallbox_last_session_end` | End of the last completed session (timestamp, diagnostic) |

### Buttons

| Entity | Description |
|---|---|
| `button.volvo_wallbox_start_charging` | Start charging |
| `button.volvo_wallbox_pause_charging` | Pause charging |

### Numbers

| Entity | Description |
|---|---|
| `number.volvo_wallbox_charging_amp_limit` | Charging current limit, 6–32 A (write-only on the API, so the value is optimistic and restored across restarts) |
| `number.volvo_wallbox_discharging_amp_limit` | Discharging (V2G/V2H) current limit, 0–32 A; becomes unavailable if the wallbox reports it unsupported |

### Services (actions)

| Service | Description |
|---|---|
| `volvo_wallbox.start_charging` | Start charging, optionally on behalf of an RFID ID token |
| `volvo_wallbox.apply_charging_schedule` | Apply a transactional charging schedule (watt- or ampere-based periods) |
| `volvo_wallbox.get_charging_sessions` | Return charging sessions in a time range as response data |
| `volvo_wallbox.read_id_token` | Put the wallbox in RFID-learn mode to read a new token |
| `volvo_wallbox.add_id_token` | Register a new RFID ID token on your account |
| `volvo_wallbox.update_id_token` | Rename an existing RFID ID token |
| `volvo_wallbox.delete_id_token` | Remove an RFID ID token from your account |

### Other capabilities

- **Config flow** with Volvo ID OAuth2 login (PKCE), live validation of the
  VCC API key and wallbox ID, and re-authentication when the token expires
- **Options flow**: polling interval (30–600 s, default 60), and keeping
  sessions that Volvo stops listing (off by default, see
  [Missing charging sessions](#missing-charging-sessions))
- **Diagnostics** download with tokens, API key, and RFID tokens redacted

## Prerequisites

1. A [Volvo developers account](https://developer.volvocars.com/) with an API
   application (gives you the **VCC API key** and OAuth **client ID/secret**).
   The application must include the Energy Device API scopes.
2. **Before first use:** verify the scope list in
   `custom_components/volvo_wallbox/const.py` (`SCOPES`) matches the scopes
   shown on the Energy Device API overview page in the developer portal.
3. Your wallbox ID (try the serial number from the Volvo Cars app or the
   unit's label — the config flow validates it and lets you retry). It looks
   like `WBVA1ABCD-WB24.01.2500001234` (a product code, `-WB`, then a
   dot-separated serial).

> **Publish** your application in the developer portal and add
> `https://my.home-assistant.io/redirect/oauth` as a redirect URI. New
> applications have a client ID starting with `vid-dc`. If yours starts with
> `dc-`, see [Migrating to the new Volvo ID](#migrating-to-the-new-volvo-id).

## Installation

Copy `custom_components/volvo_wallbox` into your Home Assistant `config/custom_components/`
directory (or add this repository to HACS as a custom repository) and restart
Home Assistant.

## Configuration

1. Settings → Devices & services → Add integration → **Volvo Wallbox**.
2. Enter your OAuth client ID/secret when asked for application credentials.
3. Log in with your Volvo ID, and select **Remember me** on the sign-in page
   (see [Staying signed in](#staying-signed-in)).
4. Enter your VCC API key.
5. Enter your wallbox ID.

## Migrating to the new Volvo ID

Volvo is replacing its sign-in system
([announcement](https://developer.volvocars.com/news/volvoid-migration/)).
Applications with a client ID starting with `dc-` stop working after
**31 January 2027**, and you need to create a new one. Until you do, the
integration keeps working and shows a repair issue.

1. In the [Volvo developer portal](https://developer.volvocars.com/account/#your-api-applications),
   create a new application with the Energy Device API scopes and the redirect
   URI `https://my.home-assistant.io/redirect/oauth`, and publish it.
2. In Home Assistant, go to **Settings → Devices & services → ⋮ →
   Application credentials** and add the new client ID and secret. Keep the
   old entry for now: Home Assistant refuses to delete credentials in use.
3. Open the repair issue under **Settings → Repairs** and submit it, then
   finish the re-authentication on the **Devices & services** page. Choose the
   new credentials and select **Remember me** when you sign in.
4. Enter the VCC API key of the new application.
5. Delete the old credentials in Home Assistant and the old application in the
   portal.

Your wallbox ID, device, entities, and history are preserved.

The same steps apply whenever you replace the application's credentials. If
there is no repair issue, start from **Reauthenticate** on the integration.

## Staying signed in

Select **Remember me** on Volvo's sign-in page. Users of the core Volvo
integration measured a session of about one hour without it, and 90 days with
it ([details](https://github.com/home-assistant/core/issues/190643)). When the
session ends, Home Assistant asks you to reauthenticate.

## Missing charging sessions

Volvo's data sometimes leaves out a finished charging session it listed before,
which makes the monthly and yearly energy drop. If you see this, open the
integration's **options** and turn on **Keep counting charging sessions that
Volvo stops listing**. It is off by default.

- Finished sessions of the current year are remembered on your Home Assistant.
  Volvo's current data always comes first: a remembered session only counts
  while Volvo lists neither it nor another session with energy at that time.
  Overlaps of less than about 5 minutes are ignored.
- The `missing_sessions_kept` attribute of
  `sensor.volvo_wallbox_energy_this_year` shows how many sessions are currently
  kept this way. `0` means nothing is missing.
- A session that went missing before you turned the option on is only counted if
  Volvo lists it again.
- If Volvo removes a session on purpose, it stays counted until the end of the
  year. Turning the option off and on again forgets all remembered sessions, but
  read the warning below first.
- It cannot correct sessions that Volvo lists late, a charging state that stays
  `idle`, or statistics already recorded.

> **Before turning the option off**, check that `missing_sessions_kept` is `0`.
> Otherwise the totals drop to Volvo's data. If one drops by more than 10 %, Home
> Assistant takes it for a meter reset and adds the whole remaining total to its
> long-term statistics again. If it is not `0`, wait until just after New Year,
> when the remembered sessions are cleared anyway.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest tests -v
```
