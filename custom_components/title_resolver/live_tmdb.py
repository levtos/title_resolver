"""Add what TMDB knows to the broadcast on the TV."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .episodes import EpisodeFinder, episode_store, index_store
from .mediathek import Mediathek, Programme, source
from .tmdb import Candidate, KindLookup, Result, decide, kind_store

# A film's title may end in its year, which narrows the search.
YEARED = re.compile(r"(.*\S)\s*\(((?:19|20)[0-9]{2})\)")


@dataclass(frozen=True, slots=True)
class Match:
    """Only what is certain; everything else stays empty."""

    kind: str | None = None
    tmdb_id: int | None = None
    poster: str | None = None
    poster_reason: str | None = None
    season: int | None = None
    episode: int | None = None
    first_aired: date | None = None
    reason: str | None = None


class LiveLookup(KindLookup):
    """The same search as for Apple TV, kept apart so neither cancels the other."""

    STORE = "tmdb_live"

    async def _search(self, title: str, language: str) -> Result:
        if found := YEARED.fullmatch(title):
            return await self._client.lookup(found[1], language, int(found[2]))
        return await self._client.lookup(title, language)


class LiveMatch:
    """Look the shown broadcast up; without a token this does nothing."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        token: str | None,
        mediathek: Mediathek,
        changed: Callable[[], None],
    ) -> None:
        self._mediathek = mediathek
        self._lookup = LiveLookup(hass, entry, token, changed)
        self._finder = EpisodeFinder(
            hass, entry, self._lookup.client, mediathek, changed
        )

    async def async_load(self) -> None:
        await self._lookup.async_load()
        await self._finder.async_load()

    @callback
    def stop(self) -> None:
        self._lookup.async_stop()
        self._finder.stop()

    @callback
    def watch(
        self,
        title: str | None,
        number: int | None,
        channel: str | None,
        start: datetime | None,
        programme: Programme | None,
    ) -> None:
        """title is the series for a numbered broadcast, else the whole title."""
        self._lookup.watch(Candidate("livetv", title, None) if title else None)
        if not title or number is None or not start or not programme:
            return
        guide = source(channel)
        if guide and guide[0] == "ARD":
            if series_id := self._lookup.tmdb_id(title, "tvshow"):
                self._finder.watch(series_id, number, start, programme, guide[1])

    def match(
        self,
        title: str | None,
        number: int | None,
        channel: str | None,
        start: datetime | None,
        duration: float | None,
        programme: Programme | None,
    ) -> Match:
        if not title:
            return Match()
        if (result := self._lookup.result(title)) is None:
            waiting = number is not None and self._lookup.status == "pending"
            return Match(
                poster_reason=self._lookup.status,
                reason="pending" if waiting else None,
            )
        if number is None:
            kind, _ = decide(result, duration)
            if (tmdb_id := self._lookup.tmdb_id(title, kind)) is None:
                return Match(poster_reason="no_unique_poster")
            return Match(kind, tmdb_id, *self._lookup.poster(title, kind))
        poster, poster_reason = self._lookup.poster(title, "tvshow")
        if (series_id := self._lookup.tmdb_id(title, "tvshow")) is None:
            return Match(
                poster_reason=poster_reason,
                reason="ambiguous" if result.shows else "not_found",
            )
        guide = source(channel)
        answer = self._finder.answer(
            series_id,
            number,
            start,
            self._mediathek.status(channel, start)
            if guide and guide[0] == "ARD"
            else None,
            programme if guide and guide[0] == "ARD" else None,
        )
        return Match(
            "tvshow",
            series_id,
            poster,
            poster_reason,
            answer.season,
            answer.episode,
            answer.first_aired,
            answer.reason,
        )


async def async_remove_stores(hass: HomeAssistant, entry_id: str) -> None:
    """Keep nothing once Live-TV or the integration is removed."""
    await kind_store(hass, entry_id, LiveLookup.STORE).async_remove()
    await episode_store(hass, entry_id).async_remove()
    await index_store(hass, entry_id).async_remove()
