"""Read-only players for the cleaned Apple TV, Netflix and the TV's Live-TV."""

from datetime import datetime
from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.loader import async_get_integration

from . import TitleResolverEntry
from .apple_tv import View
from .const import (
    APPLE_TV,
    CONF_LIVE_TV_ENTITY,
    CONF_PROFILE,
    DOMAIN,
    LIVE_TV,
    NETFLIX,
)
from .coordinator import NetflixCoordinator
from .live_tmdb import async_remove_stores
from .live_tv import APP_ID, APP_NAME, LiveTV, live_tv
from .netflix import Viewing
from .playback import reference_playback_state
from .tmdb import ATTRIBUTION


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TitleResolverEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    version = str(integration.version)
    players = [AppleTVPlayer(entry, version)]
    if entry.runtime_data.netflix:
        players.insert(0, NetflixPlayer(entry, version))
    else:
        registry = er.async_get(hass)
        if old := registry.async_get_entity_id("media_player", DOMAIN, NETFLIX):
            registry.async_remove(old)
    if television := entry.options.get(CONF_LIVE_TV_ENTITY):
        source = live_tv(hass, entry, television)
        await source.async_load()
        players.append(LiveTVPlayer(source, version))
    else:
        await async_remove_stores(hass, entry.entry_id)
    async_add_entities(players)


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
            self.coordinator.reference_app, self.coordinator.netflix_state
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
        quality = coordinator.title_quality
        attributes = {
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
        if item and (tmdb_id := coordinator.kinds.netflix_id(item)) is not None:
            attributes["tmdb_id"] = tmdb_id
        if coordinator.insights:
            attributes.update(coordinator.insights.attributes)
        return attributes


class AppleTVPlayer(CoordinatorEntity[NetflixCoordinator], MediaPlayerEntity):
    """Publish the one app that is really active, cleaned by its app rule."""

    _attr_name = "Title Resolver Apple TV"
    _attr_has_entity_name = True
    _attr_suggested_object_id = "title_resolver_apple_tv"
    _attr_unique_id = APPLE_TV
    _attr_icon = "mdi:apple"
    _attr_supported_features = MediaPlayerEntityFeature(0)

    def __init__(self, entry: TitleResolverEntry, version: str) -> None:
        super().__init__(entry.runtime_data)
        self._version = version

    async def async_update(self) -> None:
        """Follow the reference player; there is nothing to poll."""

    @property
    def available(self) -> bool:
        """Stay independent of the Netflix login."""
        return bool(self.coordinator.reference)

    @property
    def _view(self) -> View:
        return self.coordinator.apple_tv.view

    @property
    def state(self) -> MediaPlayerState | None:
        if (state := self._view.state) is None:
            return None
        try:
            return MediaPlayerState(state)
        except ValueError:
            return MediaPlayerState.IDLE

    @property
    def app_id(self) -> str | None:
        return self._view.app_id

    @property
    def app_name(self) -> str | None:
        return self._view.app_name

    @property
    def media_title(self) -> str | None:
        return self._view.media.title

    @property
    def media_series_title(self) -> str | None:
        return self._view.media.series

    @property
    def media_season(self) -> int | None:
        return self._view.media.season

    @property
    def media_episode(self) -> int | None:
        return self._view.media.episode

    @property
    def media_artist(self) -> str | None:
        return self._view.media.artist

    @property
    def media_channel(self) -> str | None:
        return self._view.media.channel

    @property
    def media_content_id(self) -> str | None:
        return self._view.content_id

    @property
    def media_duration(self) -> float | None:
        return self._view.duration

    @property
    def media_content_type(self) -> MediaType | None:
        """Use Home Assistant's own types only; media_kind has all five values."""
        kind = self._view.kind
        return MediaType(kind) if kind in {"movie", "tvshow", "music"} else None

    @property
    def media_image_url(self) -> str | None:
        """Home Assistant loads the poster itself and serves it to clients."""
        return self._view.poster

    @property
    def attribution(self) -> str | None:
        view = self._view
        return ATTRIBUTION if view.kind_source == "tmdb" or view.poster else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        view = self._view
        attributes = {
            "media_kind": view.kind,
            "media_kind_source": view.kind_source,
            "media_kind_reason": view.kind_reason,
            "held": view.held_since is not None,
            "held_since": view.held_since.isoformat() if view.held_since else None,
            "held_until": view.held_until.isoformat() if view.held_until else None,
            "title_source": view.title_source,
            "title_quality": view.title_quality,
            "observed_at": view.observed_at.isoformat() if view.observed_at else None,
            "poster_reason": view.poster_reason,
            "reference_entity": self.coordinator.reference,
            "resolver_version": self._version,
        }
        if view.tmdb_id is not None:
            attributes["tmdb_id"] = view.tmdb_id
        return attributes


class LiveTVPlayer(MediaPlayerEntity):
    """Publish the broadcast on the TV, independent of Netflix and Apple TV."""

    _attr_name = "Title Resolver Live-TV"
    _attr_has_entity_name = True
    _attr_suggested_object_id = "title_resolver_live_tv"
    _attr_unique_id = LIVE_TV
    _attr_icon = "mdi:television-classic"
    _attr_supported_features = MediaPlayerEntityFeature(0)
    _attr_should_poll = False

    def __init__(self, source: LiveTV, version: str) -> None:
        self._source = source
        self._version = version

    async def async_added_to_hass(self) -> None:
        """Ask the TV only while this entity exists."""
        self.async_on_remove(self._source.async_start(self.async_write_ha_state))

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.PLAYING if self._source.active else MediaPlayerState.OFF

    @property
    def app_id(self) -> str | None:
        return APP_ID if self._source.active else None

    @property
    def app_name(self) -> str | None:
        return APP_NAME if self._source.active else None

    @property
    def media_title(self) -> str | None:
        return self._source.broadcast.title

    @property
    def media_image_url(self) -> str | None:
        """The broadcaster's picture of this airing wins over the TMDB poster."""
        programme = self._source.programme
        return (programme and programme.image) or self._source.tmdb.poster

    @property
    def media_duration(self) -> int | None:
        start, end = self._source.broadcast.start, self._source.broadcast.end
        if not start or not end or end <= start:
            return None
        return int((end - start).total_seconds())

    @property
    def media_position(self) -> int | None:
        """Position when the broadcast was first seen; clients count on from it."""
        start, seen = self._source.broadcast.start, self.media_position_updated_at
        if not start or not seen:
            return None
        return min(max(int((seen - start).total_seconds()), 0), self.media_duration)

    @property
    def media_position_updated_at(self) -> datetime | None:
        return self._source.broadcast.observed_at if self.media_duration else None

    @property
    def attribution(self) -> str | None:
        programme = self._source.programme
        guide = f"Bild und Text: {programme.source}" if programme else None
        if self._source.tmdb.tmdb_id is None:
            return guide
        return f"{guide}. {ATTRIBUTION}" if guide else ATTRIBUTION

    @property
    def media_series_title(self) -> str | None:
        return self._source.broadcast.series

    @property
    def media_episode(self) -> int | None:
        return self._source.broadcast.episode

    @property
    def media_channel(self) -> str | None:
        return self._source.broadcast.channel

    @property
    def media_content_type(self) -> MediaType | None:
        if self._source.broadcast.series:
            return MediaType.TVSHOW
        kind = self._source.tmdb.kind
        return MediaType(kind) if kind else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        broadcast = self._source.broadcast
        programme = self._source.programme
        found = self._source.tmdb
        start, end = broadcast.start, broadcast.end
        observed = broadcast.observed_at
        return {
            "media_kind": "tvshow" if broadcast.series else found.kind or "unknown",
            "tmdb_id": found.tmdb_id,
            "tmdb_season": found.season,
            "tmdb_episode": found.episode,
            "first_aired": found.first_aired.isoformat() if found.first_aired else None,
            "tmdb_episode_reason": found.reason,
            "poster_reason": found.poster_reason,
            "raw_title": broadcast.raw_title,
            "subtitle": programme.subtitle if programme else None,
            # The guide usually says more than the TV does.
            "description": (programme and programme.description)
            or broadcast.description,
            "metadata_source": programme.source if programme else None,
            "program_start": start.isoformat() if start else None,
            "program_end": end.isoformat() if end else None,
            "observed_at": observed.isoformat() if observed else None,
            "title_reason": broadcast.reason,
            "reference_entity": self._source.reference,
            "resolver_version": self._version,
        }
