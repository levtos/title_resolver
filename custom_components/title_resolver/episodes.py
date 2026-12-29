"""Find TMDB season and episode of a numbered broadcast by its first airing.

The number a TV reports counts differently than TMDB, so it never proves
anything. The ARD guide of past days does: a rerun carries the subtitle of the
first airing, and TMDB knows which episode ran on that day.
"""

import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .mediathek import BERLIN, TOLERANCE, Mediathek, Programme, guide_day, plain
from .tmdb import FOUND_TTL, TmdbAuthError, TmdbClient, TmdbError

_LOGGER = logging.getLogger(__name__)

# How far back the index reaches; ARD itself may offer less.
DAYS_BACK = 35
# With less history "no earlier airing" says nothing.
MIN_DAYS = 14
# Seconds between two guide requests while the index is filled.
GAP = 2
# Seconds until today's guide is read again, and until a new try.
FRESH = 3600
FAILED = 300
UNPROVEN = 3600
MAX_ANSWERS = 50


@dataclass(frozen=True, slots=True)
class Airing:
    """One past or coming broadcast; texts are kept as fingerprints only."""

    show: str
    subtitle: str
    synopsis: str
    channel: str
    start: datetime

    @property
    def day(self) -> date:
        return self.start.astimezone(BERLIN).date()


@dataclass(frozen=True, slots=True)
class Answer:
    """What is known about one numbered broadcast."""

    reason: str
    season: int | None = None
    episode: int | None = None
    first_aired: date | None = None


def fingerprint(text: str | None) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12] if text else ""


def _same_slot(one: Airing, other: Airing) -> bool:
    """Whether both ran on the same channel at about the same time of day."""
    if one.channel != other.channel:
        return False
    first, second = one.start.astimezone(BERLIN), other.start.astimezone(BERLIN)
    apart = abs((first.hour - second.hour) * 60 + first.minute - second.minute) % (
        24 * 60
    )
    return timedelta(minutes=min(apart, 24 * 60 - apart)) <= TOLERANCE


def first_airing(rows: list[Airing], current: Airing, oldest: date) -> date | None:
    """Return the day this episode first ran, or None if that is not proven.

    rows are all airings of the show since oldest, current is one of them.
    """
    if (current.day - oldest).days < MIN_DAYS:
        return None
    by_subtitle: dict[str, list[Airing]] = {}
    for row in rows:
        by_subtitle.setdefault(row.subtitle, []).append(row)

    def tells_episodes_apart(subtitle: str) -> bool:
        found = by_subtitle.get(subtitle, [])
        if not subtitle or len({row.synopsis for row in found}) > 1:
            return False
        # One time slot shows an episode once; twice means two episodes.
        return not any(
            one.day != other.day and _same_slot(one, other)
            for index, one in enumerate(found)
            for other in found[index + 1 :]
        )

    def is_rerun(row: Airing) -> bool:
        return tells_episodes_apart(row.subtitle) and any(
            other.day < row.day for other in by_subtitle[row.subtitle]
        )

    if is_rerun(current):
        premiere = min(by_subtitle[current.subtitle], key=lambda row: row.start)
    else:
        premiere = current
        told_apart = tells_episodes_apart(current.subtitle)
        others = [
            row
            for row in rows
            if row.day == current.day
            and row != current
            and not (told_apart and row.subtitle == current.subtitle)
        ]
        if not all(is_rerun(row) for row in others):
            return None
    # A slot that shows reruns, or the very first day, may hide an earlier one.
    if premiere.day <= oldest or any(
        is_rerun(row) and _same_slot(row, premiere) for row in rows
    ):
        return None
    return premiere.day


