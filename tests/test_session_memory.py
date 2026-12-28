"""Tests for the opt-in memory of sessions the Volvo API stops listing."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.volvo_wallbox.api import ChargingSession
from custom_components.volvo_wallbox.const import (
    CONF_KEEP_MISSING_SESSIONS,
    DOMAIN,
)
from custom_components.volvo_wallbox.diagnostics import (
    async_get_config_entry_diagnostics,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant

WALLBOX_ID = "WB123"
YEAR_SENSOR = "sensor.volvo_wallbox_energy_this_year"


def _session(
    transaction_id: str, start: str, end: str | None, energy: float
) -> ChargingSession:
    return ChargingSession(
        wallbox_id=WALLBOX_ID,
        transaction_id=transaction_id,
        id_token="rfid-1",
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end) if end else None,
        charged_energy=energy,
        connector_id=1,
    )


# Shape of what Volvo listed in December 2026, with made-up IDs and times: earlier
# charges, a short 0 kWh session, and the real charge, which starts a minute
# before the 0 kWh session ends.
EARLIER = _session("1", "2026-11-06T20:00:00+00:00", "2026-11-07T08:00:00+00:00", 39.9)
ZERO = _session("2", "2026-11-10T19:56:00+00:00", "2026-11-10T20:01:00+00:00", 0.0)
CHARGE = _session("3", "2026-11-10T20:00:00+00:00", "2026-11-11T06:00:00+00:00", 52.0)
OPEN = replace(CHARGE, end=None, charged_energy=0.0)

BEFORE = [EARLIER, ZERO]
COMPLETE = [EARLIER, ZERO, CHARGE]


@pytest.fixture(autouse=True)
def frozen_time(freezer: FrozenDateTimeFactory) -> None:
    """Freeze the time to shortly after the made-up sessions."""
    freezer.move_to("2026-11-12 12:00:00+00:00")


async def _setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    api: AsyncMock,
    sessions: list[ChargingSession],
    *,
    keep: bool = True,
) -> None:
    """Set the integration up with the option and a first API answer."""
    hass.config_entries.async_update_entry(
        entry, options={CONF_KEEP_MISSING_SESSIONS: keep}
    )
    api.async_get_charging_sessions.return_value = sessions
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def _poll(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    api: AsyncMock,
    sessions: list[ChargingSession],
) -> None:
    """Poll once with the given API answer."""
    api.async_get_charging_sessions.return_value = sessions
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success


def _storage_key(entry: MockConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}"


def _entity_states(hass: HomeAssistant) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return all states, without the attribute the option adds."""
    return {
        state.entity_id: (
            state.state,
            {
                key: value
                for key, value in state.attributes.items()
                if key != "missing_sessions_kept"
            },
        )
        for state in hass.states.async_all()
    }


async def test_observed_sequence(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_api: AsyncMock
) -> None:
    """The charge stays counted through the sequence seen in December 2026."""
    await _setup(hass, mock_config_entry, mock_api, BEFORE)
    coordinator = mock_config_entry.runtime_data
    results = []
    for sessions in (COMPLETE, BEFORE, COMPLETE, BEFORE, BEFORE):
        await _poll(hass, mock_config_entry, mock_api, sessions)
        data = coordinator.data
        results.append(
            (
                data.energy_this_month,
                data.energy_this_year,
                data.last_session.charged_energy,
                data.state,
                data.missing_sessions_kept,
            )
        )

    assert results == [
        (91.9, 91.9, 52.0, "idle", 0),
        (91.9, 91.9, 52.0, "idle", 1),
        (91.9, 91.9, 52.0, "idle", 0),
        (91.9, 91.9, 52.0, "idle", 1),
        (91.9, 91.9, 52.0, "idle", 1),
    ]
    assert hass.states.get(YEAR_SENSOR).attributes["missing_sessions_kept"] == 1


