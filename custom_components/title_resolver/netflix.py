"""Netflix web-session viewing-history client."""

import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from math import ceil, isfinite
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

ORIGIN = URL("https://www.netflix.com")
SETTINGS = ORIGIN.with_path("/settings/viewed/")
HISTORY = ORIGIN.with_path("/api/aui/pathEvaluator/web/^2.0.0")
METADATA = ORIGIN.with_path("/nq/website/memberapi/release/metadata")
TIMEOUT = ClientTimeout(total=15)
COOKIE_NAMES = ("NetflixId", "SecureNetflixId", "nfvdid")
SAFE_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")
PROFILE_ID = re.compile(r"[A-Za-z0-9_-]{8,128}")
PROFILE_MODEL = re.compile(r'"userInfo"\s*:\s*(?=\{)')
JS_HEX_ESCAPE = re.compile(r"(?<!\\)\\x([0-9a-fA-F]{2})")
SEASON_LABEL = re.compile(r"(?:Staffel|Season)\s+([1-9][0-9]{0,2})", re.IGNORECASE)
HISTORY_ROUTE = re.compile(
    r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:viewingactivity|settings/(?:viewed|viewing-history))/?",
    re.IGNORECASE,
)
LOGIN_ROUTE = re.compile(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?login/?", re.IGNORECASE)
LOGIN_FORM = re.compile(
    r'<form\b[^>]*\baction=["\'](?:https://www\.netflix\.com)?/login\b'
)
ROUTING = json.dumps(
    {"path": "/nq/aui/endpoint/%5E1.0.0-web/pathEvaluator", "control_tag": "auinqweb"},
    separators=(",", ":"),
)


class NetflixError(Exception):
    """The Netflix request could not be completed."""


class NetflixAuthError(NetflixError):
    """Netflix rejected the session."""


class NetflixResponseError(NetflixError):
    """Netflix returned a response outside the supported format."""


def _retry_after(value: str) -> int:
    """Respect server deadlines, including absolute dates and long delays."""
    value = value.strip()
    if value.isascii() and value.isdecimal():
        digits = value.lstrip("0") or "0"
        # Beyond the representable calendar, stay blocked for this runtime.
        return max(120, int(digits) if len(digits) <= 12 else 10**12)
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        return max(120, ceil((until - datetime.now(UTC)).total_seconds()))
    except ValueError, TypeError, OverflowError:
        return 300


class NetflixRateLimit(NetflixError):
    """Netflix requested a pause before additional requests."""

    def __init__(self, delay: int) -> None:
        super().__init__("Netflix rate-limited the history request")
        self.delay = delay


@dataclass(frozen=True, slots=True)
class Profile:
    """Netflix profile read from the signed-in history page."""

    name: str
    guid: str


@dataclass(frozen=True, slots=True)
class HistoryRow:
    content_id: str
    time: datetime
    bookmark: int | float | None
    viewing: Viewing | None = None


@dataclass(frozen=True, slots=True)
class Viewing:
    """Latest row, with only metadata explicitly present in Netflix's response."""

    content_id: str
    title: str
    history_time: datetime
    series_title: str | None
    content_type: str | None
    season: int | None
    episode: int | None
    row_count: int
    bookmark: int | float | None
    series_id: str | None = None
    history_row_index: int = 0
    history_first_time: datetime | None = None
    page: tuple[HistoryRow, ...] = ()
    incomplete: bool = False


@dataclass(frozen=True, slots=True)
class CatalogMetadata:
    title: str | None = None
    content_type: str | None = None
    season: int | None = None
    episode: int | None = None


def _bookmark(row: dict) -> int | float | None:
    value = row.get("bookmark")
    if type(value) is int or (type(value) is float and isfinite(value)):
        return value
    return None


def normalize_cookie(header: str) -> str:
    """Validate the pasted cookie header and drop unrelated values."""
    header = header.strip()
    if len(header) > 16000 or "\r" in header or "\n" in header:
        raise ValueError("Invalid cookie header")
    if header.casefold().startswith("cookie:"):
        header = header.partition(":")[2]
    values = {}
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name not in COOKIE_NAMES:
            continue
        if not SAFE_COOKIE_VALUE.fullmatch(value) or (
            name in values and values[name] != value
        ):
            raise ValueError("Invalid Netflix cookie")
        values[name] = value
    if not values.get("NetflixId") or not values.get("SecureNetflixId"):
        raise ValueError("Required Netflix session cookies are missing")
    return "; ".join(
        f"{name}={values[name]}" for name in COOKIE_NAMES if name in values
    )


def parse_profile(page: str) -> Profile:
    """Read the selected profile from the settings page bootstrap data."""
    for match in PROFILE_MODEL.finditer(page):
        candidate = JS_HEX_ESCAPE.sub(
            lambda escape: "\\u00" + escape[1], page[match.end() : match.end() + 32768]
        )
        try:
            model, _ = json.JSONDecoder().raw_decode(candidate)
            data = model["data"]
            guid, name = data["userGuid"], data["name"]
        except ValueError, KeyError, TypeError, RecursionError:
            continue
        if isinstance(guid, str) and PROFILE_ID.fullmatch(guid) and _text(name):
            return Profile(_text(name), guid)
    if LOGIN_FORM.search(page):
        raise NetflixAuthError("Netflix returned a sign-in page")
    raise NetflixResponseError("Netflix did not return a readable profile")


def _text(value: Any) -> str:
    return value.strip()[:1024] if isinstance(value, str) else ""


def _positive_number(value: Any) -> int | None:
    if type(value) is int and 0 < value < 10**16:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,15}", value):
        return int(value)
    return None


