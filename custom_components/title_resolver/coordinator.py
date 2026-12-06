"""Schedule authenticated history reads around local Netflix playback."""

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import datetime

from aiohttp import DummyCookieJar
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_COOKIE, CONF_PROFILE_ID, CONF_REFERENCE_ENTITY
from .netflix import (
    NetflixAuthError,
    NetflixClient,
    NetflixError,
    NetflixRateLimit,
    Viewing,
)
from .playback import Playback, context

_LOGGER = logging.getLogger(__name__)
START_POLL = 5
ACTIVE_POLL = 15
START_BURST = 20


@dataclass(frozen=True, slots=True)
class Observation:
    item: Viewing | None
    observed_at: datetime | None = None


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
        self.playback = Playback()
        self.data = Observation(None)
        self._timer: asyncio.TimerHandle | None = None
        self._poll: asyncio.Task | None = None
        self._catalog: asyncio.Task | None = None
        self._metadata: dict[str, tuple[int | None, int | None]] = {}
        self._catalog_retry = 0.0
        self._retry_at = 0.0
        self._failures = 0
        self._auth_failed = False
        self._closed = False

    @callback
    def async_start(self) -> None:
        """Listen to Apple TV state changes and start a baseline if appropriate."""
        self._entry.async_on_unload(self.async_stop)
        if not self.reference:
            return
        self._entry.async_on_unload(
            async_track_state_change_event(
                self.hass, self.reference, self._reference_changed
            )
        )
        self._update_context(
            context(self.hass.states.get(self.reference)), startup=True
        )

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
        self._update_context(context(event.data["new_state"]))

    @callback
    def _update_context(
        self, selected: tuple[str, str | None], *, startup: bool = False
    ) -> None:
        if not self.playback.change(*selected, dt_util.utcnow(), startup=startup):
            return
        if self.playback.item is None:
            self.async_set_updated_data(Observation(None))
        self._schedule(0)

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _should_poll(self) -> bool:
        return not (self._closed or self._auth_failed) and (
            self.playback.phase == "playing"
            or self.playback.phase == "menu"
            and self.playback.needs_baseline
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
            started = self.playback.started
            recent = (
                started and (dt_util.utcnow() - started).total_seconds() < START_BURST
            )
            delay = START_POLL if recent else ACTIVE_POLL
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
            self._update_context(context(self.hass.states.get(self.reference)))
            if generation != self.playback.generation:
                return self.data
            if isinstance(error, NetflixAuthError):
                self._auth_failed = True
                self.playback.item = None
                self.data = Observation(None)
                raise ConfigEntryAuthFailed("Renew the Netflix web session") from None
            self._failures += 1
            delay = (
                error.delay
                if isinstance(error, NetflixRateLimit)
                else min(300, 15 * 2 ** min(5, self._failures - 1))
            )
            self._retry_at = max(self._retry_at, self.hass.loop.time() + delay)
            raise UpdateFailed(str(error), retry_after=delay) from None

        # HA may have written the new state before delivering the queued callback.
        self._update_context(context(self.hass.states.get(self.reference)))
        if generation != self.playback.generation:
            return self.data
        self._failures = 0
        now = dt_util.utcnow()
        if self.playback.observe(item, now):
            return Observation(item, now)
        return self.data

    @callback
    def _start_catalog(self) -> None:
        item = self.data.item
        if (
            not item
            or not item.series_id
            or (item.season and item.episode)
            or self._closed
        ):
            return
        if item.content_id in self._metadata:
            self._apply_numbers(item, self._metadata[item.content_id])
        elif self._catalog is None and self.hass.loop.time() >= self._catalog_retry:
            self._catalog = self._entry.async_create_background_task(
                self.hass,
                self._enrich(item, self.playback.generation),
                "Title Resolver Netflix catalog",
                eager_start=False,
            )

    async def _enrich(self, item: Viewing, generation: int) -> None:
        try:
            numbers = await self._client.episode_numbers(
                item.series_id, item.content_id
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
            self._metadata[item.content_id] = numbers
            self._update_context(context(self.hass.states.get(self.reference)))
            if generation == self.playback.generation:
                self._apply_numbers(item, numbers)
        finally:
            self._catalog = None

    @callback
    def _apply_numbers(
        self, item: Viewing, numbers: tuple[int | None, int | None]
    ) -> None:
        if self.data.item == item and any(numbers):
            self.async_set_updated_data(
                replace(
                    self.data,
                    item=replace(
                        item,
                        season=numbers[0] or item.season,
                        episode=item.episode or numbers[1],
                    ),
                )
            )
