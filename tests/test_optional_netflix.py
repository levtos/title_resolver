"""Exercise setup without Netflix, adding it later and removing it again."""

import json

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.title_resolver.const import (
    CONF_COOKIE,
    CONF_EXCLUSIVE_PROFILE,
    CONF_PROFILE,
    CONF_PROFILE_ID,
    CONF_REFERENCE_ENTITY,
    CONF_USE_NETFLIX,
    DOMAIN,
)

from . import test_home_assistant
from .test_home_assistant import PAGE, TEST_SESSION, Response, history

netflix_http = test_home_assistant.netflix_http

APPLE_TV = "media_player.title_resolver_apple_tv"
NETFLIX = "media_player.title_resolver_netflix"
SOURCE = "media_player.test_appletv"
NETFLIX_APP = {"app_id": "com.netflix.Netflix", "app_name": "Netflix"}
NETFLIX_OPTIONS = {
    "exclusive_profile",
    "netflix_insights",
    "menu_poll_seconds",
    "playing_poll_seconds",
}


async def _init(hass, source=config_entries.SOURCE_USER, entry=None):
    context = {"source": source}
    if entry:
        context["entry_id"] = entry.entry_id
    return await hass.config_entries.flow.async_init(DOMAIN, context=context)


async def _next(hass, flow, data):
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


