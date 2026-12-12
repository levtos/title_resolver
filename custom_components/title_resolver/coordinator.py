"""Schedule authenticated history reads around local Netflix playback."""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import ceil

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HassJob,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_COOKIE,
    CONF_EXCLUSIVE_PROFILE,
    CONF_MENU_POLL,
    CONF_PLAYING_POLL,
    CONF_PROFILE_ID,
    CONF_REFERENCE_ENTITY,
    DEFAULT_MENU_POLL,
    DEFAULT_PLAYING_POLL,
)
from .netflix import (
    CatalogMetadata,
    NetflixAuthError,
    NetflixClient,
    NetflixError,
    NetflixRateLimit,
    NetflixResponseError,
    Viewing,
)
from .playback import Playback, context

_LOGGER = logging.getLogger(__name__)
RESTART_RECOVERY_WINDOW = timedelta(minutes=5)


def _live_reference(state: State | None) -> bool:
    return bool(
        state
        and not state.attributes.get("restored")
        and not state.attributes.get("assumed_state")
    )


def _unique_latest(item: Viewing) -> bool:
    return sum(row.time == item.history_time for row in item.page) == 1


@dataclass(frozen=True, slots=True)
class Observation:
    item: Viewing | None
    observed_at: datetime | None = None
    last_success: datetime | None = None


