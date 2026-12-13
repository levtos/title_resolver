"""Synthetic pages from the reliability audit. No device or network required."""

from datetime import timedelta

import pytest

from custom_components.title_resolver.netflix import parse_history
from custom_components.title_resolver.playback import Playback

from .test_netflix import history
from .test_playback import NOW


def row(number, bookmark=10, *, stamp=None):
    when = NOW + timedelta(seconds=number if stamp is None else stamp)
    return dict(
        movieID=number,
        title=f"Item {number}",
        bookmark=bookmark,
        date=int(when.timestamp() * 1000),
    )


def observe(player, seconds, *rows, phase="playing"):
    player.change(phase)
    player.observe(parse_history(history(*rows)), NOW + timedelta(seconds=seconds))
    return player.visible.content_id if player.visible else None


@pytest.fixture
def player():
    playback = Playback(exclusive_profile=True)
    observe(playback, 0, row(9, stamp=0))
    assert observe(playback, 5, row(1)) == "1"
    return playback


def test_autoplay_and_return_same_session(player):
    generation = player.generation
    assert observe(player, 10, row(2), row(1)) == "2"
    assert observe(player, 15, row(3), row(2), row(1)) == "3"
    assert observe(player, 20, row(3), row(2), row(1, 11)) == "1"
    assert player.generation == generation
    assert player.title_evidence == "bookmark_progress"
    assert player.visible.title == "Item 1"


@pytest.mark.parametrize("older", [True, False])
def test_hold_retains_delta_until_playing(player, older):
    if older:
        observe(player, 6, row(1), row(2, stamp=0))
        page = (row(1), row(2, 11, stamp=0))
    else:
        page = (row(2), row(1))
    original = player.accepted_at
    for t in (10, 20, 30):
        assert observe(player, t, *page, phase="ambiguous") == "1"
        assert player.identity == "held"
        assert player.accepted_at == original
    assert observe(player, 35, *page) == "2"
    assert player.identity == "observed"
    assert (
        player.title_evidence
        == player.decision
        == ("bookmark_progress" if older else "accepted")
    )
    assert player.accepted_at == NOW + timedelta(seconds=35)
    observe(player, 40, *page)
    assert player.identity == "held"
    assert player.accepted_at == NOW + timedelta(seconds=35)


@pytest.mark.parametrize(
    "reason",
    [
        "stop",
        "reset",
        "missing",
        "gone",
        "empty",
        "duplicate",
        "conflict",
        "outside",
        "expired",
    ],
)
def test_pending_cannot_be_replayed(player, reason):
    a, b = row(1), row(2)
    observe(player, 10, b, a, phase="ambiguous")
    t = 20
    if reason in ("outside", "stop"):
        player.change("outside" if reason == "outside" else "stopped")
    elif reason == "expired":
        observe(player, 609, b, a, phase="ambiguous")
        t = 610
    else:
        page = {
            "reset": [row(2, 0), a],
            "missing": [row(2, None), a],
            "gone": [a],
            "empty": [],
            "duplicate": [b, b, a],
            "conflict": [b, row(1, 11)],
        }[reason]
        observe(player, 15, *page, phase="ambiguous")
        if reason in ("reset", "missing", "conflict"):
            b, a = page
    assert observe(player, t, b, a) != "2"
    assert player.identity != "observed"
    if reason == "expired":
        assert player.visible is None
        assert player.decision == "hold_expired"


def test_pause_is_not_a_title_deadline(player):
    player.change("paused")
    assert observe(player, 7200, row(1)) == "1"
    assert player.identity == "held"
    assert player.accepted_at == NOW + timedelta(seconds=5)


def test_conflict_does_not_renew_hold(player):
    for t in (10, 300, 609):
        assert observe(player, t, row(2), row(1, 11)) == "1"
        assert player.reason == "conflict"
    assert observe(player, 610, row(2), row(1, 11)) is None
    assert observe(player, 620, row(2, 12), row(1, 11)) == "2"


@pytest.mark.parametrize("failure", ["future", "incomplete", "bad_date", "empty"])
def test_gap_cannot_create_progress_or_poison_maximum(player, failure):
    page = {
        "future": [row(2, stamp=3600)],
        "incomplete": [{**row(2), "title": ""}, row(1, 11)],
        "bad_date": [{**row(2), "date": "bad"}, row(1, 11)],
        "empty": [],
    }[failure]
    assert observe(player, 10, *page) == "1"
    assert player.identity == "held"
    assert player.accepted_at == NOW + timedelta(seconds=5)
    assert player.decision == {
        "future": "future_history",
        "empty": "empty_history",
    }.get(failure, "incomplete_history")
    observe(player, 15, row(1, 12))
    assert player.identity == "held"
    assert observe(player, 20, row(3), row(1, 12)) == "3"


def test_late_progress_reset_and_reappearance(player):
    assert observe(player, 10, row(2), row(1)) == "2"
    assert observe(player, 15, row(2), row(1, 11)) == "1"
    assert observe(player, 20, row(2, 0), row(1, 11)) == "1"
    assert observe(player, 25, row(2, 2), row(1, 11)) == "2"
    observe(player, 30, row(2, 2))
    assert observe(player, 35, row(2, 2), row(1, 90)) == "2"
    assert player.identity == "held"


def test_tie_reorder_and_title_correction(player):
    b = row(2, stamp=1)
    assert observe(player, 10, b, row(1)) == "1"
    assert observe(player, 15, row(1), b) == "1"
    assert player.reordered
    observe(player, 20, row(2))
    observe(player, 25, {**row(2), "title": "Corrected"})
    assert player.identity == "held"
    observe(player, 30, {**row(2, 20), "title": "Corrected"})
    assert player.visible.title == "Corrected"


def test_same_title_progress_in_break_does_not_expire_stable_hold(player):
    original = player.accepted_at
    observe(player, 10, row(1, 11), phase="ambiguous")
    assert observe(player, 800, row(1, 11)) == "1"
    assert player.identity == "held"
    assert player.accepted_at == original


def test_pending_reset_after_intermediate_rise(player):
    for seconds, bookmark in [(10, 10), (20, 50), (30, 20)]:
        observe(player, seconds, row(2, bookmark), row(1), phase="ambiguous")
    assert observe(player, 35, row(2, 20), row(1)) == "1"
    assert player.pending is None


def test_entry_expires_and_is_not_resurrected(player):
    player.change("outside", app_exit_at=NOW + timedelta(seconds=6))
    b = row(2, stamp=9)
    observe(player, 10, b, phase="ambiguous")
    assert observe(player, 610, b) is None
    assert player.pending is None
    assert observe(player, 620, b) is None


def test_delayed_response_needs_live_recheck(player):
    player.observe(
        parse_history(history(row(2))),
        NOW + timedelta(seconds=10),
        started_playing=False,
    )
    assert player.identity == "held"
    assert player.pending
    assert observe(player, 15, row(2)) == "2"


def test_invalid_page_cancels_pending_and_requires_new_comparison(player):
    observe(player, 10, row(2), phase="ambiguous")
    observe(player, 15, row(2), {"date": 0})
    assert not player.pending
    assert player.reason == "stale"
    assert observe(player, 20, row(2, 11)) == "1"
    assert observe(player, 25, row(2, 12)) == "2"
