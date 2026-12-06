"""Set up the Netflix viewing-history platform."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import CONF_COOKIE
from .coordinator import NetflixCoordinator

type TitleResolverEntry = ConfigEntry[NetflixCoordinator]

PLATFORMS = (Platform.MEDIA_PLAYER,)


async def async_setup_entry(hass: HomeAssistant, entry: TitleResolverEntry) -> bool:
    """Start polling and forward the metadata-only entity."""
    if CONF_COOKIE not in entry.data:
        raise ConfigEntryAuthFailed("A Netflix web session must be configured")
    coordinator = NetflixCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TitleResolverEntry) -> bool:
    """Unload the platform and stop polling."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
