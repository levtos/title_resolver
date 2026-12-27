"""Regression coverage for a single failed Netflix history request."""

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.title_resolver.netflix import HistoryRow
from custom_components.title_resolver.playback import UNCERTAINTY_WINDOW

from .test_playback import FILM, NOW, started


@pytest.mark.parametrize("expired", [False, True])
def test_unchanged_history_recovers_title_after_request_failure(expired):
    playback = started()
    observed_at = playback.accepted_at
    failed_at = NOW + timedelta(seconds=30)
    playback.gap(failed_at, "request_failed")
    assert playback.reason == "stale"

    recovered_at = failed_at + timedelta(seconds=15)
    if expired:
        recovered_at = failed_at + UNCERTAINTY_WINDOW
        assert playback.expire(recovered_at)
        assert playback.visible is None

    playback.observe(FILM, recovered_at)
    playback.observe(FILM, recovered_at + UNCERTAINTY_WINDOW)
    assert playback.visible == FILM
    assert playback.identity == "held"
    assert playback.reason == "partial_evidence"
    assert playback.accepted_at == observed_at


def test_unchanged_history_does_not_cancel_a_conflict():
    playback = started()
    conflict_at = NOW + timedelta(seconds=10)
    conflicting = replace(
        FILM,
        content_id="201",
        history_time=conflict_at,
        page=(HistoryRow("201", conflict_at, 0), HistoryRow("202", conflict_at, 0)),
    )
    playback.observe(conflicting, conflict_at)
    assert playback.reason == "conflict"
    playback.gap(conflict_at + timedelta(seconds=1), "request_failed")
    playback.observe(FILM, conflict_at + timedelta(seconds=16))
    assert playback.expire(conflict_at + UNCERTAINTY_WINDOW)
    assert playback.visible is None