def parse_history(payload: Any) -> Viewing | None:
    """Select the newest valid Netflix row, retaining API order on ties."""
    try:
        activity = payload["jsonGraph"]["aui"]["viewingActivity"]
        if activity.get("$type") == "error":
            failure = activity["value"]
            if failure.get("status", failure.get("statusCode")) in (401, "401"):
                raise NetflixAuthError("Netflix rejected access to the profile")
        rows = activity["value"]["viewedItems"]
        if not isinstance(rows, list):
            raise TypeError
        if not rows:
            return None
        valid = [
            (index, row, normalized)
            for index, row in enumerate(rows)
            if (normalized := _history_row(row)) is not None
        ]
        index, row, (timestamp, identifier, title, series) = max(
            valid, key=lambda item: item[2][0]
        )
    except AttributeError, KeyError, TypeError, ValueError:
        raise NetflixResponseError(
            "Netflix changed the viewing-history response"
        ) from None

    latest = _viewing(rows, index, row, (timestamp, identifier, title, series))
    page = []
    for row_index, raw, fields in valid:
        viewing = (
            latest if row_index == index else _viewing(rows, row_index, raw, fields)
        )
        page.append(
            HistoryRow(
                viewing.content_id, viewing.history_time, viewing.bookmark, viewing
            )
        )
    return replace(latest, page=tuple(page), incomplete=len(valid) != len(rows))


def _viewing(
    rows: list, index: int, row: dict, fields: tuple[datetime, int, str, str]
) -> Viewing:
    timestamp, identifier, title, series = fields
    kind = _text(row.get("type")).lower()
    is_episode = bool(
        series
        or _positive_number(row.get("series"))
        or row.get("episodeTitle")
        or kind == "episode"
    )
    media_type = "tvshow" if is_episode else "movie" if kind == "movie" else None
    season = _positive_number(row.get("seasonNumber"))
    if is_episode and season is None:
        label = SEASON_LABEL.fullmatch(
            _text(row.get("seasonDescriptor") or row.get("seasonTitle"))
        )
        season = int(label[1]) if label else None
    series_id = _positive_number(row.get("series"))
    return Viewing(
        str(identifier),
        title,
        timestamp,
        series or None,
        media_type,
        season if is_episode else None,
        _positive_number(row.get("episodeNumber")) if is_episode else None,
        sum(
            isinstance(item, dict)
            and item.get("movieID") == row["movieID"]
            and item.get("date") == row["date"]
            for item in rows
        ),
        _bookmark(row),
        str(series_id) if series_id else None,
        index,
        _history_time(rows[0]),
    )


def _history_time(row: Any) -> datetime | None:
    if not isinstance(row, dict) or (date := _positive_number(row.get("date"))) is None:
        return None
    try:
        return datetime.fromtimestamp(date / 1000, UTC)
    except ValueError, OverflowError, OSError:
        return None


def _history_row(row: Any) -> tuple[datetime, int, str, str] | None:
    timestamp = _history_time(row)
    if (
        timestamp is None
        or (identifier := _positive_number(row.get("movieID"))) is None
    ):
        return None
    series = _text(row.get("seriesTitle"))
    title = _text(row.get("episodeTitle")) or _text(row.get("title")) or series
    return (timestamp, identifier, title, series) if title else None


