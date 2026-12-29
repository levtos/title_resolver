"""Exercise TMDB and first airings for Live-TV with invented shows."""

import asyncio
import re
from datetime import date, datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.title_resolver import episodes
from custom_components.title_resolver.const import (
    CONF_LIVE_TV_ENTITY,
    CONF_TMDB_TOKEN,
)
from custom_components.title_resolver.episodes import (
    Airing,
    fingerprint,
    first_airing,
)
from custom_components.title_resolver.mediathek import BERLIN

from . import test_live_tv
from .test_live_tv import (
    ENTITY,
    ON_AIR,
    TELEVISION,
    _live,
    _settle,
    _setup,
    _wait,
    _watch,
)

television = test_live_tv.television

TOKEN = "invented-token-0123456789"
TODAY = date(2026, 1, 20)
ARD = re.compile(r"https://programm-api\.ard\.de/.*")
TMDB = re.compile(r"https://api\.themoviedb\.org/.*")
SHOW = "Quizabend"
RERUN = "11:15"
PREMIERE = "18:00"
# The rerun of today repeats the premiere of this many days ago.
REPEATED = 8


def _day(back):
    return TODAY - timedelta(days=back)


def _entry(day, clock, subtitle, synopsis=None, title=SHOW):
    start = datetime.combine(day, datetime.strptime(clock, "%H:%M").time(), BERLIN)
    return {
        "broadcastedOn": start.isoformat(),
        "title": title,
        "coreTitle": title,
        "coreSubline": subtitle,
        "synopsis": synopsis if synopsis is not None else f"Story {subtitle}",
        "images": {},
    }


def _guests(back):
    return f"Guests of day {back}"


class Ard:
    """Three weeks of a daily show: reruns at 11:15, premieres at 18:00."""

    def __init__(self):
        self.days = {
            _day(back): {
                "daserste": [
                    _entry(_day(back), RERUN, _guests(back + 10)),
                    _entry(_day(back), PREMIERE, _guests(back)),
                ],
                "wdr": [],
            }
            for back in range(1, 23)
        }
        self.days[TODAY] = {
            "daserste": [
                _entry(TODAY, RERUN, _guests(REPEATED)),
                _entry(TODAY, PREMIERE, "The host"),
            ],
            "wdr": [],
        }
        self.status = 200
        # Fail only the requests for the index, which ask for both channels.
        self.index_status = 200
        self.requests = []
        self.gate = None

    async def answer(self, method, url, data):
        day = date.fromisoformat(url.query["day"])
        channels = url.query["channelIds"].split(",")
        self.requests.append((day, len(channels)))
        if self.gate and len(channels) == 2:
            await self.gate.wait()
        status = self.index_status if len(channels) == 2 else self.status
        if status != 200:
            return AiohttpClientMockResponse(method, url, status=status)
        if day not in self.days:
            return AiohttpClientMockResponse(method, url, text="")
        found = [
            {"id": channel, "timeSlots": [self.days[day].get(channel, [])]}
            for channel in channels
        ]
        return AiohttpClientMockResponse(method, url, json={"channels": found})


class Tmdb:
    """One season with an episode for every premiere."""

    def __init__(self):
        self.shows = {SHOW: [7]}
        self.films = {}
        self.episodes = [
            {"episode_number": 40 - back, "air_date": _day(back).isoformat()}
            for back in range(23)
        ]
        self.status = 200
        self.requests = []

    async def answer(self, method, url, data):
        path = url.path.removeprefix("/3/")
        self.requests.append((path, dict(url.query)))
        if self.status != 200:
            return AiohttpClientMockResponse(method, url, status=self.status)
        if path.startswith("search/"):
            kind = path.removeprefix("search/")
            known = self.shows if kind == "tv" else self.films
            name = "name" if kind == "tv" else "title"
            payload = {
                "results": [
                    {
                        "id": identifier,
                        name: url.query["query"],
                        "poster_path": f"/poster{identifier}.jpg",
                    }
                    for identifier in known.get(url.query["query"], [])
                ]
            }
        elif re.fullmatch(r"tv/\d+/season/3", path):
            payload = {"episodes": self.episodes}
        elif re.fullmatch(r"tv/\d+", path):
            payload = {
                "seasons": [{"season_number": 3, "air_date": "2025-09-01"}],
                "episode_run_time": [45],
            }
        else:
            payload = {"runtime": 95}
        return AiohttpClientMockResponse(method, url, json=payload)


