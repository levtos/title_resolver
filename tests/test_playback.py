"""Test Netflix app gating independently of the profile history clock."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import State

from custom_components.title_resolver.netflix import Viewing, exact_episode
from custom_components.title_resolver.playback import (
    Playback,
    context,
    reference_playback_state,
)

NOW = datetime(2026, 12, 6, 18, tzinfo=UTC)
APP = {"app_id": "com.netflix.Netflix"}
FILM = Viewing(
    "111", "A film", NOW - timedelta(minutes=8), None, "movie", None, None, 1, None
)


def test_profile_history_visible_when_netflix_opens_and_during_playback():
    player = Playback()
    player.change("menu")
    generation = player.generation
    player.observe(FILM, NOW)
    assert player.item == FILM
    for phase in ("playing", "paused", "menu", "playing"):
        player.change(phase)
        assert player.item == FILM
        assert player.generation == generation
    player.observe(FILM, NOW + timedelta(hours=2))
    assert player.accepted_at == NOW
    assert player.decision == "unchanged"


def test_title_updates_when_latest_profile_entry_changes():
    player = Playback()
    player.change("playing")
    player.observe(FILM, NOW)
    episode = replace(FILM, content_id="222", title="An episode", history_time=NOW)
    player.observe(episode, NOW)
    assert player.item == episode
    assert player.decision == "accepted"
    player.observe(None, NOW)
    assert player.item is None
    assert player.decision == "empty_history"


def test_bookmark_changes_are_diagnostic_only_and_reset_with_the_row():
    player = Playback()
    player.change("playing")
    first = replace(FILM, bookmark=120)
    player.observe(first, NOW)
    assert player.bookmark_changed_at is None

    changed_at = NOW + timedelta(seconds=30)
    player.observe(replace(first, bookmark=0), changed_at)
    assert player.bookmark_changed_at == changed_at
    assert player.phase == "playing"
    assert player.accepted_at == NOW
    assert player.decision == "unchanged"
    player.observe(replace(first, bookmark=0), changed_at + timedelta(seconds=30))
    assert player.bookmark_changed_at == changed_at

    player.observe(replace(first, history_time=changed_at), changed_at)
    assert player.bookmark_changed_at is None
    player.observe(replace(first, history_time=changed_at, bookmark=121), changed_at)
    assert player.bookmark_changed_at == changed_at
    player.observe(replace(first, history_time=changed_at, bookmark=None), changed_at)
    assert player.bookmark_changed_at is None
    player.change("outside")
    assert player.item is None


@pytest.mark.parametrize(
    "app, state, reported",
    [
        ("netflix", "playing", "playing"),
        ("netflix", "paused", "paused"),
        ("netflix", "buffering", "unknown"),
        ("netflix", "seeking", "unknown"),
        ("netflix", "idle", "unknown"),
        ("netflix", "stopped", "stopped"),
        ("other", "playing", "stopped"),
        ("inactive", "off", "stopped"),
        ("unknown", "unavailable", "unknown"),
    ],
)
def test_reference_playback_state_uses_only_the_local_signal(app, state, reported):
    assert reference_playback_state(app, state) == reported


def test_foreign_app_hides_history_and_invalidates_requests():
    player = Playback()
    player.change("playing")
    player.observe(FILM, NOW)
    generation = player.generation
    player.change("outside")
    player.observe(FILM, NOW)
    assert player.item is None
    assert player.generation != generation
    player.change("paused")
    assert not player.has_history_response
    player.observe(None, NOW)
    assert player.has_history_response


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
    assert context(State("media_player.fixture", state, attributes)) == phase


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
