# Roadmap

Open items carried over from the v0.1 development cycle (2026-07-12/14),
ordered roughly by value. Items marked *(review)* came out of the final
whole-branch code review; the full review history lived in the (git-ignored)
`.superpowers/` scratch dir, so this file is the durable record.

## Near-term

- **LICENSE file** — repo has none; blocks HACS default-store submission and
  any future library extraction. Owner to pick (MIT suggested).
- **CI workflows** — `.github/workflows/`: `hacs/action` validation
  (category: integration) + hassfest. Both required for HACS default store.
- **HACS default store submission** — after the two items above: PR adding
  the repo to the `integration` file at github.com/hacs/default (alphabetical
  order, submitted from the owner's account). Expect a months-long review
  queue; no effort while waiting.
- **Reconfigure flow** *(review)* — the design spec promised
  `async_step_reconfigure`; the plan dropped it silently. Decision: allow
  changing the **API key only** — the wallbox ID is the entry's `unique_id`
  and stays locked, mirroring core volvo's VIN lock (recreate the entry to
  change it). Mirror the core `volvo` implementation.
- **Ruff config** *(review)* — add ruff + run once; several multi-line
  ternary lambdas in `sensor.py` would be reformatted.

## Workaround to remove: sessions disappearing from the API

**Status (2026-12-28):** released in v0.3.0, off by default. Running on the owner's
installation, where a missing session is kept and counted once; not yet seen
through a new charge. Evidence is in
[`API.md`](./API.md), "Sessions can be listed late, and disappear again".

With the `keep_missing_sessions` option on, completed sessions of the current
year are remembered in `.storage/volvo_wallbox.<entry_id>` and still count when
the API stops listing them. Design rules, each covered by a test:

- **Off by default. Off means v0.2.0 behaviour**: nothing is remembered, stored
  or shown, and turning it off deletes what was remembered.
- **The current API answer always wins.** A remembered session is only added if
  its ID is not listed and no listed session with energy overlaps it. This
  covers re-issued IDs, merged and split sessions.
- **Brief overlaps are ignored**: under 5 minutes and less than half of either
  session. Otherwise a tiny neighbouring session would erase a real charge.
- **A completed session replaces a remembered one for good; an open one only
  hides it while listed**, so a session stuck open cannot erase later charges.
- **0 kWh sessions do not count as an overlap** and are not remembered. Volvo
  listed one overlapping the real charge by a minute; without this rule it
  would make us drop the very session that is missing.
- Only completed sessions are remembered, so a vanished open session cannot
  leave the state at `charging`.
- Storage problems are logged and never stop the integration.

Known limits:

- A session Volvo deletes on purpose looks the same as one it drops by mistake,
  and stays counted until the end of the year. Turning the option off and on
  forgets everything, but if that lowers a total by more than 10 %, Home
  Assistant takes it for a meter reset and inflates the statistics.
  An expiry was rejected: it is unknown whether a missing
  session ever comes back, and expiring it would make the totals drop later.
- A session missing since before the option was turned on is only learned if
  Volvo lists it again.
- If a completed session with energy overlaps a missing one by 5 minutes or more,
  the missing one is dropped for good: too low, as without the option.
- Sessions really overlapping for less than 5 minutes are both counted.
- It does not fix `charging_state` staying `idle` or sessions arriving late, and
  it does not repair statistics already recorded.

**Has Volvo fixed it?** The `missing_sessions_kept` attribute of
`sensor.volvo_wallbox_energy_this_year` is the number of remembered sessions
missing from the current answer. If it stays at 0 over several weeks with
regular charging, sessions no longer disappear. A value stuck above 0 can also be
a session Volvo deleted: wait for the new year, when the memory is cleared, and
watch again. Do not turn the option off to test this; it can inflate the
statistics (see above).

**To remove it:**

1. Delete `session_memory.py` and `tests/test_session_memory.py`.
2. `const.py`: `CONF_KEEP_MISSING_SESSIONS`.
3. `config_flow.py`: the option's field, suggested value, `BooleanSelector`.
4. `coordinator.py`: `_session_memory`, `_async_setup`, the block in
   `_async_update_data`, and `WallboxData.missing_sessions_kept`.