@pytest.fixture(autouse=True)
def no_gap(monkeypatch):
    monkeypatch.setattr(episodes, "GAP", 0)


@pytest.fixture
def web(aioclient_mock):
    ard, tmdb = Ard(), Tmdb()
    aioclient_mock.get(ARD, side_effect=ard.answer)
    aioclient_mock.get(TMDB, side_effect=tmdb.answer)
    return ard, tmdb


def _at(freezer, clock):
    """Stand five minutes after a broadcast began."""
    local = datetime.combine(
        TODAY, datetime.strptime(clock, "%H:%M").time(), BERLIN
    ) + timedelta(minutes=5)
    freezer.move_to(local.astimezone(dt_util.UTC))


async def _start(hass, freezer, television, channel="Das Erste HD", title=None):
    television.tune("one", channel, title or f"{SHOW} (1455)")
    entry = await _setup(
        hass, {CONF_LIVE_TV_ENTITY: TELEVISION, CONF_TMDB_TOKEN: TOKEN}
    )
    await _watch(hass, attributes={**ON_AIR, "media_title": channel})
    # The search waits until the title has been shown for a moment.
    await _wait(hass, freezer, 11)
    return entry


async def _switch(hass, freezer, television, channel, title):
    television.tune("two", channel, title)
    await _watch(hass, attributes={**ON_AIR, "media_title": channel})
    await _wait(hass, freezer, 11)


def _found(hass):
    shown = _live(hass)[1]
    return (
        shown["tmdb_episode_reason"],
        shown["tmdb_season"],
        shown["tmdb_episode"],
        shown["first_aired"],
    )


def _stored(hass_storage, entry):
    saved = hass_storage.get(f"title_resolver.episodes.{entry.entry_id}")
    return saved["data"]["episodes"] if saved else {}


async def test_a_rerun_leads_to_its_first_airing(
    hass, television, freezer, web, hass_storage
):
    ard, tmdb = web
    _at(freezer, RERUN)
    entry = await _start(hass, freezer, television)

    shown = _live(hass)[1]
    assert _found(hass) == ("matched", 3, 32, _day(REPEATED).isoformat())
    assert shown["tmdb_id"] == 7
    assert shown["poster_reason"] == "found"
    assert shown["entity_picture"]
    assert shown["attribution"].startswith("Bild und Text: ARD. This product uses")
    # What the TV says stays as it is.
    assert shown["media_series_title"] == SHOW
    assert shown["media_episode"] == 1455
    assert shown["media_title"] == "Folge 1455"
    assert "media_season" not in shown
    assert _stored(hass_storage, entry)["7|1455"]["episode"] == 32
    searches = [path for path, _ in tmdb.requests if path.startswith("search/")]
    assert searches == ["search/movie", "search/tv"]


async def test_the_index_is_read_once(hass, television, freezer, web, hass_storage):
    ard, _ = web
    _at(freezer, RERUN)
    entry = await _start(hass, freezer, television)
    index = [day for day, channels in ard.requests if channels == 2]
    # Newest first, until ARD has no older day.
    assert index == [_day(back) for back in range(24)]
    saved = hass_storage[f"title_resolver.broadcasts.{entry.entry_id}"]["data"]
    assert len(saved["days"]) == 23
    # Only fingerprints of guests and stories are kept.
    assert "Guests" not in str(saved)

    ard.requests.clear()
    await _switch(hass, freezer, television, "Das Erste HD", f"{SHOW} (1456)")
    await _wait(hass, freezer, 31)
    assert [day for day, channels in ard.requests if channels == 2] == []

    await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    ard.requests.clear()
    await _wait(hass, freezer, 3601)
    await _wait(hass, freezer, 11)
    # After a restart only today is read again.
    assert [day for day, channels in ard.requests if channels == 2] in ([], [TODAY])


