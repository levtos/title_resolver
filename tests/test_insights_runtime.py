"""Verify the optional diagnostics through the Home Assistant entities."""

import json
from datetime import timedelta

from homeassistant.util import dt as dt_util

from custom_components.title_resolver.const import (
    CONF_NETFLIX_INSIGHTS,
    CONF_TMDB_TOKEN,
)
from custom_components.title_resolver.insights_runtime import period_store

from .test_apple_tv import configure, report, titled, wait
from .test_home_assistant import ENTITY, Response, _row
from .test_home_assistant import netflix_http as netflix_http
from .test_runtime_reliability import APP, film, reply
from .test_runtime_reliability import active as active
from .test_tmdb import TOKEN, found, show

NEW_ATTRIBUTES = {
    "interruption",
    "interruption_since",
    "last_interruption",
    "session_ad_seconds",
    "estimated_season",
    "estimated_episode",
    "estimated_title",
    "last_episode_played_seconds",
    "last_episode_runtime_seconds",
}


async def test_existing_entity_contract_is_identical_with_and_without_insights(
    hass, active, netflix_http, freezer
):
    queue, calls = netflix_http
    entry = active.config_entry
    start = dt_util.utcnow()

    async def replay(enabled):
        freezer.move_to(start)
        await report(hass, "off")
        await configure(hass, entry, {CONF_NETFLIX_INSIGHTS: enabled})
        # A submission with unchanged options can leave the old coordinator running.
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        initial = len(calls)
        queue.append(reply(film(1)))
        snapshots = [await report(hass, "playing", APP)]
        await titled(hass, entry.runtime_data, queue)
        snapshots.append(await report(hass, "idle", {"app_id": "test.other"}))
        freezer.tick(timedelta(seconds=20))
        queue.append(reply(film(2), film(1)))
        snapshots.append(await report(hass, "playing", APP))
        snapshots.append(await report(hass, "off"))
        for _, netflix in snapshots:
            assert ("interruption" in netflix.attributes) is enabled
        assert not queue
        return [
            (
                state.state,
                {
                    key: value
                    for key, value in state.attributes.items()
                    if key not in NEW_ATTRIBUTES
                },
            )
            for states in snapshots
            for state in states
        ], len(calls) - initial

    assert await replay(True) == await replay(False)


async def test_season_request_and_estimate_use_separate_attributes(
    hass, active, netflix_http, freezer
):
    queue, calls = netflix_http
    entry = active.config_entry
    await report(hass, "off")
    queue.append(Response("{}"))
    await configure(hass, entry, {CONF_TMDB_TOKEN: TOKEN})
    runtime = entry.runtime_data
    queue.append(reply(film(1)))
    start = dt_util.utcnow()
    await report(hass, "playing", APP)
    first = _row()
    queue.extend([reply(first, film(1)), Response("{}")])
    await runtime.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    runtime._cancel_timer()

    seasons = Response(
        json.dumps(
            {
                "episodes": [
                    {"episode_number": n, "name": f"Testfolge {n}", "runtime": 1}
                    for n in (8, 9, 10)
                ]
            }
        )
    )
    queue.extend([found(), found(show("Example")), seasons])
    tv, netflix = await wait(hass, freezer, 11)
    assert tv.attributes["tmdb_id"] == netflix.attributes["tmdb_id"] == 2
    assert "estimated_episode" not in netflix.attributes

    _, netflix = await report(hass, "idle", {"app_id": "test.other"})
    assert netflix.state == "playing"
    assert netflix.attributes["interruption"] == "likely_ad"
    freezer.tick(timedelta(seconds=20))
    queue.append(reply(first, film(1)))
    await report(hass, "playing", APP)
    runtime._cancel_timer()
    freezer.tick(timedelta(seconds=49))
    queue.append(reply(first, film(1)))
    await runtime.async_request_refresh()
    state = hass.states.get(ENTITY)
    assert state.attributes["media_title"] == "A new episode"
    assert state.attributes["media_season"] == state.attributes["estimated_season"] == 2
    assert state.attributes["media_episode"] == 8
    assert state.attributes["estimated_episode"] == 9
    assert state.attributes["estimated_title"] == "Testfolge 9"
    assert state.attributes["session_ad_seconds"] == 20

    next_episode = _row(81234568) | {"episodeNumber": 9}
    queue.extend([reply(next_episode, first), Response("{}")])
    await runtime.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert state.attributes["media_episode"] == 9
    assert "estimated_episode" not in state.attributes
    assert state.attributes["last_episode_played_seconds"] == 60
    assert state.attributes["last_episode_runtime_seconds"] == 60
    assert sum("/season/" in str(url) for _, url, _ in calls) == 1
    assert not queue

    await report(hass, "off")
    await runtime.insights.async_flush()
    saved = await period_store(hass, entry.entry_id).async_load()
    assert all(len(period) == 2 for period in saved)
    assert saved[-2:] == [
        [start.isoformat(), (start + timedelta(seconds=11)).isoformat()],
        [
            (start + timedelta(seconds=31)).isoformat(),
            (start + timedelta(seconds=80)).isoformat(),
        ],
    ]


async def test_diagnostics_error_only_removes_diagnostics(
    hass, active, netflix_http, monkeypatch
):
    queue, _ = netflix_http
    await titled(hass, active, queue)
    before = hass.states.get(ENTITY)
    assert "interruption" in before.attributes

    def broken(*_, **_options):
        raise ValueError("synthetic diagnostics failure")

    monkeypatch.setattr(active.insights._model, "attributes", broken)
    queue.append(reply(film(2), film(1)))
    await active.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    after = hass.states.get(ENTITY)
    assert after.state == before.state
    assert after.attributes["media_title"] == before.attributes["media_title"]
    assert after.attributes["observed_at"] == before.attributes["observed_at"]
    assert after.attributes["candidate_decision"] == "unchanged"
    assert not NEW_ATTRIBUTES.intersection(after.attributes)
