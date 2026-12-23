"""Follow the device through real HA states for both entities."""

import asyncio

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.title_resolver.const import (
    CONF_EXCLUSIVE_PROFILE,
    CONF_REFERENCE_ENTITY,
    CONF_REMOVE_TMDB_TOKEN,
    CONF_TMDB_TOKEN,
)

from .test_home_assistant import (
    ENTITY,
    REFERENCE,
    Response,
)
from .test_home_assistant import netflix_http as netflix_http
from .test_runtime_reliability import APP, film, reply
from .test_runtime_reliability import active as active
from .test_tmdb import TOKEN, found, movie, show

APPLE_TV = "media_player.title_resolver_apple_tv"
OLD = {
    "app_id": "com.disney.disneyplus",
    "app_name": "Disney+",
    "media_title": "Alt",
}


async def report(hass, state, attributes=None):
    hass.states.async_set(REFERENCE, state, attributes or {})
    await hass.async_block_till_done(wait_background_tasks=True)
    return hass.states.get(APPLE_TV), hass.states.get(ENTITY)


async def wait(hass, freezer, seconds):
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    return hass.states.get(APPLE_TV), hass.states.get(ENTITY)


async def titled(hass, active, queue):
    queue.extend([reply(film(2), film(1)), Response("{}")])
    await active.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ENTITY).attributes["media_title"] == "Film 2"
    assert not queue


async def test_false_exits_keep_title_session_and_history(
    hass, active, netflix_http, freezer
):
    queue, calls = netflix_http
    await titled(hass, active, queue)
    before = hass.states.get(ENTITY).attributes
    requests = len(calls)

    tv, netflix = await report(hass, "paused", OLD)
    assert tv.attributes["app_id"] == APP["app_id"]
    # Only the new entity follows the resting device; Netflix keeps its status.
    assert (tv.state, netflix.state) == ("paused", "playing")
    assert tv.attributes["held"] and tv.attributes["held_until"]
    assert tv.attributes["media_title"] == "Film 2"
    assert tv.attributes["media_kind"] == "movie"
    assert tv.attributes["media_kind_source"] == "netflix"
    assert netflix.attributes.keys() == before.keys()
    for name in (
        "media_title",
        "reference_app",
        "reference_state",
        "playback_state",
        "session_phase",
        "netflix_session_generation",
        "netflix_session_started_at",
        "observed_at",
    ):
        assert netflix.attributes[name] == before[name]
    assert netflix.attributes["title_identity"] == "held"
    assert netflix.attributes["poll_interval_seconds"] is None
    await active.async_request_refresh()
    assert len(calls) == requests

    freezer.tick(2)
    queue.append(reply(film(2), film(1)))
    tv, _ = await report(hass, "idle", APP)
    assert not tv.attributes["held"]
    await report(hass, "paused", OLD)
    freezer.tick(15)
    # The new row is dated long before the jump, but was not known before it.
    queue.extend([reply(film(3), film(2), film(1)), Response("{}")])
    tv, netflix = await report(hass, "playing", APP)
    assert netflix.attributes["media_title"] == "Film 3"
    assert netflix.attributes["title_evidence"] == "accepted"
    assert tv.attributes["media_title"] == "Film 3"
    assert tv.attributes["title_quality"] == "partial_evidence"
    assert (
        netflix.attributes["netflix_session_generation"]
        == before["netflix_session_generation"]
    )
    assert not queue


@pytest.mark.parametrize("state", ["idle", "unknown", "unavailable"])
async def test_missing_app_for_140_seconds(hass, active, netflix_http, freezer, state):
    queue, _ = netflix_http
    await titled(hass, active, queue)
    tv, netflix = await report(hass, state)
    assert tv.state == ("paused" if state == "idle" else "playing")
    assert tv.attributes["held"]
    assert tv.attributes["media_title"] == "Film 2"
    assert netflix.state == "playing"
    assert netflix.attributes["reference_app"] == "netflix"
    assert netflix.attributes["reference_state"] == (
        "playing" if state == "idle" else state
    )
    await wait(hass, freezer, 140)
    queue.extend([reply(film(3), film(2), film(1)), Response("{}")])
    _, netflix = await report(hass, "playing", APP)
    assert netflix.attributes["media_title"] == "Film 3"
    assert not queue


@pytest.mark.parametrize("before", ["paused", "idle"])
async def test_resting_status_is_not_changed_by_a_hold(
    hass, active, netflix_http, before
):
    await report(hass, "off")
    await report(hass, "playing", OLD)
    await report(hass, before, OLD)
    other = {"app_id": "test.other", "app_name": "Andere"}
    for state in ("paused", "idle", "unknown"):
        tv, _ = await report(hass, state, other)
        assert tv.attributes["held"]
        assert tv.state == before
        assert tv.attributes["app_name"] == "Disney+"
        assert tv.attributes["media_title"] == "Alt"


