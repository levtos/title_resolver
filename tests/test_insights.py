"""Use synthetic device states and timestamps to verify Netflix diagnostics."""

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.title_resolver.insights import NetflixInsights
from custom_components.title_resolver.insights_runtime import InsightsRuntime
from custom_components.title_resolver.netflix import HistoryRow
from custom_components.title_resolver.playback import NETFLIX_APP
from custom_components.title_resolver.session import Signal
from custom_components.title_resolver.tmdb import Episode

from .test_playback import FILM, NOW

PLAY = Signal("playing", NETFLIX_APP)
AD = Signal("idle", "test.other")
PAUSE = Signal("idle", NETFLIX_APP)
OFF = Signal("off")
SEASON = {n: Episode(f"Testfolge {n}", 60) for n in range(1, 7)}


def at(seconds):
    return NOW + timedelta(seconds=seconds)


def episode(number=1, start=0, **changes):
    return replace(
        FILM,
        **{
            "content_id": str(number),
            "history_time": at(start),
            "content_type": "tvshow",
            "season": 1,
            "episode": number,
            **changes,
        },
    )


def history(model, *items, at_seconds, confirmed=None):
    page = replace(
        items[-1],
        page=tuple(HistoryRow(item.content_id, item.history_time, 0) for item in items),
    )
    model.history(page, confirmed, at(at_seconds))
    model.resolve(123, at(at_seconds))


@pytest.mark.parametrize(
    ("signal", "seconds", "kind", "ad_seconds"),
    [
        (AD, 20.8, "likely_ad", 20.8),
        (PAUSE, 3.1, "likely_pause", 0),
        (AD, 20.9, "likely_ad", 20.9),
        (Signal("paused", NETFLIX_APP), 4, "likely_pause", 0),
    ],
)
def test_interruptions(signal, seconds, kind, ad_seconds):
    model = NetflixInsights()
    model.feed(PLAY, (1, 0), NOW)
    model.feed(signal, (1, 0), at(10))
    active = model.attributes({}, at(10))
    assert active["interruption"] == kind
    assert active["interruption_since"] == at(10).isoformat()
    model.feed(PLAY, (1, 0), at(10 + seconds))
    attrs = model.attributes({}, at(10 + seconds))
    assert attrs["interruption"] is None
    assert attrs["last_interruption"] == {"kind": kind, "duration_seconds": seconds}
    assert attrs["session_ad_seconds"] == ad_seconds


def test_menu_is_not_a_pause_and_idle_does_not_split_an_ad():
    model = NetflixInsights()
    model.feed(PAUSE, (1, 0), NOW)
    assert model.attributes({}, NOW)["interruption"] is None
    model.feed(PLAY, (1, 0), at(10))
    model.feed(AD, (1, 0), at(15))
    model.feed(PAUSE, (1, 0), at(25))
    assert model.attributes({}, at(25))["interruption"] == "likely_ad"
    assert model.attributes({}, at(25))["interruption_since"] == at(15).isoformat()
    model.age_interruption(at(135))
    assert model.attributes({}, at(135))["interruption"] == "likely_ad"
    model.age_interruption(at(135.01))
    assert model.attributes({}, at(135.01))["interruption"] == "unclear"
    model.feed(PLAY, (1, 0), at(136))
    assert model.attributes({}, at(136))["last_interruption"] == {
        "kind": "unclear",
        "duration_seconds": 121,
    }
    assert model.attributes({}, at(136))["session_ad_seconds"] == 0


def test_late_confirmation_counts_play_since_history_date_and_excludes_ad():
    model = NetflixInsights()
    first, second = episode(), episode(2, 86)
    model.feed(PLAY, (1, 0), at(3))
    model.feed(AD, (1, 0), at(23))
    model.feed(PLAY, (1, 0), at(43))
    history(model, first, at_seconds=75, confirmed=first)
    assert "estimated_episode" not in model.attributes(SEASON, at(82))
    assert model.attributes(SEASON, at(83))["estimated_episode"] == 2
    assert model.attributes(SEASON, at(83))["estimated_title"] == "Testfolge 2"
    history(model, first, second, at_seconds=106, confirmed=second)
    attrs = model.attributes(SEASON, at(106))
    assert "estimated_episode" not in attrs
    assert attrs["last_episode_played_seconds"] == 63
    assert attrs["last_episode_runtime_seconds"] == 60
    assert model.attributes(SEASON, at(146))["estimated_episode"] == 3
    assert model.attributes(SEASON, at(1000))["estimated_episode"] == 5


@pytest.mark.parametrize(("first_seconds", "expected"), [(35, 2), (54, None)])
def test_multiple_evenings_and_completed_episode_restarts(first_seconds, expected):
    tomorrow = 86400
    before = NetflixInsights()
    before.feed(PLAY, (1, 0), NOW)
    before.feed(OFF, (2, 0), at(first_seconds))
    saved = [
        [start.isoformat(), end.isoformat()]
        for start, end in before.snapshot(at(first_seconds))
    ]

    model = NetflixInsights()
    model.periods = InsightsRuntime._decode(saved, at(tomorrow), at(tomorrow))
    model.feed(PLAY, (1, 0), at(tomorrow))
    assert "estimated_episode" not in model.attributes(SEASON, at(tomorrow + 26))
    # Netflix first makes the previous evening's row visible on the second evening.
    first, resumed = episode(), episode(start=tomorrow)
    history(model, first, resumed, at_seconds=tomorrow + 15, confirmed=resumed)
    assert (
        model.attributes(SEASON, at(tomorrow + 26)).get("estimated_episode") == expected
    )


@pytest.mark.parametrize(
    ("changes", "series_id", "episodes"),
    [
        ({"content_type": "movie"}, 123, SEASON),
        ({"episode": None}, 123, SEASON),
        ({"season": None}, 123, SEASON),
        ({}, None, SEASON),
        ({}, 123, {1: Episode("Testfolge 1", None), 2: SEASON[2]}),
        ({}, 123, {1: SEASON[1]}),
    ],
)
def test_exclusions(changes, series_id, episodes):
    model = NetflixInsights()
    model.feed(PLAY, (1, 0), NOW)
    item = episode(**changes)
    model.history(None, item, at(5))
    model.resolve(series_id, at(5))
    assert "estimated_episode" not in model.attributes(episodes, at(60))


def test_ranges_older_than_fourteen_days_are_discarded():
    model = NetflixInsights()
    model.feed(PLAY, (1, 0), NOW)
    model.feed(OFF, (2, 0), at(10))
    assert model.snapshot(at(14 * 86400 + 4)) == [(at(4), at(10))]
    assert model.snapshot(at(14 * 86400 + 10)) == []


def test_season_end_can_be_compared_once_the_next_season_is_confirmed():
    model = NetflixInsights()
    model.feed(PLAY, (1, 0), NOW)
    last = episode(6)
    history(model, last, at_seconds=5, confirmed=last)
    assert "estimated_episode" not in model.attributes(SEASON, at(61))
    next_season = episode(1, start=62, season=2)
    history(model, last, next_season, at_seconds=90, confirmed=next_season)
    attrs = model.attributes({}, at(90), comparison_episodes=SEASON)
    assert attrs["last_episode_played_seconds"] == 62
    assert attrs["last_episode_runtime_seconds"] == 60
