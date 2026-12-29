"""Find picture and text of a broadcast in the ARD and ZDF programme guides.

Only a date and a channel are sent. The guides are what the broadcasters' own
pages use; neither is a promised interface, so everything here is optional.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)

ARD_URL = "https://programm-api.ard.de/program/api/program"
ZDF_URL = "https://zdf-prod-futura.zdf.de/mediathekV2/live-tv/{day}"
# Channel names as the TV reports them, mapped to provider and guide channel.
CHANNELS = (
    (re.compile(r"(das erste|ard)( hd)?"), ("ARD", "daserste")),
    (re.compile(r"wdr( fernsehen)?( hd)?( .+)?"), ("ARD", "wdr")),
    (re.compile(r"zdf( hd)?"), ("ZDF", "ZDF")),
)
ARD_CHANNELS = ("daserste", "wdr")
BERLIN = ZoneInfo("Europe/Berlin")
# A guide day runs into the early morning of the next one.
DAY_STARTS = timedelta(hours=5, minutes=30)
TOLERANCE = timedelta(minutes=10)
# Shorter titles such as "heute" also begin unrelated ones.
PREFIX_LENGTH = 6
TIMEOUT = 15
SIZE_LIMIT = 5 * 1024 * 1024
# Seconds until a guide is read again, without a match, and after a failure.
FRESH = 3600
MISSED = 900
FAILED = 300
CACHE_SIZE = 8


@dataclass(frozen=True, slots=True)
class Programme:
    """One guide entry."""

    source: str
    start: datetime
    title: str
    brand: str | None = None
    subtitle: str | None = None
    description: str | None = None
    image: str | None = None
    end: datetime | None = None


type Key = tuple[str, str, date]


def source(channel: str | None) -> tuple[str, str] | None:
    """Return provider and guide channel for a channel that has a guide."""
    name = " ".join((channel or "").casefold().split())
    return next((found for known, found in CHANNELS if known.fullmatch(name)), None)


def guide_day(start: datetime) -> date:
    return (start.astimezone(BERLIN) - DAY_STARTS).date()


def plain(title: str | None) -> str:
    """Compare titles without episode number, punctuation and case."""
    return re.sub(r"[\W_]+", "", re.sub(r"\(\d+\)\s*$", "", title or "")).casefold()


def match(
    programmes: Iterable[Programme], title: str, start: datetime
) -> Programme | None:
    """Pick the entry with this title near this start, or none when in doubt."""
    wanted = plain(title)
    near = [item for item in programmes if abs(item.start - start) <= TOLERANCE]
    found = [item for item in near if wanted in {plain(item.title), plain(item.brand)}]
    if not found:
        found = [
            item
            for item in near
            if min(len(wanted), len(plain(item.title))) >= PREFIX_LENGTH
            and (
                plain(item.title).startswith(wanted)
                or wanted.startswith(plain(item.title))
            )
        ]
        # Regional programmes start together and share their first word.
        if len({plain(item.title) for item in found}) > 1:
            return None
    if not wanted:
        return None
    return min(found, key=lambda item: abs(item.start - start), default=None)


def on_air(programmes: Iterable[Programme], now: datetime) -> Programme | None:
    """Return the entry that is scheduled for this moment."""
    running = [item for item in programmes if item.end and item.start <= now < item.end]
    if not running:
        return None
    start = max(item.start for item in running)
    latest = [item for item in running if item.start == start]
    if len({plain(item.title) for item in latest}) == 1:
        return latest[0]
    # Regional programmes run side by side: only what they share is certain.
    shared = []
    for words in zip(*(item.title.split() for item in latest), strict=False):
        if len(set(words)) > 1:
            break
        shared.append(words[0])
    if not shared:
        return None
    return Programme(
        latest[0].source,
        start,
        " ".join(shared),
        end=min(item.end for item in latest),
    )


def _end(read: Callable[[], datetime]) -> datetime | None:
    """A missing end only means the entry cannot be called current."""
    try:
        end = read()
    except KeyError, TypeError, ValueError:
        return None
    return end if end.tzinfo else None


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _web(value: object) -> str | None:
    return value if isinstance(value, str) and value.startswith("https://") else None


def _ard(data: Any, channel: str) -> list[Programme]:
    programmes = []
    for found in data["channels"]:
        if found.get("id") != channel:
            continue
        for slot in found["timeSlots"]:
            for entry in slot:
                try:
                    start = datetime.fromisoformat(entry["broadcastedOn"])
                    title = _text(entry.get("coreTitle")) or _text(entry["title"])
                    image = ((entry.get("images") or {}).get("aspect16x9") or {}).get(
                        "src"
                    )
                except KeyError, TypeError, ValueError, AttributeError:
                    continue
                if title and start.tzinfo:
                    programmes.append(
                        Programme(
                            "ARD",
                            start,
                            title,
                            subtitle=_text(entry.get("coreSubline")),
                            description=_text(entry.get("synopsis")),
                            image=_web(image.replace("{width}", "1280"))
                            if isinstance(image, str)
                            else None,
                            end=_end(
                                lambda: datetime.fromisoformat(entry["broadcastEnd"])
                            ),
                        )
                    )
    return programmes


def _zdf_image(sizes: object) -> str | None:
    """Take the 16:9 picture closest to 1280 pixels."""
    if not isinstance(sizes, dict):
        return None
    wide = [
        item
        for item in sizes.values()
        if isinstance(item, dict)
        and isinstance(item.get("width"), int)
        and isinstance(item.get("height"), int)
        and item["width"] * 9 == item["height"] * 16
        and _web(item.get("url"))
    ]
    best = min(wide, key=lambda item: abs(item["width"] - 1280), default=None)
    return best["url"] if best else None


def _zdf(data: Any, channel: str) -> list[Programme]:
    programmes = []
    for cluster in data["epgCluster"]:
        if cluster.get("name") != channel:
            continue
        for entry in cluster["teaser"]:
            try:
                start = datetime.strptime(entry["airtime"], "%d.%m.%Y %H:%M")
                title = _text(entry["titel"])
            except KeyError, TypeError, ValueError:
                continue
            if title:
                programmes.append(
                    Programme(
                        "ZDF",
                        start.replace(tzinfo=BERLIN),
                        title,
                        brand=_text(entry.get("brandTitle")),
                        description=_text(entry.get("beschreibung")),
                        image=_zdf_image(entry.get("teaserBild")),
                        end=_end(
                            lambda: datetime.strptime(
                                entry["airtimeEnd"], "%d.%m.%Y %H:%M"
                            ).replace(tzinfo=BERLIN)
                        ),
                    )
                )
    return programmes


class Mediathek:
    """Load one guide at a time and keep it; never raise into the TV source."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, changed: Callable[[], None]
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._changed = changed
        self._guides: dict[Key, tuple[float, list[Programme]]] = {}
        self._retry: dict[Key, float] = {}
        self._task: asyncio.Task | None = None
        # The broadcasters are asked for one guide at a time.
        self._lock = asyncio.Lock()
        self._failing = False
        self._closed = False

    @staticmethod
    def _keys(provider: str, channel: str, start: datetime) -> list[Key]:
        local = start.astimezone(BERLIN)
        days = dict.fromkeys((guide_day(start), local.date()))
        return [(provider, channel, day) for day in days]

    @callback
    def find(
        self, channel: str | None, title: str | None, start: datetime | None
    ) -> Programme | None:
        """Look the broadcast up in the guides that are already loaded."""
        if not (guide := source(channel)) or not title or not start:
            return None
        for key in self._keys(*guide, start):
            if key in self._guides:
                if found := match(self._guides[key][1], title, start):
                    return found
        return None

    @callback
    def status(self, channel: str | None, start: datetime | None) -> str | None:
        """Whether the guide of this broadcast is read, pending or failed."""
        if not (guide := source(channel)) or not start:
            return None
        keys = self._keys(*guide, start)
        if any(key in self._guides for key in keys):
            return "loaded"
        return "failed" if any(key in self._retry for key in keys) else "pending"

    @callback
    def watch(
        self, channel: str | None, title: str | None, start: datetime | None
    ) -> None:
        """Load the next guide this broadcast needs, if there is one."""
        if self._closed or self._task:
            return
        if not (guide := source(channel)) or not title or not start:
            return
        now = self._hass.loop.time()
        missed = self.find(channel, title, start) is None
        for key in self._keys(*guide, start):
            loaded = self._guides.get(key)
            # Once found, the other possible guide day is not needed.
            if now < self._retry.get(key, 0) or (not missed and not loaded):
                continue
            if loaded and now - loaded[0] < (MISSED if missed else FRESH):
                continue
            self._task = self._entry.async_create_background_task(
                self._hass,
                self._load(key),
                "Title Resolver programme guide",
                eager_start=False,
            )
            return

    async def current(self, channel: str | None, now: datetime) -> Programme | None:
        """Return what is scheduled now; raise if no guide can be read."""
        if not (guide := source(channel)):
            return None
        for key in self._keys(*guide, now):
            loaded = self._guides.get(key)
            age = self._hass.loop.time() - loaded[0] if loaded else None
            if loaded and age < FRESH and (found := on_air(loaded[1], now)):
                return found
            if self._hass.loop.time() < self._retry.get(key, 0):
                if not loaded:
                    raise ValueError("Guide not available")
            elif age is None or age >= MISSED:
                try:
                    self._store(key, await self._fetch(*key))
                except Exception:
                    self._retry[key] = self._hass.loop.time() + FAILED
                    # An older copy of the guide is better than none.
                    if not loaded:
                        raise
            if found := on_air(self._guides[key][1], now):
                return found
        return None

    def _store(self, key: Key, programmes: list[Programme]) -> None:
        self._guides.pop(key, None)
        self._guides[key] = (self._hass.loop.time(), programmes)
        while len(self._guides) > CACHE_SIZE:
            del self._guides[next(iter(self._guides))]

    @callback
    def stop(self) -> None:
        self._closed = True
        if self._task:
            self._task.cancel()

    async def _load(self, key: Key) -> None:
        try:
            programmes = await self._fetch(*key)
        except Exception as error:
            # A guide is an extra: whatever goes wrong only loses picture and text.
            self._retry[key] = self._hass.loop.time() + FAILED
            if not self._failing:
                self._failing = True
                _LOGGER.warning(
                    "Could not read the %s programme guide (%s)",
                    key[0],
                    type(error).__name__,
                )
        else:
            self._failing = False
            self._store(key, programmes)
        finally:
            self._task = None
        if not self._closed:
            self._changed()

    async def _fetch(self, provider: str, channel: str, day: date) -> list[Programme]:
        if provider == "ARD":
            url, params = ARD_URL, {"day": day.isoformat(), "channelIds": channel}
        else:
            url, params = ZDF_URL.format(day=day.isoformat()), None
        data = json.loads(await self._read(url, params))
        return (_ard if provider == "ARD" else _zdf)(data, channel)

    async def fetch_ard(self, day: date) -> list[tuple[str, Programme]]:
        """Read one day of both ARD channels; empty if ARD no longer has it."""
        params = {"day": day.isoformat(), "channelIds": ",".join(ARD_CHANNELS)}
        if not (body := await self._read(ARD_URL, params)).strip():
            return []
        data = json.loads(body)
        return [
            (channel, programme)
            for channel in ARD_CHANNELS
            for programme in _ard(data, channel)
        ]

    async def _read(self, url: str, params: dict[str, str] | None) -> bytearray:
        body = bytearray()
        async with self._lock, asyncio.timeout(TIMEOUT):
            async with async_get_clientsession(self._hass).get(
                url, params=params
            ) as response:
                if response.status != 200:
                    raise ValueError("Unexpected status")
                async for chunk in response.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > SIZE_LIMIT:
                        raise ValueError("Guide too large")
        return body