async def test_the_index_waits_between_requests(
    hass, television, freezer, web, monkeypatch
):
    waits = []
    real_sleep = asyncio.sleep

    async def sleep(seconds, *args):
        if seconds > 1:
            waits.append(seconds)
            seconds = 0
        return await real_sleep(seconds, *args)

    monkeypatch.setattr(episodes, "GAP", 2)
    monkeypatch.setattr(episodes.asyncio, "sleep", sleep)
    _at(freezer, RERUN)
    await _start(hass, freezer, television)
    assert len(waits) == 23
    assert all(seconds == pytest.approx(2) for seconds in waits)


@pytest.mark.parametrize("subtitle", ["The host", "Guests nobody has seen", ""])
async def test_a_new_episode_is_the_one_left_over(
    hass, television, freezer, web, subtitle
):
    ard, _ = web
    ard.days[TODAY]["daserste"][1] = _entry(TODAY, PREMIERE, subtitle)
    _at(freezer, PREMIERE)
    await _start(hass, freezer, television)
    assert _found(hass) == ("matched", 3, 40, TODAY.isoformat())


async def test_two_new_broadcasts_on_one_day_prove_nothing(
    hass, television, freezer, web
):
    ard, _ = web
    ard.days[TODAY]["wdr"].append(_entry(TODAY, "20:15", "A special"))
    _at(freezer, PREMIERE)
    await _start(hass, freezer, television)
    assert _found(hass) == ("ambiguous", None, None, None)
    assert _live(hass)[1]["tmdb_id"] == 7


async def test_a_first_airing_older_than_the_index_stays_open(
    hass, television, freezer, web
):
    ard, _ = web
    ard.days[TODAY]["daserste"][0] = _entry(TODAY, RERUN, "Long before the index")
    _at(freezer, RERUN)
    await _start(hass, freezer, television)
    assert _found(hass) == ("ambiguous", None, None, None)


@pytest.mark.parametrize(("count", "reason"), [(0, "not_found"), (2, "ambiguous")])
async def test_tmdb_needs_exactly_one_episode_that_day(
    hass, television, freezer, web, count, reason
):
    _, tmdb = web
    day = _day(REPEATED).isoformat()
    tmdb.episodes = [
        {"episode_number": number, "air_date": day} for number in range(1, count + 1)
    ]
    _at(freezer, RERUN)
    await _start(hass, freezer, television)
    assert _found(hass) == (reason, None, None, day)


async def test_a_proven_number_is_used_on_any_channel(hass, television, freezer, web):
    _at(freezer, RERUN)
    await _start(hass, freezer, television)

    await _switch(hass, freezer, television, "Channel Two", f"{SHOW} (1455)")
    assert _found(hass) == ("remembered", 3, 32, _day(REPEATED).isoformat())
    await _switch(hass, freezer, television, "Channel One", f"{SHOW} (1457)")
    assert _found(hass) == ("no_guide", None, None, None)


async def test_two_proofs_that_disagree_are_dropped(
    hass, television, freezer, web, hass_storage, monkeypatch
):
    _at(freezer, RERUN)
    entry = await _start(hass, freezer, television)
    ard, tmdb = web
    tmdb.episodes = [{"episode_number": 5, "air_date": _day(REPEATED).isoformat()}]
    # A new start forgets the answer of this broadcast, not the stored one.
    await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    await _wait(hass, freezer, 11)

    assert _found(hass) == ("ambiguous", None, None, None)
    assert "7|1455" not in _stored(hass_storage, entry)