5. `sensor.py`: `extra_attributes_fn` of `energy_this_year`.
6. `strings.json` and `translations/en.json`: the option's label and
   `data_description`.
7. `__init__.py`: keep `async_remove_entry` for a release and also delete the
   store during setup, so that no file is left behind; then remove both.
8. Docs: this section, the README option, the pointer in `CLAUDE.md`. Keep the
   observations in `API.md`, marked as fixed.

## When real-world data arrives

- ~~Charging-state enum~~ — resolved 2026-07-18: live data showed
  `GET /wallbox/{id}` returns the wallbox identity, not a state; the sensor
  is now a derived ENUM (`charging`/`idle` from open-session presence).
- ~~`chargedEnergy` unit bug~~ — resolved 2026-07-30: live data showed a
  totals sensor reading 279,776.00 kWh instead of 279.776; the API returns
  Wh, not kWh as the earlier "confirmed plausible" note assumed.
  `ChargingSession.from_json` now divides by 1000 (all downstream sensors
  and the `get_charging_sessions` service response consume the corrected
  value with no further change). Every user upgrading past this fix will
  see all energy sensors and Energy-dashboard history drop by 1000x — worth
  a callout in the next release notes.
- ~~Overnight sessions dropped from daily/monthly/yearly totals~~ — resolved
  2026-08-01: a user's `energy_today` sat flat at 0.00 kWh across two full
  days despite a real 3.71 kWh session; `energy_since` filtered by session
  `start`, so a session starting the day before it closed fell out of both
  days' cutoffs (started before today's, but the "yesterday" total had
  already moved on by the time the session closed). Now filters by `end`
  (or `now` for still-open sessions) instead — see `docs/API.md`.
- **OAuth grant duration** — on the legacy Volvo ID server the owner had to
  reauthenticate about once a week; the cause was never established. On the new
  server, "Remember me" gives a 90-day session instead of about one hour (see
  `docs/API.md`). Check whether weekly prompts stop after migrating.
  Verified 2026-12-28 on the owner's installation: the entry uses a new
  application and `auth.volvocars.com`, and the 300 s access token renews
  itself (last checked 69 minutes after signing in). Still open: the 90 days
  and the weekly prompts.
- **Remove legacy Volvo ID support** — after 31 January 2027, drop
  `LEGACY_VOLVOID_SERVER`, `is_legacy_client`, `repairs.py` and the
  `volvoid_migration` issue.
- **Charging power sensor?** — with per-poll session energy deltas, an
  approximate power (kW) sensor could be derived; evaluate usefulness after
  observing how often `chargedEnergy` updates during an active session.

## Hardening (deferred minors from review)

- Redact the wallbox ID/serial in diagnostics output.
- Include the wallbox ID in the device name (multi-wallbox households get
  identically-named devices today).
- Test coverage: number restore path (`async_get_last_number_data`),
  remaining `WallboxOperationErrorCodes` values.
- `services.yaml` `periods` uses a plain `object:` selector (no UI shape
  validation) — revisit if HA grows a structured list selector.

## Long-term: upstreaming to Home Assistant core

Prerequisites, in order:

1. Extract `api.py` into a published PyPI library (OSI license, tagged
   releases, public CI) — or contribute Energy Device API support to
   `volvocarsapi` (github.com/thomasddn/volvo-cars-api, same author as the
   core `volvo` integration).
2. Settle the domain question with @thomasddn / an architecture discussion:
   a new `volvo_wallbox` domain vs. extending core `volvo` (the wallbox
   shares the same Volvo ID cloud — precedent favors one domain per cloud,
   cf. `tesla_fleet`).
3. Bronze quality-scale audit; notably the `scan_interval` option must be
   removed (core forbids user-configurable polling) and `version` dropped
   from the manifest.
4. Port tests to core conventions; docs PR to home-assistant.io; PR to
   home-assistant/core following its PR template strictly.
