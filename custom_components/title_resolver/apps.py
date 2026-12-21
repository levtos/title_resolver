"""Per-app title rules as data. A new app only needs a new row in APPS."""

import re
from dataclasses import dataclass
from typing import Literal

from .session import Signal

type Kind = Literal["movie", "tvshow", "music", "other", "unknown"]
type Read = Literal[
    "plain", "series_episode", "split_last", "parent", "channel", "nothing", "ignore"
]
type Second = Literal["any", "filled", "episode"]

# "S3:F4 Name", "S1 F10 Name" and "Staffel 1, Folge 10 Name" are one notation.
EPISODE = re.compile(
    r"(?:S|Staffel\s+)(\d{1,4})\s*[:,]?\s*(?:F|Folge\s+)(\d{1,5})(?:\s+(.+))?",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Case:
    """The first case whose conditions match decides how the fields are read."""

    read: Read = "plain"
    kind: Kind | None = None
    reason: str | None = None
    second: Second = "any"
    # None accepts every content ID, "" requires that there is none.
    content_id: str | None = None

    def matches(self, signal: Signal) -> bool:
        if self.content_id == "" and signal.content_id:
            return False
        if self.content_id and not (signal.content_id or "").startswith(
            self.content_id
        ):
            return False
        if self.second == "filled":
            return bool(signal.second)
        if self.second == "episode":
            return bool(EPISODE.fullmatch(signal.second or ""))
        return True


@dataclass(frozen=True, slots=True)
class App:
    names: tuple[str, ...] = ()
    ids: tuple[str, ...] = ()
    cases: tuple[Case, ...] = (Case(),)
    # Whether titles without a media kind may be sent to TMDB.
    lookup: bool = True
    history: bool = False


_EPISODE_APP = (
    Case("series_episode", "tvshow", "episode_pattern", second="episode"),
    Case(),
)
_PARENT_APP = (Case("parent", "other", "app_rule"),)

APPS = (
    App(("Netflix",), ("com.netflix.netflix",), lookup=False, history=True),
    App(("Disney+",), ("com.disney.disneyplus",), _EPISODE_APP),
    App(("Prime Video", "Amazon Prime Video"), (), _EPISODE_APP),
    App(
        ("MagentaTV",),
        (),
        (
            Case("split_last", "tvshow", "content_id", content_id="GN_EP"),
            Case("plain", "movie", "content_id", content_id="GN_MV"),
            Case("ignore", content_id="GN_SEASON"),
            Case("channel", "other", "app_rule", second="filled", content_id=""),
            Case(),
        ),
    ),
    App(("YouTube",), (), _PARENT_APP),
    App(("Podcasts", "Apple Podcasts"), ("com.apple.podcasts",), _PARENT_APP),
    App(
        ("Musik", "Music", "Apple Music"),
        ("com.apple.tvmusic",),
        (Case("parent", "music", "app_rule"),),
    ),
    App(
        ("Fitness", "Fitness+", "Apple Fitness+"),
        (),
        (Case("nothing", "other", "app_rule"),),
        lookup=False,
    ),
    # Private titles: these must never leave Home Assistant.
    App(("stashyTV",), (), (Case("nothing"),), lookup=False),
    App(("AirPlay",), ("com.apple.tvairplay",), lookup=False),
    App(("Fotos", "Photos"), (), lookup=False),
)
DEFAULT = App()
# Nothing is known about the source, so its title stays local as well.
UNIDENTIFIED = App(lookup=False)

_BY_ID = {identifier: app for app in APPS for identifier in app.ids}
_BY_NAME = {name.casefold(): app for app in APPS for name in app.names}


def find(signal: Signal) -> App:
    """Match the ID first. A listed name still applies if the ID is unlisted."""
    if not signal.identified:
        return UNIDENTIFIED
    name = " ".join((signal.app_name or "").casefold().split())
    return _BY_ID.get((signal.app_id or "").casefold()) or _BY_NAME.get(name) or DEFAULT


@dataclass(frozen=True, slots=True)
class Media:
    """Normalized media fields of one app report."""

    title: str | None = None
    series: str | None = None
    season: int | None = None
    episode: int | None = None
    artist: str | None = None
    channel: str | None = None
    kind: Kind | None = None
    reason: str | None = None
    ignored: bool = False


def read(app: App, signal: Signal) -> Media:
    """Apply the first matching case; an app without a match reports no title."""
    case = next((case for case in app.cases if case.matches(signal)), None)
    if case is None or case.read == "ignore":
        return Media(ignored=True)
    if case.read == "nothing":
        return Media(kind=case.kind, reason=case.reason)
    title, second = signal.title, signal.second
    if not title:
        return Media()
    if case.read == "series_episode":
        season, episode, name = EPISODE.fullmatch(second or "").groups()
        return Media(
            name or title,
            title,
            int(season),
            int(episode),
            kind=case.kind,
            reason=case.reason,
        )
    if case.read == "split_last":
        series, separator, name = title.rpartition(" - ")
        if separator and series.strip() and name.strip():
            return Media(
                name.strip(), series.strip(), kind=case.kind, reason=case.reason
            )
    return Media(
        title,
        artist=second if case.read in {"plain", "parent"} else None,
        channel=second if case.read == "channel" else None,
        kind=case.kind,
        reason=case.reason,
    )
