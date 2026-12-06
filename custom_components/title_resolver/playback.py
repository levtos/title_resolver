"""Correlate profile history with an optional local media player."""

import re
from datetime import datetime, timedelta

from homeassistant.core import State

from .netflix import Viewing

START_WINDOW = timedelta(seconds=30)
CLOCK_SKEW = timedelta(seconds=2)
MAX_HISTORY_AGE = timedelta(seconds=25)
NETFLIX_APP = "com.netflix.netflix"
WATCH_ID = re.compile(r"https://(?:www\.)?netflix\.com/watch/([0-9]+)(?:[?#].*)?")


def context(state: State | None) -> tuple[str, str | None]:
    """Return a conservative app/playback phase and an explicit Netflix URL ID."""
    if state is None or state.state in {"off", "standby", "unknown", "unavailable"}:
        return "outside", None
    app_id = state.attributes.get("app_id")
    app_name = state.attributes.get("app_name")
    if isinstance(app_id, str) and app_id.strip():
        is_netflix = app_id.casefold() == NETFLIX_APP
    else:
        is_netflix = isinstance(app_name, str) and app_name.casefold() == "netflix"
    if not is_netflix:
        return "outside", None
    if state.state not in {"playing", "paused"}:
        return "menu", None
    identifier = state.attributes.get("media_content_id")
    match = WATCH_ID.fullmatch(identifier) if isinstance(identifier, str) else None
    return state.state, match[1] if match else None


class Playback:
    """Track only in-memory candidates for the current local viewing session."""

    def __init__(self) -> None:
        self.phase = "outside"
        self.generation = 0
        self.started: datetime | None = None
        self.local_id: str | None = None
        self.baseline: Viewing | None = None
        self.needs_baseline = True
        self.item: Viewing | None = None

    def change(
        self, phase: str, local_id: str | None, now: datetime, *, startup: bool = False
    ) -> bool:
        """Invalidate requests across meaningful playback or app boundaries."""
        previous = self.phase
        id_changed = local_id is not None and (
            (self.local_id is not None and self.local_id != local_id)
            or (self.item is not None and self.item.content_id != local_id)
        )
        if previous == phase and not id_changed:
            self.local_id = local_id or self.local_id
            return False
        self.phase = phase
        self.generation += 1
        if phase in {"outside", "menu"}:
            self.started = None
            self.item = None
            self.baseline = None
            self.needs_baseline = True
            self.local_id = None
        elif id_changed or (phase == "playing" and self.started is None):
            self.started = now
            self.item = None
            self.local_id = local_id
            # At startup the device may already be playing. Seed the baseline
            # before accepting any change in the history.
            self.needs_baseline = startup
        else:
            self.local_id = local_id or self.local_id
            if phase == "playing" and self.item is None:
                self.started = now
        return True

    def observe(self, candidate: Viewing | None, now: datetime) -> bool:
        """Accept only a fresh playback event with compatible local context."""
        if self.needs_baseline:
            self.baseline = candidate
            self.needs_baseline = False
            return False
        if self.phase != "playing" or self.started is None or candidate is None:
            return False
        if (
            self.item is None
            and self.baseline is None
            and candidate.history_time < self.started
        ):
            self.baseline = candidate
            return False
        if candidate.history_time < max(
            self.started - CLOCK_SKEW, now - MAX_HISTORY_AGE
        ):
            return False
        if candidate.history_time > now + CLOCK_SKEW:
            return False
        if self.local_id and candidate.content_id != self.local_id:
            return False
        if self.baseline and candidate.history_time <= self.baseline.history_time:
            return False
        if self.item:
            if candidate.history_time <= self.item.history_time:
                return False
            same_series = (
                candidate.series_id == self.item.series_id
                if candidate.series_id and self.item.series_id
                else candidate.series_title is not None
                and candidate.series_title == self.item.series_title
            )
            if candidate.content_id != self.item.content_id and not (
                same_series or self.local_id
            ):
                return False
        elif not self.local_id and now - self.started > START_WINDOW:
            # A different device can add a history row long after local playback started.
            return False
        self.item = candidate
        return True
