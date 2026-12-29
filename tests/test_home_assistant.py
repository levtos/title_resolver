"""Exercise Home Assistant against synthetic Netflix HTTP responses."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.title_resolver.const import (
    CONF_COOKIE,
    CONF_EXCLUSIVE_PROFILE,
    CONF_REFERENCE_ENTITY,
    DOMAIN,
)
from custom_components.title_resolver.netflix import HISTORY, METADATA, SETTINGS

from .test_netflix import history

ENTITY = "media_player.title_resolver_netflix"
REFERENCE = "media_player.test_appletv"
TEST_SESSION = "NetflixId=fixture; SecureNetflixId=fixture"
PAGE = '<script>{"userInfo":{"data":{"name":"Test","userGuid":"PROFILE123"}}}</script>'
EXAMPLES = json.loads(
    (Path(__file__).parents[1] / "docs" / "prisma-netflix-cases.json").read_text(
        encoding="utf-8"
    )
)


def _check_example(hass, name):
    """Check the published HA input subset, without simulating a Prisma consumer."""
    expected = EXAMPLES[name]["attributes"]
    actual = hass.states.get(ENTITY).attributes
    assert {key: actual[key] for key in expected} == expected


class Response:
    """Minimal response implementing the client's streaming contract."""

    def __init__(self, body="", status=200, headers=None):
        self.body = body
        self.status = status
        self.headers = headers or {}
        self.content = self

    async def iter_chunked(self, size):
        yield self.body.encode()


@pytest.fixture
def netflix_http(monkeypatch):
    """Provide deterministic HTTPS fixtures without registering real credentials."""
    calls = []
    queue = []

    @asynccontextmanager
    async def request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        assert not kwargs["allow_redirects"]
        response = queue.pop(0)
        if isinstance(response, tuple):
            started, pending = response
            started.set()
            response = await pending
        yield response

    monkeypatch.setattr(aiohttp.ClientSession, "request", request)
    return queue, calls


async def _start(hass, value):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert flow["menu_options"] == ["netflix", "without_netflix"]
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "netflix"}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_COOKIE: value}
    )


def _row(number=81234567):
    return {
        "movieID": number,
        "date": int(dt_util.utcnow().timestamp() * 1000),
        "episodeTitle": "A new episode",
        "seriesTitle": "Example",
        "series": 81234560,
        "seasonNumber": 2,
        "episodeNumber": 8,
    }


