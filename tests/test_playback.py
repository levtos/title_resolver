"""Exercise source-independent playback and session evidence."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.title_resolver.netflix import (
    HistoryRow,
    Viewing,
    exact_metadata,
    parse_history,
)
from custom_components.title_resolver.playback import (
    Playback,
    context,
    reference_playback_state,
)

from .test_netflix import history

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)
OLD = Viewing(
    "111", "Old", NOW - timedelta(minutes=8), None, "movie", None, None, 1, 10
)
FILM = replace(OLD, title="Film", history_time=NOW, bookmark=20)


def started() -> Playback:
    playback = Playback(exclusive_profile=True)
    playback.change("ambiguous")
    playback.observe(OLD, NOW)
    assert playback.visible is None
    playback.change("playing")
    playback.observe(FILM, NOW)
    assert playback.visible == FILM
    return playback


def test_activation_without_netflix_and_first_poll_after_restart():
    playback = Playback(exclusive_profile=True)
    playback.observe(OLD, NOW)
    assert playback.visible is None
    assert playback.generation == 0
    playback.change("playing")
    playback.observe(FILM, NOW)
    assert playback.visible is None
    assert playback.decision == "baseline"


def test_hold_through_ad_pause_and_ambiguous_browsing_without_refresh():
    playback = started()
    later = NOW + timedelta(minutes=2)
    for phase in ("ambiguous", "playing", "paused", "playing", "ambiguous"):
        playback.change(phase)
        playback.observe(FILM, later)
        assert playback.visible == FILM
        assert playback.identity == "held"
        assert playback.accepted_at == NOW
    playback.observe(None, later)
    assert playback.visible == FILM


@pytest.mark.parametrize("first_phase", ["playing", "ambiguous"])
def test_new_entry_during_app_gap_is_accepted_when_playing(first_phase):
    playback = started()
    exit_at = NOW + timedelta(seconds=10)
    history_at = exit_at + timedelta(seconds=27)
    playing_at = history_at + timedelta(seconds=33)
    new = replace(FILM, content_id="222", history_time=history_at, bookmark=None)

    playback.change("outside", app_exit_at=exit_at)
    assert playback.visible is None
    playback.change(first_phase)
    playback.observe(new, playing_at)
    assert playback.revision == 1
    if first_phase == "ambiguous":
        assert playback.visible is None
        playback.observe(new, playing_at)
        assert playback.visible is None
        playback.change("playing")
        playback.observe(new, playing_at)
    assert playback.visible == new
    assert playback.decision == "accepted_on_entry"
    playback.observe(new, playing_at + timedelta(seconds=5))
    assert playback.title_evidence == "accepted_on_entry"
    assert playback.decision == "unchanged"


@pytest.mark.parametrize(
    "scenario", ["unchanged", "old", "lost_reference", "ambiguous_rows", "shared"]
)
def test_entry_comparison_does_not_promote_ambiguous_or_old_history(scenario):
    playback = started()
    exit_at = NOW + timedelta(seconds=10)
    new_at = exit_at + timedelta(seconds=20)
    current = replace(FILM, content_id="222", history_time=new_at)
    if scenario == "old":
        current = replace(current, history_time=NOW + timedelta(seconds=5))
    elif scenario == "unchanged":
        current = FILM
    elif scenario == "ambiguous_rows":
        current = replace(
            current,
            page=(
                HistoryRow("222", new_at, None),
                HistoryRow("333", new_at - timedelta(seconds=1), None),
            ),
        )
    elif scenario == "shared":
        playback.exclusive_profile = False

    playback.change("outside", app_exit_at=exit_at)
    if scenario == "lost_reference":
        playback.change("outside")
    playback.change("playing")
    playback.observe(current, new_at)
    assert playback.visible is None
    assert playback.decision == (
        "conflict" if scenario == "ambiguous_rows" else "baseline"
    )


def test_stopped_hides_title_until_new_evidence_and_exit_clears_session():
    playback = started()
    playback.change("stopped")
    assert playback.visible is None
    assert playback.item == FILM
    playback.change("playing")
    playback.observe(FILM, NOW)
    assert playback.visible is None
    next_time = NOW + timedelta(minutes=1)
    playback.observe(replace(FILM, history_time=next_time), next_time)
    assert playback.visible.content_id == FILM.content_id
    assert playback.accepted_at == next_time
    generation = playback.generation
    playback.change("outside")
    assert playback.visible is None
    assert playback.generation != generation
    playback.change("playing")
    playback.observe(FILM, NOW)
    assert playback.visible is None


@pytest.mark.parametrize("when", ["on_entry", "while_waiting"])
def test_competing_progress_invalidates_ad_candidate(when):
    playback = started()
    playback.change("outside", app_exit_at=NOW + timedelta(seconds=1))
    playback.change("ambiguous")
    later = NOW + timedelta(seconds=10)
    latest = HistoryRow("222", later, None)
    old = HistoryRow(FILM.content_id, NOW, FILM.bookmark)
    new = replace(FILM, content_id="222", history_time=later, bookmark=None)
    if when == "while_waiting":
        playback.observe(replace(new, page=(latest, old)), later)
        assert playback.decision == "attribution_pending"
    conflict = replace(new, page=(latest, replace(old, bookmark=50)))
    playback.observe(conflict, later)
    assert playback.decision == "conflict"
    playback.change("playing")
    playback.observe(conflict, later + timedelta(seconds=5))
    assert playback.visible is None
    assert playback.accepted_at is None
    assert playback.reason == "conflict"


def test_duplicate_baseline_cannot_manufacture_bookmark_progress():
    playback = Playback(exclusive_profile=True)
    playback.change("playing")
    row = HistoryRow(FILM.content_id, NOW, FILM.bookmark)
    playback.observe(replace(FILM, page=(row, replace(row, bookmark=0))), NOW)
    playback.observe(FILM, NOW + timedelta(seconds=1))
    assert playback.visible is None
    assert playback.bookmark_revision == 0
    playback.observe(replace(FILM, bookmark=30), NOW + timedelta(seconds=2))
    assert playback.decision == "bookmark_progress"


def test_shared_profile_never_promotes_history():
    playback = Playback()
    playback.change("playing")
    playback.observe(OLD, NOW)
    playback.observe(FILM, NOW)
    assert playback.visible is None
    assert playback.reason == "attribution_pending"


@pytest.mark.parametrize(
    "exclusive, phase, after, conflicting, detected",
    [
        (True, "playing", 34, False, True),
        (True, "playing", 30, False, False),
        (True, "playing", 0, False, False),
        (True, "paused", 34, False, False),
        (False, "playing", 34, False, False),
        (True, "playing", 34, True, False),
    ],
)
def test_resume_identifies_the_changed_older_episode(
    exclusive, phase, after, conflicting, detected
):
    playback = Playback(exclusive_profile=exclusive)
    playback.change("ambiguous")
    old_date = int(OLD.history_time.timestamp() * 1000)
    resumed = {
        "movieID": 222,
        "date": old_date,
        "episodeTitle": "Resumed episode",
        "seriesTitle": "Series",
        "seasonNumber": 8,
        "episodeNumber": 9,
        "bookmark": 30,
    }
    newest = {
        "movieID": 333,
        "date": int(NOW.timestamp() * 1000),
        "title": "Unrelated newest title",
        "bookmark": 10,
    }
    playback.observe(parse_history(history(newest, resumed)), NOW)
    assert playback.visible is None
    playback.change(phase)
    changed = parse_history(
        history(
            {**newest, "bookmark": 20 if conflicting else 10},
            {**resumed, "bookmark": after},
        )
    )
    playback.observe(changed, NOW + timedelta(seconds=5))
    if detected:
        assert playback.visible.content_id == "222"
        assert playback.visible.title == "Resumed episode"
        assert playback.visible.episode == 9
        assert playback.decision == "bookmark_progress"
    else:
        assert playback.visible is None
        if conflicting:
            assert playback.decision == "conflict"


def test_page_deltas_include_older_bookmarks_and_reordering():
    playback = started()
    older = HistoryRow("222", OLD.history_time, 20)
    current = HistoryRow(FILM.content_id, NOW, FILM.bookmark)
    playback.observe(replace(FILM, page=(current, older)), NOW)
    later = NOW + timedelta(seconds=30)
    changed = replace(FILM, page=(replace(older, bookmark=0), current))
    playback.observe(changed, later)
    assert playback.reordered
    assert playback.changes == (
        (older.content_id, older.time.isoformat(), "bookmark_changed"),
    )
    assert playback.accepted_at == NOW
    assert playback.bookmark_changed_at is None


def test_same_row_bookmark_and_distinct_title_changes():
    playback = started()
    later = NOW + timedelta(seconds=30)
    playback.observe(replace(FILM, bookmark=0), later)
    assert playback.bookmark_changed_at == later
    assert playback.visible.content_id == FILM.content_id
    assert playback.identity == "held"
    assert playback.accepted_at == NOW
    assert playback.decision == "historical_change"
    assert playback.title_evidence == "accepted"
    series = replace(
        FILM, content_id="222", history_time=later, content_type="tvshow", episode=2
    )
    playback.observe(series, later)
    assert playback.visible == series
    assert playback.bookmark_changed_at is None
    film = replace(FILM, content_id="333", history_time=later + timedelta(seconds=1))
    playback.observe(film, film.history_time)
    assert playback.visible == film
    assert playback.visible.episode is None


def test_conflicting_new_titles_keep_previously_observed_identity():
    playback = started()
    later = NOW + timedelta(minutes=1)
    changed = replace(
        FILM,
        content_id="222",
        history_time=later,
        page=(
            HistoryRow("222", later, None),
            HistoryRow("333", later, None),
        ),
    )
    playback.observe(changed, later)
    assert playback.reason == "conflict"
    assert playback.visible == FILM
    assert playback.accepted_at == NOW


@pytest.mark.parametrize(
    "state, app, phase",
    [
        ("off", True, "outside"),
        ("unavailable", True, "outside"),
        ("idle", True, "ambiguous"),
        ("buffering", True, "ambiguous"),
        ("playing", False, "outside"),
        ("paused", True, "paused"),
        ("stopped", True, "stopped"),
    ],
)
def test_local_context(state, app, phase):
    assert context(state, "com.netflix.Netflix" if app else "other", None) == phase


@pytest.mark.parametrize(
    "app, state, reported",
    [
        ("netflix", "playing", "playing"),
        ("netflix", "paused", "paused"),
        ("netflix", "idle", "unknown"),
        ("netflix", "stopped", "stopped"),
        ("other", "playing", "stopped"),
        ("inactive", "off", "stopped"),
        ("unknown", "unavailable", "unknown"),
    ],
)
def test_reference_playback_state(app, state, reported):
    assert reference_playback_state(app, state) == reported


def test_catalog_repairs_truncated_film_title_and_requires_exact_episode():
    movie = {
        "video": {"id": 111, "type": "movie", "title": "The Lost City – Das Geheimnis"}
    }
    assert exact_metadata(movie, FILM).title == "The Lost City – Das Geheimnis"
    assert exact_metadata(movie, replace(FILM, content_id="222")).title is None
    episode = replace(FILM, series_id="444")
    matching = {"id": 111, "seq": 8, "title": "Episode eight"}
    episodes = [{"id": 112, "seq": 9}, matching]
    show = {
        "video": {
            "id": 444,
            "type": "show",
            "currentEpisode": 112,
            "seasons": [{"seq": 9, "episodes": episodes}],
        }
    }
    result = exact_metadata(show, episode)
    assert (result.title, result.season, result.episode) == ("Episode eight", 9, 8)
    episodes.append(matching)
    assert exact_metadata(show, episode).title is None
