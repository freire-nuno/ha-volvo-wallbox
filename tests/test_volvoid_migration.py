"""Tests for the Volvo ID server selection, token handling and migration."""

from __future__ import annotations

import base64
from datetime import timedelta
import time
from unittest.mock import patch

from aiohttp import ClientConnectionError
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.volvo_wallbox.api import (
    EnergyDeviceApiError,
    EnergyDeviceAuthError,
    VolvoWallboxAuth,
)
from custom_components.volvo_wallbox.application_credentials import (
    async_get_auth_implementation,
)
from custom_components.volvo_wallbox.const import (
    API_BASE_URL,
    CONF_WALLBOX_ID,
    DOMAIN,
    LEGACY_VOLVOID_SERVER,
    VOLVOID_SERVER,
)
from custom_components.volvo_wallbox.repairs import async_create_fix_flow

from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_API_KEY, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session
from homeassistant.setup import async_setup_component

LEGACY_CLIENT_ID = "dc-legacy"
NEW_CLIENT_ID = "vid-dc-new"
SECRET = "secret"
WALLBOX_ID = "WB123"
NEW_TOKEN = {
    "access_token": "new-access",
    "refresh_token": "new-refresh",
    "expires_in": 300,
}


def _entry(hass: HomeAssistant, client_id: str, expires_at: float) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Volvo Wallbox {WALLBOX_ID}",
        unique_id=WALLBOX_ID,
        data={
            "auth_implementation": client_id,
            CONF_TOKEN: {
                "access_token": "old-access",
                "refresh_token": "old-refresh",
                "expires_at": expires_at,
            },
            CONF_API_KEY: "vcc-key",
            CONF_WALLBOX_ID: WALLBOX_ID,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _add_credential(hass: HomeAssistant, client_id: str) -> None:
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(
        hass, DOMAIN, ClientCredential(client_id, SECRET), client_id
    )


async def _expired_auth(hass: HomeAssistant) -> VolvoWallboxAuth:
    implementation = await async_get_auth_implementation(
        hass, DOMAIN, ClientCredential(NEW_CLIENT_ID, SECRET)
    )
    entry = _entry(hass, NEW_CLIENT_ID, 0)
    return VolvoWallboxAuth(OAuth2Session(hass, entry, implementation))


@pytest.mark.parametrize(
    ("client_id", "server"),
    [
        pytest.param(LEGACY_CLIENT_ID, LEGACY_VOLVOID_SERVER, id="legacy"),
        pytest.param(NEW_CLIENT_ID, VOLVOID_SERVER, id="new"),
    ],
)
async def test_server_follows_client_id(
    hass: HomeAssistant, client_id: str, server: tuple[str, str]
) -> None:
    """The client ID prefix selects the Volvo ID server."""
    implementation = await async_get_auth_implementation(
        hass, DOMAIN, ClientCredential(client_id, SECRET)
    )

    assert (implementation.authorize_url, implementation.token_url) == server
    assert implementation.name == client_id


async def test_new_server_uses_basic_auth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The new server gets the client credentials in the header only."""
    aioclient_mock.post(VOLVOID_SERVER.token_url, json=NEW_TOKEN)
    implementation = await async_get_auth_implementation(
        hass, DOMAIN, ClientCredential(NEW_CLIENT_ID, SECRET)
    )

    token = await implementation.async_refresh_token({"refresh_token": "old-refresh"})

    assert token["access_token"] == "new-access"
    _, _, body, headers = aioclient_mock.mock_calls[0]
    assert body == {"grant_type": "refresh_token", "refresh_token": "old-refresh"}
    expected = base64.b64encode(f"{NEW_CLIENT_ID}:{SECRET}".encode()).decode()
    assert headers["Authorization"] == f"Basic {expected}"


async def test_legacy_server_uses_body_credentials(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The legacy server keeps getting the client credentials in the body."""
    aioclient_mock.post(LEGACY_VOLVOID_SERVER.token_url, json=NEW_TOKEN)
    implementation = await async_get_auth_implementation(
        hass, DOMAIN, ClientCredential(LEGACY_CLIENT_ID, SECRET)
    )

    await implementation.async_refresh_token({"refresh_token": "old-refresh"})

    body = aioclient_mock.mock_calls[0][2]
    assert body["client_id"] == LEGACY_CLIENT_ID
    assert body["client_secret"] == SECRET


@pytest.mark.parametrize(
    ("status", "is_auth_error"),
    [
        pytest.param(400, True, id="invalid_grant"),
        pytest.param(401, True, id="invalid_client"),
        pytest.param(403, False, id="spurious_forbidden"),
        pytest.param(429, False, id="rate_limited"),
        pytest.param(503, False, id="server_error"),
    ],
)
async def test_refresh_error_mapping(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    is_auth_error: bool,
) -> None:
    """Only a definitively rejected refresh token is an auth error."""
    aioclient_mock.post(VOLVOID_SERVER.token_url, status=status, json={})
    auth = await _expired_auth(hass)

    with pytest.raises(EnergyDeviceApiError) as exc_info:
        await auth.async_get_access_token()

    assert isinstance(exc_info.value, EnergyDeviceAuthError) is is_auth_error


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(ClientConnectionError(), id="connection"),
        pytest.param(TimeoutError(), id="timeout"),
    ],
)
async def test_refresh_connection_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, error: Exception
) -> None:
    """Connection problems during a refresh are not auth errors."""
    aioclient_mock.post(VOLVOID_SERVER.token_url, exc=error)
    auth = await _expired_auth(hass)

    with pytest.raises(EnergyDeviceApiError) as exc_info:
        await auth.async_get_access_token()

    assert not isinstance(exc_info.value, EnergyDeviceAuthError)


