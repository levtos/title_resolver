"""Exercise Live-TV for a Philips TV, which only names the channel."""

import re
from datetime import datetime, timedelta

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.title_resolver.const import CONF_LIVE_TV_ENTITY
from custom_components.title_resolver.mediathek import BERLIN, Programme, on_air

from .test_live_tv import _live, _setup, _wait, _watch

ARD = re.compile(r"https://programm-api\.ard\.de/.*")
ZDF = re.compile(r"https://zdf-prod-futura\.zdf\.de/.*")
NOW = "2026-01-05 19:00:00+01:00"


def _watching(channel):
    """What the philips_js entity reports while a channel is on."""
    return {
        "media_content_type": "channel",
        "media_title": channel,
        "media_channel": channel,
        "assumed_state": True,
    }


def _at(minutes):
    return dt_util.utcnow().replace(microsecond=0) + timedelta(minutes=minutes)


def _ard(channel, *slots):
    entries = [
        {
            "broadcastedOn": _at(start).astimezone(BERLIN).isoformat(),
            "broadcastEnd": _at(end).astimezone(BERLIN).isoformat(),
            "coreTitle": title,
            "synopsis": f"Long story about {title}",
            "images": {"aspect16x9": {"src": "https://images.example.test/{width}"}},
        }
        for title, start, end in slots
    ]
    return {"channels": [{"id": channel, "timeSlots": [entries]}]}


def _zdf(title, start, end):
    def local(minutes):
        return _at(minutes).astimezone(BERLIN).strftime("%d.%m.%Y %H:%M")

    entry = {"airtime": local(start), "airtimeEnd": local(end), "titel": title}
    return {"epgCluster": [{"name": "ZDF", "teaser": [entry]}]}


@pytest.fixture(autouse=True)
def _television(hass, freezer):
    freezer.move_to(NOW)
    er.async_get(hass).async_get_or_create(
        "media_player", "philips_js", "tv", suggested_object_id="test_tv"
    )


async def test_the_guide_names_what_is_on(hass, aioclient_mock):
    aioclient_mock.get(
        ARD,
        json=_ard(
            "daserste",
            ("Frühere Sendung", -50, -5),
            ("Quizabend (1455)", -5, 40),
            ("Spätere Sendung", 40, 90),
        ),
    )
    await _setup(hass)
    assert _live(hass)[0] == "off"

    await _watch(hass, attributes=_watching("Das Erste HD"))

    state, shown = _live(hass)
    assert state == "playing"
    assert shown["media_channel"] == "Das Erste HD"
    assert shown["media_series_title"] == "Quizabend"
    assert shown["media_episode"] == 1455
    assert shown["media_title"] == "Folge 1455"
    assert shown["media_duration"] == 45 * 60
    assert shown["description"] == "Long story about Quizabend (1455)"
    assert shown["entity_picture"]
    assert shown["metadata_source"] == "ARD"
    assert shown["app_id"] == "com.webos.app.livetv"


async def test_the_next_broadcast_follows(hass, aioclient_mock, freezer):
    aioclient_mock.get(
        ARD,
        json=_ard("daserste", ("Erste Sendung", -5, 1), ("Zweite Sendung", 1, 30)),
    )
    await _setup(hass)
    await _watch(hass, attributes=_watching("Das Erste HD"))
    assert _live(hass)[1]["media_title"] == "Erste Sendung"

    await _wait(hass, freezer, 30)
    await _wait(hass, freezer, 32)

    assert _live(hass)[1]["media_title"] == "Zweite Sendung"
    # The guide is read once, not on every look.
    assert aioclient_mock.call_count == 1


async def test_switching_channels_and_sources(hass, aioclient_mock):
    aioclient_mock.get(ARD, json=_ard("daserste", ("Erste Sendung", -5, 40)))
    aioclient_mock.get(ZDF, json=_zdf("Zweite Sendung", -5, 40))
    await _setup(hass)
    await _watch(hass, attributes=_watching("Das Erste HD"))

    await _watch(hass, attributes=_watching("ZDF HD"))
    shown = _live(hass)[1]
    assert shown["media_channel"] == "ZDF HD"
    assert shown["media_title"] == "Zweite Sendung"

    # HDMI and apps report no channel.
    await _watch(hass, attributes={"assumed_state": True})
    assert _live(hass)[0] == "off"
    await _watch(hass, state="off", attributes={})
    assert _live(hass)[0] == "off"


async def test_a_channel_without_a_guide_keeps_its_name(hass, aioclient_mock):
    await _setup(hass)
    await _watch(hass, attributes=_watching("Channel One"))

    state, shown = _live(hass)
    assert state == "playing"
    assert shown["media_channel"] == "Channel One"
    assert "media_title" not in shown
    assert shown["title_reason"] == "no_program"
    assert aioclient_mock.call_count == 0


async def test_an_unreadable_guide_is_not_asked_all_the_time(
    hass, aioclient_mock, freezer
):
    aioclient_mock.get(ARD, status=500)
    await _setup(hass)
    await _watch(hass, attributes=_watching("Das Erste HD"))

    assert _live(hass)[1]["title_reason"] == "request_failed"
    assert _live(hass)[1]["media_channel"] == "Das Erste HD"
    asked = aioclient_mock.call_count
    await _wait(hass, freezer, 30)
    assert aioclient_mock.call_count == asked

    aioclient_mock.clear_requests()
    aioclient_mock.get(ARD, json=_ard("daserste", ("Erste Sendung", -5, 40)))
    await _wait(hass, freezer, 300)
    assert _live(hass)[1]["media_title"] == "Erste Sendung"


async def test_regional_programmes_show_their_common_name(hass, aioclient_mock):
    aioclient_mock.get(
        ARD,
        json=_ard(
            "wdr",
            ("Regionalzeit Nord", -5, 25),
            ("Regionalzeit Süd", -5, 25),
        ),
    )
    await _setup(hass)
    await _watch(hass, attributes=_watching("WDR HD Irgendwo"))

    shown = _live(hass)[1]
    assert shown["media_title"] == "Regionalzeit"
    assert "entity_picture" not in shown


def test_on_air_needs_a_time_range():
    start = datetime(2026, 1, 5, 19, 0, tzinfo=BERLIN)

    def show(title, begin=0, end=30):
        return Programme(
            "ARD",
            start + timedelta(minutes=begin),
            title,
            end=None if end is None else start + timedelta(minutes=end),
        )

    now = start + timedelta(minutes=10)
    long, news = show("Langer Abend", 0, 90), show("Kurz dazwischen", 5, 20)
    assert on_air([long, news], now) is news
    assert on_air([show("Ohne Ende", end=None)], now) is None
    assert on_air([show("Vorbei", -30, 10)], now) is None
    assert on_air([show("Eines"), show("Anderes")], now) is None


@pytest.mark.parametrize("platform", ["webostv", "philips_js", "other"])
async def test_only_supported_tvs_can_be_chosen(hass, platform):
    entry = await _setup(hass, options={})
    chosen = (
        er.async_get(hass)
        .async_get_or_create("media_player", platform, "chosen")
        .entity_id
    )
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_LIVE_TV_ENTITY: chosen}
    )
    if platform == "other":
        assert result["errors"] == {CONF_LIVE_TV_ENTITY: "not_webostv"}
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
