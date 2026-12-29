"""Set up the shared Apple TV resolver with its Netflix history."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import CONF_COOKIE, CONF_USE_NETFLIX
from .coordinator import NetflixCoordinator, restart_store
from .insights_runtime import period_store
from .live_tmdb import async_remove_stores
from .tmdb import kind_store

type TitleResolverEntry = ConfigEntry[NetflixCoordinator]

PLATFORMS = (Platform.MEDIA_PLAYER,)


async def async_setup_entry(hass: HomeAssistant, entry: TitleResolverEntry) -> bool:
    """Start polling and forward the metadata-only entity."""
    if not entry.data.get(CONF_USE_NETFLIX, True):
        # Nothing of an earlier Netflix setup is kept.
        await period_store(hass, entry.entry_id).async_remove()
        await restart_store(hass, entry.entry_id).async_remove()
    elif CONF_COOKIE not in entry.data:
        raise ConfigEntryAuthFailed("A Netflix web session must be configured")
    coordinator = NetflixCoordinator(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await coordinator.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TitleResolverEntry) -> bool:
    """Unload the platform and stop polling."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    if insights := entry.runtime_data.insights:
        await insights.async_flush()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop stored lookups together with the setup."""
    await kind_store(hass, entry.entry_id).async_remove()
    await period_store(hass, entry.entry_id).async_remove()
    await async_remove_stores(hass, entry.entry_id)