async def test_persistent_forbidden_becomes_auth_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A 403 that outlasts the grace period asks for reauth, across reloads."""
    aioclient_mock.post(VOLVOID_SERVER.token_url, status=403, json={})
    auth = await _expired_auth(hass)
    with pytest.raises(EnergyDeviceApiError):
        await auth.async_get_access_token()

    freezer.tick(timedelta(minutes=11))
    reloaded_auth = VolvoWallboxAuth(auth._oauth_session)

    with pytest.raises(EnergyDeviceAuthError):
        await reloaded_auth.async_get_access_token()


async def test_recovered_forbidden_resets_grace(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A successful refresh starts a new grace period for a later 403."""
    aioclient_mock.post(VOLVOID_SERVER.token_url, status=403, json={})
    auth = await _expired_auth(hass)
    with pytest.raises(EnergyDeviceApiError):
        await auth.async_get_access_token()

    aioclient_mock.clear_requests()
    aioclient_mock.post(VOLVOID_SERVER.token_url, json=NEW_TOKEN)
    assert await auth.async_get_access_token() == "new-access"

    freezer.tick(timedelta(minutes=11))
    aioclient_mock.clear_requests()
    aioclient_mock.post(VOLVOID_SERVER.token_url, status=403, json={})
    with pytest.raises(EnergyDeviceApiError) as exc_info:
        await auth.async_get_access_token()
    assert not isinstance(exc_info.value, EnergyDeviceAuthError)


async def test_rejected_refresh_token_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A dead refresh token results in a reauth flow."""
    await _add_credential(hass, NEW_CLIENT_ID)
    aioclient_mock.post(
        VOLVOID_SERVER.token_url, status=400, json={"error": "invalid_grant"}
    )
    entry = _entry(hass, NEW_CLIENT_ID, 0)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))) == 1


@pytest.mark.parametrize(
    ("client_id", "has_issue"),
    [
        pytest.param(LEGACY_CLIENT_ID, True, id="legacy"),
        pytest.param(NEW_CLIENT_ID, False, id="new"),
    ],
)
async def test_migration_issue(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    issue_registry: ir.IssueRegistry,
    client_id: str,
    has_issue: bool,
) -> None:
    """Entries on a legacy application raise a repair issue but keep working."""
    await _add_credential(hass, client_id)
    aioclient_mock.get(
        f"{API_BASE_URL}/wallbox/{WALLBOX_ID}/chargingsessions", json=[]
    )
    entry = _entry(hass, client_id, time.time() + 3600)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    issue = issue_registry.async_get_issue(
        DOMAIN, f"volvoid_migration_{entry.entry_id}"
    )
    assert (issue is not None) is has_issue


async def test_repair_flow(hass: HomeAssistant) -> None:
    """The repair flow needs a new credential, then starts reauth."""
    await _add_credential(hass, LEGACY_CLIENT_ID)
    entry = _entry(hass, LEGACY_CLIENT_ID, time.time() + 3600)
    flow = await async_create_fix_flow(
        hass, f"volvoid_migration_{entry.entry_id}", {"entry_id": entry.entry_id}
    )
    flow.hass = hass

    result = await flow.async_step_init()
    assert result["type"] is FlowResultType.FORM

    result = await flow.async_step_confirm({})
    assert result["errors"] == {"base": "no_new_credential"}

    await _add_credential(hass, NEW_CLIENT_ID)
    with patch.object(MockConfigEntry, "async_start_reauth") as reauth:
        result = await flow.async_step_confirm({})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_started"
    reauth.assert_called_once()
