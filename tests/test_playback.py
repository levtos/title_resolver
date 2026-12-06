"""Test local session boundaries and exact Netflix catalog matches."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import State

from custom_components.title_resolver.netflix import Viewing, exact_episode
from custom_components.title_resolver.playback import Playback, context

NOW = datetime(2026, 12, 6, 18, tzinfo=UTC)
APP = {"app_id": "com.netflix.Netflix"}
FILM = Viewing("111", "A film", NOW, None, "movie", None, None, 1, None)
SERIES = Viewing(
    "222", "An episode", NOW, "A series", "tvshow", 9, None, 1, None, "444"
)


def test_menu_baseline_previous_day_and_movie_start():
    player = Playback()
    player.change("menu", None, NOW)
    old = replace(FILM, history_time=NOW - timedelta(days=1))
    assert not player.observe(old, NOW)
    assert player.item is None
    player.change("playing", None, NOW)
    assert not player.observe(old, NOW)
    assert player.observe(FILM, NOW)


def test_same_content_replay_and_automatic_episode_change():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(SERIES, NOW)
    later = NOW + timedelta(seconds=3)
    assert not player.observe(replace(SERIES, bookmark=200), later)
    assert player.observe(replace(SERIES, history_time=later), later)
    later += timedelta(seconds=15)
    assert player.observe(replace(SERIES, content_id="223", history_time=later), later)


def test_pause_resume_and_menu():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(FILM, NOW)
    token = player.generation
    player.change("paused", None, NOW)
    assert player.item == FILM
    assert player.generation != token
    assert not player.observe(SERIES, NOW)
    resumed = NOW + timedelta(hours=2)
    player.change("playing", None, resumed)
    assert player.item == FILM
    assert not player.observe(FILM, resumed)
    assert not player.observe(
        replace(SERIES, history_time=resumed - timedelta(minutes=10)), resumed
    )
    player.change("menu", None, resumed)
    assert player.item is None
    assert player.accepted == FILM
    player.change("playing", None, resumed + timedelta(seconds=2))
    assert player.item == FILM
    assert player.quality == "provisional"
    assert player.observe(
        replace(FILM, history_time=resumed + timedelta(seconds=3)),
        resumed + timedelta(seconds=4),
    )
    assert player.quality == "correlated"


def test_restart_rejects_old_content_and_accepts_a_late_result():
    player = Playback()
    player.change("playing", None, NOW)
    assert not player.observe(replace(FILM, history_time=NOW - timedelta(days=1)), NOW)
    assert player.item is None
    assert player.observe(FILM, NOW + timedelta(minutes=2))


@pytest.mark.parametrize("initial", ["menu", "outside"])
def test_delayed_apple_tv_signal_without_baseline(initial):
    player = Playback()
    player.change(initial, None, NOW - timedelta(seconds=2))
    player.change("playing", None, NOW, observed_start=True)
    old = NOW - timedelta(seconds=61)
    assert not player.observe(replace(FILM, history_time=old), NOW)
    assert player.decision == "before_local_start"
    assert player.candidate_history_time == old
    assert player.earliest == NOW - timedelta(seconds=60)
    assert player.observe(replace(FILM, history_time=NOW - timedelta(seconds=38)), NOW)


def test_grace_does_not_cross_confirmed_previous_exit():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(FILM, NOW)
    exit_time = NOW + timedelta(seconds=5)
    player.change("outside", None, exit_time, confirmed_outside=True)
    player.change("menu", None, exit_time + timedelta(seconds=2))
    local_start = exit_time + timedelta(seconds=15)
    player.change("playing", None, local_start, observed_start=True)
    assert not player.observe(FILM, local_start)
    assert player.earliest == exit_time
    assert player.observe(
        replace(FILM, history_time=exit_time + timedelta(seconds=1)), local_start
    )


def test_grace_does_not_promote_menu_baseline_or_cold_start():
    recent = replace(FILM, history_time=NOW - timedelta(seconds=10))
    cold = Playback()
    cold.change("playing", None, NOW)
    assert not cold.observe(recent, NOW)
    assert cold.earliest == NOW

    player = Playback()
    player.change("menu", None, NOW - timedelta(seconds=2))
    assert not player.observe(recent, NOW)
    player.change("playing", None, NOW, observed_start=True)
    assert not player.observe(recent, NOW)
    assert player.decision == "baseline_event"


def test_grace_does_not_restore_last_title_after_app_signal_dropout():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(FILM, NOW)
    later = NOW + timedelta(seconds=5)
    player.change("outside", None, later)
    player.change("playing", None, later, observed_start=True)
    assert not player.observe(FILM, later)
    assert player.decision == "previous_session_event"
    assert player.item is None


def test_series_and_film_switch_in_one_app_session():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(SERIES, NOW)
    second = NOW + timedelta(seconds=3)
    assert player.observe(
        replace(SERIES, series_id="555", content_id="333", history_time=second), second
    )
    later = second + timedelta(seconds=3)
    assert player.observe(replace(FILM, history_time=later), later)


def test_observed_direct_start_allows_limited_timestamp_skew():
    player = Playback()
    player.change("outside", None, NOW, confirmed_outside=True)
    local_start = NOW + timedelta(seconds=7)
    player.change("playing", None, local_start)
    assert not player.observe(
        replace(FILM, history_time=NOW - timedelta(seconds=1)), local_start
    )
    assert player.observe(
        replace(FILM, history_time=NOW + timedelta(seconds=4)), local_start
    )


def test_abort_browse_and_select_different_title():
    player = Playback()
    player.change("playing", None, NOW)
    later = NOW + timedelta(seconds=3)
    player.change("menu", None, later)
    assert not player.observe(FILM, later)
    next_start = later + timedelta(seconds=1)
    player.change("playing", None, next_start)
    assert not player.observe(FILM, next_start)
    assert player.observe(replace(SERIES, history_time=next_start), next_start)
    player.change("outside", None, next_start)
    assert player.accepted is None
    assert player.baseline is None


def test_seek_without_new_event_and_ambiguous_time():
    player = Playback()
    player.change("playing", None, NOW)
    assert player.observe(FILM, NOW)
    assert not player.change("playing", None, NOW)
    assert not player.observe(replace(FILM, bookmark=1), NOW)
    assert player.item == FILM
    assert not player.observe(SERIES, NOW)
    assert player.quality == "ambiguous"


@pytest.mark.parametrize(
    "state, attributes, phase",
    [
        ("off", APP, "outside"),
        ("unknown", APP, "outside"),
        ("unavailable", APP, "outside"),
        ("idle", APP, "menu"),
        ("playing", {"app_name": "Netflix"}, "playing"),
        ("playing", {"app_id": "com.other.app"}, "outside"),
        ("paused", APP, "paused"),
    ],
)
def test_native_apple_tv_signals(state, attributes, phase):
    assert context(State("media_player.fixture", state, attributes)) == (phase, None)


def test_explicit_local_netflix_id_limits_correlation():
    player = Playback()
    player.change("playing", SERIES.content_id, NOW)
    assert not player.observe(FILM, NOW)
    assert player.observe(SERIES, NOW)


def test_catalog_matches_exact_content_even_with_other_current_episode():
    payload = {
        "video": {
            "type": "show",
            "id": 444,
            "currentEpisode": 70143138,
            "seasons": [
                {
                    "seq": 9,
                    "episodes": [
                        {"id": 70143138, "seq": 9},
                        {"id": 70143137, "seq": 8},
                    ],
                },
            ],
        }
    }
    assert exact_episode(payload, "444", "70143137") == (9, 8)
    assert exact_episode(payload, "444", "11111111") == (None, None)
    assert exact_episode(payload, "555", "70143137") == (None, None)
    payload["video"]["seasons"][0]["episodes"].append({"id": 70143137, "seq": 91})
    assert exact_episode(payload, "444", "70143137") == (None, None)