async def test_false_exit_before_netflix_ever_played(
    hass, active, netflix_http, freezer
):
    """Netflix idle, short jump, idle with a new row, then playing."""
    queue, _ = netflix_http
    await report(hass, "off")
    queue.append(reply(film(1)))
    tv, netflix = await report(hass, "idle", APP)
    assert tv.state == "idle" and tv.attributes.get("app_id") is None
    assert netflix.attributes["candidate_decision"] == "baseline"
    generation = netflix.attributes["netflix_session_generation"]
    tv, netflix = await report(hass, "paused", OLD)
    assert tv.state == "idle" and not tv.attributes["held"]
    assert netflix.attributes["session_phase"] == "ambiguous"
    freezer.tick(20)
    queue.append(reply(film(2), film(1)))
    _, netflix = await report(hass, "idle", APP)
    assert "media_title" not in netflix.attributes
    assert netflix.attributes["candidate_pending"]
    # Without playback, the same row is never shown.
    queue.append(reply(film(2), film(1)))
    await active.async_request_refresh()
    assert "media_title" not in hass.states.get(ENTITY).attributes
    queue.extend([reply(film(2), film(1)), Response("{}")])
    tv, netflix = await report(hass, "playing", APP)
    assert netflix.attributes["media_title"] == "Film 2"
    assert netflix.attributes["netflix_session_generation"] == generation
    assert tv.attributes["media_title"] == "Film 2"
    assert not queue


async def test_first_history_answer_during_the_jump_becomes_the_baseline(
    hass, active, netflix_http, freezer
):
    queue, _ = netflix_http
    await report(hass, "off")
    started, late = asyncio.Event(), hass.loop.create_future()
    queue.append((started, late))
    hass.states.async_set(REFERENCE, "idle", APP)
    await asyncio.wait_for(started.wait(), 2)
    hass.states.async_set(REFERENCE, "paused", OLD)
    late.set_result(reply(film(1)))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert active.playback.has_history_response
    queue.append(reply(film(2), film(1)))
    await report(hass, "idle", APP)
    queue.extend([reply(film(2), film(1)), Response("{}")])
    _, netflix = await report(hass, "playing", APP)
    assert netflix.attributes["media_title"] == "Film 2"


@pytest.mark.parametrize("failing", [False, True])
async def test_late_answers_during_hold_are_discarded(
    hass, active, netflix_http, failing
):
    queue, _ = netflix_http
    await titled(hass, active, queue)
    started, late = asyncio.Event(), hass.loop.create_future()
    queue.append((started, late))
    refresh = asyncio.create_task(active.async_request_refresh())
    await asyncio.wait_for(started.wait(), 2)
    hass.states.async_set(REFERENCE, "paused", OLD)
    late.set_result(
        Response(status=503) if failing else reply(film(3), film(2), film(1))
    )
    await refresh
    await hass.async_block_till_done(wait_background_tasks=True)
    attributes = hass.states.get(ENTITY).attributes
    assert attributes["media_title"] == "Film 2"
    assert attributes["discarded_responses"] == 1
    assert attributes["poll_error"] is None
    queue.extend([reply(film(3), film(2), film(1)), Response("{}")])
    _, netflix = await report(hass, "playing", APP)
    assert netflix.attributes["media_title"] == "Film 3"


async def test_real_exits(hass, active, netflix_http, freezer):
    queue, _ = netflix_http
    await titled(hass, active, queue)
    tv, netflix = await report(hass, "paused", OLD)
    left = dt_util.utcnow()
    tv, netflix = await wait(hass, freezer, 179)
    assert netflix.attributes["media_title"] == "Film 2"
    # The timer ends the hold without another device report.
    tv, netflix = await wait(hass, freezer, 2)
    assert "media_title" not in netflix.attributes
    assert netflix.attributes["reference_app"] == "other"
    assert netflix.state == "idle"
    assert tv.state == "idle"
    assert "media_title" not in tv.attributes
    # The exit counts from the moment Netflix was last seen.
    assert active.playback._entry_baseline[1] == left

    queue.append(reply(film(2), film(1)))
    await report(hass, "playing", APP)
    tv, netflix = await report(hass, "playing", OLD)
    assert netflix.attributes["reference_app"] == "other"
    assert (tv.state, tv.attributes["app_name"]) == ("playing", "Disney+")
    assert tv.attributes["media_title"] == "Alt"


