"""Exercise the Live-TV source against an invented webostv service."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.title_resolver.const import (
    CONF_COOKIE,
    CONF_LIVE_TV_ENTITY,
    CONF_PROFILE,
    CONF_PROFILE_ID,
    CONF_REFERENCE_ENTITY,
    DOMAIN,
)
from custom_components.title_resolver.live_tv import split_title
from custom_components.title_resolver.netflix import NetflixAuthError, NetflixClient

ENTITY = "media_player.title_resolver_live_tv"
TELEVISION = "media_player.test_tv"
REFERENCE = "media_player.test_appletv"
ON_AIR = {"app_id": "com.webos.app.livetv", "assumed_state": True}
CHANNEL = "tv/getCurrentChannel"
PROGRAM = "tv/getChannelCurrentProgramInfo"


def _stamp(moment):
    return moment.strftime("%Y,%m,%d,%H,%M,%S")


class Television:
    """Answer the two requests the way the webostv integration does."""

    def __init__(self):
        self.calls = []
        self.errors = set()
        self.gate = None
        self.running = 0
        self.most_running = 0
        self.tune("one", "Channel One", "Quizabend (1455)")

    def tune(self, channel_id, channel, title, minutes=45, **program):
        start = dt_util.utcnow().replace(microsecond=0) - timedelta(minutes=5)
        end = start + timedelta(minutes=minutes)
        self.channel = {"channelId": channel_id, "channelName": channel}
        self.program = {
            **self.channel,
            "programName": title,
            "description": "An invented broadcast",
            "startTime": _stamp(start),
            "endTime": _stamp(end),
            "duration": minutes * 60,
            **program,
        }
        return end

    async def command(self, call):
        command = call.data["command"]
        self.calls.append(command)
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            # The answer belongs to the moment of the request, not of the reply.
            answer = dict(self.channel if command == CHANNEL else self.program)
            if self.gate:
                await self.gate.wait()
            if command in self.errors:
                raise HomeAssistantError("communication_error")
            return {call.data[ATTR_ENTITY_ID]: answer}
        finally:
            self.running -= 1


@pytest.fixture
def television(hass):
    fake = Television()

    async def handle(call):
        return await fake.command(call)

    hass.services.async_register(
        "webostv", "command", handle, supports_response=SupportsResponse.OPTIONAL
    )
    return fake


async def _setup(hass, options=None):
    """Set up without an Apple TV reference, so Netflix is never asked."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_COOKIE: "c=d", CONF_PROFILE: "Test", CONF_PROFILE_ID: "PROFILE"},
        options={CONF_LIVE_TV_ENTITY: TELEVISION} if options is None else options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    return entry


async def _settle(hass):
    await hass.async_block_till_done(wait_background_tasks=True)


async def _watch(hass, state="on", attributes=ON_AIR):
    hass.states.async_set(TELEVISION, state, attributes)
    await _settle(hass)


async def _tick(hass, freezer, seconds):
    """Advance time without waiting for a request that hangs."""
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    for _ in range(20):
        await asyncio.sleep(0)


async def _wait(hass, freezer, seconds):
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await _settle(hass)


def _live(hass):
    state = hass.states.get(ENTITY)
    return state.state, state.attributes


@pytest.mark.parametrize(
    ("title", "duration", "expected"),
    [
        ("Quizabend (1455)", 2700, ("Quizabend", 1455)),
        ("Abendnachrichten", 900, (None, None)),
        ("Der Beispielfilm (2019)", 5700, (None, None)),
        ("Der Beispielfilm (2019)", 4200, (None, None)),
        ("Magazin (2019)", 1800, ("Magazin", 2019)),
        ("Magazin (2019)", None, (None, None)),
        ("Reihe (1899)", 5700, ("Reihe", 1899)),
        ("Reihe (2028)", 5700, ("Reihe", 2028)),
        ("Reihe (2027)", 5700, (None, None)),
        ("Talk (Wiederholung)", 2700, (None, None)),
        ("Talk (12) extra", 2700, (None, None)),
        ("(12)", 2700, (None, None)),
    ],
)
def test_only_a_final_number_is_an_episode(title, duration, expected):
    assert split_title(title, duration, 2026) == expected