def exact_metadata(payload: Any, item: Viewing) -> CatalogMetadata:
    if not isinstance(payload, dict) or not isinstance(
        video := payload.get("video"), dict
    ):
        return CatalogMetadata()
    expected_id = item.series_id or item.content_id
    if str(_positive_number(video.get("id"))) != expected_id:
        return CatalogMetadata()
    if not item.series_id:
        if video.get("type") == "movie":
            return CatalogMetadata(_text(video.get("title")) or None, "movie")
        return CatalogMetadata()
    if video.get("type") != "show":
        return CatalogMetadata()
    try:
        matches = [
            (season, episode)
            for season in video["seasons"]
            for episode in season["episodes"]
            if str(_positive_number(episode.get("id"))) == item.content_id
        ]
    except AttributeError, KeyError, TypeError:
        return CatalogMetadata()
    if len(matches) != 1:
        return CatalogMetadata()
    season, episode = matches[0]
    return CatalogMetadata(
        _text(episode.get("title")) or None,
        "tvshow",
        _positive_number(season.get("seq")),
        _positive_number(episode.get("seq")),
    )


class NetflixClient:
    """Send only the existing session to the fixed HTTPS Netflix origin."""

    def __init__(self, session: ClientSession, cookie: str) -> None:
        self._session = session
        self._cookie = cookie

    async def _request(
        self,
        method: str,
        url: URL,
        *,
        limit: int,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
    ) -> tuple[str, URL | None]:
        try:
            async with self._session.request(
                method,
                url,
                headers={"Cookie": self._cookie, **(headers or {})},
                params=params,
                data=data,
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                if response.status == HTTPStatus.UNAUTHORIZED:
                    raise NetflixAuthError("Netflix rejected the session")
                if response.status == HTTPStatus.TOO_MANY_REQUESTS:
                    value = response.headers.get("Retry-After", "")
                    raise NetflixRateLimit(_retry_after(value))
                if 300 <= response.status < 400:
                    try:
                        location = url.join(URL(response.headers["Location"]))
                        safe_origin = (
                            location.is_absolute() and location.origin() == ORIGIN
                        )
                    except KeyError, ValueError:
                        raise NetflixResponseError(
                            "Invalid redirect from Netflix"
                        ) from None
                    if not safe_origin or location.user is not None:
                        raise NetflixResponseError("Unexpected redirect from Netflix")
                    if LOGIN_ROUTE.fullmatch(location.path):
                        raise NetflixAuthError("Netflix redirected to sign-in")
                    return "", location
                if response.status != HTTPStatus.OK:
                    raise NetflixError(f"Netflix returned HTTP {response.status}")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > limit:
                        raise NetflixResponseError(
                            "Netflix returned an oversized response"
                        )
                return body.decode("utf-8"), None
        except ClientError, TimeoutError, UnicodeError:
            raise NetflixError("The Netflix request could not be read") from None

    async def profile(self) -> Profile:
        """Resolve the current cookie to a profile before saving credentials."""
        url = SETTINGS
        for _ in range(3):
            page, redirect = await self._request("GET", url, limit=8 * 1024 * 1024)
            if redirect is None:
                return parse_profile(page)
            if not HISTORY_ROUTE.fullmatch(redirect.path):
                break
            url = redirect
        raise NetflixResponseError(
            "Unexpected navigation from the Netflix history page"
        )

    async def metadata(self, item: Viewing, language: str) -> CatalogMetadata:
        """Resolve the exact item through the authenticated Netflix catalog."""
        page, redirect = await self._request(
            "GET",
            METADATA,
            limit=8 * 1024 * 1024,
            params={
                "movieid": item.series_id or item.content_id,
                "languages": language,
            },
        )
        if redirect is not None:
            raise NetflixResponseError("Unexpected redirect from Netflix catalog")
        try:
            return exact_metadata(json.loads(page), item)
        except ValueError, RecursionError:
            raise NetflixResponseError(
                "Netflix returned an unreadable catalog response"
            ) from None

    async def history(self, profile_id: str) -> Viewing | None:
        """Fetch the first page of the regular web viewing history."""
        page, redirect = await self._request(
            "POST",
            HISTORY,
            limit=1024 * 1024,
            headers={
                "Accept": "application/json",
                "Origin": str(ORIGIN),
                "Referer": str(SETTINGS),
                "x-netflix.request.routing": ROUTING,
            },
            params={
                "method": "call",
                "callPath": json.dumps(
                    ["aui", "viewingActivity", 0, 50], separators=(",", ":")
                ),
                "falcor_server": "0.1.0",
            },
            data={"param": json.dumps({"guid": profile_id}, separators=(",", ":"))},
        )
        if redirect is not None:
            raise NetflixResponseError(
                "Unexpected redirect from the Netflix history request"
            )
        if LOGIN_FORM.search(page):
            raise NetflixAuthError("Netflix returned a sign-in page")
        try:
            return parse_history(json.loads(page))
        except ValueError, RecursionError:
            raise NetflixResponseError(
                "Netflix returned an unreadable history response"
            ) from None