async def test_a_failing_tmdb_or_ard_leaves_what_the_tv_says(
    hass, television, freezer, web, caplog
):
    ard, tmdb = web
    tmdb.status = 500
    _at(freezer, RERUN)
    await _start(hass, freezer, television)

    shown = _live(hass)[1]
    assert shown["media_title"] == "Folge 1455"
    assert shown["tmdb_id"] is None
    assert shown["poster_reason"] == "lookup_failed"
    assert _live(hass)[0] == "playing"

    tmdb.status, ard.status, ard.index_status = 200, 500, 500
    await _wait(hass, freezer, 301)
    await _wait(hass, freezer, 31)
    assert _live(hass)[1]["tmdb_id"] == 7
    assert _found(hass)[1:3] == (None, None)
    assert _live(hass)[1]["media_title"] == "Folge 1455"


async def test_a_failing_index_is_tried_again(hass, television, freezer, web, caplog):
    ard, _ = web
    ard.index_status = 500
    _at(freezer, RERUN)
    await _start(hass, freezer, television)
    assert _found(hass) == ("no_guide", None, None, None)
    assert _live(hass)[1]["metadata_source"] == "ARD"
    await _wait(hass, freezer, 301)
    assert len([1 for _, channels in ard.requests if channels == 2]) == 2
    assert caplog.text.count("Could not look up the episode") == 1

    ard.index_status = 200
    await _wait(hass, freezer, 301)
    assert _found(hass)[:3] == ("matched", 3, 32)


async def test_switching_while_the_index_loads(hass, television, freezer, web):
    ard, _ = web
    ard.gate = asyncio.Event()
    _at(freezer, RERUN)
    television.tune("one", "Das Erste HD", f"{SHOW} (1455)")
    await _setup(hass, {CONF_LIVE_TV_ENTITY: TELEVISION, CONF_TMDB_TOKEN: TOKEN})
    hass.states.async_set(TELEVISION, "on", {**ON_AIR, "media_title": "Das Erste HD"})
    for seconds in (0, 11, 0):
        await test_live_tv._tick(hass, freezer, seconds)
    assert _found(hass)[0] == "pending"

    television.tune("two", "Channel Two", "Abendnachrichten")
    hass.states.async_set(TELEVISION, "on", {**ON_AIR, "media_title": "Channel Two"})
    await test_live_tv._tick(hass, freezer, 0)
    ard.gate.set()
    await _settle(hass)

    shown = _live(hass)[1]
    assert shown["media_title"] == "Abendnachrichten"
    assert _found(hass) == (None, None, None, None)
    assert shown["tmdb_id"] is None


async def test_without_a_token_nothing_is_asked(hass, television, freezer, web):
    ard, tmdb = web
    _at(freezer, RERUN)
    television.tune("one", "Das Erste HD", f"{SHOW} (1455)")
    await _setup(hass)
    await _watch(hass, attributes={**ON_AIR, "media_title": "Das Erste HD"})
    await _wait(hass, freezer, 31)

    shown = _live(hass)[1]
    assert tmdb.requests == []
    assert all(channels == 1 for _, channels in ard.requests)
    assert shown["tmdb_id"] is None
    assert shown["poster_reason"] == "no_key"
    assert _found(hass) == (None, None, None, None)
    assert shown["attribution"] == "Bild und Text: ARD"


async def test_a_film_is_narrowed_by_its_year(hass, television, freezer, web):
    _, tmdb = web
    tmdb.films = {"Der Beispielfilm": [11]}
    television.tune("one", "Channel One", "Der Beispielfilm (2019)", minutes=95)
    await _setup(hass, {CONF_LIVE_TV_ENTITY: TELEVISION, CONF_TMDB_TOKEN: TOKEN})
    await _watch(hass)
    await _wait(hass, freezer, 11)

    shown = _live(hass)[1]
    assert shown["tmdb_id"] == 11
    assert shown["media_kind"] == "movie"
    assert shown["media_content_type"] == "movie"
    assert shown["media_title"] == "Der Beispielfilm (2019)"
    assert shown["entity_picture"]
    assert shown["tmdb_episode_reason"] is None
    queries = {path: query for path, query in tmdb.requests}
    assert queries["search/movie"]["query"] == "Der Beispielfilm"
    assert queries["search/movie"]["primary_release_year"] == "2019"
    assert queries["search/tv"]["first_air_date_year"] == "2019"


