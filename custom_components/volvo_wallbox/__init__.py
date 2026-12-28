"""The Volvo Wallbox integration."""

from __future__ import annotations

from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    aiohttp_client,
    config_validation as cv,
    issue_registry as ir,
)
from homeassistant.helpers.config_entry_oauth2_flow import (
    AbstractOAuth2Implementation,
    LocalOAuth2Implementation,
    OAuth2Session,
    async_get_config_entry_implementation,
)
from homeassistant.helpers.typing import ConfigType

from .api import EnergyDeviceApi, VolvoWallboxAuth
from .const import DOMAIN, PLATFORMS, VOLVOID_MIGRATION_URL, is_legacy_client
from .coordinator import VolvoWallboxConfigEntry, WallboxCoordinator
from .services import async_setup_services
from .session_memory import async_forget_sessions

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Volvo Wallbox integration."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: VolvoWallboxConfigEntry
) -> bool:
    """Set up Volvo Wallbox from a config entry."""
    implementation = await async_get_config_entry_implementation(hass, entry)
    _async_check_volvoid_migration(hass, entry, implementation)
    oauth_session = OAuth2Session(hass, entry, implementation)
    web_session = aiohttp_client.async_get_clientsession(hass)

    api = EnergyDeviceApi(
        web_session, VolvoWallboxAuth(oauth_session), entry.data[CONF_API_KEY]
    )
    coordinator = WallboxCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: VolvoWallboxConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: VolvoWallboxConfigEntry
) -> None:
    """Delete the stored data of a removed config entry."""
    await async_forget_sessions(hass, entry.entry_id)


@callback
def _async_check_volvoid_migration(
    hass: HomeAssistant,
    entry: VolvoWallboxConfigEntry,
    implementation: AbstractOAuth2Implementation,
) -> None:
    """Raise a repair issue while the entry uses a legacy Volvo application."""
    issue_id = f"volvoid_migration_{entry.entry_id}"

    if not (
        isinstance(implementation, LocalOAuth2Implementation)
        and is_legacy_client(implementation.client_id)
    ):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return

    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="volvoid_migration",
        translation_placeholders={"name": entry.title},
        learn_more_url=VOLVOID_MIGRATION_URL,
        data={"entry_id": entry.entry_id},
    )