@pytest.mark.parametrize(
    "answers",
    [
        pytest.param([[], [EARLIER], BEFORE, COMPLETE, COMPLETE], id="growing"),
        pytest.param([[EARLIER], [EARLIER, OPEN], [EARLIER, CHARGE]], id="open_closes"),
        pytest.param(
            [COMPLETE, [EARLIER, ZERO, replace(CHARGE, charged_energy=48.0)]],
            id="energy_corrected_down",
        ),
        pytest.param(
            [[EARLIER, OPEN], [EARLIER], [EARLIER]], id="open_session_vanishes"
        ),
        pytest.param([COMPLETE, [EARLIER, ZERO, OPEN]], id="completed_listed_as_open"),
    ],
)
async def test_same_result_as_api_when_nothing_completed_is_missing(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    answers: list[list[ChargingSession]],
) -> None:
    """With complete answers the option changes nothing."""
    results: dict[bool, list[Any]] = {}
    for keep in (False, True):
        await _setup(hass, mock_config_entry, mock_api, [], keep=keep)
        results[keep] = []
        for sessions in answers:
            await _poll(hass, mock_config_entry, mock_api, sessions)
            data = asdict(mock_config_entry.runtime_data.data)
            assert data.pop("missing_sessions_kept") == {True: 0, False: None}[keep]
            results[keep].append((data, _entity_states(hass)))
        await hass.config_entries.async_unload(mock_config_entry.entry_id)

    assert results[True] == results[False]


@pytest.mark.parametrize(
    "replacements",
    [
        pytest.param([replace(CHARGE, transaction_id="4")], id="reissued_id"),
        pytest.param(
            [
                replace(
                    CHARGE,
                    transaction_id="4",
                    start=datetime(2026, 11, 10, 19, 56, tzinfo=UTC),
                    end=datetime(2026, 11, 11, 6, 10, tzinfo=UTC),
                    charged_energy=53.0,
                )
            ],
            id="merged",
        ),
        pytest.param(
            [
                replace(
                    CHARGE,
                    transaction_id="4",
                    end=datetime(2026, 11, 11, 2, 0, tzinfo=UTC),
                    charged_energy=20.0,
                ),
                replace(
                    CHARGE,
                    transaction_id="5",
                    start=datetime(2026, 11, 11, 2, 0, tzinfo=UTC),
                    charged_energy=32.0,
                ),
            ],
            id="split",
        ),
        pytest.param(
            [replace(CHARGE, transaction_id="4", end=None, charged_energy=1.0)],
            id="reissued_open_with_energy",
        ),
    ],
)
async def test_replaced_session_is_not_counted_twice(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    replacements: list[ChargingSession],
) -> None:
    """A listed session covering the same time replaces the remembered one."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(hass, mock_config_entry, mock_api, [*BEFORE, *replacements])

    data = mock_config_entry.runtime_data.data
    assert data.missing_sessions_kept == 0
    assert data.energy_this_year == pytest.approx(
        39.9 + sum(session.charged_energy for session in replacements)
    )


@pytest.mark.parametrize(
    "neighbour",
    [
        pytest.param(
            _session("4", "2026-11-10T19:52:00+00:00", "2026-11-10T20:01:00+00:00", 0.1),
            id="ends_just_after_start",
        ),
        pytest.param(
            _session("4", "2026-11-11T05:59:00+00:00", "2026-11-11T08:00:00+00:00", 9.0),
            id="starts_just_before_end",
        ),
        pytest.param(
            _session("4", "2026-11-11T05:59:00+00:00", None, 0.1),
            id="open_starts_just_before_end",
        ),
    ],
)
async def test_brief_overlap_keeps_session(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    neighbour: ChargingSession,
) -> None:
    """A neighbouring session overlapping by a minute replaces nothing."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(hass, mock_config_entry, mock_api, [*BEFORE, neighbour])

    data = mock_config_entry.runtime_data.data
    assert data.missing_sessions_kept == 1
    assert data.energy_this_year == pytest.approx(91.9 + neighbour.charged_energy)


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param(
            _session("4", "2026-11-10T20:00:00+00:00", "2026-11-10T20:03:00+00:00", 0.2),
            id="short_part_of_the_session",
        ),
        pytest.param(
            _session("4", "2026-11-10T16:00:00+00:00", "2026-11-10T20:06:00+00:00", 9.0),
            id="overlap_over_tolerance",
        ),
    ],
)
async def test_real_overlap_replaces_session_for_good(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    replacement: ChargingSession,
) -> None:
    """A replaced session does not return next to its remembered replacement."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(hass, mock_config_entry, mock_api, [*BEFORE, replacement])
    assert mock_config_entry.runtime_data.data.missing_sessions_kept == 0

    await _poll(hass, mock_config_entry, mock_api, BEFORE)
    data = mock_config_entry.runtime_data.data
    assert data.energy_this_year == pytest.approx(39.9 + replacement.charged_energy)


@pytest.mark.parametrize(
    "open_session",
    [
        pytest.param(
            _session("4", "2026-11-05T10:00:00+00:00", None, 0.5), id="stuck_open"
        ),
        pytest.param(replace(CHARGE, end=None, charged_energy=1.0), id="same_id"),
    ],
)
async def test_open_session_hides_but_does_not_erase(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    open_session: ChargingSession,
) -> None:
    """Sessions covered by an open one count again once it is gone."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(hass, mock_config_entry, mock_api, [*BEFORE, open_session])
    data = mock_config_entry.runtime_data.data
    assert data.missing_sessions_kept == 0
    assert data.energy_this_year == pytest.approx(39.9 + open_session.charged_energy)

    await _poll(hass, mock_config_entry, mock_api, BEFORE)
    data = mock_config_entry.runtime_data.data
    assert data.missing_sessions_kept == 1
    assert data.energy_this_year == 91.9


