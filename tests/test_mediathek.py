"""Exercise switching channels and the ARD and ZDF guides with invented shows."""

import asyncio
import re
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.title_resolver.mediathek import (
    BERLIN,
    Programme,
    match,
    source,
)

from . import test_live_tv
from .test_live_tv import (
    CHANNEL,
    ENTITY,
    ON_AIR,
    PROGRAM,
    TELEVISION,
    _live,
    _settle,
    _setup,
    _wait,
    _watch,
)

ARD = re.compile(r"https://programm-api\.ard\.de/.*")
ZDF = re.compile(r"https://zdf-prod-futura\.zdf\.de/.*")
IMAGE = "https://images.example.test/show?w={width}"
television = test_live_tv.television


def _on(channel):
    return {**ON_AIR, "media_title": channel}


def _started():
    return dt_util.utcnow().replace(microsecond=0) - timedelta(minutes=5)


def _ard(channel, *titles, start=None):
    start = (start or _started()).astimezone(BERLIN)
    entries = [
        {
            "broadcastedOn": start.isoformat(),
            "title": title,
            "coreTitle": title,
            "coreSubline": f"Episode of {title}",
            "synopsis": f"Long story about {title}",
            "images": {"aspect16x9": {"src": IMAGE + f"&n={number}"}},
        }
        for number, title in enumerate(titles)
    ]
    return {"channels": [{"id": channel, "timeSlots": [entries]}]}


def _zdf(title, brand=None):
    def picture(width, height):
        url = f"https://images.example.test/{width}x{height}"
        return {"url": url, "width": width, "height": height}

    entry = {
        "airtime": _started().astimezone(BERLIN).strftime("%d.%m.%Y %H:%M"),
        "titel": title,
        "brandTitle": brand,
        "beschreibung": "What the guide says",
        "teaserBild": {
            "1": picture(1920, 1080),
            "2": picture(1280, 720),
            "3": picture(1140, 240),
        },
    }
    return {"epgCluster": [{"name": "ZDF", "teaser": [entry]}]}


def _entity(hass):
    return hass.data["entity_components"]["media_player"].get_entity(ENTITY)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Das Erste HD", ("ARD", "daserste")),
        ("Das Erste", ("ARD", "daserste")),
        ("WDR HD Köln", ("ARD", "wdr")),
        ("WDR Fernsehen", ("ARD", "wdr")),
        ("ZDF HD", ("ZDF", "ZDF")),
        ("ZDFneo HD", None),
        ("ZDFinfo", None),
        ("Channel One", None),
        (None, None),
    ],
)
def test_only_three_channels_have_a_guide(name, expected):
    assert source(name) == expected


def test_matching_needs_time_and_title():
    start = datetime(2026, 1, 5, 19, 30, tzinfo=BERLIN)

    def show(title, brand=None, minutes=0):
        return Programme("ARD", start + timedelta(minutes=minutes), title, brand=brand)

    north, south = show("Regionalzeit Nord"), show("Regionalzeit Süd")
    assert match([north, south], "Regionalzeit Süd", start) is south
    assert match([north, south], "Regionalzeit", start) is None
    numbered = show("Quizabend")
    assert match([numbered], "Quizabend (12)", start) is numbered
    episode = show("Die Folge", brand="Die Reihe", minutes=3)
    assert match([episode], "Die Reihe", start) is episode
    longer = show("Abendschau extra")
    assert match([longer], "Abendschau", start) is longer
    assert match([show("heute journal")], "heute", start) is None
    assert match([show("Quizabend", minutes=11)], "Quizabend", start) is None
    later, sooner = show("Quizabend", minutes=9), show("Quizabend", minutes=1)
    assert match([later, sooner], "Quizabend", start) is sooner
    assert match([show("...")], "?!", start) is None


async def test_switching_channels_is_read_at_once(hass, television):
    television.tune("one", "Channel One", "Erste Sendung")
    await _setup(hass)
    await _watch(hass, attributes=_on("Channel One"))
    television.tune("two", "Channel Two", "Zweite Sendung")

    await _watch(hass, attributes=_on("Channel Two"))

    shown = _live(hass)[1]
    assert shown["media_channel"] == "Channel Two"
    assert shown["media_title"] == "Zweite Sendung"
    assert television.calls == [CHANNEL, PROGRAM] * 2
    # Volume changes and the like do not ask again.
    await _watch(hass, attributes={**_on("Channel Two"), "volume_level": 0.2})
    assert len(television.calls) == 4


async def test_a_late_or_missing_channel_name_asks_nothing_extra(hass, television):
    await _setup(hass)
    await _watch(hass)
    await _watch(hass, attributes=_on("Channel One"))
    await _watch(hass)
    assert television.calls == [CHANNEL, PROGRAM]


