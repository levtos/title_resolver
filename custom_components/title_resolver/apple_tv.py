"""Combine device session, app rules, Netflix history and TMDB into one view."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .apps import Kind, Media, find, read
from .session import LOST_STATES, OFF_STATES, Session, Signal
from .tmdb import Candidate, decide

if TYPE_CHECKING:
    from .coordinator import NetflixCoordinator


@dataclass(frozen=True, slots=True)
class View:
    """Everything the cleaned Apple TV entity publishes."""

    state: str | None = None
    app_id: str | None = None
    app_name: str | None = None
    media: Media = Media()
    content_id: str | None = None
    duration: float | None = None
    kind: Kind = "unknown"
    kind_source: str | None = None
    kind_reason: str | None = None
    held_since: datetime | None = None
    held_until: datetime | None = None
    title_source: str | None = None
    title_quality: str = "unknown"
    observed_at: datetime | None = None
    poster: str | None = None
    poster_reason: str | None = None
    tmdb_id: int | None = None


class AppleTV:
    """Own the session of the reference player and derive its published view."""

    def __init__(self, coordinator: NetflixCoordinator, hold: timedelta) -> None:
        self._coordinator = coordinator
        self.session = Session(hold)
        self._title: tuple[str | None, Media] | None = None
        self._observed_at: datetime | None = None
        self._last = View()

    def feed(self, signal: Signal, now: datetime) -> None:
        self.session.feed(signal, now)
        active = self.session.active
        app = find(active) if active else None
        media = read(app, active) if active and app else Media()
        title = (active.app_id or active.app_name, media) if media.title else None
        if title != self._title:
            self._title, self._observed_at = title, now if title else None
        self.watch()

    def watch(self) -> None:
        """Offer the title that is really playing for one TMDB lookup."""
        active, candidate = self.session.active, None
        if active and active.state == "playing" and not self.session.held:
            app = find(active)
            if app.history:
                if title := self._netflix_title():
                    # Its kind is known; episodes must not count as evidence.
                    candidate = Candidate("netflix", title, None)
            elif app.lookup:
                media = read(app, active)
                if media.title and media.kind is None:
                    candidate = Candidate(
                        active.app_id or active.app_name or "",
                        media.title,
                        active.content_id,
                    )
        self._coordinator.kinds.watch(candidate)

    def _netflix_title(self) -> str | None:
        """Return the name TMDB knows: the series, not its episode."""
        item = self._coordinator.data.item
        if item is None or item.content_type not in {"movie", "tvshow"}:
            return None
        return item.title if item.content_type == "movie" else item.series_title

    def changed(self) -> bool:
        """Report whether listeners need to publish a new view."""
        view = self.view
        changed = view != self._last
        self._last = view
        return changed

    @property
    def view(self) -> View:
        session, active = self.session, self.session.active
        if active is None:
            state = session.raw.state
            if state in LOST_STATES:
                return View(None)
            return View("off" if state in OFF_STATES else "idle")
        app = find(active)
        media = read(app, active)
        view = View(
            "idle" if media.ignored else active.state,
            active.app_id,
            active.app_name,
            held_since=session.hold.since,
            held_until=session.hold.until,
        )
        if app.history:
            return self._netflix(view)
        view = replace(
            view,
            media=media,
            content_id=active.content_id if media.title else None,
            duration=active.duration if media.title else None,
        )
        if media.title:
            view = replace(
                view,
                title_source="app",
                title_quality="reported",
                observed_at=self._observed_at,
            )
        if media.kind:
            return replace(
                view, kind=media.kind, kind_source="app", kind_reason=media.reason
            )
        if not media.title:
            return replace(view, kind_reason="no_title")
        if not app.lookup:
            return replace(view, kind_reason="lookup_not_allowed")
        kinds = self._coordinator.kinds
        if (result := kinds.result(media.title)) is None:
            return replace(view, kind_reason=kinds.status)
        kind, reason = decide(result, active.duration)
        if kind != "unknown":
            poster, poster_reason = kinds.poster(media.title, kind)
            view = replace(view, poster=poster, poster_reason=poster_reason)
        return replace(
            view,
            # TMDB only names the series; the reported title stays untouched.
            media=replace(media, series=media.title) if kind == "tvshow" else media,
            kind=kind,
            kind_source="tmdb" if kind != "unknown" else None,
            kind_reason=reason,
            tmdb_id=kinds.tmdb_id(media.title, kind),
        )

    def _netflix(self, view: View) -> View:
        coordinator = self._coordinator
        if (item := coordinator.data.item) is None:
            return replace(view, kind_reason="no_title")
        kind = item.content_type if item.content_type in {"movie", "tvshow"} else None
        if title := self._netflix_title():
            poster, reason = coordinator.kinds.poster(title, kind)
            view = replace(
                view,
                poster=poster,
                poster_reason=reason,
                tmdb_id=coordinator.kinds.netflix_id(item),
            )
        return replace(
            view,
            media=Media(item.title, item.series_title, item.season, item.episode),
            content_id=item.content_id,
            kind=kind or "unknown",
            kind_source="netflix" if kind else None,
            kind_reason="netflix_history" if kind else "not_reported",
            title_source="netflix",
            title_quality=coordinator.title_quality,
            observed_at=coordinator.data.observed_at,
        )
