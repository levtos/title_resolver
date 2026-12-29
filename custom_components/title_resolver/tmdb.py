"""Look up film or series and the poster of a title, at most once per title."""

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http import HTTPStatus
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from yarl import URL

from .apps import Kind
from .netflix import Viewing, _retry_after

_LOGGER = logging.getLogger(__name__)

API = URL("https://api.themoviedb.org/3")
IMAGES = "https://image.tmdb.org/t/p/w780"
POSTER = re.compile(r"/[A-Za-z0-9_-]{1,128}\.(?:jpg|png|webp)")
ATTRIBUTION = (
    "This product uses TMDB and the TMDB APIs but is not endorsed, certified, "
    "or otherwise approved by TMDB."
)
TOKEN = re.compile(r"[A-Za-z0-9._-]{20,4096}")
TIMEOUT = ClientTimeout(total=15)
RESPONSE_LIMIT = 2 * 1024 * 1024

STABLE_SECONDS = 10
# The TMDB terms forbid keeping any result for more than six months.
FOUND_TTL = timedelta(days=180)
MISSING_TTL = timedelta(days=7)
MAX_TITLES = 2000
MAX_DETAILS = 3
MIN_FILM_MINUTES = 40
SUBTITLE = re.compile(r" [-\N{EN DASH}] |: ")


class TmdbError(Exception):
    """The lookup could not be completed."""

    def __init__(self, delay: int = 0) -> None:
        super().__init__("The TMDB request could not be completed")
        self.delay = delay


class TmdbAuthError(TmdbError):
    """TMDB rejected the access token."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A title that is really playing and may be looked up."""

    app: str
    title: str
    content_id: str | None


@dataclass(frozen=True, slots=True)
class Result:
    """Exact matches as runtimes in minutes; None marks an unknown runtime."""

    movies: tuple[float | None, ...] = ()
    shows: tuple[float | None, ...] = ()
    episodes: bool = False
    short: bool = False
    movie_poster: str | None = None
    show_poster: str | None = None
    movie_id: int | None = None
    show_id: int | None = None


@dataclass(frozen=True, slots=True)
class Episode:
    """Localized episode metadata from one TMDB season."""

    title: str
    runtime_seconds: int | None


def short_title(title: str) -> str | None:
    """Return the part before the first subtitle separator."""
    head, *subtitle = SUBTITLE.split(title, maxsplit=1)
    return (head.strip() or None) if subtitle else None


def _valid_poster(value: Any) -> str | None:
    return value if isinstance(value, str) and POSTER.fullmatch(value) else None


def _poster(matches: list[dict[str, Any]]) -> str | None:
    """Several exact matches do not tell which poster is the right one."""
    return _valid_poster(matches[0].get("poster_path")) if len(matches) == 1 else None


