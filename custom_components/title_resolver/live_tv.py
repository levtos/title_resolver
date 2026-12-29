"""Name the broadcast on the TV: asked from an LG, looked up for a Philips."""

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import CONF_TMDB_TOKEN
from .live_tmdb import LiveMatch, Match
from .mediathek import Mediathek, Programme

_LOGGER = logging.getLogger(__name__)

APP_ID = "com.webos.app.livetv"
APP_NAME = "Live-TV"
# Integrations whose TVs can be followed.
PHILIPS = "philips_js"
TV_PLATFORMS = ("webostv", PHILIPS)
# webostv reports more than "on" once the TV sends a media status.
ON_STATES = frozenset({"on", "playing", "paused", "idle"})
INTERVAL = 30
AFTER_END = 2
SWITCH_RETRY = 2
TIMEOUT = 10
# From this length on, a number that looks like a year is one.
FILM_SECONDS = 70 * 60
NUMBERED = re.compile(r"(.*\S)\s*\(([0-9]{1,6})\)")


@dataclass(frozen=True, slots=True)
class Broadcast:
    """What the TV shows; series and episode only when the title proves them."""

    channel_id: str | None = None
    channel: str | None = None
    raw_title: str | None = None
    description: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    series: str | None = None
    episode: int | None = None
    observed_at: datetime | None = None
    # Why there is no title.
    reason: str | None = None

    @property
    def title(self) -> str | None:
        return self.raw_title if self.episode is None else f"Folge {self.episode}"


def split_title(
    title: str, duration: float | None, this_year: int
) -> tuple[str | None, int | None]:
    """Return series and episode for a title ending in a number in brackets."""
    if not (match := NUMBERED.fullmatch(title)):
        return None, None
    number = int(match[2])
    # Without a duration a year stays undecided, so the title stays whole.
    if 1900 <= number <= this_year + 1 and (
        duration is None or duration >= FILM_SECONDS
    ):
        return None, None
    return match[1], number


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _time(value: object) -> datetime | None:
    """Read the UTC notation "year,month,day,hour,minute,second"."""
    try:
        year, month, day, hour, minute, second = map(int, str(value).split(","))
        return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except ValueError, OverflowError:
        return None


def _duration(
    value: object, start: datetime | None, end: datetime | None
) -> float | None:
    if isinstance(value, int | float) and value > 0:
        return value
    return (end - start).total_seconds() if start and end and end > start else None