@pytest.mark.parametrize(("films", "minutes"), [([11, 12], 95), ([11], 15), ([], 95)])
async def test_a_doubtful_title_stays_empty(
    hass, television, freezer, web, films, minutes
):
    _, tmdb = web
    tmdb.films = {"Abendfilm": films}
    television.tune("one", "Channel One", "Abendfilm", minutes=minutes)
    await _setup(hass, {CONF_LIVE_TV_ENTITY: TELEVISION, CONF_TMDB_TOKEN: TOKEN})
    await _watch(hass)
    await _wait(hass, freezer, 11)

    shown = _live(hass)[1]
    assert shown["tmdb_id"] is None
    assert shown["media_kind"] == "unknown"
    assert shown["poster_reason"] == "no_unique_poster"
    assert "entity_picture" not in shown


async def test_stored_results_go_with_live_tv(
    hass, television, freezer, web, hass_storage
):
    _at(freezer, RERUN)
    entry = await _start(hass, freezer, television)
    keys = [
        f"title_resolver.{name}.{entry.entry_id}"
        for name in ("tmdb_live", "episodes", "broadcasts")
    ]
    assert all(key in hass_storage for key in keys)

    assert await hass.config_entries.async_remove(entry.entry_id)
    await _settle(hass)
    assert not any(key in hass_storage for key in keys)


async def test_remembered_numbers_are_kept_180_days(
    hass, television, freezer, web, hass_storage
):
    _at(freezer, RERUN)
    entry = await _start(hass, freezer, television)
    await _watch(hass, state="off")
    await _wait(hass, freezer, 181 * 24 * 3600)
    assert _stored(hass_storage, entry) == {}
    assert hass.states.get(ENTITY).state == "off"


def _airing(back, clock, subtitle, synopsis=None, channel="daserste"):
    start = datetime.combine(
        _day(back), datetime.strptime(clock, "%H:%M").time(), BERLIN
    )
    return Airing(
        "quizabend",
        fingerprint(subtitle),
        fingerprint(subtitle if synopsis is None else synopsis),
        channel,
        start,
    )


def _first(current, *others, oldest=22):
    return first_airing([current, *others], current, _day(oldest))


def test_the_earliest_airing_counts():
    now = _airing(0, RERUN, "Ann")
    assert _first(now, _airing(9, PREMIERE, "Ann")) == _day(9)
    twice = (_airing(5, RERUN, "Ann", channel="wdr"), _airing(14, PREMIERE, "Ann"))
    assert _first(now, *twice) == _day(14)


def test_a_slot_with_reruns_hides_the_first_airing():
    now = _airing(0, RERUN, "Ann")
    earlier = _airing(9, "11:10", "Ann")
    # That slot shows a rerun on another day.
    assert (
        _first(now, earlier, _airing(3, RERUN, "Bo"), _airing(12, PREMIERE, "Bo"))
        is None
    )
    assert _first(now, _airing(22, PREMIERE, "Ann")) is None
    assert _first(now, _airing(9, PREMIERE, "Ann"), oldest=13) is None


@pytest.mark.parametrize(
    "same_words",
    [
        # Another story under the same line.
        _airing(9, PREMIERE, "The host", "Another story"),
        # The premiere slot twice is two episodes.
        _airing(9, RERUN, "The host"),
    ],
)
def test_a_line_shared_by_episodes_proves_no_rerun(same_words):
    now = _airing(0, RERUN, "The host")
    # Taken as new, and nothing else ran today.
    assert _first(now, same_words) == TODAY


def test_an_empty_line_proves_no_rerun():
    now = _airing(0, PREMIERE, "")
    assert _first(now, _airing(9, PREMIERE, "")) == TODAY
    assert _first(now, _airing(0, RERUN, "")) is None
