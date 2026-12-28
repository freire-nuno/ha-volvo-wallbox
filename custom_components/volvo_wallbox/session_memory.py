"""Opt-in workaround for charging sessions the Volvo API stops listing.

Remove this module once Volvo has fixed its API; docs/ROADMAP.md lists every
place that belongs to it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import ChargingSession
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
# Neighbouring sessions can overlap by about a minute.
_OVERLAP_TOLERANCE = timedelta(minutes=5)


def _async_get_store(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, dict[str, Any]]]:
    """Return the store of a config entry."""
    return Store(
        hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}", private=True, atomic_writes=True
    )


async def async_forget_sessions(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the remembered sessions of a config entry."""
    try:
        await _async_get_store(hass, entry_id).async_remove()
    except OSError as err:
        _LOGGER.warning("Could not delete the remembered charging sessions: %s", err)


def _overlaps(
    remembered: ChargingSession, listed: ChargingSession, now: datetime
) -> bool:
    """Return if a listed session may hold the energy of a remembered one.

    Sessions without energy are ignored: they cannot cause double counting, and
    Volvo lists 0 kWh sessions that overlap the real charge following them. A
    brief overlap is ignored too, unless it is at least half of either session.
    """
    overlap = min(remembered.end, listed.end or now) - max(
        remembered.start, listed.start
    )
    if listed.charged_energy == 0 or overlap <= timedelta(0):
        return False

    shortest = remembered.end - remembered.start
    if listed.end is not None:
        shortest = min(shortest, listed.end - listed.start)
    return overlap >= _OVERLAP_TOLERANCE or overlap >= shortest / 2


class SessionMemory:
    """Remember completed sessions so they still count when no longer listed."""

    def __init__(self, hass: HomeAssistant, entry_id: str, wallbox_id: str) -> None:
        """Initialize the memory."""
        self._store = _async_get_store(hass, entry_id)
        self._wallbox_id = wallbox_id
        self._sessions: dict[str, ChargingSession] = {}

    async def async_load(self) -> None:
        """Load the remembered sessions; start empty if they are unreadable."""
        try:
            stored = await self._store.async_load() or {}
            self._sessions = {
                transaction_id: self._restore(transaction_id, item)
                for transaction_id, item in stored.items()
            }
        except (
            AttributeError,
            HomeAssistantError,
            KeyError,
            NotImplementedError,
            OSError,
            TypeError,
            ValueError,
        ) as err:
            _LOGGER.warning(
                "Could not read the remembered charging sessions, starting again "
                "from what the Volvo API lists: %r",
                err,
            )

    async def async_update(
        self, listed: list[ChargingSession], year_start: datetime, now: datetime
    ) -> list[ChargingSession]:
        """Learn from an API answer and return the sessions missing from it.

        The current answer always wins: a remembered session is only returned if
        its ID is not listed and no listed session covers the same time. A
        completed session replaces it for good, an open one only while listed.
        """
        kept = []
        missing = []
        for session in self._sessions.values():
            covering = [
                other
                for other in listed
                if other.transaction_id == session.transaction_id
                or _overlaps(session, other, now)
            ]
            if any(other.end is not None for other in covering):
                continue
            kept.append(session)
            if not covering and session.end >= year_start:
                missing.append(session)

        sessions = {
            session.transaction_id: replace(session, id_token="", connector_id=None)
            for session in (*listed, *kept)
            if session.end is not None
            and session.end >= year_start
            and session.charged_energy != 0
        }
        if sessions != self._sessions:
            self._sessions = sessions
            await self._async_save()
        return missing

    async def _async_save(self) -> None:
        """Save the remembered sessions, without RFID tokens."""
        try:
            await self._store.async_save(
                {
                    transaction_id: {
                        "start": session.start.isoformat(),
                        "end": session.end.isoformat(),
                        "charged_energy": session.charged_energy,
                    }
                    for transaction_id, session in self._sessions.items()
                }
            )
        except (HomeAssistantError, OSError) as err:
            _LOGGER.warning("Could not save the remembered charging sessions: %s", err)

    def _restore(self, transaction_id: str, item: dict[str, Any]) -> ChargingSession:
        """Create a session from its stored form."""
        start = dt_util.parse_datetime(item["start"], raise_on_error=True)
        end = dt_util.parse_datetime(item["end"], raise_on_error=True)
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("stored session has no time zone")
        return ChargingSession(
            wallbox_id=self._wallbox_id,
            transaction_id=transaction_id,
            id_token="",
            start=start,
            end=end,
            charged_energy=float(item["charged_energy"]),
            connector_id=None,
        )