class NetflixCoordinator(DataUpdateCoordinator[Observation]):
    """Track a foreground session and discard responses from previous sessions."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Netflix viewing history",
            always_update=False,
        )
        session = async_create_clientsession(hass, cookie_jar=DummyCookieJar())
        self._entry = entry
        self._client = NetflixClient(session, entry.data[CONF_COOKIE])
        self._profile_id = entry.data[CONF_PROFILE_ID]
        self.reference = entry.options.get(CONF_REFERENCE_ENTITY)
        self.menu_interval = int(entry.options.get(CONF_MENU_POLL, DEFAULT_MENU_POLL))
        self.playing_interval = int(
            entry.options.get(CONF_PLAYING_POLL, DEFAULT_PLAYING_POLL)
        )
        self.playback = Playback(
            exclusive_profile=entry.options.get(CONF_EXCLUSIVE_PROFILE, False)
        )
        self.data = Observation(None)
        self.reference_state = "unknown"
        self.reference_app = "unknown"
        self.poll_error: str | None = None
        self.discarded_responses = 0
        self._timer: asyncio.TimerHandle | None = None
        self._poll: asyncio.Task | None = None
        self._catalog: asyncio.Task | None = None
        self._metadata: dict[str, CatalogMetadata] = {}
        self._catalog_retry = 0.0
        self._retry_at = 0.0
        self._failures = 0
        self._auth_failed = False
        self._closed = False
        self._restart_store = Store[dict[str, str]](
            hass, 1, f"title_resolver.restart.{entry.entry_id}", atomic_writes=True
        )
        self._restart_candidate: dict[str, str] | None = None

    async def async_start(self) -> None:
        """Listen to Apple TV state changes and load history when Netflix is active."""
        self._entry.async_on_unload(self.async_stop)
        if not self.reference:
            return
        if self.playback.exclusive_profile:
            try:
                saved = await self._restart_store.async_load()
                if saved:
                    await self._restart_store.async_save({})
                    if isinstance(saved, dict) and all(
                        isinstance(value, str) for value in saved.values()
                    ):
                        self._restart_candidate = saved
            except HomeAssistantError, OSError:
                _LOGGER.warning(
                    "Could not read or consume the Netflix restart candidate"
                )
            self._entry.async_on_unload(
                self.hass.async_add_shutdown_job(HassJob(self._save_restart_candidate))
            )
        self._entry.async_on_unload(
            async_track_state_change_event(
                self.hass, self.reference, self._reference_changed
            )
        )
        self._update_context(self.hass.states.get(self.reference))

    async def _save_restart_candidate(self) -> None:
        reference = self.hass.states.get(self.reference)
        item = self.data.item
        latest = self.playback.history_item
        observed_at = self.data.observed_at
        if (
            self.playback.phase != "playing"
            or not _live_reference(reference)
            or context(
                reference.state,
                reference.attributes.get("app_id"),
                reference.attributes.get("app_name"),
            )
            != "playing"
            or self.playback.reason not in {"partial_evidence", "input_restored"}
            or not item
            or not latest
            or not _unique_latest(latest)
            or not observed_at
            or not self.data.last_success
            or self.poll_error
            or (item.content_id, item.history_time)
            != (latest.content_id, latest.history_time)
        ):
            return
        now = dt_util.utcnow()
        if now - self.data.last_success > timedelta(seconds=2 * self.playing_interval):
            return
        await self._restart_store.async_save(
            {
                "reference": self.reference,
                "profile": self._profile_id,
                "content_id": item.content_id,
                "history_time": item.history_time.isoformat(),
                "observed_at": observed_at.isoformat(),
                "saved_at": now.isoformat(),
            }
        )

    def _recheck_restart_candidate(self, item: Viewing | None, now: datetime) -> None:
        saved = self._restart_candidate
        if saved is None:
            return
        observed_at = dt_util.parse_datetime(saved.get("observed_at", ""))
        saved_at = dt_util.parse_datetime(saved.get("saved_at", ""))
        if (
            not observed_at
            or not saved_at
            or observed_at.tzinfo is None
            or saved_at.tzinfo is None
            or not observed_at <= saved_at <= now
            or now - saved_at > RESTART_RECOVERY_WINDOW
            or saved.get("reference") != self.reference
            or saved.get("profile") != self._profile_id
            or item is None
            or item.content_id != saved.get("content_id")
            or item.history_time.isoformat() != saved.get("history_time")
            or not _unique_latest(item)
            or self.playback.reason in {"conflict", "attribution_pending"}
            or self.playback.visible is not None
        ):
            self._restart_candidate = None
            return
        reference = self.hass.states.get(self.reference)
        if self.playback.phase == "playing" and _live_reference(reference):
            self._restart_candidate = None
            self.playback.restore(item, observed_at)

    @callback
    def async_stop(self) -> None:
        self._closed = True
        self.playback.generation += 1
        self._cancel_timer()
        for task in (self._poll, self._catalog):
            if task:
                task.cancel()

    @callback
    def _reference_changed(self, event: Event[EventStateChangedData]) -> None:
        self._update_context(event.data["new_state"])

    @callback
    def _update_context(self, state: State | None) -> None:
        # A cached HA state cannot start a session or authorize a history delta.
        if not _live_reference(state):
            state = None
        local_state = state.state if state else "unknown"
        attributes = state.attributes if state else {}
        selected = context(
            local_state, attributes.get("app_id"), attributes.get("app_name")
        )
        if selected != "outside":
            app = "netflix"
        elif local_state in {"off", "standby"}:
            app = "inactive"
        elif local_state in {"unknown", "unavailable"} or not state:
            app = "unknown"
        else:
            app = (
                "other"
                if state.attributes.get("app_id") or state.attributes.get("app_name")
                else "unknown"
            )
        state_changed = (local_state, app) != (self.reference_state, self.reference_app)
        if (
            app in {"other", "inactive"}
            or selected == "stopped"
            or (selected == "outside" and self.playback.phase != "outside")
        ):
            self._restart_candidate = None
        self.reference_state = local_state
        self.reference_app = app
        changed = self.playback.change(
            selected, app_exit_at=dt_util.utcnow() if app == "other" else None
        )
        if (
            changed
            and selected != "outside"
            and self.playback.session_started_at is None
        ):
            self.playback.session_started_at = dt_util.utcnow()
        if changed or state_changed:
            self.data = self._observation()
            self.async_update_listeners()
        if changed:
            self._schedule(0)

    def _observation(self, last_success: datetime | None = None) -> Observation:
        item = self.playback.visible if not self._auth_failed else None
        return Observation(
            item,
            self.playback.accepted_at if item else None,
            last_success or self.data.last_success,
        )

    @property
    def poll_interval(self) -> int | None:
        if not self._should_poll():
            return None
        return (
            self.playing_interval
            if self.playback.phase == "playing"
            else self.menu_interval
        )

    @property
    def retry_in_seconds(self) -> int | None:
        """Report the current network backoff when a poll would be relevant."""
        if self.poll_interval is None:
            return None
        return max(0, ceil(self._retry_at - self.hass.loop.time()))

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _should_poll(self) -> bool:
        return not (self._closed or self._auth_failed) and (
            self.playback.phase in {"playing", "ambiguous", "stopped"}
            or self.playback.phase == "paused"
            and not self.playback.has_history_response
        )

    @callback
    def _schedule(self, delay: float) -> None:
        self._cancel_timer()
        if self._should_poll() and self._poll is None:
            delay = max(delay, self._retry_at - self.hass.loop.time())
            if delay <= 0:
                self._launch()
            else:
                self._timer = self.hass.loop.call_later(delay, self._launch)

    @callback
    def _launch(self) -> None:
        self._timer = None
        if self._should_poll() and self._poll is None:
            if self.hass.loop.time() < self._retry_at:
                self._schedule(0)
                return
            self._poll = self._entry.async_create_background_task(
                self.hass,
                self._run(),
                "Title Resolver Netflix polling",
                eager_start=False,
            )

    async def async_request_refresh(self) -> None:
        """Allow update_entity while respecting context, single flight and backoff."""
        if not self._should_poll() or self.hass.loop.time() < self._retry_at:
            return
        self._cancel_timer()
        self._launch()
        if self._poll:
            await asyncio.shield(self._poll)

    async def _run(self) -> None:
        generation = self.playback.generation
        try:
            await self.async_refresh()
            self._start_catalog()
        finally:
            self._poll = None
            delay = self.poll_interval or 0
            self._schedule(delay if generation == self.playback.generation else 0)

    async def _async_update_data(self) -> Observation:
        if not self._should_poll():
            return self.data
        generation = self.playback.generation
        try:
            item = await self._client.history(self._profile_id)
        except NetflixError as error:
            if isinstance(error, NetflixRateLimit):
                self._retry_at = max(
                    self._retry_at, self.hass.loop.time() + error.delay
                )
            self._update_context(self.hass.states.get(self.reference))
            if generation != self.playback.generation:
                self.discarded_responses += 1
                self.async_update_listeners()
                return self.data
            if isinstance(error, NetflixAuthError):
                self._auth_failed = True
                self.poll_error = "authentication_required"
                self.data = self._observation()
                raise ConfigEntryAuthFailed("Renew the Netflix web session") from None
            self._failures += 1
            if self.playback.item:
                self.playback.identity = "held"
            delay = (
                error.delay
                if isinstance(error, NetflixRateLimit)
                else min(300, 15 * 2 ** min(5, self._failures - 1))
            )
            self._retry_at = max(self._retry_at, self.hass.loop.time() + delay)
            if isinstance(error, NetflixRateLimit):
                self.poll_error = "rate_limited"
            elif isinstance(error, NetflixResponseError):
                self.poll_error = "unsupported_response"
            else:
                self.poll_error = "request_failed"
            self.async_update_listeners()
            return self.data

        # HA may have written the new state before delivering the queued callback.
        self._update_context(self.hass.states.get(self.reference))
        now = dt_util.utcnow()
        if generation != self.playback.generation:
            self.discarded_responses += 1
            self.async_update_listeners()
            return self.data
        self._failures = 0
        self.poll_error = None
        if item and (metadata := self._metadata.get(item.content_id)) is not None:
            item = self._with_metadata(item, metadata)
        self.playback.observe(item, now)
        self._recheck_restart_candidate(item, now)
        result = self._observation(now)
        if result == self.data:
            self.async_update_listeners()
        return result

    @callback
    def _start_catalog(self) -> None:
        item = self.data.item
        if not item or self._closed or self.poll_error:
            return
        if item.content_id in self._metadata:
            self._apply_metadata(item, self._metadata[item.content_id])
        elif self._catalog is None and self.hass.loop.time() >= self._catalog_retry:
            self._catalog = self._entry.async_create_background_task(
                self.hass,
                self._enrich(item, self.playback.generation),
                "Title Resolver Netflix catalog",
                eager_start=False,
            )

    async def _enrich(self, item: Viewing, generation: int) -> None:
        try:
            language = self.hass.config.language
            metadata = await self._client.metadata(
                item, {"de": "de-DE", "en": "en-US"}.get(language, language)
            )
        except NetflixError as error:
            delay = error.delay if isinstance(error, NetflixRateLimit) else 300
            self._catalog_retry = self.hass.loop.time() + delay
            if isinstance(error, NetflixRateLimit):
                self._retry_at = max(self._retry_at, self._catalog_retry)
                if self._poll is None:
                    self._schedule(delay)
        else:
            if len(self._metadata) >= 128:
                self._metadata.pop(next(iter(self._metadata)))
            self._metadata[item.content_id] = metadata
            self._update_context(self.hass.states.get(self.reference))
            if generation == self.playback.generation:
                self._apply_metadata(item, metadata)
        finally:
            self._catalog = None

    @callback
    def _apply_metadata(self, item: Viewing, metadata: CatalogMetadata) -> None:
        if self.data.item == item:
            enriched = self._with_metadata(item, metadata)
            if enriched != item:
                self.playback.item = enriched
                self.async_set_updated_data(self._observation())

    @staticmethod
    def _with_metadata(item: Viewing, metadata: CatalogMetadata) -> Viewing:
        return replace(
            item,
            title=metadata.title or item.title,
            content_type=metadata.content_type or item.content_type,
            season=metadata.season or item.season,
            episode=metadata.episode or item.episode,
        )
