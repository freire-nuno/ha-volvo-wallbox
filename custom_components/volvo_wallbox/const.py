"""Constants for the Volvo Wallbox integration."""

from __future__ import annotations

from typing import NamedTuple

from homeassistant.const import Platform

DOMAIN = "volvo_wallbox"
PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]

API_BASE_URL = "https://api.volvocars.com/energy-device/v1"


class VolvoIdServer(NamedTuple):
    """OAuth endpoints of a Volvo ID server."""

    authorize_url: str
    token_url: str


VOLVOID_SERVER = VolvoIdServer(
    "https://auth.volvocars.com/realms/volvocars/protocol/openid-connect/auth",
    "https://auth.volvocars.com/realms/volvocars/protocol/openid-connect/token",
)
# Stops working after 31 January 2027; remove once that date has passed.
LEGACY_VOLVOID_SERVER = VolvoIdServer(
    "https://volvoid.eu.volvocars.com/as/authorization.oauth2",
    "https://volvoid.eu.volvocars.com/as/token.oauth2",
)
LEGACY_CLIENT_ID_PREFIX = "dc-"
VOLVOID_MIGRATION_URL = "https://developer.volvocars.com/news/volvoid-migration/"
VOLVO_DEV_PORTAL_URL = "https://developer.volvocars.com/account/#your-api-applications"

# Energy Device API scopes; the API application on
# https://developer.volvocars.com/ must have these granted.
SCOPES = [
    "openid",
    "energy_device:user_id_token:readwrite",
    "energy_device:wallbox:read",
    "energy_device:wallbox:write",
    "energy_device:wallbox:control",
]

CONF_WALLBOX_ID = "wallbox_id"
CONF_KEEP_MISSING_SESSIONS = "keep_missing_sessions"
DEFAULT_SCAN_INTERVAL = 60

MANUFACTURER = "Volvo"


def is_legacy_client(client_id: str) -> bool:
    """Return if the client ID belongs to the legacy Volvo ID server."""
    return client_id.startswith(LEGACY_CLIENT_ID_PREFIX)


def get_volvoid_server(client_id: str) -> VolvoIdServer:
    """Return the Volvo ID server the client ID is registered with."""
    return LEGACY_VOLVOID_SERVER if is_legacy_client(client_id) else VOLVOID_SERVER