def _valid_id(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(value)
    except TypeError, ValueError:
        return None


def _match_id(matches: list[dict[str, Any]]) -> int | None:
    return _valid_id(matches[0].get("id")) if len(matches) == 1 else None


def normalize(title: str) -> str:
    text = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", text).split()) or text.strip()


def _fits(minutes: float, runtimes: tuple[float | None, ...]) -> bool:
    return any(
        runtime is not None and abs(minutes - runtime) <= max(3, runtime * 0.05)
        for runtime in runtimes
    )


def _excluded(minutes: float, runtimes: tuple[float | None, ...]) -> bool:
    """Only complete runtimes can rule a side out."""
    return None not in runtimes and not _fits(minutes, runtimes)


def decide(result: Result, duration: float | None) -> tuple[Kind, str]:
    """Never guess: anything that is not clearly one side stays unknown."""
    minutes = duration / 60 if duration else None
    if not result.movies and not result.shows:
        return "unknown", "not_found"
    if not result.movies:
        return "tvshow", "short_title_match" if result.short else "title_match"
    if result.shows:
        if result.episodes:
            return "tvshow", "episode_change"
        if minutes is None:
            return "unknown", "ambiguous"
        if _fits(minutes, result.shows) and _excluded(minutes, result.movies):
            return "tvshow", "runtime"
        if not (_fits(minutes, result.movies) and _excluded(minutes, result.shows)):
            return "unknown", "ambiguous"
    # A trailer or clip carries the same title as its film.
    if minutes is None:
        return "unknown", "no_duration"
    if minutes < MIN_FILM_MINUTES:
        return "unknown", "too_short"
    return "movie", "runtime" if result.shows else "title_match"


class TmdbClient:
    """Send the token only as a header to the fixed HTTPS origin."""

    def __init__(self, session: ClientSession, token: str) -> None:
        self._session = session
        self._token = token

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict:
        try:
            async with self._session.request(
                "GET",
                API / path,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                },
                params=params,
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                if response.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                    raise TmdbAuthError
                if response.status == HTTPStatus.TOO_MANY_REQUESTS:
                    raise TmdbError(
                        _retry_after(response.headers.get("Retry-After", ""))
                    )
                if response.status != HTTPStatus.OK:
                    raise TmdbError
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > RESPONSE_LIMIT:
                        raise TmdbError
            payload = json.loads(body)
        except ClientError, TimeoutError, ValueError, RecursionError:
            raise TmdbError from None
        if not isinstance(payload, dict):
            raise TmdbError
        return payload

    async def check(self) -> None:
        """Raise TmdbAuthError only if TMDB itself rejects the token."""
        await self._get("authentication")

    async def season(
        self, series_id: int, season: int, language: str
    ) -> dict[int, Episode]:
        payload = await self._get(
            f"tv/{series_id}/season/{season}", {"language": language}
        )
        rows = payload.get("episodes")
        if not isinstance(rows, list):
            raise TmdbError
        episodes = {}
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or not (
                number := _valid_id(row.get("episode_number"))
            ):
                continue
            if number in seen:
                episodes.pop(number, None)
                continue
            seen.add(number)
            runtime = _valid_id(row.get("runtime"))
            name = row.get("name")
            episodes[number] = Episode(
                name.strip() if isinstance(name, str) else "",
                runtime * 60 if runtime else None,
            )
        return episodes

    async def seasons(self, series_id: int) -> dict[int, date | None]:
        """Return each season of a series with the day it started."""
        payload = await self._get(f"tv/{series_id}")
        rows = payload.get("seasons")
        if not isinstance(rows, list):
            raise TmdbError
        return {
            row["season_number"]: _date(row.get("air_date"))
            for row in rows
            if isinstance(row, dict)
            and type(row.get("season_number")) is int
            and row["season_number"] >= 0
        }

    async def air_dates(self, series_id: int, season: int) -> list[tuple[int, date]]:
        """Return the dated episodes of one season."""
        payload = await self._get(f"tv/{series_id}/season/{season}")
        rows = payload.get("episodes")
        if not isinstance(rows, list):
            raise TmdbError
        return [
            (number, aired)
            for row in rows
            if isinstance(row, dict)
            and (number := _valid_id(row.get("episode_number")))
            and (aired := _date(row.get("air_date")))
        ]

    async def _matches(
        self, kind: str, title: str, language: str, year: int | None = None
    ) -> list[dict[str, Any]]:
        params = {"query": title[:256], "language": language, "include_adult": "false"}
        if year:
            field = "primary_release_year" if kind == "movie" else "first_air_date_year"
            params[field] = str(year)
        payload = await self._get(f"search/{kind}", params)
        rows = payload.get("results")
        if not isinstance(rows, list):
            raise TmdbError
        fields = (
            ("title", "original_title")
            if kind == "movie"
            else ("name", "original_name")
        )
        wanted = normalize(title)
        return [
            row
            for row in rows
            if isinstance(row, dict)
            and type(row.get("id")) is int
            and any(
                isinstance(row.get(field), str) and normalize(row[field]) == wanted
                for field in fields
            )
        ]

    async def _runtimes(
        self, kind: str, matches: list[dict[str, Any]]
    ) -> tuple[float | None, ...]:
        runtimes: list[float | None] = []
        for match in matches[:MAX_DETAILS]:
            details = await self._get(f"{kind}/{match['id']}")
            values = [details.get("runtime")]
            if kind == "tv":
                listed = details.get("episode_run_time")
                last = details.get("last_episode_to_air")
                values = [
                    *(listed if isinstance(listed, list) else []),
                    last.get("runtime") if isinstance(last, dict) else None,
                ]
            known = [value for value in values if type(value) is int and value > 0]
            runtimes.extend(known or [None])
        if len(matches) > MAX_DETAILS:
            runtimes.append(None)
        return tuple(runtimes)

    async def lookup(
        self, title: str, language: str, year: int | None = None
    ) -> Result:
        """Search films and series; load runtimes only for a shared title."""
        movies = await self._matches("movie", title, language, year)
        shows = await self._matches("tv", title, language, year)
        metadata = {
            "movie_poster": _poster(movies),
            "show_poster": _poster(shows),
            "movie_id": _match_id(movies),
            "show_id": _match_id(shows),
        }
        if movies and shows:
            return Result(
                await self._runtimes("movie", movies),
                await self._runtimes("tv", shows),
                **metadata,
            )
        if movies or shows:
            return Result(
                (None,) if movies else (), (None,) if shows else (), **metadata
            )
        return await self._lookup_short(title, language, year)

    async def _lookup_short(
        self, title: str, language: str, year: int | None
    ) -> Result:
        """A shortened title only ever proves a series without a namesake film."""
        if (
            (short := short_title(title))
            and (shows := await self._matches("tv", short, language, year))
            and not await self._matches("movie", short, language, year)
        ):
            return Result(
                shows=(None,),
                short=True,
                show_poster=_poster(shows),
                show_id=_match_id(shows),
            )
        return Result()


def kind_store(
    hass: HomeAssistant, entry_id: str, name: str = "tmdb"
) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"title_resolver.{name}.{entry_id}", atomic_writes=True)