async def test_expired_hold_does_not_bring_back_the_previous_app(
    hass, active, netflix_http, freezer
):
    await report(hass, "off")
    other = {"app_id": "test.tv", "app_name": "TV", "media_title": "Neu"}
    await report(hass, "playing", OLD)
    await report(hass, "playing", other)
    tv, _ = await report(hass, "paused", OLD)
    assert tv.attributes["held"] and tv.attributes["media_title"] == "Neu"
    tv, _ = await wait(hass, freezer, 181)
    assert tv.state == "idle" and not tv.attributes["held"]
    assert "media_title" not in tv.attributes
    assert tv.attributes.get("app_name") is None
    tv, _ = await report(hass, "playing", OLD)
    assert (tv.state, tv.attributes["media_title"]) == ("playing", "Alt")


async def test_power_off_ends_a_hold(hass, active, netflix_http):
    await titled(hass, active, netflix_http[0])
    await report(hass, "paused", OLD)
    tv, netflix = await report(hass, "off")
    assert tv.state == "off"
    assert "media_title" not in netflix.attributes
    assert not active.holding and active._hold_timer is None


async def test_netflix_menu_is_read_while_another_app_is_held(
    hass, active, netflix_http
):
    queue, calls = netflix_http
    await report(hass, "off")
    await report(hass, "playing", OLD)
    requests = len(calls)
    queue.append(reply(film(1)))
    tv, netflix = await report(hass, "idle", APP)
    assert tv.attributes["app_name"] == "Disney+" and tv.attributes["held"]
    assert netflix.attributes["candidate_decision"] == "baseline"
    assert len(calls) == requests + 1


async def test_unload_cancels_the_hold_timer(hass, active, netflix_http):
    await titled(hass, active, netflix_http[0])
    await report(hass, "paused", OLD)
    assert active._hold_timer
    await hass.config_entries.async_unload(active.config_entry.entry_id)
    assert active._hold_timer is None


async def configure(hass, entry, data):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {CONF_REFERENCE_ENTITY: REFERENCE, CONF_EXCLUSIVE_PROFILE: True, **data},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return flow, result


async def test_tmdb_option_and_published_kind(
    hass, active, netflix_http, freezer, caplog
):
    queue, calls = netflix_http
    entry = active.config_entry
    await report(hass, "off")
    queue.append(Response(status=401))
    _, result = await configure(hass, entry, {CONF_TMDB_TOKEN: TOKEN})
    assert result["errors"] == {CONF_TMDB_TOKEN: "invalid_tmdb_token"}
    _, result = await configure(hass, entry, {CONF_TMDB_TOKEN: "zu kurz"})
    assert result["errors"] == {CONF_TMDB_TOKEN: "invalid_tmdb_token"}
    # An outage does not block saving.
    queue.append(Response(status=503))
    _, result = await configure(hass, entry, {CONF_TMDB_TOKEN: TOKEN})
    assert "errors" not in result
    assert entry.options[CONF_TMDB_TOKEN] == TOKEN
    flow, _ = await configure(hass, entry, {})
    assert entry.options[CONF_TMDB_TOKEN] == TOKEN
    for key in flow["data_schema"].schema:
        assert TOKEN not in str(getattr(key, "description", None))

    series = {"app_id": "test.tv", "app_name": "TV", "media_title": "Beispiel"}
    tv, _ = await report(hass, "playing", series)
    assert tv.attributes["media_kind"] == "unknown"
    assert tv.attributes["media_kind_reason"] == "pending"
    queue.extend([found(), found(show())])
    tv, _ = await wait(hass, freezer, 11)
    assert tv.attributes["media_title"] == "Beispiel"
    assert tv.attributes["media_series_title"] == "Beispiel"
    assert tv.attributes["media_content_type"] == "tvshow"
    assert tv.attributes["media_kind_source"] == "tmdb"
    assert "TMDB" in tv.attributes["attribution"]

    named = {**series, "media_title": "Kurz - Untertitel"}
    queue.extend([found(), found(), found(show("Kurz")), found()])
    await report(hass, "playing", named)
    tv, _ = await wait(hass, freezer, 11)
    assert tv.attributes["media_kind"] == "tvshow"
    assert tv.attributes["media_kind_reason"] == "short_title_match"
    # The app's own title stays, TMDB never shortens it.
    assert tv.attributes["media_title"] == "Kurz - Untertitel"
    assert tv.attributes["media_series_title"] == "Kurz - Untertitel"

    clip = {**OLD, "media_title": "Film", "media_duration": 120}
    queue.extend([found(movie("Film")), found()])
    await report(hass, "playing", clip)
    tv, _ = await wait(hass, freezer, 11)
    assert tv.attributes["media_kind"] == "unknown"
    assert tv.attributes["media_kind_reason"] == "too_short"
    count = len(calls)
    tv, _ = await report(hass, "playing", {**clip, "media_duration": 6000})
    assert tv.attributes["media_kind"] == "movie"

    for app in ("stashyTV", "AirPlay", "Fotos"):
        await report(
            hass,
            "playing",
            {"app_id": f"test.{app}", "app_name": app, "media_title": "Privat"},
        )
        tv, _ = await wait(hass, freezer, 11)
        assert tv.state == "playing"
        assert tv.attributes["media_kind"] == "unknown"
    assert len(calls) == count
    for state in hass.states.async_all():
        assert TOKEN not in str(state.as_dict())
    assert TOKEN not in caplog.text

    await configure(hass, entry, {CONF_REMOVE_TMDB_TOKEN: True})
    assert CONF_TMDB_TOKEN not in entry.options
    assert CONF_REMOVE_TMDB_TOKEN not in entry.options