async def test_episode_news_and_film(hass, television, freezer):
    end = television.tune("one", "Channel One", "Quizabend (1455)")
    await _setup(hass)
    assert _live(hass)[0] == "off"
    await _watch(hass)

    state, shown = _live(hass)
    assert state == "playing"
    assert shown["app_id"] == "com.webos.app.livetv"
    assert shown["app_name"] == "Live-TV"
    assert shown["media_channel"] == "Channel One"
    assert shown["media_series_title"] == "Quizabend"
    assert shown["media_episode"] == 1455
    assert shown["media_title"] == "Folge 1455"
    assert shown["media_kind"] == "tvshow"
    assert shown["media_content_type"] == "tvshow"
    assert shown["raw_title"] == "Quizabend (1455)"
    assert shown["description"] == "An invented broadcast"
    assert shown["program_end"] == end.isoformat()
    assert shown["program_start"] == (end - timedelta(minutes=45)).isoformat()
    assert shown["observed_at"]
    assert shown["title_reason"] is None
    observed = shown["observed_at"]

    await _wait(hass, freezer, 31)
    assert television.calls == [CHANNEL, PROGRAM] * 2
    assert _live(hass)[1]["observed_at"] == observed

    for title, minutes in (("Abendnachrichten", 15), ("Der Beispielfilm (2019)", 95)):
        television.tune("two", "Channel Two", title, minutes)
        await _wait(hass, freezer, 31)
        shown = _live(hass)[1]
        assert shown["media_title"] == title
        assert shown["media_channel"] == "Channel Two"
        assert shown["media_kind"] == "unknown"
        assert "media_series_title" not in shown
        assert "media_episode" not in shown
        assert shown["observed_at"] != observed


async def test_next_broadcast_is_read_shortly_after_the_end(hass, television, freezer):
    television.tune("one", "Channel One", "Erste Sendung", minutes=5.25)
    await _setup(hass)
    await _watch(hass)
    television.tune("one", "Channel One", "Zweite Sendung")

    await _wait(hass, freezer, 18)
    assert _live(hass)[1]["media_title"] == "Zweite Sendung"
    assert len(television.calls) == 4


async def test_switching_between_the_two_requests(hass, television, freezer):
    television.program["channelId"] = "two"
    await _setup(hass)
    await _watch(hass)
    assert "media_title" not in _live(hass)[1]
    assert _live(hass)[1]["title_reason"] == "pending"

    await _wait(hass, freezer, 3)
    # Asked once more shortly, then back to the normal interval.
    assert len(television.calls) == 4
    await _wait(hass, freezer, 3)
    assert len(television.calls) == 4
    television.tune("two", "Channel Two", "Neue Sendung")
    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["media_title"] == "Neue Sendung"


async def test_channel_without_a_broadcast(hass, television, freezer):
    await _setup(hass)
    await _watch(hass)
    television.tune("two", "Channel Two", "")
    await _wait(hass, freezer, 31)

    state, shown = _live(hass)
    assert state == "playing"
    assert shown["media_channel"] == "Channel Two"
    assert "media_title" not in shown
    assert shown["raw_title"] is None
    assert shown["title_reason"] == "no_program"


async def test_failure_keeps_the_title_only_until_its_end(
    hass, television, freezer, caplog
):
    television.tune("one", "Channel One", "Quizabend (1455)", minutes=7)
    await _setup(hass)
    await _watch(hass)
    television.errors = {CHANNEL}

    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["media_title"] == "Folge 1455"
    await _wait(hass, freezer, 31)
    await _wait(hass, freezer, 31)
    await _wait(hass, freezer, 31)
    state, shown = _live(hass)
    assert state == "playing"
    assert "media_title" not in shown
    assert shown["media_channel"] == "Channel One"
    assert shown["title_reason"] == "request_failed"
    assert caplog.text.count("Could not read the Live-TV broadcast") == 1

    television.errors = set()
    television.tune("one", "Channel One", "Abendnachrichten")
    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["media_title"] == "Abendnachrichten"


async def test_new_channel_drops_the_title_when_its_broadcast_fails(
    hass, television, freezer
):
    await _setup(hass)
    await _watch(hass)
    television.tune("two", "Channel Two", "Unbekannt")
    television.errors = {PROGRAM}
    await _wait(hass, freezer, 31)

    shown = _live(hass)[1]
    assert shown["media_channel"] == "Channel Two"
    assert "media_title" not in shown
    assert shown["title_reason"] == "request_failed"


async def test_a_hanging_request_times_out_and_never_overlaps(
    hass, television, freezer, caplog
):
    television.tune("one", "Channel One", "Quizabend (1455)", minutes=10)
    await _setup(hass)
    await _watch(hass)
    television.gate = asyncio.Event()

    await _tick(hass, freezer, 31)
    assert television.running == 1
    await _tick(hass, freezer, 11)
    assert television.running == 0
    assert "TimeoutError" in caplog.text
    assert _live(hass)[1]["media_title"] == "Folge 1455"

    await _tick(hass, freezer, 31)
    assert television.running == 1
    assert television.most_running == 1
    television.gate.set()
    await _settle(hass)


async def test_a_hanging_request_cannot_hold_a_title_past_its_end(
    hass, television, freezer
):
    television.tune("one", "Channel One", "Quizabend (1455)", minutes=5.6)
    await _setup(hass)
    await _watch(hass)
    television.gate = asyncio.Event()
    await _tick(hass, freezer, 31)
    assert television.running == 1
    assert _live(hass)[1]["media_title"] == "Folge 1455"

    await _tick(hass, freezer, 6)
    # Still waiting for the TV, but the broadcast is over.
    assert television.running == 1
    assert "media_title" not in _live(hass)[1]
    television.gate.set()
    await _settle(hass)


