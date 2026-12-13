"""Read-only projection of local playback and correlated Netflix metadata."""

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.loader import async_get_integration

from . import TitleResolverEntry
from .const import CONF_PROFILE, DOMAIN, NETFLIX
from .coordinator import NetflixCoordinator
from .netflix import Viewing
from .playback import reference_playback_state


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TitleResolverEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    async_add_entities([NetflixPlayer(entry, str(integration.version))])


class NetflixPlayer(CoordinatorEntity[NetflixCoordinator], MediaPlayerEntity):
    """Keep local playback state independent of title attribution."""

    _attr_name = "Title Resolver Netflix"
    _attr_has_entity_name = True
    _attr_suggested_object_id = "title_resolver_netflix"
    _attr_unique_id = NETFLIX
    _attr_icon = "mdi:text-search"
    _attr_supported_features = MediaPlayerEntityFeature(0)
    _unrecorded_attributes = frozenset(
        {
            "candidate_pending",
            "catalog_status",
            "history_bookmark",
            "history_page_changes",
            "last_successful_poll",
            "retry_in_seconds",
        }
    )

    def __init__(self, entry: TitleResolverEntry, version: str) -> None:
        super().__init__(entry.runtime_data)
        self._profile = entry.data[CONF_PROFILE]
        self._version = version

    @property
    def state(self) -> MediaPlayerState | None:
        return {
            "playing": MediaPlayerState.PLAYING,
            "paused": MediaPlayerState.PAUSED,
            "stopped": MediaPlayerState.IDLE,
        }.get(self._playback_state)

    @property
    def _playback_state(self) -> str:
        return reference_playback_state(
            self.coordinator.reference_app, self.coordinator.reference_state
        )

    @property
    def _item(self) -> Viewing | None:
        return self.coordinator.data.item

    @property
    def media_title(self) -> str | None:
        return self._item.title if self._item else None

    @property
    def media_content_id(self) -> str | None:
        return self._item.content_id if self._item else None

    @property
    def media_series_title(self) -> str | None:
        return self._item.series_title if self._item else None

    @property
    def media_content_type(self) -> MediaType | None:
        return (
            MediaType(self._item.content_type)
            if self._item and self._item.content_type
            else None
        )

    @property
    def media_season(self) -> int | None:
        return self._item.season if self._item else None

    @property
    def media_episode(self) -> int | None:
        return self._item.episode if self._item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        item = self._item
        coordinator = self.coordinator
        playback = coordinator.playback
        observed = coordinator.data.observed_at
        last_success = coordinator.data.last_success
        history = playback.history_item
        bookmark_changed = playback.bookmark_changed_at
        playback_state = self._playback_state
        started = playback.session_started_at
        quality = (
            "unknown"
            if not item
            else "stale"
            if coordinator.poll_error
            else playback.reason
        )
        return {
            "provider": NETFLIX,
            "resolver_version": self._version,
            "netflix_session_generation": playback.generation,
            "netflix_session_started_at": started.isoformat() if started else None,
            "profile": self._profile,
            "reference_entity": self.coordinator.reference,
            "attribution": "exclusive_profile_correlation" if item else None,
            "metadata_quality": quality,
            "reference_state": coordinator.reference_state,
            "reference_app": coordinator.reference_app,
            "playback_state": playback_state,
            "playback_state_source": "reference_entity"
            if playback_state != "unknown"
            else None,
            "current_title_quality": quality,
            "title_identity": playback.identity if item else "unknown",
            "title_evidence": playback.title_evidence if item else None,
            "netflix_series_id": item.series_id if item else None,
            "title_reason": playback.reason,
            "session_phase": playback.phase,
            "last_successful_poll": last_success.isoformat() if last_success else None,
            "poll_interval_seconds": coordinator.poll_interval,
            "retry_in_seconds": coordinator.retry_in_seconds,
            "candidate_decision": playback.decision,
            "candidate_history_time": history.history_time.isoformat()
            if history
            else None,
            "history_selected_row": history.history_row_index + 1 if history else None,
            "history_first_row_time": history.history_first_time.isoformat()
            if history and history.history_first_time
            else None,
            "poll_error": coordinator.poll_error,
            "catalog_status": coordinator.catalog_status if item else None,
            "candidate_pending": playback.pending is not None,
            "discarded_responses": coordinator.discarded_responses,
            "history_date": item.history_time.isoformat() if item else None,
            "history_bookmark": history.bookmark if history else None,
            "history_page_changes": playback.changes,
            "history_change_count": len(playback.changes),
            "history_revision": playback.revision,
            "history_bookmark_revision": playback.bookmark_revision,
            "history_reordered": playback.reordered,
            "history_bookmark_changed_at": bookmark_changed.isoformat()
            if bookmark_changed
            else None,
            "observed_at": observed.isoformat() if observed else None,
            "netflix_url": f"https://www.netflix.com/watch/{item.content_id}"
            if item
            else None,
        }