async def test_existing_setup_gains_one_entity(hass, active):
    entry = active.config_entry
    assert entry.version == 1
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {(item.entity_id, item.unique_id) for item in entities} == {
        (ENTITY, "netflix"),
        (APPLE_TV, "apple_tv"),
    }


async def test_apple_tv_survives_an_expired_netflix_login(hass, active, netflix_http):
    netflix_http[0].append(Response(status=401))
    await active.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    tv, netflix = await report(hass, "playing", OLD)
    assert netflix.state == "unavailable"
    assert (tv.state, tv.attributes["media_title"]) == ("playing", "Alt")


def episode(number, name="Serie"):
    return film(number) | {
        "title": f'{name}: Staffel 1: "Folge {number}"',
        "episodeTitle": f"Folge {number}",
        "seriesTitle": name,
        "series": 900,
        "type": "episode",
    }


async def test_netflix_poster(hass, active, netflix_http, freezer, caplog):
    queue, calls = netflix_http
    entry = active.config_entry
    await report(hass, "off")
    queue.append(Response("{}"))
    await configure(hass, entry, {CONF_TMDB_TOKEN: TOKEN})
    active = entry.runtime_data

    async def play(*rows):
        queue.extend([reply(*rows), Response("{}")])
        await active.async_request_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert not queue
        return hass.states.get(APPLE_TV)

    def searches():
        return [
            options["params"]["query"]
            for _, url, options in calls
            if "/search/" in str(url)
        ]

    queue.append(reply(film(1)))
    tv, _ = await report(hass, "playing", APP)
    assert "entity_picture" not in tv.attributes
    assert tv.attributes["poster_reason"] is None

    tv = await play(episode(2), film(1))
    assert tv.attributes["media_series_title"] == "Serie"
    assert tv.attributes["poster_reason"] == "pending"
    assert "attribution" not in tv.attributes
    # Netflix keeps polling next to the lookup.
    active._cancel_timer()
    queue.extend([found(), found(show("Serie") | {"poster_path": "/serie.jpg"})])
    tv, netflix = await wait(hass, freezer, 11)
    assert searches() == ["Serie", "Serie"]
    assert tv.attributes["poster_reason"] == "found"
    # Clients get the picture from Home Assistant, never from TMDB.
    assert tv.attributes["entity_picture"].startswith(
        f"/api/media_player_proxy/{APPLE_TV}"
    )
    assert "TMDB" in tv.attributes["attribution"]
    # Title and kind still come from Netflix.
    assert tv.attributes["media_title"] == "Folge 2"
    assert tv.attributes["media_kind_source"] == "netflix"
    assert "entity_picture" not in netflix.attributes
    picture = tv.attributes["entity_picture"]

    tv = await play(episode(3), episode(2), film(1))
    assert tv.attributes["media_title"] == "Folge 3"
    assert tv.attributes["entity_picture"] == picture
    active._cancel_timer()
    await wait(hass, freezer, 11)
    assert len(searches()) == 2

    # The poster belongs to the held title, a new title never inherits it.
    tv, _ = await report(hass, "paused", OLD)
    assert tv.attributes["held"]
    assert tv.attributes["entity_picture"] == picture
    queue.append(reply(episode(3), episode(2), film(1)))
    await report(hass, "playing", APP)
    tv = await play(film(4), episode(3), episode(2), film(1))
    assert tv.attributes["media_title"] == "Film 4"
    assert "entity_picture" not in tv.attributes
    active._cancel_timer()
    queue.extend([found(movie("Film 4") | {"poster_path": "/film.jpg"}), found()])
    tv, _ = await wait(hass, freezer, 11)
    assert searches()[2:] == ["Film 4", "Film 4"]
    assert tv.attributes["entity_picture"] != picture
    assert not queue
    assert TOKEN not in caplog.text


async def test_netflix_titles_stay_local_without_a_token(
    hass, active, netflix_http, freezer
):
    queue, calls = netflix_http
    await titled(hass, active, queue)
    active._cancel_timer()
    count = len(calls)
    tv, _ = await wait(hass, freezer, 11)
    assert tv.attributes["poster_reason"] == "no_key"
    assert "entity_picture" not in tv.attributes
    assert len(calls) == count
