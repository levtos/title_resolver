"""Cross the real HA boundary using only synthetic HTTP responses."""

import asyncio
import json
from datetime import timedelta
from email.utils import format_datetime

import pytest
from homeassistant.util import dt as dt_util

from custom_components.title_resolver.const import (
    CONF_EXCLUSIVE_PROFILE,
    CONF_REFERENCE_ENTITY,
)
from custom_components.title_resolver.coordinator import NetflixCoordinator
from custom_components.title_resolver.netflix import CatalogMetadata

from .test_home_assistant import (
    ENTITY,
    PAGE,
    REFERENCE,
    TEST_SESSION,
    Response,
    _start,
)
from .test_home_assistant import (
    netflix_http as netflix_http,
)
from .test_netflix import history
from .test_playback import FILM

APP = {"app_id": "com.netflix.Netflix"}


def reply(*rows):
    return Response(json.dumps(history(*rows)))


def film(number):
    return dict(
        movieID=number,
        title=f"Film {number}",
        type="movie",
        date=1600000000000 + number * 1000,
    )


@pytest.fixture
async def active(hass, netflix_http):
    queue, _ = netflix_http
    queue.extend([Response(PAGE), reply(film(1))])
    profile = await _start(hass, TEST_SESSION)
    entry = (await hass.config_entries.flow.async_configure(profile["flow_id"], {}))[
        "result"
    ]
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {CONF_REFERENCE_ENTITY: REFERENCE, CONF_EXCLUSIVE_PROFILE: True},
    )
    await hass.async_block_till_done()
    queue.append(reply(film(1)))
    hass.states.async_set(REFERENCE, "playing", APP)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry.runtime_data


async def test_same_session_contract(hass, active, netflix_http):
    queue, _ = netflix_http
    generation = active.playback.generation

    async def step(state, rows, expected, decision, *, enrich=False):
        queue.append(reply(*rows))
        if enrich:
            queue.append(Response("{}"))
        if hass.states.get(REFERENCE).state == state:
            await active.async_request_refresh()
        else:
            hass.states.async_set(REFERENCE, state, APP)
        await hass.async_block_till_done(wait_background_tasks=True)
        attrs = hass.states.get(ENTITY).attributes
        assert attrs["netflix_session_generation"] == generation
        assert attrs["media_content_id"] == str(expected)
        assert attrs["media_title"] == f"Film {expected}"
        assert attrs["candidate_decision"] == decision
        assert not queue
        return attrs

    a, b, c = {**film(2), "bookmark": 5}, film(3), film(4)
    first = await step("playing", [a], 2, "accepted", enrich=True)
    held = await step("buffering", [b, a], 2, "attribution_pending")
    assert held["title_identity"] == "held"
    assert first["observed_at"] == held["observed_at"]
    second = await step("playing", [b, a], 3, "accepted", enrich=True)
    third = await step("playing", [c, b, a], 4, "accepted", enrich=True)
    last = await step("playing", [c, b, {**a, "bookmark": 6}], 2, "bookmark_progress")
    for attrs in [first, second, third, last]:
        assert attrs["title_evidence"] == attrs["candidate_decision"]
        assert attrs["title_identity"] == "observed"
        assert attrs["current_title_quality"] == "partial_evidence"
        assert attrs["attribution"] == "exclusive_profile_correlation"
        assert (
            attrs["netflix_session_started_at"]
            <= attrs["observed_at"]
            <= attrs["last_successful_poll"]
        )


async def test_stop_crossing_single_flight(hass, active, netflix_http):
    queue, calls = netflix_http
    before = len(calls)
    started, late = asyncio.Event(), hass.loop.create_future()
    queue.append((started, late))
    first = asyncio.create_task(active.async_request_refresh())
    await asyncio.wait_for(started.wait(), 2)
    second = asyncio.create_task(active.async_request_refresh())
    await asyncio.sleep(0)
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    assert not late.cancelled()
    hass.states.async_set(REFERENCE, "stopped", APP)
    hass.states.async_set(REFERENCE, "playing", APP)
    await hass.async_block_till_done()
    queue.append(reply(film(1)))
    late.set_result(reply(film(2)))
    await first
    await hass.async_block_till_done(wait_background_tasks=True)
    assert active.discarded_responses == 1
    assert not active.data.item
    assert len(calls) == before + 2
    assert not queue


async def test_stale_catalog_never_seeds_cache(hass, active, netflix_http):
    queue, _ = netflix_http
    started, late = asyncio.Event(), hass.loop.create_future()
    queue.extend([reply(film(2)), (started, late)])
    await active.async_request_refresh()
    await asyncio.wait_for(started.wait(), 2)
    hass.states.async_set(REFERENCE, "off", {})
    await hass.async_block_till_done()
    late.set_result(
        Response(json.dumps({"video": {"id": 2, "type": "movie", "title": "Old"}}))
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not active._metadata
    assert not active.data.item
    assert not active._timer


@pytest.mark.parametrize(
    "header,seconds", [("172800", 172800), ("date", 7200), ("bad", 300), ("1", 120)]
)
async def test_retry_after(hass, active, netflix_http, header, seconds):
    queue, calls = netflix_http
    if header == "date":
        header = format_datetime(
            dt_util.utcnow() + timedelta(seconds=seconds), usegmt=True
        )
    queue.append(Response(status=429, headers={"Retry-After": header}))
    await active.async_request_refresh()
    assert seconds - 2 <= active.retry_in_seconds <= seconds
    before = len(calls)
    await active.async_request_refresh()
    await hass.config_entries.async_reload(active._entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(calls) == before
    assert active._closed and active._timer is None


async def test_metadata_mismatch():
    assert (
        NetflixCoordinator._with_metadata(
            FILM, CatalogMetadata("Other", "tvshow", 1, 2)
        )
        == FILM
    )