class AirIndex:
    """Keep who ran when on Das Erste and WDR, loading each past day once."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str, mediathek: Mediathek
    ) -> None:
        self._hass = hass
        self._mediathek = mediathek
        self.store = index_store(hass, entry_id)
        self._days: dict[date, dict[str, Any]] = {}
        # Days ARD no longer has; only remembered until the next restart.
        self._gone: set[date] = set()
        self._last_request = float("-inf")
        self._unsaved = False

    async def async_load(self) -> None:
        try:
            saved = await self.store.async_load()
            for key, row in (saved or {}).get("days", {}).items():
                self._days[date.fromisoformat(key)] = {
                    "final": row["final"] is True,
                    "loaded": datetime.fromisoformat(row["loaded"]),
                    "rows": [
                        Airing(*item[:4], datetime.fromisoformat(item[4]))
                        for item in row["rows"]
                    ],
                }
        except (
            HomeAssistantError,
            OSError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ):
            _LOGGER.warning("Could not read the stored broadcast index")
            self._days = {}

    async def _save(self) -> None:
        if not self._unsaved:
            return
        days = {
            day.isoformat(): {
                "final": row["final"],
                "loaded": row["loaded"].isoformat(),
                "rows": [
                    [
                        item.show,
                        item.subtitle,
                        item.synopsis,
                        item.channel,
                        item.start.isoformat(),
                    ]
                    for item in row["rows"]
                ],
            }
            for day, row in self._days.items()
        }
        try:
            await self.store.async_save({"days": days})
            self._unsaved = False
        except HomeAssistantError, OSError:
            _LOGGER.warning("Could not store the broadcast index")

    async def update(self, today: date) -> None:
        """Add the missing days, newest first, one request at a time."""
        oldest = today - timedelta(days=DAYS_BACK)
        old = [day for day in self._days if day < oldest]
        for day in old:
            del self._days[day]
        self._unsaved |= bool(old)
        try:
            await self._fill(today)
        except Exception:
            # Keep what was read; a cancelled update writes nothing.
            await self._save()
            raise
        await self._save()

    async def _fill(self, today: date) -> None:
        for back in range(DAYS_BACK + 1):
            day = today - timedelta(days=back)
            if day in self._gone:
                return
            if row := self._days.get(day):
                age = dt_util.utcnow() - row["loaded"]
                if row["final"] or (not back and age < timedelta(seconds=FRESH)):
                    continue
            wait = self._last_request + GAP - self._hass.loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request = self._hass.loop.time()
            programmes = await self._mediathek.fetch_ard(day)
            if programmes:
                self._days[day] = {
                    "final": back > 0,
                    "loaded": dt_util.utcnow(),
                    "rows": [_airing(channel, item) for channel, item in programmes],
                }
            elif not back:
                raise ValueError("No guide for today")
            elif row:
                # Keep what was read while it was still today.
                row["final"] = True
            else:
                self._gone.add(day)
                return
            self._unsaved = True

    def window(self, today: date) -> tuple[list[Airing], date]:
        """Return all airings of the unbroken run of days that ends today."""
        rows: list[Airing] = []
        day = today
        while day in self._days:
            rows.extend(self._days[day]["rows"])
            day -= timedelta(days=1)
        return rows, day + timedelta(days=1)


def _airing(channel: str, item: Programme) -> Airing:
    return Airing(
        plain(item.title),
        fingerprint(item.subtitle),
        fingerprint(item.description),
        channel,
        item.start,
    )


class EpisodeFinder:
    """Prove season and episode, and remember what was once proven."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: TmdbClient | None,
        mediathek: Mediathek,
        changed: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._client = client
        self._changed = changed
        self._index = AirIndex(hass, entry.entry_id, mediathek)
        self._store = episode_store(hass, entry.entry_id)
        # "series id|TV number" to the proven season and episode.
        self._known: dict[str, dict[str, Any]] = {}
        # Per broadcast: the answer and the loop time until which it holds.
        self._answers: dict[tuple, tuple[Answer, float]] = {}
        self._task: asyncio.Task | None = None
        self._rejected = False
        self._failing = False
        self._closed = False

    async def async_load(self) -> None:
        if self._client is None:
            # Without a token there is no license to keep earlier results.
            await self._store.async_remove()
            await self._index.store.async_remove()
            return
        await self._index.async_load()
        try:
            saved = await self._store.async_load()
        except HomeAssistantError, OSError:
            _LOGGER.warning("Could not read the remembered episodes")
            saved = None
        known = saved.get("episodes") if isinstance(saved, dict) else None
        if isinstance(known, dict):
            self._known = {key: row for key, row in known.items() if _valid_known(row)}
        if self._purge():
            await self._save()
        self._entry.async_on_unload(
            async_track_time_interval(self._hass, self._async_purge, timedelta(days=1))
        )

    @callback
    def stop(self) -> None:
        self._closed = True
        if self._task:
            self._task.cancel()

    def _purge(self) -> bool:
        now = dt_util.utcnow()
        expired = [key for key, row in self._known.items() if _expired(row, now)]
        for key in expired:
            del self._known[key]
        return bool(expired)

    async def _async_purge(self, _now: datetime) -> None:
        if self._purge():
            await self._save()

    async def _save(self) -> None:
        try:
            await self._store.async_save({"episodes": self._known})
        except HomeAssistantError, OSError:
            _LOGGER.warning("Could not store the remembered episodes")

    def answer(
        self,
        series_id: int,
        number: int,
        start: datetime | None,
        guide: str | None,
        programme: Programme | None,
    ) -> Answer:
        """Tell what is known; guide says how far the channel's guide is."""
        found = self._answers.get((series_id, number, start))
        current = found[0] if found else None
        if current and (current.season is not None or current.reason == "conflict"):
            return Answer("ambiguous") if current.reason == "conflict" else current
        row = self._known.get(f"{series_id}|{number}")
        if row and not _expired(row, dt_util.utcnow()):
            return Answer(
                "remembered",
                row["season"],
                row["episode"],
                date.fromisoformat(row["first_aired"]),
            )
        if current:
            return current
        if programme or guide == "pending":
            return Answer("pending")
        return Answer("no_guide")

    @callback
    def watch(
        self,
        series_id: int,
        number: int,
        start: datetime,
        programme: Programme,
        channel: str,
    ) -> None:
        """Try to prove the episode of a broadcast that the ARD guide knows."""
        if self._client is None or self._closed or self._rejected or self._task:
            return
        key = (series_id, number, start)
        if (found := self._answers.get(key)) and self._hass.loop.time() < found[1]:
            return
        self._task = self._entry.async_create_background_task(
            self._hass,
            self._prove(key, programme, channel),
            "Title Resolver episode",
            eager_start=False,
        )

    async def _prove(self, key: tuple, programme: Programme, channel: str) -> None:
        series_id, number, _ = key
        hold = float(UNPROVEN)
        answer = Answer("ambiguous")
        try:
            today = guide_day(programme.start)
            await self._index.update(today)
            rows, oldest = self._index.window(today)
            show = plain(programme.title)
            rows = [row for row in rows if row.show == show]
            current = next(
                (
                    row
                    for row in rows
                    if row.channel == channel and row.start == programme.start
                ),
                None,
            )
            if current is None:
                answer = Answer("no_guide")
            elif day := first_airing(rows, current, oldest):
                answer = await self._episode_on(series_id, day)
                if answer.season is not None:
                    hold = float("inf")
                    answer = await self._remember(f"{series_id}|{number}", answer)
        except TmdbAuthError:
            self._rejected = True
            answer = Answer("pending")
        except TmdbError as error:
            answer, hold = Answer("pending"), max(FAILED, error.delay)
        except Exception as error:
            # An extra: whatever goes wrong only leaves season and episode empty.
            if not self._failing:
                self._failing = True
                _LOGGER.warning(
                    "Could not look up the episode (%s)", type(error).__name__
                )
            answer, hold = Answer("no_guide"), FAILED
        else:
            self._failing = False
        finally:
            self._task = None
        self._answers.pop(key, None)
        self._answers[key] = (answer, self._hass.loop.time() + hold)
        while len(self._answers) > MAX_ANSWERS:
            del self._answers[next(iter(self._answers))]
        if not self._closed:
            self._changed()

    async def _episode_on(self, series_id: int, day: date) -> Answer:
        """TMDB must know exactly one episode of that day."""
        seasons = await self._client.seasons(series_id)
        started = sorted(
            (
                number
                for number, start in seasons.items()
                if number and (start is None or start <= day)
            ),
            key=lambda number: (seasons[number] or date.min, number),
        )
        # The newest season, its predecessor in case both overlap, and specials.
        wanted = started[-2:] + ([0] if 0 in seasons else [])
        found = [
            (season, episode)
            for season in wanted
            for episode, aired in await self._client.air_dates(series_id, season)
            if aired == day
        ]
        if len(found) != 1:
            return Answer("ambiguous" if found else "not_found", first_aired=day)
        return Answer("matched", *found[0], first_aired=day)

    async def _remember(self, key: str, answer: Answer) -> Answer:
        before = self._known.pop(key, None)
        if before and (before["season"], before["episode"]) != (
            answer.season,
            answer.episode,
        ):
            # Two proofs that disagree prove nothing.
            await self._save()
            return Answer("conflict")
        self._known[key] = {
            "season": answer.season,
            "episode": answer.episode,
            "first_aired": answer.first_aired.isoformat(),
            "checked_at": dt_util.utcnow().isoformat(),
        }
        await self._save()
        return answer


def _valid_known(row: Any) -> bool:
    try:
        date.fromisoformat(row["first_aired"])
        return type(row["season"]) is int and type(row["episode"]) is int
    except KeyError, TypeError, ValueError:
        return False


def _expired(row: dict[str, Any], now: datetime) -> bool:
    checked = dt_util.parse_datetime(str(row.get("checked_at", "")))
    return (
        checked is None
        or checked.tzinfo is None
        or not now - FOUND_TTL < checked <= now
    )


def index_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"title_resolver.broadcasts.{entry_id}", atomic_writes=True)


def episode_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"title_resolver.episodes.{entry_id}", atomic_writes=True)