class LiveTV:
    """Poll the TV only while it shows Live-TV, never twice at the same time."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, reference: str) -> None:
        self.reference = reference
        self.active = False
        self.broadcast = Broadcast(reason="not_live_tv")
        self._hass = hass
        self._entry = entry
        self._publish: Callable[[], None] = lambda: None
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._expiry: CALLBACK_TYPE | None = None
        self._task: asyncio.Task | None = None
        # Answers of an earlier visit to Live-TV do not count.
        self._generation = 0
        self._switched = False
        self._failing = False
        self._closed = False
        # The channel name the TV entity last reported.
        self._tv_channel: str | None = None
        self._mediathek = Mediathek(hass, entry, self._guide_changed)
        self._tmdb = LiveMatch(
            hass,
            entry,
            entry.options.get(CONF_TMDB_TOKEN),
            self._mediathek,
            self._guide_changed,
        )

    async def async_load(self) -> None:
        """Read the stored TMDB results before the first broadcast."""
        await self._tmdb.async_load()

    @property
    def programme(self) -> Programme | None:
        """Return the guide entry of the broadcast that is shown."""
        shown = self.broadcast
        return self._mediathek.find(shown.channel, shown.raw_title, shown.start)

    @property
    def tmdb(self) -> Match:
        """Return what TMDB knows about the broadcast that is shown."""
        shown = self.broadcast
        start, end = shown.start, shown.end
        return self._tmdb.match(
            shown.series or shown.raw_title,
            shown.episode,
            shown.channel,
            start,
            (end - start).total_seconds() if start and end and end > start else None,
            self.programme,
        )

    @callback
    def _watch_guide(self) -> None:
        shown = self.broadcast
        self._mediathek.watch(shown.channel, shown.raw_title, shown.start)
        self._tmdb.watch(
            shown.series or shown.raw_title,
            shown.episode,
            shown.channel,
            shown.start,
            self.programme,
        )

    @callback
    def _guide_changed(self) -> None:
        if not self._closed and self.active:
            self._watch_guide()
            self._publish()

    @callback
    def async_start(self, publish: Callable[[], None]) -> CALLBACK_TYPE:
        """Follow the TV and return the function that stops all of it."""
        self._publish = publish
        self._unsubscribe = async_track_state_change_event(
            self._hass, self.reference, self._changed
        )
        self._follow(self._hass.states.get(self.reference))
        return self._stop

    @callback
    def _stop(self) -> None:
        self._closed = True
        self._cancel_timer()
        self._cancel_expiry()
        self._mediathek.stop()
        self._tmdb.stop()
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        if self._task:
            self._task.cancel()

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        self._follow(event.data["new_state"])

    @callback
    def _follow(self, state: State | None) -> None:
        # The TV reports assumed_state while the picture runs, so that is no
        # reason to distrust it. A restored state is "unavailable" anyway.
        active = bool(state and state.state in ON_STATES and self._shows_live_tv(state))
        channel = _text(state.attributes.get("media_title")) if active else None
        if active == self.active:
            # The TV names the channel on every switch, though not at all times.
            if not channel or channel == self._tv_channel:
                return
            self._tv_channel = channel
            if channel == self.broadcast.channel:
                return
        else:
            self.active = active
            self._tv_channel = channel
        self._generation += 1
        self._switched = False
        self._cancel_timer()
        self._cancel_expiry()
        self.broadcast = Broadcast(
            channel=channel, reason="pending" if active else "not_live_tv"
        )
        # Nothing of the old channel is left to look up.
        self._watch_guide()
        self._publish()
        self._schedule(0)

    def _shows_live_tv(self, state: State) -> bool:
        return state.attributes.get("app_id") == APP_ID

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _cancel_expiry(self) -> None:
        if self._expiry:
            self._expiry()
            self._expiry = None

    @callback
    def _schedule(self, delay: float) -> None:
        self._cancel_timer()
        if self._closed or not self.active or self._task:
            return
        if delay <= 0:
            self._launch()
        else:
            self._timer = async_call_later(self._hass, delay, self._launch)

    @callback
    def _launch(self, _now: datetime | None = None) -> None:
        self._timer = None
        if self._closed or not self.active or self._task:
            return
        # A kept title must not outlive its broadcast while a request hangs.
        self._cancel_expiry()
        end = self.broadcast.end
        if end and end > dt_util.utcnow():
            self._expiry = async_track_point_in_utc_time(self._hass, self._expired, end)
        self._task = self._entry.async_create_background_task(
            self._hass, self._poll(), "Title Resolver Live-TV", eager_start=False
        )

    async def _poll(self) -> None:
        generation = self._generation
        delay: float = INTERVAL
        try:
            delay = await self._read(generation)
        finally:
            self._task = None
            # Back on Live-TV while the old request ran: ask again at once.
            self._schedule(delay if generation == self._generation else 0)

    async def _command(self, command: str) -> dict[str, Any]:
        async with asyncio.timeout(TIMEOUT):
            response = await self._hass.services.async_call(
                "webostv",
                "command",
                {"entity_id": self.reference, "command": command},
                blocking=True,
                return_response=True,
            )
        data = (response or {}).get(self.reference)
        if not isinstance(data, dict):
            raise ValueError("No answer from the TV")
        return data

    async def _read(self, generation: int) -> float:
        """Read channel and broadcast and return the seconds until the next read."""
        channel_id = name = None
        try:
            channel = await self._command("tv/getCurrentChannel")
            if not (channel_id := _text(channel.get("channelId"))):
                raise ValueError("No channel")
            name = _text(channel.get("channelName"))
            if generation != self._generation:
                return 0
            program = await self._command("tv/getChannelCurrentProgramInfo")
        except Exception as error:
            # Whatever the TV or its integration raises stays in this source.
            if generation != self._generation:
                return 0
            return self._failed(error, channel_id, name)
        if generation != self._generation:
            return 0
        if (other := _text(program.get("channelId"))) and other != channel_id:
            # Switched between the two requests: ask once more, shortly.
            retried, self._switched = self._switched, True
            return INTERVAL if retried else SWITCH_RETRY
        self._switched = False
        self._failing = False
        self._cancel_expiry()
        self._show(
            self._broadcast(
                channel_id, name or _text(program.get("channelName")), program
            )
        )
        self._watch_guide()
        return self._next_delay()

    def _broadcast(
        self, channel_id: str, channel: str | None, program: dict[str, Any]
    ) -> Broadcast:
        if not (title := _text(program.get("programName"))):
            return Broadcast(channel_id, channel, reason="no_program")
        start, end = _time(program.get("startTime")), _time(program.get("endTime"))
        return self._titled(
            channel_id,
            channel,
            title,
            _text(program.get("description")),
            start,
            end,
            _duration(program.get("duration"), start, end),
        )

    def _titled(
        self,
        channel_id: str | None,
        channel: str | None,
        title: str,
        description: str | None,
        start: datetime | None,
        end: datetime | None,
        duration: float | None,
    ) -> Broadcast:
        series, episode = split_title(title, duration, dt_util.now().year)
        found = Broadcast(
            channel_id,
            channel,
            title,
            description,
            start,
            end,
            series,
            episode,
            dt_util.utcnow(),
        )
        # The same broadcast keeps the time it was first seen.
        same = replace(found, observed_at=self.broadcast.observed_at)
        return self.broadcast if same == self.broadcast else found

    def _failed(
        self, error: Exception, channel_id: str | None, channel: str | None
    ) -> float:
        if not self._failing:
            self._failing = True
            _LOGGER.warning(
                "Could not read the Live-TV broadcast (%s)", type(error).__name__
            )
        current = self.broadcast
        if channel_id and channel_id != current.channel_id:
            # Another channel is on; a kept title would belong to the old one.
            self._cancel_expiry()
            self._show(Broadcast(channel_id, channel, reason="request_failed"))
        elif not current.raw_title:
            self._show(replace(current, reason="request_failed"))
        elif not current.end or current.end <= dt_util.utcnow():
            self._drop_title()
        return self._next_delay()

    @callback
    def _expired(self, _now: datetime) -> None:
        self._expiry = None
        self._drop_title()

    @callback
    def _drop_title(self) -> None:
        self._show(
            Broadcast(
                self.broadcast.channel_id,
                self.broadcast.channel,
                reason="request_failed",
            )
        )

    @callback
    def _show(self, broadcast: Broadcast) -> None:
        if broadcast != self.broadcast:
            self.broadcast = broadcast
            self._publish()

    def _next_delay(self) -> float:
        if end := self.broadcast.end:
            left = (end - dt_util.utcnow()).total_seconds()
            if left > 0:
                return min(INTERVAL, left + AFTER_END)
        return INTERVAL


class GuideLiveTV(LiveTV):
    """A TV that only names the channel; the broadcaster's guide names the rest."""

    def _shows_live_tv(self, state: State) -> bool:
        return state.attributes.get("media_content_type") == "channel"

    async def _read(self, generation: int) -> float:
        channel = self._tv_channel
        try:
            found = await self._mediathek.current(channel, dt_util.utcnow())
        except Exception as error:
            if generation != self._generation:
                return 0
            return self._failed(error, channel, channel)
        if generation != self._generation:
            return 0
        self._failing = False
        self._cancel_expiry()
        self._show(
            self._titled(
                channel,
                channel,
                found.title,
                found.description,
                found.start,
                found.end,
                _duration(None, found.start, found.end),
            )
            if found
            else Broadcast(channel, channel, reason="no_program")
        )
        self._watch_guide()
        return self._next_delay()


def live_tv(hass: HomeAssistant, entry: ConfigEntry, reference: str) -> LiveTV:
    """Pick the source that fits the integration of the selected TV."""
    registered = er.async_get(hass).async_get(reference)
    philips = registered is not None and registered.platform == PHILIPS
    return (GuideLiveTV if philips else LiveTV)(hass, entry, reference)
