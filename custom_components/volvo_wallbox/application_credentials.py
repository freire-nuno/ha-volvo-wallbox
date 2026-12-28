"""Application credentials platform for the Volvo Wallbox integration."""

from __future__ import annotations

import base64
import logging
from typing import cast
from urllib.parse import quote_plus

from homeassistant.components.application_credentials import ClientCredential
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)

from .const import SCOPES, get_volvoid_server, is_legacy_client

_LOGGER = logging.getLogger(__name__)


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> VolvoWallboxOAuth2Implementation:
    """Return auth implementation."""
    return VolvoWallboxOAuth2Implementation(hass, auth_domain, credential)


class VolvoWallboxOAuth2Implementation(LocalOAuth2ImplementationWithPkce):
    """Volvo ID OAuth2 implementation with PKCE."""

    def __init__(
        self, hass: HomeAssistant, auth_domain: str, credential: ClientCredential
    ) -> None:
        """Initialize the implementation for the server of the client ID."""
        server = get_volvoid_server(credential.client_id)
        super().__init__(
            hass,
            auth_domain,
            credential.client_id,
            server.authorize_url,
            server.token_url,
            credential.client_secret,
        )
        self._name = credential.name

    @property
    def name(self) -> str:
        """Name shown when picking between several credentials."""
        return self._name or self.client_id

    @property
    def extra_authorize_data(self) -> dict:
        """Extra data appended to the authorize url."""
        return super().extra_authorize_data | {"scope": " ".join(SCOPES)}

    async def _token_request(self, data: dict) -> dict:
        """Make a token request.

        The new server only accepts HTTP Basic client authentication, and rejects
        requests that repeat the client ID in the body. Home Assistant supports
        that natively (`token_auth_method`) only since 2026.11.
        """
        if is_legacy_client(self.client_id):
            return await super()._token_request(data)

        credentials = f"{quote_plus(self.client_id)}:{quote_plus(self.client_secret)}"
        encoded = base64.b64encode(credentials.encode()).decode()
        response = await async_get_clientsession(self.hass).post(
            self.token_url,
            data={k: v for k, v in data.items() if k != "client_id"},
            headers={"Authorization": f"Basic {encoded}"},
        )
        if response.status >= 400:
            _LOGGER.debug(
                "Token request failed (%s): %s", response.status, await response.text()
            )
        response.raise_for_status()
        return cast(dict, await response.json())
