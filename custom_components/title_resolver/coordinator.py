"""Poll the Netflix profile at a shared, conservative interval."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_COOKIE, CONF_PROFILE_ID
from .netflix import (
    NetflixAuthError,
    NetflixClient,
    NetflixError,
    NetflixRateLimit,
    Viewing,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Observation:
    """Current history snapshot, with a timestamp only for detected changes."""

    item: Viewing | None
    observed_at: datetime | None = None


class NetflixCoordinator(DataUpdateCoordinator[Observation]):
    """Fetch metadata without treating the Netflix account as a player."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Netflix viewing history",
            update_interval=timedelta(minutes=1),
            always_update=False,
        )
        session = async_create_clientsession(hass, cookie_jar=DummyCookieJar())
        self._client = NetflixClient(session, entry.data[CONF_COOKIE])
        self._profile_id = entry.data[CONF_PROFILE_ID]

    async def _async_update_data(self) -> Observation:
        try:
            item = await self._client.history(self._profile_id)
        except NetflixAuthError:
            raise ConfigEntryAuthFailed("Renew the Netflix web session") from None
        except NetflixRateLimit as error:
            raise UpdateFailed(str(error), retry_after=error.delay) from None
        except NetflixError as error:
            raise UpdateFailed(str(error)) from None

        if self.data is None:
            return Observation(item)
        if self.data.item == item:
            return self.data
        return Observation(item, dt_util.utcnow() if item is not None else None)
