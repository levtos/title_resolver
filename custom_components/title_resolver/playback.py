"""Correlate Netflix history within a local app session."""

import re
from datetime import datetime, timedelta

from homeassistant.core import State

from .netflix import Viewing

START_LOOKBACK = timedelta(seconds=60)
FUTURE_SKEW = timedelta(seconds=15)
NETFLIX_APP = "com.netflix.netflix"
WATCH_ID = re.compile(r"https://(?:www\.)?netflix\.com/watch/([0-9]+)(?:[?#].*)?")


def context(state: State | None) -> tuple[str, str | None]:
    """Read the local app/playback phase and an explicit Netflix video URL."""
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
    if state.state not in {"playing", "paused", "buffering", "seeking"}:
        return "menu", None
    identifier = state.attributes.get("media_content_id")
    match = WATCH_ID.fullmatch(identifier) if isinstance(identifier, str) else None
    return ("playing" if state.state == "playing" else "paused"), match[
        1
    ] if match else None


def key(item: Viewing) -> tuple[datetime, str]:
    """Use the provider time and content ID as the event identity."""
    return item.history_time, item.content_id


class Playback:
    """Track the app, local transport, known title and visible title separately."""

    def __init__(self) -> None:
        self.phase = "outside"
        self.generation = 0
        self.started: datetime | None = None
        self.earliest: datetime | None = None
        self.outside_since: datetime | None = None
        self.last_confirmed_exit: datetime | None = None
        self.previous_session_history_time: datetime | None = None
        self.candidate_history_time: datetime | None = None
        self.local_id: str | None = None
        self.baseline: Viewing | None = None
        self.accepted: Viewing | None = None
        self.accepted_at: datetime | None = None
        self.item: Viewing | None = None
        self.quality: str | None = None
        self.decision = "outside_netflix"

    def change(
        self,
        phase: str,
        local_id: str | None,
        now: datetime,
        *,
        confirmed_outside: bool = False,
        observed_start: bool = False,
    ) -> bool:
        """Invalidate requests across local transport or app boundaries."""
        previous = self.phase
        if phase == "outside":
            if not confirmed_outside:
                self.outside_since = None
            elif previous != "outside" or self.outside_since is None:
                self.outside_since = now
            if confirmed_outside and previous != "outside":
                self.last_confirmed_exit = now
        explicit_change = local_id is not None and (
            self.local_id not in (None, local_id)
            or (self.item is not None and self.item.content_id != local_id)
        )
        if previous == phase and not explicit_change:
            self.local_id = local_id
            return False

        self.phase = phase
        self.generation += 1
        self.candidate_history_time = None
        if phase == "outside":
            if self.accepted:
                # Keep only a watermark when an app change resets the title.
                self.previous_session_history_time = self.accepted.history_time
            self.started = self.accepted_at = None
            self.local_id = None
            self.baseline = self.accepted = self.item = None
            self.quality = None
            self.earliest = None
            self.decision = "outside_netflix"
            return True

        if phase == "menu":
            self.started = None
            self.earliest = None
            self.local_id = None
            self.item = None
            self.quality = None
            self.decision = "browsing"
            return True

        self.local_id = local_id
        if phase == "playing" and (self.started is None or explicit_change):
            self.started = now
            self.earliest = now
            if previous == "menu" or (
                previous == "outside" and (observed_start or self.outside_since)
            ):
                # App identification and the playing state can both arrive late.
                lookback = now - START_LOOKBACK
                self.earliest = max(
                    lookback,
                    self.last_confirmed_exit or lookback,
                    self.outside_since or lookback,
                )
            self.item = (
                self.accepted
                if self.accepted and self.local_id in (None, self.accepted.content_id)
                else None
            )
            self.quality = "provisional" if self.item else None
            self.decision = "reused_after_menu" if self.item else "waiting_for_history"
        elif explicit_change:
            self.item = None
            self.quality = None
            self.decision = "awaiting_matching_local_id"
        elif previous == "paused" and phase == "playing":
            self.started = now
            self.earliest = now
            self.decision = (
                "resumed_known_title" if self.item else "waiting_for_history"
            )
        return True

    def observe(self, candidate: Viewing | None, now: datetime) -> bool:
        """Accept only a new event compatible with local playback."""
        self.candidate_history_time = candidate.history_time if candidate else None
        if candidate is None:
            self.decision = "empty_history"
            return False
        if self.phase == "menu":
            if (
                self.baseline is None
                or candidate.history_time >= self.baseline.history_time
            ):
                self.baseline = candidate
            self.decision = "menu_baseline"
            return False
        if self.phase != "playing" or self.earliest is None:
            return False
        if self.local_id and candidate.content_id != self.local_id:
            self.decision = "local_id_mismatch"
            return False
        if candidate.history_time > now + FUTURE_SKEW:
            self.decision = "future_history_time"
            return False
        if self.baseline and key(candidate) == key(self.baseline):
            self.decision = "baseline_event"
            return False
        if self.accepted and key(candidate) == key(self.accepted):
            self.decision = "already_accepted"
            return False

        # An observed app or menu boundary allows limited clock skew.
        # If HA first sees an already playing device, require a new event
        # at or after the observed start. Never turn it into a baseline.
        if candidate.history_time < self.earliest:
            self.decision = "before_local_start"
            return False
        if (
            self.previous_session_history_time
            and candidate.history_time <= self.previous_session_history_time
        ):
            self.decision = "previous_session_event"
            return False
        for previous in (self.baseline, self.accepted):
            if previous is None:
                continue
            if candidate.history_time < previous.history_time:
                self.decision = "older_history"
                return False
            if candidate.history_time == previous.history_time and not self.local_id:
                self.decision = "ambiguous_timestamp"
                if self.item:
                    self.quality = "ambiguous"
                return False

        self.accepted = self.item = candidate
        self.accepted_at = now
        self.quality = "correlated"
        self.decision = "accepted"
        return True
