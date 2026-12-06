"""Read-only entity exposing the Netflix profile's last history entry."""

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

from . import TitleResolverEntry
from .const import CONF_PROFILE, NETFLIX
from .coordinator import NetflixCoordinator
from .netflix import Viewing


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TitleResolverEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([NetflixPlayer(entry)])


class NetflixPlayer(CoordinatorEntity[NetflixCoordinator], MediaPlayerEntity):
    """Publish profile history while keeping a non-playing state."""

    _attr_name = "Title Resolver Netflix"
    _attr_has_entity_name = True
    _attr_suggested_object_id = "title_resolver_netflix"
    _attr_unique_id = NETFLIX
    _attr_icon = "mdi:text-search"
    _attr_state = MediaPlayerState.IDLE
    _attr_supported_features = MediaPlayerEntityFeature(0)
    _unrecorded_attributes = frozenset({"last_successful_poll", "retry_in_seconds"})

    def __init__(self, entry: TitleResolverEntry) -> None:
        super().__init__(entry.runtime_data)
        self._profile = entry.data[CONF_PROFILE]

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
        return {
            "provider": NETFLIX,
            "profile": self._profile,
            "reference_entity": self.coordinator.reference,
            "attribution": "correlated" if item else None,
            "metadata_quality": (
                "stale" if coordinator.poll_error else playback.quality
            )
            if item
            else None,
            "reference_state": coordinator.reference_state,
            "reference_app": coordinator.reference_app,
            "session_phase": playback.phase,
            "last_successful_poll": last_success.isoformat() if last_success else None,
            "poll_interval_seconds": coordinator.poll_interval,
            "retry_in_seconds": coordinator.retry_in_seconds,
            "baseline_available": playback.baseline is not None,
            "candidate_decision": playback.decision,
            "candidate_history_time": playback.candidate_history_time.isoformat()
            if playback.candidate_history_time
            else None,
            "local_start_boundary": playback.earliest.isoformat()
            if playback.earliest
            else None,
            "local_playback_started_at": playback.started.isoformat()
            if playback.started
            else None,
            "poll_error": coordinator.poll_error,
            "discarded_responses": coordinator.discarded_responses,
            "history_date": item.history_time.isoformat() if item else None,
            "observed_at": observed.isoformat() if observed else None,
            "netflix_url": f"https://www.netflix.com/watch/{item.content_id}"
            if item
            else None,
        }
