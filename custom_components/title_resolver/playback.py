"""Resolve session identity from local context and normalized profile history."""

from datetime import datetime

from .netflix import HistoryRow, Viewing

NETFLIX_APP = "com.netflix.netflix"


def context(state: str, app_id: object, app_name: object) -> str:
    if state in {"off", "standby", "unknown", "unavailable"}:
        return "outside"
    if isinstance(app_id, str) and app_id.strip():
        netflix = app_id.casefold() == NETFLIX_APP
    else:
        netflix = isinstance(app_name, str) and app_name.casefold() == "netflix"
    if not netflix:
        return "outside"
    return state if state in {"playing", "paused", "stopped"} else "ambiguous"


def reference_playback_state(app: str, state: str) -> str:
    if app in {"inactive", "other"}:
        return "stopped"
    if app == "netflix" and state in {"playing", "paused", "stopped"}:
        return state
    return "unknown"


class Playback:
    def __init__(self, *, exclusive_profile: bool = False) -> None:
        self.exclusive_profile = exclusive_profile
        self.generation = 0
        self.phase = "outside"
        self._reset()

    def _reset(self) -> None:
        self.item: Viewing | None = None
        self.history_item: Viewing | None = None
        self.accepted_at: datetime | None = None
        self.bookmark_changed_at: datetime | None = None
        self.snapshot: tuple[HistoryRow, ...] = ()
        self.changes: tuple[tuple[str, str, str], ...] = ()
        self.reordered = False
        self.suppressed = False
        self.empty_baseline_at: datetime | None = None
        self.latest: datetime | None = None
        self.revision = 0
        self.bookmark_revision = 0
        self.session_started_at: datetime | None = None
        self.has_history_response = False
        self.identity = "unknown"
        self.reason = "input_unknown"
        self.decision = (
            "waiting_for_history" if self.phase != "outside" else "outside_netflix"
        )

    def change(self, phase: str) -> bool:
        previous = self.phase
        if previous == phase:
            return False
        self.phase = phase
        if "outside" in (previous, phase):
            self.generation += 1
            self._reset()
        elif self.item and phase != "playing":
            self.identity = "held"
            if phase == "stopped":
                self.suppressed = True
        return True

    @property
    def visible(self) -> Viewing | None:
        return self.item if not self.suppressed else None

    def observe(self, candidate: Viewing | None, now: datetime) -> None:
        if self.phase == "outside":
            return
        if self.item:
            self.identity = "held"
        if candidate is None:
            if not self.has_history_response:
                self.empty_baseline_at = now
            self.has_history_response = True
            self.history_item = None
            self.bookmark_changed_at = None
            self.changes = ()
            self.reordered = False
            self.decision = "empty_history"
            return

        page = candidate.page or (
            HistoryRow(
                candidate.content_id, candidate.history_time, candidate.bookmark
            ),
        )
        previous = {(row.content_id, row.time): row.bookmark for row in self.snapshot}
        current = {(row.content_id, row.time): row.bookmark for row in page}
        key = (candidate.content_id, candidate.history_time)
        if (
            key not in previous
            or candidate.bookmark is None
            or (
                self.history_item
                and key
                != (self.history_item.content_id, self.history_item.history_time)
            )
        ):
            self.bookmark_changed_at = None
        self.history_item = candidate
        self.snapshot = page
        self.has_history_response = True
        added = current.keys() - previous.keys()
        common = current.keys() & previous.keys()
        updated = {
            entry
            for entry in common
            if current[entry] is not None
            and previous[entry] is not None
            and current[entry] != previous[entry]
        }
        self.reordered = [entry for entry in previous if entry in common] != [
            entry for entry in current if entry in common
        ]
        if key in updated:
            self.bookmark_changed_at = now
        self.changes = (
            tuple(
                (identifier, stamp.isoformat(), kind)
                for entries, kind in ((added, "new_row"), (updated, "bookmark_changed"))
                for identifier, stamp in sorted(entries)
            )
            if previous
            else ()
        )
        if self.changes or self.reordered:
            self.revision += 1
        if updated:
            self.bookmark_revision += 1
        latest = self.latest or self.empty_baseline_at
        self.latest = max(candidate.history_time, self.latest or candidate.history_time)
        if not previous and self.empty_baseline_at is None:
            self.decision = "baseline"
            return

        self.empty_baseline_at = None
        new_entries = {
            entry for entry in added if latest is not None and entry[1] > latest
        }
        progress = {entry for entry in updated if 0 <= previous[entry] < current[entry]}
        signals = (
            new_entries
            | progress
            | {
                entry
                for entry in updated
                if entry[1] == latest
                and self.visible
                and entry[0] == self.visible.content_id
            }
        )
        if not signals:
            self.decision = (
                "historical_change" if self.changes or self.reordered else "unchanged"
            )
            return
        if len({entry[0] for entry in signals}) > 1 or len(current) != len(page):
            self.decision = "conflict"
            self.reason = "conflict"
            return
        if self.phase != "playing" or not self.exclusive_profile:
            self.decision = "attribution_pending"
            self.reason = "attribution_pending"
            return
        if key in signals:
            matched = candidate
        elif not new_entries and len(progress) == 1:
            matched = next(
                row.viewing for row in page if (row.content_id, row.time) in progress
            )
        else:
            matched = None
        if matched is None:
            self.decision = "attribution_pending"
            self.reason = "attribution_pending"
            return
        self.item = matched
        self.suppressed = False
        self.accepted_at = now
        self.identity = "observed"
        self.reason = "partial_evidence"
        self.decision = (
            "accepted" if new_entries or not progress else "bookmark_progress"
        )
