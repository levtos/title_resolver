"""Schedule authenticated history reads around local Netflix playback."""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import ceil

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HassJob,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .apple_tv import AppleTV
from .const import (
    CONF_COOKIE,
    CONF_EXCLUSIVE_PROFILE,
    CONF_HOLD,
    CONF_MENU_POLL,
    CONF_NETFLIX_INSIGHTS,
    CONF_PLAYING_POLL,
    CONF_PROFILE_ID,
    CONF_REFERENCE_ENTITY,
    CONF_TMDB_TOKEN,
    CONF_USE_NETFLIX,
    DEFAULT_HOLD,
    DEFAULT_MENU_POLL,
    DEFAULT_PLAYING_POLL,
    DOMAIN,
)
from .insights_runtime import InsightsRuntime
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
from .session import LOST_STATES, OFF_STATES, Hold, Signal
from .tmdb import KindLookup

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


type CatalogKey = tuple[str, str | None, str]


@dataclass(frozen=True, slots=True)
class CachedMetadata:
    metadata: CatalogMetadata
    history_title: str
    until: float


def restart_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, str]]:
    return Store(hass, 1, f"title_resolver.restart.{entry_id}", atomic_writes=True)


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
        self._entry = entry
        # Without Netflix the coordinator only serves the Apple TV.
        self.netflix = entry.data.get(CONF_USE_NETFLIX, True)
        self._client = (
            NetflixClient(
                async_create_clientsession(hass, cookie_jar=DummyCookieJar()),
                entry.data[CONF_COOKIE],
            )
            if self.netflix
            else None
        )
        self._profile_id = entry.data.get(CONF_PROFILE_ID)
        self.reference = entry.options.get(CONF_REFERENCE_ENTITY)
        self.menu_interval = int(entry.options.get(CONF_MENU_POLL, DEFAULT_MENU_POLL))
        self.playing_interval = int(
            entry.options.get(CONF_PLAYING_POLL, DEFAULT_PLAYING_POLL)
        )
        self.playback = Playback(
            exclusive_profile=self.netflix
            and entry.options.get(CONF_EXCLUSIVE_PROFILE, False)
        )
        self.data = Observation(None)
        self.reference_state = "unknown"
        self.reference_app = "unknown"
        # The last state reported by Netflix itself survives a hold.
        self.netflix_state = "unknown"
        hold = timedelta(seconds=int(entry.options.get(CONF_HOLD, DEFAULT_HOLD)))
        self._hold = Hold(hold)
        self._hold_timer: CALLBACK_TYPE | None = None
        self.kinds = KindLookup(
            hass, entry, entry.options.get(CONF_TMDB_TOKEN), self._kind_changed
        )
        self.apple_tv = AppleTV(self, hold)
        self.insights: InsightsRuntime | None = None
        self.poll_error: str | None = None
        self.discarded_responses = 0
        self._timer: asyncio.TimerHandle | None = None
        self._poll: asyncio.Task | None = None
        self._catalog: asyncio.Task | None = None
        self._metadata: dict[CatalogKey, CachedMetadata] = {}
        self.catalog_status: str | None = None
        self._catalog_retry = 0.0
        # A single Netflix profile shares a monotonic rate limit across reloads.
        self._retry_at = self.hass.data.get(DOMAIN + "_retry_at", 0.0)
        self._failures = 0
        self._auth_failed = False
        self._closed = False
        self._restart_store = restart_store(hass, entry.entry_id)
        self._restart_candidate: dict[str, str] | None = None

    @property
    def _boundary(self) -> tuple[int, int]:
        return self.playback.generation, self.playback.stop_epoch

    def _block_requests(self, delay: int) -> None:
        self._retry_at = max(self._retry_at, self.hass.loop.time() + delay)
        self.hass.data[DOMAIN + "_retry_at"] = self._retry_at

    async def async_start(self) -> None:
        """Listen to Apple TV state changes and load history when Netflix is active."""
        self._entry.async_on_unload(self.async_stop)
        if not self.reference:
            return
        await self.kinds.async_load()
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
        if self.netflix and self._entry.options.get(CONF_NETFLIX_INSIGHTS, True):
            try:
                self.insights = InsightsRuntime(
                    self.hass,
                    self._entry,
                    self.kinds.netflix_id,
                    super().async_update_listeners,
                )
                self.insights.start()
            except Exception:
                self.insights = None
                _LOGGER.warning("Netflix playback diagnostics could not be started")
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
        self._cancel_hold_timer()
        self.kinds.async_stop()
        if self.insights:
            self.insights.stop()
        for task in (self._poll, self._catalog):
            if task:
                task.cancel()

    @callback
    def _reference_changed(self, event: Event[EventStateChangedData]) -> None:
        self._update_context(event.data["new_state"])

    @property
    def holding(self) -> bool:
        """Whether Netflix is only kept across a possible false exit."""
        return self._hold.since is not None

    @callback
    def async_update_listeners(self) -> None:
        """A new Netflix title may need its poster before it is published."""
        if not self._closed:
            self.apple_tv.watch()
        super().async_update_listeners()

    @callback
    def _kind_changed(self) -> None:
        if not self._closed:
            if self.insights:
                self.insights.update(dt_util.utcnow())
            self.apple_tv.changed()
            self.async_update_listeners()

    @callback
    def _cancel_hold_timer(self) -> None:
        if self._hold_timer:
            self._hold_timer()
            self._hold_timer = None

    @callback
    def _hold_expired(self, _now: datetime) -> None:
        self._hold_timer = None
        self._update_context(self.hass.states.get(self.reference))

    @callback
    def _update_context(self, state: State | None) -> None:
        """Apply the raw state to the device session first, then to Netflix."""
        if self._closed:
            return
        # A cached HA state cannot start a session or authorize a history delta.
        if not _live_reference(state):
            state = None
        now = dt_util.utcnow()
        signal = Signal.read(state.state, state.attributes) if state else Signal()
        self.apple_tv.feed(signal, now)
        updated = self._update_netflix(state, signal, now)
        if self.insights:
            self.insights.update(now, signal=signal, boundary=self._boundary)
        self._cancel_hold_timer()
        deadlines = [
            hold.until
            for hold in (self._hold, self.apple_tv.session.hold)
            if hold.until
        ]
        if deadlines:
            self._hold_timer = async_track_point_in_utc_time(
                self.hass, self._hold_expired, min(deadlines)
            )
        if self.apple_tv.changed() or updated:
            self.async_update_listeners()

    def _update_netflix(
        self, state: State | None, signal: Signal, now: datetime
    ) -> bool:
        """Follow Netflix from its first report, even before it is playing."""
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
        if (
            selected == "outside"
            and self.playback.phase != "outside"
            and local_state not in OFF_STATES
            and not signal.switches_app
        ):
            entered = not self.holding
            if self._hold.keep(now):
                # Keep the history baseline too: a row that appears meanwhile must
                # still count as new after the return.
                shown = local_state if local_state in LOST_STATES else None
                before = self.reference_state
                self.reference_state = shown or self.netflix_state
                if entered:
                    self.playback.hold()
                    self._cancel_timer()
                return entered or before != self.reference_state
        resumed = self.holding and selected != "outside"
        # A real exit happened when Netflix was last seen, not when the hold ended.
        exit_at = self._hold.since or now
        self._hold.clear()
        self.netflix_state = local_state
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
            selected, app_exit_at=exit_at if app == "other" else None
        )
        if (
            changed
            and selected != "outside"
            and self.playback.session_started_at is None
        ):
            self.playback.session_started_at = now
        if changed and selected in {"outside", "stopped"}:
            self.catalog_status = None
        if changed or state_changed:
            self.playback.expire(now)
            self.data = self._observation()
        if changed or resumed:
            self._schedule(0)
        return changed or state_changed or resumed

    def _observation(self, last_success: datetime | None = None) -> Observation:
        item = self.playback.visible if not self._auth_failed else None
        return Observation(
            item,
            self.playback.accepted_at if item else None,
            last_success or self.data.last_success,
        )

    @property
    def title_quality(self) -> str:
        """Describe the visible Netflix title for both entities."""
        if not self.data.item:
            return "unknown"
        return "stale" if self.poll_error else self.playback.reason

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
        if not self.netflix:
            return False
        return not (self._closed or self._auth_failed or self.holding) and (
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
        boundary = self._boundary
        try:
            await self.async_refresh()
            self._start_catalog()
        finally:
            self._poll = None
            delay = self.poll_interval or 0
            self._schedule(delay if boundary == self._boundary else 0)

    async def _async_update_data(self) -> Observation:
        if not self._should_poll() or self.hass.loop.time() < self._retry_at:
            return self.data
        boundary = self._boundary
        started_playing = self.playback.phase == "playing"
        try:
            item = await self._client.history(self._profile_id)
        except NetflixError as error:
            if isinstance(error, NetflixRateLimit):
                self._block_requests(error.delay)
            if self._closed:
                return self.data
            self._update_context(self.hass.states.get(self.reference))
            if boundary != self._boundary or self.holding:
                self.discarded_responses += 1
                self.async_update_listeners()
                return self.data
            if isinstance(error, NetflixAuthError):
                self._auth_failed = True
                self.poll_error = "authentication_required"
                self.data = self._observation()
                raise ConfigEntryAuthFailed("Renew the Netflix web session") from None
            self._failures += 1
            self.playback.gap(dt_util.utcnow(), "request_failed")
            self._restart_candidate = None
            self.data = self._observation()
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

        if self._closed:
            return self.data
        # HA may have written the new state before delivering the queued callback.
        self._update_context(self.hass.states.get(self.reference))
        now = dt_util.utcnow()
        if boundary != self._boundary or (
            self.holding and self.playback.has_history_response
        ):
            self.discarded_responses += 1
            self.async_update_listeners()
            return self.data
        self._failures = 0
        self.poll_error = None
        if self.holding:
            # Without a baseline, the first row after the return could not be told
            # apart from an old one. This response can still not confirm a title.
            started_playing = False
        self.playback.observe(item, now, started_playing=started_playing)
        if self.insights:
            self.insights.update(
                now,
                page=self.playback.history_item,
                confirmed=self.playback.visible
                if self.playback.identity == "observed"
                else None,
            )
        if not self.holding:
            self._recheck_restart_candidate(self.playback.history_item, now)
        visible = self.playback.visible
        if visible is not self.data.item:
            self.catalog_status = None
            if visible and (metadata := self._cached(visible)) is not None:
                self.catalog_status = (
                    "cached" if self._compatible(visible, metadata) else "no_match"
                )
                self.playback.item = self._with_metadata(visible, metadata)
        result = self._observation(now)
        if result == self.data:
            self.async_update_listeners()
        return result

    def _catalog_key(self, item: Viewing) -> CatalogKey:
        return (item.content_id, item.series_id, self.hass.config.language)

    def _cached(self, item: Viewing) -> CatalogMetadata | None:
        key = self._catalog_key(item)
        result = self._metadata.get(key)
        if result is None:
            return None
        if self.hass.loop.time() >= result.until:
            del self._metadata[key]
            return None
        if item.title not in (result.history_title, result.metadata.title):
            # A later correction must not be overwritten by an older catalog label.
            return CatalogMetadata()
        return result.metadata

    @callback
    def _start_catalog(self) -> None:
        item = self.data.item
        if (
            not item
            or self._closed
            or self.poll_error
            or self._catalog is not None
            or self.holding
            or self.playback.phase != "playing"
            or (self.playback.identity == "held" and self.catalog_status is not None)
            or self.playback.reason not in {"partial_evidence", "input_restored"}
            or self.hass.loop.time() < max(self._retry_at, self._catalog_retry)
            or self._cached(item) is not None
        ):
            return
        self._catalog = self._entry.async_create_background_task(
            self.hass,
            self._enrich(item, self._boundary, self._catalog_key(item)),
            "Title Resolver Netflix catalog",
            eager_start=False,
        )

    def _current_item(
        self, item: Viewing, boundary: tuple[int, int], key: CatalogKey
    ) -> bool:
        if self._closed:
            return False
        self._update_context(self.hass.states.get(self.reference))
        return (
            self._boundary == boundary
            and self.playback.reason in {"partial_evidence", "input_restored"}
            and self.data.item is item
            and self._catalog_key(item) == key
            and not self.poll_error
        )

    async def _enrich(
        self, item: Viewing, boundary: tuple[int, int], key: CatalogKey
    ) -> None:
        try:
            if (
                not self._current_item(item, boundary, key)
                or self.hass.loop.time() < self._retry_at
            ):
                return
            language = self.hass.config.language
            metadata = await self._client.metadata(
                item, {"de": "de-DE", "en": "en-US"}.get(language, language)
            )
        except NetflixError as error:
            if isinstance(error, NetflixRateLimit):
                self._block_requests(error.delay)
                if self._poll is None and not self._closed:
                    self._schedule(error.delay)
            if self._current_item(item, boundary, key):
                if not isinstance(error, NetflixRateLimit):
                    self._catalog_retry = self.hass.loop.time() + 300
                self.catalog_status = (
                    "rate_limited"
                    if isinstance(error, NetflixRateLimit)
                    else "request_failed"
                )
                self.async_update_listeners()
        else:
            if not self._current_item(item, boundary, key):
                return
            if len(self._metadata) >= 128:
                self._metadata.pop(next(iter(self._metadata)))
            valid = self._compatible(item, metadata)
            self.catalog_status = "matched" if valid else "no_match"
            self._metadata[key] = CachedMetadata(
                metadata if valid else CatalogMetadata(),
                item.title,
                self.hass.loop.time() + (3600 if valid else 300),
            )
            enriched = self._with_metadata(item, metadata)
            if enriched != item:
                self.playback.item = enriched
                self.async_set_updated_data(self._observation())
            else:
                self.async_update_listeners()
        finally:
            self._catalog = None
            if (
                not self._closed
                and self.data.item is not item
                and self._boundary == boundary
            ):
                self._start_catalog()

    @staticmethod
    def _compatible(item: Viewing, metadata: CatalogMetadata) -> bool:
        return bool(
            metadata.content_type
            and (not item.content_type or item.content_type == metadata.content_type)
            and (not item.series_id or metadata.content_type == "tvshow")
            and (
                not item.season or not metadata.season or item.season == metadata.season
            )
            and (
                not item.episode
                or not metadata.episode
                or item.episode == metadata.episode
            )
        )

    @staticmethod
    def _with_metadata(item: Viewing, metadata: CatalogMetadata) -> Viewing:
        if not NetflixCoordinator._compatible(item, metadata):
            return item
        return replace(
            item,
            title=metadata.title or item.title,
            content_type=metadata.content_type or item.content_type,
            season=metadata.season or item.season,
            episode=metadata.episode or item.episode,
        )
