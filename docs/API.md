# Energy Device API reference

Durable, semantically-annotated reference for the Volvo Energy Device API
endpoints this integration calls. The raw contract lives in
[`energy-device-api-specification.json`](./energy-device-api-specification.json)
(OpenAPI 3.0, checked in from the developer portal) — verify against it
before changing any endpoint call. This file adds what the spec doesn't say:
actual field units, known quirks, and how each field maps to our code
(`custom_components/volvo_wallbox/api.py`, `coordinator.py`, `sensor.py`).

All endpoints require both an `authorization: Bearer <token>` header (Volvo
ID OAuth2/PKCE) and a `vcc-api-key` header. Base URL:
`https://api.volvocars.com/energy-device/v1`.

## `GET /wallbox/{id}`

Wallbox identity probe, **not** a charging-state endpoint (confirmed live
2026-07-18 — an earlier assumption that this returned state was wrong).

| Field | Type | Notes |
|---|---|---|
| `value` | string | Opaque identity string, format `WBVA1ABCD-WB24.01.2500001234`-style. We only use it for config-flow validation (`async_get_wallbox_state`); nothing is stored as a sensor. |

## `GET /wallbox/{id}/chargingsessions?start&end&idToken`

Returns a JSON array of sessions in the window. Polled by the coordinator
every `scan_interval` (default 60s) for the window `[start of current local
year, now]` — this is the only endpoint polled on a schedule; everything
else is on-demand.

| Field | Type | Notes |
|---|---|---|
| `wallboxId` | string | Echo of the wallbox ID. |
| `transactionId` | string | Unique session ID. Maps to `ChargingSession.transaction_id`. |
| `idToken` | string | RFID token that authorized the session. Maps to `id_token`. |
| `start` | datetime | Session start, ISO 8601. |
| `end` | datetime, nullable | `null` while the session is still open — this is how `find_current_session` derives `charging`/`idle` state. There is no separate state field to poll. |
| `chargedEnergy` | double | **In Wh, not kWh** — confirmed 2026-07-30 after a live sensor read 279,776.00 kWh instead of 279.776. `ChargingSession.from_json` divides by 1000 on parse; every downstream consumer (coordinator derivations, sensors, the `get_charging_sessions` service response) already receives the corrected kWh value. Do not re-apply the conversion elsewhere. |
| `connectorId` | int, nullable | Which physical connector was used. |

Derived values (`coordinator.py`): `find_current_session` (open session),
`find_last_completed_session` (latest `end`), `energy_since(sessions,
cutoff, now)` (sum of `charged_energy` for sessions ending — or, if still
open, as of `now` — at/after cutoff; powers today/month/year totals).

**Attribute by `end`, never by `start`.** `chargedEnergy` is only known once
a session closes (see the identity/state note above — Volvo doesn't push
partial energy for an open session either). A session that starts the
day/month/year before it ends must be attributed to the period it *ends*
in, or its energy silently disappears from every period — confirmed live
2026-08-01: a 3.71 kWh overnight session vanished from `energy_today`
entirely (not counted for either the day it started or the day it ended)
because the original `energy_since` filtered by `start`. Fixed by filtering
on `s.end or now` instead; see `test_energy_since_counts_session_spanning_the_cutoff`
in `tests/test_coordinator.py` for the regression case.

### Sessions can be listed late, and disappear again

Observed on one wallbox in December 2026, polling every 60 s. This began before
v0.2.0 was installed, so it is not caused by that release or by the new login
server. Dates and times are left out on purpose: this repository is public.

| When | What the API listed |
|---|---|
| Before the charge | Seven short 0 kWh sessions were first listed about 12 hours late, and some newer ones disappeared again for a few minutes |
| During the charge | A charge of about 52 kWh took place, confirmed by a separate meter. No open session was listed at any time, so `charging_state` stayed `idle` |
| about 21 hours after it ended | The 52 kWh session appeared |
| about 2 hours later | It was gone |
| about 3.5 hours later | It was back, with the same ID, start, end and energy |
| about 25 minutes later | It was gone, and still missing a day later |

The requests succeeded each time; the session was just not in the answer. A few
polls failed with a 500, which is a separate matter: those make
the entities unavailable for one poll.

Effects without the workaround below: the month and year totals miss the charge.
The monthly sensor is `total_increasing` and dropped by more than 10 %, which
Home Assistant reads as a meter reset, so its long-term statistics rose by
662 kWh for one 52 kWh charge.

Also observed: 69 sessions recorded from July to December 2026 had transaction
IDs that were numbers counting up, each with one unchanging start, end and
energy. The last 0 kWh session overlapped the start of the real charge by about
a minute.

