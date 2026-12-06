"""Exercise Home Assistant against synthetic Netflix HTTP responses."""

import json
from contextlib import asynccontextmanager

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from custom_components.title_resolver.const import CONF_COOKIE, DOMAIN
from custom_components.title_resolver.netflix import HISTORY, SETTINGS

from .test_netflix import history

ENTITY = "media_player.title_resolver_netflix"
TEST_SESSION = "NetflixId=fixture; SecureNetflixId=fixture"
PAGE = '<script>{"userInfo":{"data":{"name":"Test","userGuid":"PROFILE123"}}}</script>'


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
        yield queue.pop(0)

    monkeypatch.setattr(aiohttp.ClientSession, "request", request)
    return queue, calls


async def _start(hass, value):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_COOKIE: value}
    )


def _row(number=81234567):
    return {
        "movieID": number,
        "date": 1796500000000,
        "episodeTitle": "A new episode",
        "seriesTitle": "Example",
        "series": 81234560,
        "seasonNumber": 2,
    }


async def test_setup_observation_manual_update_and_reload(hass, netflix_http):
    assert await async_setup_component(hass, "homeassistant", {})
    queue, calls = netflix_http
    first = Response(json.dumps(history(_row())))
    queue.extend([Response(PAGE), first, first])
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
    assert state.state == "idle"
    assert state.attributes["observed_at"] is None
    assert state.attributes["media_title"] == "A new episode"
    assert state.attributes["media_content_id"] == "81234567"
    assert state.attributes["media_season"] == 2
    assert state.attributes.get("media_episode") is None
    assert state.attributes["netflix_url"] == "https://www.netflix.com/watch/81234567"

    changed = Response(json.dumps(history(_row(81234568))))
    queue.append(changed)
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": ENTITY}, blocking=True
    )
    state = hass.states.get(ENTITY)
    assert state.attributes["media_content_id"] == "81234568"
    assert state.attributes["observed_at"] is not None

    queue.append(changed)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "idle"
    assert hass.states.get(ENTITY).attributes["observed_at"] is None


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
    queue.extend([Response(PAGE), first, first])
    profile = await _start(hass, TEST_SESSION)
    result = await hass.config_entries.flow.async_configure(profile["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()

    queue.append(Response(status=401))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    reauth = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(reauth) == 1
    assert reauth[0]["step_id"] == "reauth_confirm"
    replacement = "NetflixId=renewed; SecureNetflixId=renewed"
    queue.extend([Response(PAGE), first, first])
    result = await hass.config_entries.flow.async_configure(
        reauth[0]["flow_id"], {CONF_COOKIE: replacement}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_COOKIE] == replacement
    assert hass.states.get(ENTITY).state == "idle"
