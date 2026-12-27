"""Own optional diagnostics, time-range storage and bounded TMDB requests."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_TMDB_TOKEN
from .insights import AD_LIMIT, RETENTION, NetflixInsights, Period, SeasonKey
from .netflix import Viewing
from .session import Signal
from .tmdb import FOUND_TTL, Episode, TmdbAuthError, TmdbClient, TmdbError

_LOGGER = logging.getLogger(__name__)
SAVE_INTERVAL = timedelta(minutes=1)
SEASON_CACHE_LIMIT = 128


def period_store(hass: HomeAssistant, entry_id: str) -> Store[list[list[str]]]:
    return Store(hass, 1, f"title_resolver.play_periods.{entry_id}", atomic_writes=True)


class InsightsRuntime:
    """Keep diagnostics I/O and failures outside the history coordinator."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        series_id: Callable[[Viewing], int | None],
        changed: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._series_id = series_id
        self._changed = changed
        self._model = NetflixInsights()
        token = entry.options.get(CONF_TMDB_TOKEN)
        self._client = (
            TmdbClient(async_get_clientsession(hass), token) if token else None
        )
        self._store = period_store(hass, entry.entry_id)
        self._seasons: dict[
            tuple[SeasonKey, str], tuple[dict[int, Episode], datetime]
        ] = {}
        self._retry_at: dict[tuple[SeasonKey, str], datetime] = {}
        self._season_task: asyncio.Task | None = None
        self._load_task: asyncio.Task | None = None
        self._write_task: asyncio.Task | None = None
        self._write_lock = asyncio.Lock()
        self._saved: list[list[str]] = []
        self._next_save: datetime | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._notification: asyncio.Handle | None = None
        self._ready = False
        self._closed = False
        self._failed = False
        self.attributes: dict[str, Any] = {}

    @callback
    def start(self) -> None:
        self._load_task = self._entry.async_create_background_task(
            self._hass, self._load(), "Title Resolver play periods", eager_start=False
        )
        self._entry.async_on_unload(
            self._hass.async_add_shutdown_job(HassJob(self.async_flush))
        )

    @callback
    def stop(self) -> None:
        self._closed = True
        if self._timer:
            self._timer()
        if self._notification:
            self._notification.cancel()
        for task in (self._load_task, self._season_task, self._write_task):
            if task:
                task.cancel()

    def _publish(self, attributes: dict[str, Any]) -> None:
        if attributes == self.attributes:
            return
        self.attributes = attributes
        if self._notification is None and not self._closed:
            self._notification = self._hass.loop.call_soon(self._notify)

    def _notify(self) -> None:
        self._notification = None
        if not self._closed:
            self._changed()

    def _fail(self) -> None:
        self._failed = True
        if self._timer:
            self._timer()
            self._timer = None
        _LOGGER.warning("Netflix playback diagnostics could not be updated")
        self._publish({})

    async def _load(self) -> None:
        try:
            saved = await self._store.async_load()
            if self._closed:
                return
            now = dt_util.utcnow()
            current = self._model.periods
            limit = current[0][0] if current else self._model.started or now
            if saved is not None:
                if not isinstance(saved, list):
                    raise ValueError("Invalid playback ranges")
                self._saved = saved
                self._model.periods = self._decode(saved, limit, now) + current
            self._ready = True
            self._next_save = now
            self.update(now)
        except Exception:
            self._fail()
        finally:
            self._load_task = None

    @staticmethod
    def _decode(saved: list[list[str]], limit: datetime, now: datetime) -> list[Period]:
        ranges: list[Period] = []
        for start_text, end_text in saved:
            start = datetime.fromisoformat(start_text)
            end = datetime.fromisoformat(end_text)
            if start.tzinfo is None or end.tzinfo is None:
                raise ValueError("Missing timezone on playback range")
            start, end = max(start, now - RETENTION), min(end, limit)
            if start < end:
                ranges.append((start, end))
        merged: list[Period] = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1]:
                start = merged[-1][0]
                end = max(end, merged.pop()[1])
            merged.append((start, end))
        return merged

    async def async_flush(self) -> None:
        """Persist only bounded start and end times, with writes serialized."""
        try:
            if self._load_task is not None:
                await asyncio.shield(self._load_task)
            if not self._ready or self._failed:
                return
            async with self._write_lock:
                data = [
                    [start.isoformat(), end.isoformat()]
                    for start, end in self._model.snapshot(dt_util.utcnow())
                ]
                if data != self._saved:
                    await self._store.async_save(data)
                    self._saved = data
        except Exception:
            self._fail()

    async def _write(self) -> None:
        try:
            await self.async_flush()
        finally:
            self._write_task = None

    @callback
    def update(
        self,
        now: datetime,
        *,
        signal: Signal | None = None,
        boundary: tuple[int, int] | None = None,
        page: Viewing | None = None,
        confirmed: Viewing | None = None,
    ) -> None:
        if self._closed or self._failed:
            return
        try:
            closed = (
                signal is not None
                and boundary is not None
                and self._model.feed(signal, boundary, now)
            )
            if page or confirmed:
                self._model.history(page, confirmed, now)
            self._model.age_interruption(now)
            if not self._ready:
                return
            episodes = self._episodes(now)
            previous = self._model.comparison_season
            self._publish(
                self._model.attributes(
                    episodes,
                    now,
                    comparison_episodes=self._cached(self._cache_key(previous), now)
                    if previous
                    else None,
                )
            )
            self._maintain_store(now, closed)
        except Exception:
            self._fail()

    def _maintain_store(self, now: datetime, closed: bool) -> None:
        model = self._model
        if self._next_save <= now or closed:
            if self._write_task is None:
                self._next_save = now + SAVE_INTERVAL
                self._write_task = self._entry.async_create_background_task(
                    self._hass,
                    self._write(),
                    "Title Resolver save play periods",
                    eager_start=False,
                )
        deadlines = []
        if model.started or self._write_task:
            deadlines.append(self._next_save)
        if model.periods:
            deadlines.append(max(self._next_save, model.periods[0][1] + RETENTION))
        if model.interruption == "likely_ad":
            deadlines.append(model.since + AD_LIMIT + timedelta(milliseconds=1))
        if self._timer:
            self._timer()
            self._timer = None
        if deadlines:
            self._timer = async_track_point_in_utc_time(
                self._hass, self._tick, max(now + timedelta(seconds=1), min(deadlines))
            )

    @callback
    def _tick(self, now: datetime) -> None:
        self._timer = None
        self.update(now)

    def _episodes(self, now: datetime) -> dict[int, Episode]:
        item = self._model.confirmed
        key = self._model.resolve(self._series_id(item) if item else None, now)
        if key is None or self._client is None:
            return {}
        cache_key = self._cache_key(key)
        if (cached := self._cached(cache_key, now)) is not None:
            return cached
        if (
            self._model.started is not None
            and self._season_task is None
            and self._retry_at.get(cache_key, now) <= now
        ):
            self._season_task = self._entry.async_create_background_task(
                self._hass,
                self._load_season(cache_key),
                "Title Resolver TMDB season",
                eager_start=False,
            )
        return {}

    def _cache_key(self, key: SeasonKey) -> tuple[SeasonKey, str]:
        language = self._hass.config.language
        return key, {"de": "de-DE", "en": "en-US"}.get(language, language)

    def _cached(
        self, key: tuple[SeasonKey, str], now: datetime
    ) -> dict[int, Episode] | None:
        if (cached := self._seasons.get(key)) is not None and cached[1] > now:
            return cached[0]
        return None

    async def _load_season(self, cache_key: tuple[SeasonKey, str]) -> None:
        (series_id, number), language = cache_key
        try:
            episodes = await self._client.season(series_id, number, language)
        except TmdbAuthError:
            self._client = None
        except TmdbError as error:
            if len(self._retry_at) >= SEASON_CACHE_LIMIT:
                self._retry_at.pop(next(iter(self._retry_at)))
            self._retry_at[cache_key] = dt_util.utcnow() + timedelta(
                seconds=max(300, error.delay)
            )
        except Exception:
            self._fail()
        else:
            self._retry_at.pop(cache_key, None)
            if len(self._seasons) >= SEASON_CACHE_LIMIT:
                self._seasons.pop(next(iter(self._seasons)))
            self._seasons[cache_key] = episodes, dt_util.utcnow() + FOUND_TTL
        finally:
            self._season_task = None
        self.update(dt_util.utcnow())
