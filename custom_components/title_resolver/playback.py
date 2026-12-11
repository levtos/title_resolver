"""Use the local Netflix app as the gate for profile history."""

from dataclasses import replace
from datetime import datetime

from homeassistant.core import State

from .netflix import Viewing

NETFLIX_APP = "com.netflix.netflix"


def context(state: State | None) -> str:
    """Return whether Netflix is active and which polling phase applies."""
    if state is None or state.state in {"off", "standby", "unknown", "unavailable"}:
        return "outside"
    app_id = state.attributes.get("app_id")
    app_name = state.attributes.get("app_name")
    if isinstance(app_id, str) and app_id.strip():
        is_netflix = app_id.casefold() == NETFLIX_APP
    else:
        is_netflix = isinstance(app_name, str) and app_name.casefold() == "netflix"
    if not is_netflix:
        return "outside"
    if state.state == "playing":
        return "playing"
    if state.state in {"paused", "buffering", "seeking"}:
        return "paused"
    return "menu"


def reference_playback_state(app: str, state: str) -> str:
    """Report the local playback signal separately from polling and history."""
    if app in {"inactive", "other"}:
        return "stopped"
    if app == "netflix" and state in {"playing", "paused", "stopped"}:
        return state
    return "unknown"


class Playback:
    """Hold only the last received history snapshot for the active app."""

    def __init__(self) -> None:
        self.phase = "outside"
        self.generation = 0
        self.item: Viewing | None = None
        self.accepted_at: datetime | None = None
        self.bookmark_changed_at: datetime | None = None
        self.has_history_response = False
        self.decision = "outside_netflix"

    def change(self, phase: str) -> bool:
        """Invalidate in-flight responses only when the app is entered or left."""
        previous = self.phase
        if previous == phase:
            return False
        self.phase = phase
        if "outside" in (previous, phase):
            self.generation += 1
            self.item = None
            self.accepted_at = None
            self.bookmark_changed_at = None
            self.has_history_response = False
            self.decision = (
                "outside_netflix" if phase == "outside" else "waiting_for_history"
            )
        return True

    def observe(self, candidate: Viewing | None, now: datetime) -> None:
        """Show the newest history row as history, regardless of its age."""
        if self.phase == "outside":
            return
        self.has_history_response = True
        if candidate is None:
            self.item = None
            self.accepted_at = None
            self.bookmark_changed_at = None
            self.decision = "empty_history"
            return
        if self.item and (candidate.content_id, candidate.history_time) == (
            self.item.content_id,
            self.item.history_time,
        ):
            self.decision = "unchanged"
            if candidate.bookmark is None:
                self.bookmark_changed_at = None
            elif (
                self.item.bookmark is not None
                and candidate.bookmark != self.item.bookmark
            ):
                self.bookmark_changed_at = now
            # Retain exact catalog enrichment while updating row diagnostics.
            self.item = replace(
                candidate,
                season=candidate.season or self.item.season,
                episode=candidate.episode or self.item.episode,
            )
            return
        self.item = candidate
        self.accepted_at = now
        self.bookmark_changed_at = None
        self.decision = "accepted"