async def test_corrected_energy_is_remembered(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_api: AsyncMock
) -> None:
    """The latest listed energy is kept, also if it went down."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(
        hass, mock_config_entry, mock_api, [replace(CHARGE, charged_energy=48.0)]
    )
    await _poll(hass, mock_config_entry, mock_api, BEFORE)
    assert mock_config_entry.runtime_data.data.last_session.charged_energy == 48.0

    await _poll(
        hass, mock_config_entry, mock_api, [*BEFORE, replace(CHARGE, charged_energy=0)]
    )
    await _poll(hass, mock_config_entry, mock_api, BEFORE)
    assert mock_config_entry.runtime_data.data.energy_this_year == 39.9


async def test_restart_restores_sessions(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
) -> None:
    """Remembered sessions survive a reload and hold no RFID token."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    assert hass_storage[_storage_key(mock_config_entry)]["data"] == {
        "1": {
            "start": "2026-11-06T20:00:00+00:00",
            "end": "2026-11-07T08:00:00+00:00",
            "charged_energy": 39.9,
        },
        "3": {
            "start": "2026-11-10T20:00:00+00:00",
            "end": "2026-11-11T06:00:00+00:00",
            "charged_energy": 52.0,
        },
    }

    mock_api.async_get_charging_sessions.return_value = BEFORE
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    data = mock_config_entry.runtime_data.data
    assert data.energy_this_year == 91.9
    assert data.last_session.end == CHARGE.end
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    assert "rfid-1" not in str(diagnostics)


async def test_saves_only_changes(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_api: AsyncMock
) -> None:
    """Polls that teach nothing new do not write to disk."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    with patch(
        "custom_components.volvo_wallbox.session_memory.Store.async_save"
    ) as mock_save:
        await _poll(hass, mock_config_entry, mock_api, COMPLETE)
        await _poll(hass, mock_config_entry, mock_api, BEFORE)
        await _poll(hass, mock_config_entry, mock_api, COMPLETE)
        assert mock_save.call_count == 0
        await _poll(
            hass, mock_config_entry, mock_api, [replace(CHARGE, charged_energy=50.0)]
        )
        assert mock_save.call_count == 1


async def test_new_year_forgets_old_sessions(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
) -> None:
    """Sessions of the previous local year are dropped (tests run in US/Pacific)."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)

    freezer.move_to("2027-01-01 07:59:00+00:00")
    await _poll(hass, mock_config_entry, mock_api, [])
    assert mock_config_entry.runtime_data.data.energy_this_year == 91.9

    freezer.move_to("2027-01-01 08:01:00+00:00")
    await _poll(hass, mock_config_entry, mock_api, [])
    assert mock_config_entry.runtime_data.data.energy_this_year == 0
    assert hass_storage[_storage_key(mock_config_entry)]["data"] == {}