async def test_the_old_answer_is_dropped_after_a_switch(hass, television):
    await _setup(hass)
    television.tune("one", "Channel One", "Erste Sendung")
    television.gate = asyncio.Event()
    hass.states.async_set(TELEVISION, "on", _on("Channel One"))
    await asyncio.sleep(0.01)
    television.tune("two", "Channel Two", "Zweite Sendung")
    hass.states.async_set(TELEVISION, "on", _on("Channel Two"))
    await asyncio.sleep(0.01)

    shown = _live(hass)[1]
    assert shown["media_channel"] == "Channel Two"
    assert "media_title" not in shown
    television.gate.set()
    await _settle(hass)
    assert _live(hass)[1]["media_title"] == "Zweite Sendung"
    assert television.most_running == 1


async def test_ard_adds_picture_text_and_progress(
    hass, television, freezer, aioclient_mock
):
    aioclient_mock.get(ARD, json=_ard("daserste", "Quizabend (1455)"))
    television.tune("one", "Das Erste HD", "Quizabend (1455)")
    await _setup(hass)
    await _watch(hass)

    shown = _live(hass)[1]
    assert shown["media_title"] == "Folge 1455"
    assert shown["subtitle"] == "Episode of Quizabend (1455)"
    assert shown["description"] == "Long story about Quizabend (1455)"
    assert shown["metadata_source"] == "ARD"
    assert shown["attribution"] == "Bild und Text: ARD"
    assert shown["media_duration"] == 2700
    assert shown["media_position"] == 300
    assert shown["media_position_updated_at"]
    assert shown["entity_picture"].startswith("/api/media_player_proxy/")
    assert _entity(hass).media_image_url == IMAGE.replace("{width}", "1280") + "&n=0"
    params = dict(aioclient_mock.mock_calls[0][1].query)
    # Only a day and a channel leave the house.
    assert set(params) == {"day", "channelIds"}
    assert params["channelIds"] == "daserste"

    position = shown["media_position_updated_at"]
    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["media_position_updated_at"] == position
    assert aioclient_mock.call_count == 1


async def test_regional_programmes_are_told_apart(hass, television, aioclient_mock):
    aioclient_mock.get(ARD, json=_ard("wdr", "Regionalzeit Nord", "Regionalzeit Süd"))
    television.tune("one", "WDR HD Köln", "Regionalzeit Süd")
    await _setup(hass)
    await _watch(hass)
    assert _entity(hass).media_image_url.endswith("&n=1")


async def test_zdf_takes_the_wide_picture(hass, television, aioclient_mock):
    aioclient_mock.get(ZDF, json=_zdf("Die Folge", brand="Die Reihe"))
    television.tune("one", "ZDF HD", "Die Reihe")
    await _setup(hass)
    await _watch(hass)

    shown = _live(hass)[1]
    assert shown["media_title"] == "Die Reihe"
    assert shown["subtitle"] is None
    assert shown["description"] == "What the guide says"
    assert shown["metadata_source"] == "ZDF"
    assert _entity(hass).media_image_url == "https://images.example.test/1280x720"


async def test_other_channels_ask_no_guide(hass, television, aioclient_mock):
    await _setup(hass)
    await _watch(hass)
    shown = _live(hass)[1]
    assert shown["metadata_source"] is None
    assert shown["description"] == "An invented broadcast"
    assert "entity_picture" not in shown
    assert shown["media_duration"] == 2700
    assert aioclient_mock.call_count == 0


async def test_a_failing_guide_changes_nothing_else(
    hass, television, freezer, aioclient_mock, caplog
):
    aioclient_mock.get(ARD, status=500)
    television.tune("one", "Das Erste HD", "Quizabend (1455)")
    await _setup(hass)
    await _watch(hass)
    for _ in range(3):
        await _wait(hass, freezer, 31)

    shown = _live(hass)[1]
    assert shown["media_title"] == "Folge 1455"
    assert shown["description"] == "An invented broadcast"
    assert shown["title_reason"] is None
    assert aioclient_mock.call_count == 1
    assert caplog.text.count("Could not read the ARD programme guide") == 1

    aioclient_mock.clear_requests()
    aioclient_mock.get(ARD, json=_ard("daserste", "Quizabend (1455)"))
    await _wait(hass, freezer, 301)
    assert _live(hass)[1]["metadata_source"] == "ARD"


async def test_leaving_live_tv_removes_picture(hass, television, aioclient_mock):
    aioclient_mock.get(ARD, json=_ard("daserste", "Quizabend (1455)"))
    television.tune("one", "Das Erste HD", "Quizabend (1455)")
    await _setup(hass)
    await _watch(hass)
    await _watch(hass, state="off")

    state, shown = _live(hass)
    assert state == "off"
    assert "entity_picture" not in shown
    assert "media_duration" not in shown
    assert shown["metadata_source"] is None
