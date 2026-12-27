"""Resolve session identity from local context and normalized profile history."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from .netflix import HistoryRow, Viewing

NETFLIX_APP = "com.netflix.netflix"
type RowKey = tuple[str, datetime]
type Bookmarks = dict[RowKey, int | float | None]


# Two maximum configured poll intervals. Never slide on unchanged responses.
UNCERTAINTY_WINDOW = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class Pending:
    key: RowKey
    evidence: str
    since: datetime
    bookmark: int | float | None

    def confirmed(
        self, previous: Bookmarks, current: Bookmarks, latest: RowKey
    ) -> bool:
        if self.key not in current:
            return False
        if self.evidence != "bookmark_progress" and self.key != latest:
            return False
        value = current[self.key]
        prior = previous.get(self.key, self.bookmark)
        return prior is None or value is not None and value >= prior


def _bookmarks(page: tuple[HistoryRow, ...]) -> Bookmarks:
    """Keep ambiguous keys for membership only, never for comparing positions."""
    values: Bookmarks = {}
    for row in page:
        key = (row.content_id, row.time)
        values[key] = None if key in values else row.bookmark
    return values


def _progress(previous: Bookmarks, current: Bookmarks) -> set[RowKey]:
    return {
        key
        for key, value in current.items()
        if value is not None
        and (old := previous.get(key)) is not None
        and 0 <= old < value
    }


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
        self.stop_epoch = 0
        self.phase = "outside"
        self._entry_baseline: tuple[Bookmarks, datetime] | None = None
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
        self.pending: Pending | None = None
        self._uncertain_since: datetime | None = None
        self._request_recovery: tuple[Bookmarks, str] | None = None
        self.title_evidence: str | None = None
        self.identity = "unknown"
        self.reason = "input_unknown"
        self.decision = (
            "waiting_for_history" if self.phase != "outside" else "outside_netflix"
        )

    def change(self, phase: str, *, app_exit_at: datetime | None = None) -> bool:
        previous = self.phase
        if phase == "outside":
            if app_exit_at is None:
                self._entry_baseline = None
            elif previous != "outside":
                self._entry_baseline = (
                    (
                        _bookmarks(self.snapshot),
                        max(app_exit_at, self.latest or app_exit_at),
                    )
                    if self.history_item and self.snapshot
                    else None
                )
        if previous == phase:
            return False
        self.phase = phase
        if "stopped" in (previous, phase):
            self.stop_epoch += 1
        if phase == "stopped":
            self.pending = None
            self._uncertain_since = None
            self._request_recovery = None
        if "outside" in (previous, phase):
            self.generation += 1
            self._reset()
        elif self.item and phase != "playing":
            self.identity = "held"
            if phase == "stopped":
                self.suppressed = True
        return True

    def hold(self) -> None:
        """Freeze the session while the device briefly reports something else."""
        if self.item:
            self.identity = "held"

    @property
    def visible(self) -> Viewing | None:
        return self.item if not self.suppressed else None

    def restore(self, item: Viewing, observed_at: datetime) -> None:
        """Publish a rechecked restart candidate without refreshing its observation time."""
        self.item = item
        self.accepted_at = observed_at
        self.identity = "held"
        self.reason = "input_restored"
        self.decision = "restored_after_restart"
        self.title_evidence = self.decision

    def _uncertain(self, now: datetime, reason: str) -> None:
        self.reason = reason
        if self.visible and self._uncertain_since is None:
            self._uncertain_since = now

    def expire(self, now: datetime) -> bool:
        """Expire unresolved transitions, never an ordinary pause or stable title."""
        pending_expired = (
            self.pending is not None and now - self.pending.since >= UNCERTAINTY_WINDOW
        )
        if pending_expired:
            self.pending = None
            self.decision = "pending_expired"
        if self._uncertain_since and now - self._uncertain_since >= UNCERTAINTY_WINDOW:
            self.pending = None
            self._uncertain_since = None
            self.suppressed = True
            self.reason = "input_unknown"
            self.decision = "hold_expired"
            return True
        return pending_expired

    def gap(self, now: datetime, decision: str) -> None:
        """Break comparison across missing data without refreshing a held item."""
        self._request_recovery = (
            (_bookmarks(self.snapshot), self.reason)
            if decision == "request_failed"
            and self.visible
            and self.reason in {"partial_evidence", "input_restored"}
            else None
        )
        self.pending = None
        self._entry_baseline = None
        self.snapshot = ()
        self.history_item = None
        self.bookmark_changed_at = None
        self.changes = ()
        self.reordered = False
        self.empty_baseline_at = None
        if self.visible:
            self.identity = "held"
            self._uncertain(now, "stale")
        self.decision = decision
        self.expire(now)

    def _recover_request(self, key: RowKey, current: Bookmarks, row_count: int) -> None:
        recovery, self._request_recovery = self._request_recovery, None
        if not recovery or not self.item:
            return
        previous, reason = recovery
        if (
            key == (self.item.content_id, self.item.history_time)
            and key in previous
            and current[key] == previous[key]
            and len(current) == row_count
            and not _progress(previous, current)
        ):
            self._uncertain_since = None
            self.suppressed = False
            self.reason = reason

    def observe(
        self, candidate: Viewing | None, now: datetime, *, started_playing: bool = True
    ) -> None:
        if self.phase == "outside":
            return
        if self.item:
            self.identity = "held"
        if candidate is None:
            first = not self.has_history_response
            self.gap(now, "empty_history")
            if first:
                self.empty_baseline_at = now
            self.has_history_response = True
            return
        if candidate.incomplete or candidate.history_time > now:
            self.gap(
                now, "incomplete_history" if candidate.incomplete else "future_history"
            )
            self.has_history_response = True
            return

        expired = self.expire(now)
        page = candidate.page or (
            HistoryRow(
                candidate.content_id, candidate.history_time, candidate.bookmark
            ),
        )
        previous = _bookmarks(self.snapshot)
        current = _bookmarks(page)
        key = (candidate.content_id, candidate.history_time)
        if (
            key not in previous
            or current.get(key) is None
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
            self._recover_request(key, current, len(page))
            self._compare_entry(current, key, len(page), now)
            if self.pending is None or self.phase != "playing":
                return

        self.empty_baseline_at = None
        new_entries = {
            entry for entry in added if latest is not None and entry[1] > latest
        }
        progress = _progress(previous, current)
        signals = new_entries | progress
        pending = self.pending
        if pending and not pending.confirmed(previous, current, key):
            self.pending = pending = None
            self.decision = "pending_invalidated"
            if not signals and len(current) == len(page):
                return
        if pending:
            signals.add(pending.key)
        if len({entry[0] for entry in signals}) > 1 or len(current) != len(page):
            self.pending = None
            self.decision = "conflict"
            self._uncertain(now, "conflict")
            return
        if not signals:
            if not expired:
                self.decision = (
                    "historical_change"
                    if self.changes or self.reordered
                    else "unchanged"
                )
            return

        selected = (
            key
            if key in signals
            else next(iter(signals))
            if len(signals) == 1
            else None
        )
        matched = (
            candidate
            if selected == key
            else next(
                (row.viewing for row in page if (row.content_id, row.time) == selected),
                None,
            )
        )
        evidence = (
            pending.evidence
            if pending and pending.key == selected
            else "accepted"
            if selected in new_entries
            else "bookmark_progress"
        )
        if (
            not started_playing
            or self.phase != "playing"
            or not self.exclusive_profile
            or matched is None
        ):
            if selected and self.visible and selected[0] == self.visible.content_id:
                self.decision = "held_progress"
                return
            self.decision = "attribution_pending"
            self._uncertain(now, "attribution_pending")
            if (
                pending is None
                and selected
                and matched
                and self.exclusive_profile
                and (
                    self.phase == "ambiguous"
                    or (not started_playing and self.phase == "playing")
                )
            ):
                self.pending = Pending(selected, evidence, now, current[selected])
            return
        self.pending = None
        self._uncertain_since = None
        self.item = matched
        self.suppressed = False
        self.accepted_at = now
        self.identity = "observed"
        self.reason = "partial_evidence"
        self.decision = self.title_evidence = evidence

    def _compare_entry(
        self,
        current: Bookmarks,
        key: RowKey,
        row_count: int,
        now: datetime,
    ) -> None:
        baseline = self._entry_baseline
        self._entry_baseline = None
        self.decision = "baseline"
        if not baseline or not self.exclusive_profile or self.phase == "stopped":
            return
        previous, cutoff = baseline
        new = {entry for entry in current.keys() - previous.keys() if entry[1] > cutoff}
        if not new:
            return
        self.changes = tuple(
            (identifier, stamp.isoformat(), "new_row")
            for identifier, stamp in sorted(new)
        )
        self.revision += 1
        if (
            new != {key}
            or len(current) != row_count
            or any(entry[0] != key[0] for entry in _progress(previous, current))
        ):
            self.decision = "conflict"
            self.reason = "conflict"
            return
        self.pending = Pending(key, "accepted_on_entry", now, current[key])
        self.decision = "attribution_pending"
        self.reason = "attribution_pending"