async def _without_netflix(hass):
    menu = await _init(hass)
    assert menu["type"] is FlowResultType.MENU
    assert menu["menu_options"] == ["netflix", "without_netflix"]
    result = await _next(hass, menu, {"next_step_id": "without_netflix"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result["result"]


async def _options(hass, entry, data):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)


def _fields(flow):
    return {key.schema for key in flow["data_schema"].schema}


def _registered(hass, entity_id):
    return er.async_get(hass).async_get(entity_id) is not None


def _netflix_entry(hass, **options):
    """An entry as every version before 0.12.0 stored it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="netflix",
        title="Title Resolver Netflix (Test)",
        data={
            CONF_COOKIE: TEST_SESSION,
            CONF_PROFILE: "Test",
            CONF_PROFILE_ID: "PROFILE123",
        },
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def _load(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _session_answers():
    return [Response(PAGE), Response(json.dumps(history()))]


async def test_without_netflix_nothing_of_netflix_runs(hass, netflix_http):
    _, calls = netflix_http
    entry = await _without_netflix(hass)

    assert entry.title == "Title Resolver"
    assert entry.data == {CONF_USE_NETFLIX: False}
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert hass.states.get(APPLE_TV)
    assert hass.states.get(NETFLIX) is None
    assert not _registered(hass, NETFLIX)

    await _options(hass, entry, {CONF_REFERENCE_ENTITY: SOURCE})
    hass.states.async_set(SOURCE, "playing", NETFLIX_APP)
    await hass.async_block_till_done(wait_background_tasks=True)

    state = hass.states.get(APPLE_TV)
    assert state.state == "playing"
    assert state.attributes["app_name"] == "Netflix"
    assert "media_title" not in state.attributes
    assert calls == []
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_without_netflix_other_apps_keep_their_titles(hass, netflix_http):
    entry = await _without_netflix(hass)
    await _options(hass, entry, {CONF_REFERENCE_ENTITY: SOURCE})
    hass.states.async_set(
        SOURCE,
        "playing",
        {"app_id": "com.disney.disneyplus", "media_title": "An invented film"},
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(APPLE_TV).attributes["media_title"] == "An invented film"


async def test_options_offer_netflix_fields_only_with_netflix(hass, netflix_http):
    entry = await _without_netflix(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    without = _fields(flow)
    assert not without & NETFLIX_OPTIONS
    assert {"reference_entity", "live_tv_entity", "tmdb_token"} <= without

    hass.config_entries.async_update_entry(entry, data={CONF_COOKIE: "c=d"})
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert _fields(flow) == without | NETFLIX_OPTIONS


async def test_netflix_is_added_later(hass, netflix_http):
    queue, _ = netflix_http
    entry = await _without_netflix(hass)
    await _options(hass, entry, {CONF_REFERENCE_ENTITY: SOURCE})

    form = await _init(hass, config_entries.SOURCE_RECONFIGURE, entry)
    assert form["step_id"] == "netflix"
    queue.extend(_session_answers())
    profile = await _next(hass, form, {CONF_COOKIE: TEST_SESSION})
    assert profile["step_id"] == "profile"
    result = await _next(hass, profile, {})

    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_COOKIE] == TEST_SESSION
    assert entry.title == "Title Resolver Netflix (Test)"
    assert entry.options[CONF_REFERENCE_ENTITY] == SOURCE
    assert hass.states.get(NETFLIX)
    assert hass.states.get(APPLE_TV)
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_netflix_is_removed_again(hass, netflix_http, hass_storage):
    _, calls = netflix_http
    entry = _netflix_entry(
        hass,
        reference_entity=SOURCE,
        exclusive_profile=True,
        menu_poll_seconds=20,
        hold_seconds=200,
    )
    await _load(hass, entry)
    assert _registered(hass, NETFLIX)
    stores = [
        f"title_resolver.{name}.{entry.entry_id}"
        for name in ("play_periods", "restart")
    ]
    for key in stores:
        hass_storage[key] = {"version": 1, "key": key, "data": {}}

    menu = await _init(hass, config_entries.SOURCE_RECONFIGURE, entry)
    assert menu["menu_options"] == ["netflix", "remove_netflix"]
    confirm = await _next(hass, menu, {"next_step_id": "remove_netflix"})
    assert confirm["step_id"] == "remove_netflix"
    assert entry.data[CONF_COOKIE] == TEST_SESSION
    result = await _next(hass, confirm, {})

    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_USE_NETFLIX: False}
    assert entry.options == {CONF_REFERENCE_ENTITY: SOURCE, "hold_seconds": 200}
    assert entry.title == "Title Resolver"
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert hass.states.get(NETFLIX) is None
    assert not _registered(hass, NETFLIX)
    assert hass.states.get(APPLE_TV)
    assert [key for key in stores if key in hass_storage] == []

    hass.states.async_set(SOURCE, "playing", NETFLIX_APP)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert calls == []


async def test_an_earlier_setup_is_unchanged(hass, netflix_http):
    entry = _netflix_entry(hass, **{CONF_EXCLUSIVE_PROFILE: True})
    await _load(hass, entry)

    registry = er.async_get(hass)
    assert {
        item.entity_id: item.unique_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    } == {NETFLIX: "netflix", APPLE_TV: "apple_tv"}
    assert entry.title == "Title Resolver Netflix (Test)"
    assert CONF_USE_NETFLIX not in entry.data


async def test_a_lost_cookie_still_asks_for_a_new_session(hass, netflix_http):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="netflix", data={})
    entry.add_to_hass(hass)
    await _load(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["step_id"] for flow in flows] == ["reauth_confirm"]


@pytest.mark.parametrize(
    ("stored", "reason"),
    [("PROFILE123", "reconfigure_successful"), ("OTHER", "wrong_profile")],
)
async def test_a_session_is_renewed_for_the_same_profile(
    hass, netflix_http, stored, reason
):
    queue, _ = netflix_http
    entry = _netflix_entry(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_PROFILE_ID: stored}
    )
    await _load(hass, entry)

    menu = await _init(hass, config_entries.SOURCE_RECONFIGURE, entry)
    form = await _next(hass, menu, {"next_step_id": "netflix"})
    queue.extend(_session_answers())
    result = await _next(hass, form, {CONF_COOKIE: TEST_SESSION})
    assert result["reason"] == reason


async def test_only_one_setup(hass, netflix_http):
    await _without_netflix(hass)
    result = await _init(hass)
    assert result["reason"] == "already_configured"


async def test_removing_netflix_drops_a_pending_sign_in(hass, netflix_http):
    entry = _netflix_entry(hass)
    await _load(hass, entry)
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1

    menu = await _init(hass, config_entries.SOURCE_RECONFIGURE, entry)
    confirm = await _next(hass, menu, {"next_step_id": "remove_netflix"})
    await _next(hass, confirm, {})

    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