async def test_setup_observation_manual_update_and_reload(hass, netflix_http):
    assert await async_setup_component(hass, "homeassistant", {})
    queue, calls = netflix_http
    baseline = _row()
    baseline["date"] -= 86400000
    first = Response(json.dumps(history(baseline)))
    queue.extend([Response(PAGE), first])
    profile = await _start(hass, TEST_SESSION)
    assert profile["step_id"] == "profile"
    assert profile["description_placeholders"] == {"profile": "Test"}
    result = await hass.config_entries.flow.async_configure(profile["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert calls[0][:2] == ("GET", SETTINGS)
    assert calls[1][:2] == ("POST", HISTORY)
    assert calls[1][2]["headers"]["Cookie"] == TEST_SESSION
    assert json.loads(calls[1][2]["data"]["param"]) == {"guid": "PROFILE123"}
    assert calls[1][2]["params"]["method"] == "call"
    state = hass.states.get(ENTITY)
    assert state.state == "unknown"
    manifest = (
        Path(__file__).parents[1] / "custom_components/title_resolver/manifest.json"
    )
    assert (
        state.attributes["resolver_version"]
        == json.loads(manifest.read_text(encoding="utf-8"))["version"]
    )
    assert state.attributes["title_evidence"] is None
    assert state.attributes["netflix_series_id"] is None
    assert state.attributes["observed_at"] is None
    assert state.attributes["playback_state"] == "unknown"
    assert state.attributes["current_title_quality"] == "unknown"
    assert "media_title" not in state.attributes

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {CONF_REFERENCE_ENTITY: REFERENCE, CONF_EXCLUSIVE_PROFILE: True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    queue.append(first)
    hass.states.async_set(REFERENCE, "idle", {"app_id": "com.netflix.Netflix"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "media_title" not in hass.states.get(ENTITY).attributes
    assert hass.states.get(ENTITY).attributes["candidate_decision"] == "baseline"
    assert len(calls) == 3

    row = _row()
    row["date"] -= 1000  # Allow the next synthetic title to be 1 ms newer.
    row["bookmark"] = 100
    row.pop("episodeNumber")
    fresh = Response(json.dumps(history(baseline, row)))
    catalog = {
        "video": {
            "type": "show",
            "id": 81234560,
            "currentEpisode": 81234568,
            "seasons": [
                {
                    "seq": 2,
                    "episodes": [
                        {"id": 81234568, "seq": 9},
                        {"id": 81234567, "seq": 8},
                    ],
                }
            ],
        }
    }
    queue.extend([fresh, Response(json.dumps(catalog))])
    hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert state.state == "playing"
    assert state.attributes["media_title"] == "A new episode"
    assert state.attributes["media_content_id"] == "81234567"
    assert state.attributes["netflix_series_id"] == "81234560"
    assert state.attributes["title_evidence"] == "accepted"
    assert state.attributes["media_season"] == 2
    assert state.attributes["media_episode"] == 8
    _check_example(hass, "new_episode")
    assert state.attributes["playback_state"] == "playing"
    assert state.attributes["playback_state_source"] == "reference_entity"
    assert state.attributes["current_title_quality"] == "partial_evidence"
    assert state.attributes["history_bookmark"] == 100
    assert state.attributes["history_bookmark_changed_at"] is None
    assert state.attributes["history_selected_row"] == 2
    assert datetime.fromisoformat(
        state.attributes["history_first_row_time"]
    ) < datetime.fromisoformat(state.attributes["candidate_history_time"])
    assert calls[-1][:2] == ("GET", METADATA)
    assert calls[-1][2]["params"]["movieid"] == "81234560"
    assert calls[-1][2]["headers"]["Cookie"] == TEST_SESSION
    assert state.attributes["netflix_url"] == "https://www.netflix.com/watch/81234567"

    queue.append(Response(json.dumps(history({**row, "bookmark": 120}))))
    await entry.runtime_data.async_request_refresh()
    state = hass.states.get(ENTITY)
    assert state.attributes["history_bookmark"] == 120
    _check_example(hass, "progress")
    assert state.attributes["title_evidence"] == "bookmark_progress"
    assert state.attributes["history_bookmark_changed_at"] is not None
    assert state.attributes["current_title_quality"] == "partial_evidence"
    queue.append(Response(json.dumps(history({**row, "bookmark": 120}))))
    await entry.runtime_data.async_request_refresh()
    held = hass.states.get(ENTITY).attributes
    assert held["candidate_decision"] == "unchanged"
    _check_example(hass, "held")
    assert held["title_evidence"] == "bookmark_progress"
    assert held["observed_at"] == state.attributes["observed_at"]

    changed = Response(json.dumps(history({**_row(81234568), "date": row["date"] + 1})))
    queue.extend([changed, Response(json.dumps(catalog))])
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": ENTITY}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert state.attributes["media_content_id"] == "81234568"
    assert state.attributes["observed_at"] is not None

    queue.append(first)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ENTITY).state == "playing"
    assert hass.states.get(ENTITY).attributes["observed_at"] is None
    assert "media_title" not in hass.states.get(ENTITY).attributes
    assert hass.states.get(ENTITY).attributes["current_title_quality"] == "unknown"
    assert hass.states.get(ENTITY).attributes["history_bookmark_changed_at"] is None

    # A previous-session request can complete after leaving Netflix.
    pending = hass.loop.create_future()
    started = asyncio.Event()
    queue.append((started, pending))
    request = entry.async_create_background_task(
        hass,
        entry.runtime_data.async_request_refresh(),
        "Manual refresh test",
        eager_start=False,
    )
    await asyncio.wait_for(started.wait(), 2)
    hass.states.async_set(REFERENCE, "playing", {"app_id": "other.app"})
    hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    queue.append(Response(json.dumps(history())))
    pending.set_result(
        Response(
            json.dumps(
                history(
                    {
                        **_row(81234569),
                        "date": int(dt_util.utcnow().timestamp() * 1000) + 10,
                    }
                )
            )
        )
    )
    await request
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "media_title" not in hass.states.get(ENTITY).attributes

    queue.append(Response(status=429, headers={"Retry-After": "240"}))
    await entry.runtime_data.async_request_refresh()
    deadline = entry.runtime_data._retry_at
    assert deadline > hass.loop.time() + 230
    request_count = len(calls)
    await entry.runtime_data.async_request_refresh()
    hass.states.async_set(REFERENCE, "off", {"app_id": "com.netflix.Netflix"})
    await hass.async_block_till_done(wait_background_tasks=True)
    await entry.runtime_data.async_request_refresh()
    assert len(calls) == request_count


@pytest.mark.parametrize(
    "scenario",
    [
        "same_title",
        "different_title",
        "expired",
        "tied_after",
        "restored",
        "assumed_state",
        "tied_before",
        "conflict_before",
    ],
)
async def test_clean_restart_rechecks_saved_title(hass, netflix_http, scenario):
    queue, _ = netflix_http
    before = _row()
    before["date"] -= 90000
    baseline = Response(json.dumps(history(before)))
    queue.extend([Response(PAGE), baseline])
    profile = await _start(hass, TEST_SESSION)
    result = await hass.config_entries.flow.async_configure(profile["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {CONF_REFERENCE_ENTITY: REFERENCE, CONF_EXCLUSIVE_PROFILE: True},
    )
    await hass.async_block_till_done()

    queue.append(baseline)
    hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    await hass.async_block_till_done(wait_background_tasks=True)
    row = _row(81234568)
    _check_example(hass, "baseline")
    queue.extend([Response(json.dumps(history(row))), Response("{}")])
    await entry.runtime_data.async_request_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    original = hass.states.get(ENTITY).attributes["observed_at"]
    assert original is not None

    if scenario in {"tied_before", "conflict_before"}:
        extra = [{**row, "movieID": 81234569}]
        if scenario == "conflict_before":
            extra = [
                {**row, "movieID": n, "date": row["date"] - n, "bookmark": 1}
                for n in (1, 2)
            ]
            queue.append(Response(json.dumps(history(row, *extra))))
            await entry.runtime_data.async_request_refresh()
            extra = [{**other, "bookmark": 5} for other in extra]
        queue.append(Response(json.dumps(history(row, *extra))))
        await entry.runtime_data.async_request_refresh()
        if scenario == "conflict_before":
            assert (
                hass.states.get(ENTITY).attributes["current_title_quality"]
                == "conflict"
            )
            _check_example(hass, "conflict")
        await entry.runtime_data._save_restart_candidate()
        assert not await entry.runtime_data._restart_store.async_load()
        return

    await entry.runtime_data._save_restart_candidate()
    if scenario == "expired":
        saved = await entry.runtime_data._restart_store.async_load()
        saved["saved_at"] = (dt_util.utcnow() - timedelta(minutes=10)).isoformat()
        await entry.runtime_data._restart_store.async_save(saved)
    if scenario == "different_title":
        row = {**row, "movieID": 81234569}
    valid = scenario in {"same_title", "restored", "assumed_state"}
    if scenario in {"restored", "assumed_state"}:
        hass.states.async_set(
            REFERENCE, "playing", {"app_id": "com.netflix.Netflix", scenario: True}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        state = hass.states.get(ENTITY)
        assert state.state == "unknown"
        assert state.attributes["poll_interval_seconds"] is None
        assert "media_title" not in state.attributes
    other = [{**row, "movieID": 81234569}] if scenario == "tied_after" else []
    queue.append(Response(json.dumps(history(row, *other))))
    if valid:
        queue.append(Response("{}"))
    if scenario in {"restored", "assumed_state"}:
        hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    else:
        await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert state.state == "playing"
    if valid:
        assert state.attributes["media_content_id"] == "81234568"
        assert state.attributes["candidate_decision"] == "restored_after_restart"
        _check_example(hass, "restored")
        assert state.attributes["title_evidence"] == "restored_after_restart"
        assert state.attributes["current_title_quality"] == "input_restored"
        assert state.attributes["observed_at"] == original
    else:
        assert "media_title" not in state.attributes
        assert state.attributes["title_evidence"] is None
        assert state.attributes["netflix_series_id"] is None
    assert not queue
    assert await entry.runtime_data._restart_store.async_load() == {}


async def test_playing_during_menu_request_and_loss_of_reference(hass, netflix_http):
    queue, calls = netflix_http
    queue.extend([Response(PAGE), Response(json.dumps(history()))])
    profile = await _start(hass, TEST_SESSION)
    result = await hass.config_entries.flow.async_configure(profile["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            CONF_REFERENCE_ENTITY: REFERENCE,
            "menu_poll_seconds": 18,
            "playing_poll_seconds": 9,
        },
    )
    await hass.async_block_till_done()

    pending = hass.loop.create_future()
    started = asyncio.Event()
    queue.append((started, pending))
    hass.states.async_set(REFERENCE, "idle", {"app_id": "com.netflix.Netflix"})
    await asyncio.wait_for(started.wait(), 2)
    assert hass.states.get(ENTITY).attributes["poll_interval_seconds"] == 18
    hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    row = _row()
    row["date"] -= 38000
    current = Response(json.dumps(history(row)))
    pending.set_result(current)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert state.state == "playing"
    assert "media_title" not in state.attributes
    assert state.attributes["poll_interval_seconds"] == 9
    assert state.attributes["reference_app"] == "netflix"
    assert state.attributes["last_successful_poll"] is not None
    older = _row(number=81234569)
    older["date"] -= 120000
    queue.append(Response(json.dumps(history(older))))
    await entry.runtime_data.async_request_refresh()
    snapshot = hass.states.get(ENTITY).attributes
    assert snapshot["candidate_decision"] == "historical_change"
    assert "media_content_id" not in snapshot

    queue.append(Response(status=503))
    await entry.runtime_data.async_request_refresh()
    assert hass.states.get(ENTITY).attributes["current_title_quality"] == "unknown"
    assert hass.states.get(ENTITY).attributes["poll_error"] == "request_failed"

    hass.states.async_set(REFERENCE, "unavailable")
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(ENTITY)
    assert "media_title" not in state.attributes
    assert state.attributes["reference_state"] == "unavailable"
    assert state.attributes["poll_interval_seconds"] is None
    count = len(calls)
    await entry.runtime_data.async_request_refresh()
    assert len(calls) == count


async def test_expired_cookie_and_no_cross_host_redirect(hass, netflix_http):
    queue, calls = netflix_http
    queue.append(Response(status=302, headers={"Location": "/de-en/login"}))
    result = await _start(hass, TEST_SESSION)
    assert result["errors"] == {"base": "invalid_auth"}
    assert len(calls) == 1

    queue.append(
        Response(
            status=302, headers={"Location": "https://external.test/settings/viewed/"}
        )
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_COOKIE: TEST_SESSION}
    )
    assert result["errors"] == {"base": "unsupported_response"}
    assert len(calls) == 2


async def test_expired_runtime_session_starts_ha_reauth(hass, netflix_http):
    queue, _ = netflix_http
    first = Response(json.dumps(history(_row())))
    queue.extend([Response(PAGE), first])
    profile = await _start(hass, TEST_SESSION)
    result = await hass.config_entries.flow.async_configure(profile["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_REFERENCE_ENTITY: REFERENCE}
    )
    await hass.async_block_till_done()
    queue.append(Response(status=401))
    hass.states.async_set(REFERENCE, "playing", {"app_id": "com.netflix.Netflix"})
    await hass.async_block_till_done(wait_background_tasks=True)
    reauth = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(reauth) == 1
    assert reauth[0]["step_id"] == "reauth_confirm"
    replacement = "NetflixId=renewed; SecureNetflixId=renewed"
    queue.extend([Response(PAGE), first, first])
    result = await hass.config_entries.flow.async_configure(
        reauth[0]["flow_id"], {CONF_COOKIE: replacement}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_COOKIE] == replacement
    assert hass.states.get(ENTITY).state == "playing"