**Not known:** why Volvo does this, whether it affects other wallboxes, and
whether a missing session comes back in the end. Servers with different copies
of the data would explain it, but that is an assumption.

The opt-in `keep_missing_sessions` option works around this
(`session_memory.py`, off by default). Status and removal steps are in
[`ROADMAP.md`](./ROADMAP.md).

### Last session attributes

`sensor.volvo_wallbox_last_session_energy` additionally exposes
`transaction_id`/`start`/`end` as `extra_state_attributes` (added
2026-07-31), so a single state change is a self-contained session record —
built for exporting one InfluxDB point per session (state = energy, fields =
start/end/transaction_id) for Grafana, rather than needing a separate
"all sessions" list entity.

## `POST /wallbox/{id}/start?idToken`

Starts charging, optionally on behalf of a given RFID token. Response body
(`ChargingStateResponse.value`) is fetched but discarded — not surfaced.

## `POST /wallbox/{id}/pause`

Pauses charging. Same response shape, also discarded.

## `POST /wallbox/{id}/setChargingAmpLimit?limit`

Sets max charge current in amps. No response body — **write-only**, which is
why `number.volvo_wallbox_charging_amp_limit` is optimistic
(`RestoreNumber`, no read-back).

## `POST /wallbox/{id}/setDischargingAmpLimit?limit`

Sets max discharge current (V2G/V2H) in amps. Same write-only shape. A
`NOT_SUPPORTED_BY_WALLBOX` error (see below) marks
`number.volvo_wallbox_discharging_amp_limit` unavailable.

## `POST /wallbox/{id}/chargingSchedule`

Applies a transactional charging schedule.

| Body field | Type | Notes |
|---|---|---|
| `start` | datetime | Schedule start. |
| `periods[]` | `WattPeriod \| AmperePeriod` | Discriminated union (`$type`). Each has either `watt` or `ampere` (float) plus `duration` (`hh:mm:ss`-style timespan string). |
| `scheduleId.value` | string, nullable | Optional caller-supplied schedule ID. |

## `POST /wallbox/{id}/readIdToken`

Puts the wallbox into RFID-learn mode. No request/response body.

## `GET /user/idTokens`

Lists RFID tokens registered to the user.

| Field | Type | Notes |
|---|---|---|
| `name` | string | User-friendly label. |
| `token` | string | The RFID token value. |

## `POST /user/idTokens` / `PATCH /user/idTokens`

Add / rename a token. Body `{name, token}` both ways — PATCH renames the
token matching `token`.

## `DELETE /user/idTokens/{id}`

Removes a token by its value (URL-encoded in the path).

## Error shape (409/422 on any endpoint)

| Field | Type | Notes |
|---|---|---|
| `message` | string | Human-readable error. |
| `code` | enum | `UNKNOWN_ERROR`, `WALLBOX_OFFLINE`, `WALLBOX_INCORRECT_STATUS`, `WALLBOX_IN_COOLDOWN`, `NOT_SUPPORTED_BY_WALLBOX`. Mapped to `WallboxOperationError.code`, surfaced as the `operation_failed` translation key. |

401/403 map to `EnergyDeviceAuthError` → `ConfigEntryAuthFailed` (triggers
reauth) when raised from the coordinator. Other non-2xx map to
`EnergyDeviceApiError` → `UpdateFailed`.

## Volvo ID (OAuth)

The client ID decides which server an application belongs to:

| | Legacy (`dc-…`) | New (`vid-dc…`) |
|---|---|---|
| Host | `volvoid.eu.volvocars.com` | `auth.volvocars.com` (Keycloak, realm `volvocars`) |
| Client authentication | in the POST body | HTTP Basic only; `client_id` must not be repeated in the body |
| Access token | — | 300 s |
| Session | — | about 1 h; 90 days with "Remember me" |
| Available until | 31 January 2027 | — |

`offline_access` is listed in the
[discovery document](https://auth.volvocars.com/realms/volvocars/.well-known/openid-configuration)
but rejected with `invalid_scope`. Behaviour of the new server is as reported in
home-assistant/core#190643, not measured here.

Token refresh errors: 4xx means reauth, except 429 and a 403 lasting less than
10 minutes, because Volvo ID can briefly reject a valid refresh token
(home-assistant/core#196604).

## Other facts

- No list-wallboxes endpoint — the wallbox ID is user-supplied and validated
  via `GET /wallbox/{id}` during config flow.
- Rate limit: 10,000 requests/day per application; default 60s polling of
  the sessions endpoint alone is ≈ 2,900/day.
- Transient errors make entities unavailable for one poll cycle (~1 min) and
  recover on the next — expected `DataUpdateCoordinator` behavior, not a bug.