def _valid_runtimes(value: Any) -> bool:
    return isinstance(value, list) and all(
        item is None or (type(item) in (int, float) and item > 0) for item in value
    )


class KindLookup:
    """Keep results and run at most one lookup at a time, apart from playback."""

    STORE = "tmdb"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        token: str | None,
        changed: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._client = (
            TmdbClient(async_get_clientsession(hass), token) if token else None
        )
        self._changed = changed
        self._store = kind_store(hass, entry.entry_id, self.STORE)
        self._titles: dict[str, dict[str, Any]] = {}
        self._candidate: Candidate | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._task: asyncio.Task | None = None
        self._retry_at = 0.0
        self._failures = 0
        self._rejected = False
        self._closed = False

    async def async_load(self) -> None:
        if self._client is None:
            # Without a token there is no license to keep earlier results.
            await self._store.async_remove()
            return
        try:
            saved = await self._store.async_load()
        except HomeAssistantError, OSError:
            _LOGGER.warning("Could not read the stored TMDB results")
            saved = None
        titles = saved.get("titles") if isinstance(saved, dict) else None
        if isinstance(titles, dict):
            self._titles = {
                key: row
                for key, row in titles.items()
                if isinstance(row, dict)
                and _valid_runtimes(row.get("movies"))
                and _valid_runtimes(row.get("shows"))
                # Misses from before 0.6.2 were never searched by short title.
                and (row["movies"] or row["shows"] or "short" in row)
            }
        if self._purge():
            await self._save()
        self._entry.async_on_unload(
            async_track_time_interval(self._hass, self._async_purge, timedelta(days=1))
        )

    @callback
    def async_stop(self) -> None:
        self._closed = True
        self._cancel_timer()
        if self._task:
            self._task.cancel()

    @property
    def client(self) -> TmdbClient | None:
        return self._client

    @property
    def status(self) -> str:
        """Explain why a title has no result yet."""
        if self._client is None:
            return "no_key"
        if self._rejected:
            return "invalid_key"
        return "lookup_failed" if self._failures else "pending"

    def _key(self, title: str) -> str:
        return f"{self._hass.config.language}|{normalize(title)}"

    @staticmethod
    def _expired(row: dict[str, Any], now: datetime) -> bool:
        checked = dt_util.parse_datetime(str(row.get("checked_at", "")))
        ttl = FOUND_TTL if row["movies"] or row["shows"] else MISSING_TTL
        return (
            checked is None or checked.tzinfo is None or not now - ttl < checked <= now
        )

    def _purge(self) -> bool:
        now = dt_util.utcnow()
        expired = [key for key, row in self._titles.items() if self._expired(row, now)]
        for key in expired:
            del self._titles[key]
        return bool(expired)

    async def _async_purge(self, _now: datetime) -> None:
        if self._purge():
            await self._save()

    async def _save(self) -> None:
        try:
            await self._store.async_save({"titles": self._titles})
        except HomeAssistantError, OSError:
            _LOGGER.warning("Could not store the TMDB results")

    def _row(self, title: str) -> dict[str, Any] | None:
        row = self._titles.get(self._key(title))
        return row if row and not self._expired(row, dt_util.utcnow()) else None

    def result(self, title: str) -> Result | None:
        if self._client is None or (row := self._row(title)) is None:
            return None
        return Result(
            tuple(row["movies"]),
            tuple(row["shows"]),
            row.get("episodes") is True,
            row.get("short") is True,
            *map(_valid_poster, self._posters(row) or (None, None)),
        )

    @staticmethod
    def _posters(row: dict[str, Any]) -> list[Any] | None:
        """Return film and series poster; None marks a row from before 0.7.0."""
        posters = row.get("posters")
        return posters if isinstance(posters, list) and len(posters) == 2 else None

    def _complete(self, row: dict[str, Any] | None) -> bool:
        """Earlier hits are still valid, but need one more search for a poster."""
        return row is not None and (
            self._posters(row) is not None or not (row["movies"] or row["shows"])
        )

    def poster(self, title: str, kind: Kind) -> tuple[str | None, str]:
        """Return the poster for a title whose kind is known, and the reason."""
        result = self.result(title)
        if result is None or not self._complete(self._row(title)):
            return None, self.status
        path = result.movie_poster if kind == "movie" else result.show_poster
        return (f"{IMAGES}{path}", "found") if path else (None, "no_unique_poster")

    def tmdb_id(self, title: str, kind: Kind | None) -> int | None:
        """Return the cached unique identifier for the already resolved kind."""
        key = {"movie": "movie_id", "tvshow": "show_id"}.get(kind)
        if key and self._client and (row := self._row(title)):
            return _valid_id(row.get(key))
        return None

    def netflix_id(self, item: Viewing) -> int | None:
        """Netflix provides the kind, and TMDB knows a series by its name."""
        if item.content_type == "movie":
            return self.tmdb_id(item.title, "movie")
        if item.content_type == "tvshow" and item.series_title:
            return self.tmdb_id(item.series_title, "tvshow")
        return None

    @callback
    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _arm(self, delay: float) -> None:
        self._cancel_timer()
        self._timer = async_call_later(self._hass, delay, self._settled)

    @callback
    def watch(self, candidate: Candidate | None) -> None:
        """Wait until the same item has been playing for a moment."""
        if self._client is None or self._closed or candidate == self._candidate:
            return
        self._candidate = candidate
        self._cancel_timer()
        if candidate:
            self._arm(STABLE_SECONDS)

    @callback
    def _settled(self, _now: datetime) -> None:
        self._timer = None
        candidate = self._candidate
        if candidate is None or self._closed:
            return
        row = self._row(candidate.title)
        if row is not None and self._complete(row):
            if self._note_content(row, candidate):
                self._entry.async_create_background_task(
                    self._hass, self._save(), "Title Resolver TMDB store"
                )
                self._changed()
            return
        if self._rejected or self._task is not None:
            return  # A running lookup checks the current candidate when it ends.
        wait = self._retry_at - self._hass.loop.time()
        if wait > 0:
            self._arm(wait)
            return
        self._task = self._entry.async_create_background_task(
            self._hass,
            self._lookup(candidate),
            "Title Resolver TMDB lookup",
            eager_start=False,
        )

    @staticmethod
    def _note_content(row: dict[str, Any], candidate: Candidate) -> bool:
        """Two played items under one shared title are episodes, not a film."""
        if (
            not (row["movies"] and row["shows"])
            or not candidate.content_id
            or row.get("episodes")
        ):
            return False
        seen = [candidate.app, candidate.content_id]
        before = row.get("content")
        if before == seen:
            return False
        if isinstance(before, list) and before[:1] == seen[:1]:
            row["episodes"] = True
        else:
            row["content"] = seen
        return True

    async def _search(self, title: str, language: str) -> Result:
        return await self._client.lookup(title, language)

    async def _lookup(self, candidate: Candidate) -> None:
        try:
            language = self._hass.config.language
            key = self._key(candidate.title)
            result = await self._search(
                candidate.title, {"de": "de-DE", "en": "en-US"}.get(language, language)
            )
        except TmdbAuthError:
            self._rejected = True
            _LOGGER.warning("TMDB rejected the configured access token")
        except TmdbError as error:
            self._failures += 1
            delay = min(3600, 300 * 2 ** min(4, self._failures - 1))
            self._retry_at = self._hass.loop.time() + max(delay, error.delay)
        else:
            self._failures = 0
            row = {
                "movies": list(result.movies),
                "shows": list(result.shows),
                "short": result.short,
                "posters": [result.movie_poster, result.show_poster],
                "movie_id": result.movie_id,
                "show_id": result.show_id,
                "checked_at": dt_util.utcnow().isoformat(),
            }
            # Refreshing an earlier hit must not forget its episode change.
            before = self._titles.pop(key, {})
            row |= {
                name: before[name] for name in ("content", "episodes") if name in before
            }
            self._note_content(row, candidate)
            self._purge()
            while len(self._titles) >= MAX_TITLES:
                self._titles.pop(next(iter(self._titles)))
            self._titles[key] = row
            await self._save()
        finally:
            self._task = None
        if self._closed:
            return
        self._changed()
        current = self._candidate
        if (
            current
            and self._timer is None
            and not self._complete(self._row(current.title))
        ):
            self._settled(dt_util.utcnow())
