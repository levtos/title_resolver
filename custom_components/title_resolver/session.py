"""Decide which Apple TV app is really active, without Home Assistant or I/O."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

OFF_STATES = frozenset({"off", "standby"})
LOST_STATES = frozenset({"unknown", "unavailable"})
RESTING_STATES = frozenset({"paused", "idle"})


def _text(value: object) -> str | None:
    # Apps wrap long names, for example the two parts of a double episode.
    return (" ".join(value.split()) or None) if isinstance(value, str) else None


@dataclass(frozen=True, slots=True)
class Signal:
    """One raw report of the reference player."""

    state: str = "unknown"
    app_id: str | None = None
    app_name: str | None = None
    title: str | None = None
    second: str | None = None
    content_id: str | None = None
    duration: float | None = None

    @classmethod
    def read(cls, state: str, attributes: Mapping[str, Any]) -> Signal:
        duration = attributes.get("media_duration")
        return cls(
            state,
            _text(attributes.get("app_id")),
            _text(attributes.get("app_name")),
            _text(attributes.get("media_title")),
            _text(attributes.get("media_artist")),
            _text(attributes.get("media_content_id")),
            duration
            if isinstance(duration, int | float)
            and not isinstance(duration, bool)
            and duration > 0
            else None,
        )

    @property
    def identified(self) -> bool:
        return bool(self.app_id or self.app_name)

    @property
    def switches_app(self) -> bool:
        """Only a playing, named app proves that another app took over."""
        return self.state == "playing" and self.identified


class Hold:
    """Count one absence from its first foreign signal; later ones never extend it."""

    def __init__(self, duration: timedelta) -> None:
        self.duration = duration
        self.since: datetime | None = None

    @property
    def until(self) -> datetime | None:
        return self.since + self.duration if self.since else None

    def keep(self, now: datetime) -> bool:
        if self.since is None:
            self.since = now
        return now < self.since + self.duration

    def clear(self) -> None:
        self.since = None


class Session:
    """Track the active app; only playback makes an app active."""

    def __init__(self, hold: timedelta) -> None:
        self.hold = Hold(hold)
        self.active: Signal | None = None
        self.raw = Signal()
        self._ids: dict[str, str] = {}

    @property
    def held(self) -> bool:
        return self.hold.since is not None

    def _key(self, signal: Signal) -> str:
        """Prefer the ID and remember it for reports that only carry the name."""
        name = (signal.app_name or "").casefold()
        if signal.app_id:
            key = signal.app_id.casefold()
            if name:
                self._ids[name] = key
            return key
        return self._ids.get(name, name)

    def feed(self, signal: Signal, now: datetime) -> None:
        self.raw = signal
        key = self._key(signal)
        if signal.state in OFF_STATES:
            self.active = None
            self.hold.clear()
            return
        playing = signal.state == "playing"
        lost = signal.state in LOST_STATES
        own = self.active is not None and key == self._key(self.active)
        if self.active and not signal.switches_app and (lost or not own):
            if self.hold.keep(now):
                # App and title are held, but nothing plays once the device rests.
                # A lost connection says nothing, so the last status stays.
                if (
                    signal.state in RESTING_STATES
                    and self.active.state not in RESTING_STATES
                ):
                    self.active = replace(self.active, state="paused")
                return
        self.hold.clear()
        # An old paused session and a real return look the same, so a resting app
        # only stays active if it already was.
        stays = own and signal.identified and not lost
        self.active = signal if playing or stays else None