async def test_leaving_live_tv_while_a_request_runs(hass, television):
    await _setup(hass)
    television.gate = asyncio.Event()
    hass.states.async_set(TELEVISION, "on", ON_AIR)
    await asyncio.sleep(0.01)
    assert television.calls == [CHANNEL]

    hass.states.async_set(TELEVISION, "on", {"app_id": "com.example.other"})
    await asyncio.sleep(0)
    state, shown = _live(hass)
    assert state == "off"
    assert "media_title" not in shown
    assert "media_channel" not in shown
    assert shown["title_reason"] == "not_live_tv"

    television.gate.set()
    await _settle(hass)
    # The late answer does not count and the second request is never sent.
    assert television.calls == [CHANNEL]
    assert _live(hass)[0] == "off"


async def test_returning_while_the_old_request_runs(hass, television):
    await _setup(hass)
    television.gate = asyncio.Event()
    hass.states.async_set(TELEVISION, "on", ON_AIR)
    await asyncio.sleep(0.01)
    hass.states.async_set(TELEVISION, "off")
    television.tune("two", "Channel Two", "Neue Sendung")
    hass.states.async_set(TELEVISION, "on", ON_AIR)
    await asyncio.sleep(0.01)
    assert television.calls == [CHANNEL]

    television.gate.set()
    await _settle(hass)
    assert television.most_running == 1
    assert _live(hass)[1]["media_title"] == "Neue Sendung"


@pytest.mark.parametrize(
    ("state", "attributes", "asked"),
    [
        ("on", ON_AIR, True),
        ("playing", ON_AIR, True),
        ("paused", ON_AIR, True),
        ("on", {"app_id": "netflix"}, False),
        ("on", {}, False),
        ("off", ON_AIR, False),
        ("unavailable", ON_AIR, False),
    ],
)
async def test_the_tv_is_only_asked_on_live_tv(
    hass, television, freezer, state, attributes, asked
):
    hass.states.async_set(TELEVISION, state, attributes)
    await _setup(hass)
    await _wait(hass, freezer, 31)
    assert bool(television.calls) is asked
    assert _live(hass)[0] == ("playing" if asked else "off")


async def test_unload_stops_the_requests(hass, television, freezer):
    entry = await _setup(hass)
    await _watch(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _wait(hass, freezer, 31)
    assert television.calls == [CHANNEL, PROGRAM]


async def test_without_a_selection_nothing_changes(hass, television, freezer):
    await _setup(hass, options={})
    await _watch(hass)
    await _wait(hass, freezer, 31)
    assert hass.states.get(ENTITY) is None
    assert not television.calls
    assert hass.states.get("media_player.title_resolver_netflix")
    assert hass.states.get("media_player.title_resolver_apple_tv")


async def test_netflix_login_and_tv_fail_independently(
    hass, television, freezer, monkeypatch
):
    async def expired(self, profile_id):
        raise NetflixAuthError

    monkeypatch.setattr(NetflixClient, "history", expired)
    await _setup(
        hass,
        options={
            CONF_LIVE_TV_ENTITY: TELEVISION,
            CONF_REFERENCE_ENTITY: REFERENCE,
        },
    )
    hass.states.async_set(REFERENCE, "playing", {"app_name": "YouTube"})
    await _watch(hass)
    netflix = {"app_id": "com.netflix.Netflix", "media_title": "Ignored"}
    hass.states.async_set(REFERENCE, "playing", netflix)
    await _settle(hass)
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    television.tune("two", "Channel Two", "Neue Sendung")
    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["media_title"] == "Neue Sendung"

    television.errors = {CHANNEL}
    await _wait(hass, freezer, 31)
    hass.states.async_set(
        REFERENCE, "playing", {"app_name": "YouTube", "media_title": "Clip"}
    )
    await _settle(hass)
    apple = hass.states.get("media_player.title_resolver_apple_tv")
    assert apple.attributes["media_title"] == "Clip"


async def test_options_accept_only_a_webos_tv(hass, television):
    entry = await _setup(hass, options={})
    registry = er.async_get(hass)
    other = registry.async_get_or_create(
        "media_player", "cast", "speaker", suggested_object_id="speaker"
    )
    webos = registry.async_get_or_create(
        "media_player", "webostv", "tv", suggested_object_id="test_tv"
    )
    assert webos.entity_id == TELEVISION

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_LIVE_TV_ENTITY: other.entity_id}
    )
    assert result["errors"] == {CONF_LIVE_TV_ENTITY: "not_webostv"}
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_LIVE_TV_ENTITY: TELEVISION}
    )
    await _settle(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_LIVE_TV_ENTITY] == TELEVISION
    assert hass.states.get(ENTITY).state == "off"


def test_texts_and_version():
    root = Path(__file__).parents[1] / "custom_components/title_resolver"
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        options = json.loads((root / name).read_text(encoding="utf-8"))["options"]
        assert options["step"]["init"]["data"][CONF_LIVE_TV_ENTITY]
        assert options["step"]["init"]["data_description"][CONF_LIVE_TV_ENTITY]
        assert options["error"]["not_webostv"]