async def test_turning_off_returns_to_api_values(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
) -> None:
    """Turning the option off uses the API only and forgets the sessions."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    await _poll(hass, mock_config_entry, mock_api, BEFORE)
    assert mock_config_entry.runtime_data.data.energy_this_year == 91.9

    for keep in (False, True):
        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_SCAN_INTERVAL: 60, CONF_KEEP_MISSING_SESSIONS: keep},
        )
        await hass.async_block_till_done()
        assert mock_config_entry.runtime_data.data.energy_this_year == 39.9
        assert (_storage_key(mock_config_entry) in hass_storage) is keep


async def test_off_by_default(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
) -> None:
    """Without the option nothing is remembered, stored or exposed."""
    mock_api.async_get_charging_sessions.return_value = COMPLETE
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    await _poll(hass, mock_config_entry, mock_api, BEFORE)

    assert mock_config_entry.runtime_data.data.energy_this_year == 39.9
    assert "missing_sessions_kept" not in hass.states.get(YEAR_SENSOR).attributes
    assert _storage_key(mock_config_entry) not in hass_storage


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param({"version": 1, "data": {"3": {}}}, id="missing_fields"),
        pytest.param({"version": 1, "data": ["3"]}, id="wrong_type"),
        pytest.param(
            {
                "version": 1,
                "data": {
                    "3": {
                        "start": "2026-11-10T20:00:00",
                        "end": "2026-11-11T06:00:00",
                        "charged_energy": 52.0,
                    }
                },
            },
            id="no_time_zone",
        ),
        pytest.param({"version": 99, "data": {}}, id="newer_version"),
    ],
)
async def test_unreadable_store_falls_back_to_api(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    stored: dict[str, Any],
) -> None:
    """An unreadable store logs once and never stops the integration."""
    key = _storage_key(mock_config_entry)
    hass_storage[key] = {"minor_version": 1, "key": key, **stored}

    await _setup(hass, mock_config_entry, mock_api, BEFORE)
    await _poll(hass, mock_config_entry, mock_api, BEFORE)

    assert mock_config_entry.runtime_data.data.energy_this_year == 39.9
    assert caplog.text.count("Could not read the remembered charging sessions") == 1


@pytest.mark.parametrize(
    ("method", "keep"),
    [
        pytest.param("async_load", True, id="load"),
        pytest.param("async_save", True, id="save"),
        pytest.param("async_remove", False, id="remove"),
    ],
)
async def test_disk_error_does_not_stop_the_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
    method: str,
    keep: bool,
) -> None:
    """Disk errors leave the integration working."""
    store = AsyncMock()
    store.async_load.return_value = None
    getattr(store, method).side_effect = OSError("disk")
    with patch(
        "custom_components.volvo_wallbox.session_memory._async_get_store",
        return_value=store,
    ):
        await _setup(hass, mock_config_entry, mock_api, COMPLETE, keep=keep)
        await _poll(hass, mock_config_entry, mock_api, COMPLETE)

    assert getattr(store, method).called
    assert mock_config_entry.runtime_data.data.energy_this_year == 91.9


async def test_remove_entry_deletes_store(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    mock_api: AsyncMock,
) -> None:
    """Removing the entry deletes its remembered sessions."""
    await _setup(hass, mock_config_entry, mock_api, COMPLETE)
    assert _storage_key(mock_config_entry) in hass_storage

    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert _storage_key(mock_config_entry) not in hass_storage
