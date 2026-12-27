"""Derive optional Netflix diagnostics from raw device signals and history."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .netflix import Viewing
from .playback import context
from .session import OFF_STATES, Signal
from .tmdb import Episode

RETENTION = timedelta(days=14)
AD_LIMIT = timedelta(seconds=120)
type Period = tuple[datetime, datetime]
type SeasonKey = tuple[int, int]
type RowKey = tuple[str, datetime]


@dataclass(frozen=True, slots=True)
class Anchor:
    """A confirmed Netflix row and its corresponding episode in TMDB."""

    row: RowKey
    season: SeasonKey
    episode: int


class NetflixInsights:
    """Only estimate within a season, independently of the visible title."""

    def __init__(self) -> None:
        self.started: datetime | None = None
        self.periods: list[Period] = []
        self.interruption: str | None = None
        self.since: datetime | None = None
        self.last_interruption: dict[str, str | float] | None = None
        self.ad_seconds = 0.0
        self._boundary: tuple[int, int] | None = None
        self._anchor: Anchor | None = None
        self._previous: Anchor | None = None
        self._comparison: tuple[Anchor, datetime] | None = None
        self._confirmed: Viewing | None = None
        self._confirmed_at: datetime | None = None
        self._rows: set[RowKey] = set()

    def trim(self, now: datetime) -> None:
        cutoff = now - RETENTION
        expired = bisect_right(self.periods, cutoff, key=lambda period: period[1])
        del self.periods[:expired]
        if self.periods:
            start, end = self.periods[0]
            self.periods[0] = max(start, cutoff), end
        self._rows = {row for row in self._rows if row[1] >= cutoff}

    def snapshot(self, now: datetime) -> list[Period]:
        self.trim(now)
        if self.started is not None and self.started < now:
            return [*self.periods, (max(now - RETENTION, self.started), now)]
        return self.periods.copy()

    def feed(self, signal: Signal, boundary: tuple[int, int], now: datetime) -> bool:
        """Return whether a played interval just closed and should be saved."""
        selected = context(signal.state, signal.app_id, signal.app_name)
        if boundary != self._boundary:
            if self._boundary is None or boundary[0] != self._boundary[0]:
                self.ad_seconds = 0.0
            self._boundary = boundary
            self._confirmed = self._anchor = None
        playing = selected == "playing"
        was_playing = self.started is not None
        closed = was_playing and not playing
        if closed:
            if self.started < now:
                self.periods.append((self.started, now))
            self.started = None
            self.trim(now)
        elif playing and not was_playing:
            self.started = max(now, self.periods[-1][1]) if self.periods else now

        exited = signal.state in OFF_STATES or (
            selected == "outside" and signal.switches_app
        )
        self.age_interruption(now)
        if self.since and (playing or exited or selected == "stopped"):
            self._finish_interruption(now, returned=playing)
        elif closed and not exited:
            if selected == "outside":
                self.since, self.interruption = now, "likely_ad"
            elif signal.state in {"idle", "paused"}:
                self.since, self.interruption = now, "likely_pause"
        return closed

    def age_interruption(self, now: datetime) -> None:
        if (
            self.interruption == "likely_ad"
            and self.since is not None
            and now - self.since > AD_LIMIT
        ):
            self.interruption = "unclear"

    def _finish_interruption(self, now: datetime, *, returned: bool) -> None:
        seconds = max(0.0, (now - self.since).total_seconds())
        kind = self.interruption
        if kind == "likely_ad":
            if returned:
                self.ad_seconds += seconds
            else:
                kind = "unclear"
        self.last_interruption = {"kind": kind, "duration_seconds": round(seconds, 3)}
        self.since = self.interruption = None

    def history(
        self, page: Viewing | None, confirmed: Viewing | None, now: datetime
    ) -> None:
        """Record visible row boundaries, and use only a newly confirmed row as anchor."""
        cutoff = now - RETENTION
        if page:
            self._rows.update(
                (row.content_id, row.time)
                for row in page.page
                if cutoff <= row.time <= now
            )
        if confirmed is not None:
            self._confirmed = confirmed
            self._confirmed_at = now
            self._anchor = None
            if cutoff <= confirmed.history_time <= now:
                self._rows.add((confirmed.content_id, confirmed.history_time))
            self.trim(now)

    @property
    def confirmed(self) -> Viewing | None:
        return self._confirmed

    @property
    def comparison_season(self) -> SeasonKey | None:
        return self._comparison[0].season if self._comparison else None

    def resolve(self, series_id: int | None, now: datetime) -> SeasonKey | None:
        item = self._confirmed
        if (
            item is None
            or item.content_type != "tvshow"
            or not (series_id and item.season and item.episode)
            or item.history_time < now - RETENTION
        ):
            self._anchor = None
            return None
        resolved = Anchor(
            (item.content_id, item.history_time), (series_id, item.season), item.episode
        )
        if self._anchor != resolved:
            previous = self._previous
            if previous != resolved:
                self._comparison = (
                    (previous, resolved.row[1])
                    if previous and self._next_episode(previous, resolved)
                    else None
                )
            self._anchor = self._previous = resolved
        return resolved.season

    @staticmethod
    def _next_episode(previous: Anchor, current: Anchor) -> bool:
        series, season = previous.season
        return previous.row[1] < current.row[1] and (
            (
                previous.season == current.season
                and previous.episode + 1 == current.episode
            )
            or ((series, season + 1) == current.season and current.episode == 1)
        )

    def attributes(
        self,
        episodes: dict[int, Episode],
        now: datetime,
        *,
        comparison_episodes: dict[int, Episode] | None = None,
    ) -> dict[str, Any]:
        result = {
            "interruption": self.interruption,
            "interruption_since": self.since.isoformat() if self.since else None,
            "last_interruption": self.last_interruption,
            "session_ad_seconds": round(self.ad_seconds, 3),
        }
        anchor = self._anchor
        if not anchor:
            return result
        if self._comparison:
            previous, end = self._comparison
            comparison = (
                episodes if previous.season == anchor.season else comparison_episodes
            )
            if (
                comparison
                and (runtime := self._runtime(comparison, previous.episode))
                and (
                    previous.season == anchor.season
                    or previous.episode == max(comparison)
                )
            ):
                result.update(
                    last_episode_played_seconds=round(
                        self._played(previous.row, runtime, end), 3
                    ),
                    last_episode_runtime_seconds=runtime,
                )
        if self.started is not None and now > self._confirmed_at:
            result.update(self._estimate(anchor, episodes, now))
        return result

    def _estimate(
        self, anchor: Anchor, episodes: dict[int, Episode], now: datetime
    ) -> dict[str, int | str]:
        if any(
            stamp >= anchor.row[1] and (identifier, stamp) != anchor.row
            for identifier, stamp in self._rows
        ):
            return {}  # A newer or simultaneous row makes the anchor ambiguous.
        number = anchor.episode
        runtime = self._runtime(episodes, number)
        if not runtime:
            return {}
        remaining = self._played(anchor.row, runtime, now)
        for _ in range(3):
            if remaining < runtime:
                break
            next_runtime = self._runtime(episodes, number + 1)
            if not next_runtime:
                return {}
            remaining -= runtime
            number += 1
            runtime = next_runtime
        if number == anchor.episode:
            return {}
        return {
            "estimated_season": anchor.season[1],
            "estimated_episode": number,
            "estimated_title": episodes[number].title,
        }

    @staticmethod
    def _runtime(episodes: dict[int, Episode], number: int) -> int | None:
        episode = episodes.get(number)
        return episode.runtime_seconds if episode else None

    def _played(self, row: RowKey, runtime: int, end: datetime) -> float:
        """Attribute bounded intervals and restart a previously completed episode."""
        identifier, start = row
        rows = sorted(
            (stamp, content_id)
            for content_id, stamp in self._rows
            if end - RETENTION <= stamp <= end
        )
        total = 0.0
        for index, (stamp, content_id) in enumerate(rows):
            if content_id != identifier or stamp > start:
                continue
            if (index and rows[index - 1][0] == stamp) or (
                index + 1 < len(rows) and rows[index + 1][0] == stamp
            ):
                continue  # Simultaneous rows cannot share the same playback.
            if total >= runtime * 0.9:
                total = 0.0
            stop = min(end, rows[index + 1][0]) if index + 1 < len(rows) else end
            total += self._overlap(stamp, stop, end)
        return total

    def _overlap(self, start: datetime, stop: datetime, now: datetime) -> float:
        index = bisect_right(self.periods, start, key=lambda period: period[1])
        seconds = 0.0
        for begin, end in self.periods[index:]:
            if begin >= stop:
                break
            seconds += (min(end, stop) - max(begin, start)).total_seconds()
        if self.started is not None:
            seconds += max(
                0.0,
                (min(now, stop) - max(start, self.started)).total_seconds(),
            )
        return seconds
