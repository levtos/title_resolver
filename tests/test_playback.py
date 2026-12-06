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
    assert not player.observe(replace(FILM, history_time=later), later)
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
    player.change("playing", None, NOW)
    assert player.item == FILM
    player.change("menu", None, NOW)
    assert player.item is None


def test_restart_seeds_baseline_and_rejects_late_unmatched_start():
    player = Playback()
    player.change("playing", None, NOW, startup=True)
    assert not player.observe(FILM, NOW)
    later = NOW + timedelta(minutes=1)
    assert not player.observe(replace(FILM, history_time=later), later)
    assert player.item is None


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
