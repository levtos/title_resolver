"""Exercise the film/series decision and its store with synthetic answers."""

import asyncio
import json
from datetime import timedelta

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.title_resolver import async_remove_entry
from custom_components.title_resolver.const import DOMAIN
from custom_components.title_resolver.tmdb import (
    Candidate,
    KindLookup,
    Result,
    TmdbClient,
    TmdbError,
    decide,
    kind_store,
    normalize,
    short_title,
)

from .test_home_assistant import Response
from .test_home_assistant import netflix_http as netflix_http

TOKEN = "synthetic.test-token_0123456789"
FILM = Candidate("test.app", "Beispiel", None)


def found(*rows):
    return Response(json.dumps({"results": rows}))


def movie(title="Beispiel", identifier=1):
    return {"id": identifier, "title": title, "original_title": title}


def show(name="Beispiel", identifier=2):
    return {"id": identifier, "name": name, "original_name": name}


@pytest.mark.parametrize(
    "result, minutes, expected",
    [
        (Result(), 100, ("unknown", "not_found")),
        (Result(shows=(None,)), None, ("tvshow", "title_match")),
        (Result(shows=(None,), short=True), None, ("tvshow", "short_title_match")),
        (Result((None,)), 100, ("movie", "title_match")),
        (Result((None,)), 2, ("unknown", "too_short")),
        (Result((None,)), None, ("unknown", "no_duration")),
        (Result((100,), (45,)), 101, ("movie", "runtime")),
        (Result((100,), (45,)), 44, ("tvshow", "runtime")),
        (Result((100,), (45,)), 70, ("unknown", "ambiguous")),
        (Result((100,), (45,)), None, ("unknown", "ambiguous")),
        (Result((100,), (99,)), 100, ("unknown", "ambiguous")),
        # An unknown runtime cannot rule the other side out.
        (Result((100,), (None,)), 100, ("unknown", "ambiguous")),
        (Result((100, None), (45,)), 45, ("unknown", "ambiguous")),
        (Result((30,), (60,)), 30, ("unknown", "too_short")),
        (Result((100,), (99,), True), 100, ("tvshow", "episode_change")),
    ],
)
def test_decision(result, minutes, expected):
    assert decide(result, minutes and minutes * 60) == expected


def test_normalize_ignores_case_and_punctuation_only():
    assert normalize("Ein  Titel: Teil 2!") == normalize("ein titel – teil 2")
    assert normalize("Titel 1") != normalize("Titel 2")
    assert normalize("...") == "..."


@pytest.fixture
def lookup(hass, netflix_http):
    created = []

    async def create(token=TOKEN, entry=None):
        if entry is None:
            entry = MockConfigEntry(domain=DOMAIN)
            entry.add_to_hass(hass)
        kinds = KindLookup(hass, entry, token, lambda: None)
        await kinds.async_load()
        created.append((kinds, entry))
        return kinds, entry

    yield create
    for kinds, entry in created:
        kinds.async_stop()
        for unsubscribe in entry._on_unload or ():
            unsubscribe()


async def settle(hass, freezer, seconds=11):
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    "answers, expected",
    [
        ([found(movie(), movie("Beispiel 2", 3)), found()], Result((None,))),
        ([found(), found(show())], Result(shows=(None,))),
        ([found(movie("Beispiele")), found(show("Mein Beispiel"))], Result()),
        (
            [
                found(movie()),
                found(show()),
                Response('{"runtime": 100}'),
                Response(
                    '{"episode_run_time": [], "last_episode_to_air": {"runtime": 45}}'
                ),
            ],
            Result((100,), (45,)),
        ),
        (
            [
                found(movie()),
                found(show()),
                Response('{"runtime": 0}'),
                Response('{"episode_run_time": [50]}'),
            ],
            Result((None,), (50,)),
        ),
    ],
)
async def test_one_lookup_per_title(
    hass, netflix_http, freezer, lookup, answers, expected
):
    queue, calls = netflix_http
    queue.extend(answers)
    kinds, entry = await lookup()
    kinds.watch(FILM)
    assert kinds.status == "pending"
    await settle(hass, freezer, 5)
    assert not calls
    await settle(hass, freezer)
    assert kinds.result("Beispiel") == expected
    assert not queue
    for method, url, options in calls:
        assert method == "GET" and url.host == "api.themoviedb.org"
        assert options["headers"]["Authorization"] == f"Bearer {TOKEN}"
        assert TOKEN not in str(url) and TOKEN not in str(options["params"])

    # Neither a repetition nor a reload asks again.
    count = len(calls)
    kinds.watch(None)
    kinds.watch(FILM)
    await settle(hass, freezer)
    again, _ = await lookup(entry=entry)
    again.watch(FILM)
    await settle(hass, freezer)
    assert again.result("beispiel") == expected
    assert len(calls) == count


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Kurz - Eins", "Kurz"),
        ("Kurz – Eins", "Kurz"),
        ("Kurz: Eins", "Kurz"),
        ("Kurz: Eins - Zwei", "Kurz"),
        ("Kurz - Eins: Zwei", "Kurz"),
        ("Kurz", None),
        ("Kurz-Eins", None),
        ("Kurz:Eins", None),
        (": Eins", None),
    ],
)
def test_short_title(title, expected):
    assert short_title(title) == expected


@pytest.mark.parametrize(
    "answers, queries, expected",
    [
        # The full title always wins and needs no second search.
        (
            [found(movie("Kurz: Eins")), found()],
            ["Kurz: Eins"] * 2,
            Result((None,)),
        ),
        (
            [found(), found(), found(show("Kurz")), found(movie("Kurzer"))],
            ["Kurz: Eins"] * 2 + ["Kurz"] * 2,
            Result(shows=(None,), short=True),
        ),
        # A namesake film or a film alone never decides anything.
        (
            [found(), found(), found(show("Kurz")), found(movie("Kurz"))],
            ["Kurz: Eins"] * 2 + ["Kurz"] * 2,
            Result(),
        ),
        ([found()] * 3, ["Kurz: Eins"] * 2 + ["Kurz"], Result()),
    ],
)
async def test_short_title_is_searched_once_after_a_full_miss(
    hass, netflix_http, freezer, lookup, answers, queries, expected
):
    queue, calls = netflix_http
    queue.extend(answers)
    kinds, entry = await lookup()
    playing = Candidate("test.app", "Kurz: Eins", None)
    kinds.watch(playing)
    await settle(hass, freezer)
    assert [options["params"]["query"] for _, _, options in calls] == queries
    assert kinds.result("Kurz: Eins") == expected
    # Hits and misses are both kept across a reload.
    again, _ = await lookup(entry=entry)
    again.watch(playing)
    await settle(hass, freezer)
    assert again.result("Kurz: Eins") == expected
    assert len(calls) == len(queries)
    freezer.tick(timedelta(days=8))
    assert (again.result("Kurz: Eins") is None) is (expected == Result())


async def test_misses_from_older_versions_expire_with_the_update(
    hass, netflix_http, lookup, freezer
):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    checked = dt_util.utcnow().isoformat()
    language = hass.config.language
    await kind_store(hass, entry.entry_id).async_save(
        {
            "titles": {
                f"{language}|{normalize(title)}": {
                    "movies": movies,
                    "shows": [],
                    "checked_at": checked,
                }
                for title, movies in (("Kurz: Eins", []), ("Beispiel", [None]))
            }
        }
    )
    freezer.tick(1)
    kinds, _ = await lookup(entry=entry)
    assert kinds.result("Kurz: Eins") is None
    assert kinds.result("Beispiel") == Result((None,))


async def test_results_expire(hass, netflix_http, freezer, lookup):
    queue, _ = netflix_http
    queue.extend([found(movie()), found(), found(), found()])
    kinds, entry = await lookup()
    kinds.watch(FILM)
    await settle(hass, freezer)
    kinds.watch(Candidate("test.app", "Fehlt", None))
    await settle(hass, freezer)
    kinds.watch(None)
    freezer.tick(timedelta(days=8))
    assert kinds.result("Fehlt") is None
    assert kinds.result("Beispiel") is not None
    freezer.tick(timedelta(days=173))
    assert kinds.result("Beispiel") is None
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await kinds._store.async_load() == {"titles": {}}
    assert not queue


@pytest.mark.parametrize("failure", ["timeout", "server", "limited", "broken"])
async def test_failures_are_not_stored_and_wait(
    hass, netflix_http, freezer, lookup, failure
):
    queue, calls = netflix_http
    kinds, _ = await lookup()
    if failure == "timeout":
        started, late = asyncio.Event(), hass.loop.create_future()
        late.set_exception(TimeoutError())
        queue.append((started, late))
    else:
        queue.append(
            {
                "server": Response(status=503),
                "limited": Response(status=429, headers={"Retry-After": "600"}),
                "broken": Response("[]"),
            }[failure]
        )
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert kinds.status == "lookup_failed"
    assert kinds.result("Beispiel") is None
    assert len(calls) == 1
    wait = kinds._retry_at - hass.loop.time()
    assert (590 if failure == "limited" else 290) < wait <= 600
    kinds.watch(None)
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert len(calls) == 1
    kinds._retry_at = 0.0
    queue.extend([found(movie()), found()])
    kinds.watch(None)
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert kinds.result("Beispiel") == Result((None,))
    assert kinds.status == "pending"


async def test_rejected_token_stops_without_leaking_it(
    hass, netflix_http, freezer, lookup, caplog
):
    queue, calls = netflix_http
    queue.append(Response(status=401))
    kinds, _ = await lookup()
    for title in ("Eins", "Zwei"):
        kinds.watch(Candidate("test.app", title, None))
        await settle(hass, freezer)
    assert kinds.status == "invalid_key"
    assert len(calls) == 1
    assert "TMDB rejected" in caplog.text
    assert TOKEN not in caplog.text
    assert "Eins" not in caplog.text


async def test_without_token_nothing_is_sent_or_kept(
    hass, netflix_http, freezer, lookup
):
    queue, calls = netflix_http
    queue.extend([found(movie()), found()])
    kinds, entry = await lookup()
    kinds.watch(FILM)
    await settle(hass, freezer)
    count = len(calls)
    kinds, _ = await lookup(token=None, entry=entry)
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert kinds.status == "no_key"
    assert kinds.result("Beispiel") is None
    assert await kinds._store.async_load() is None
    assert len(calls) == count


async def test_episode_change_settles_a_shared_title(
    hass, netflix_http, freezer, lookup
):
    queue, _ = netflix_http
    queue.extend([found(movie()), found(show()), Response("{}"), Response("{}")])
    kinds, entry = await lookup()
    for app, content_id, episodes in (
        ("test.app", "one", False),
        ("test.app", "one", False),
        ("test.app", "two", True),
    ):
        kinds.watch(Candidate(app, "Beispiel", content_id))
        await settle(hass, freezer)
        kinds.watch(None)
        assert kinds.result("Beispiel").episodes is episodes
    again, _ = await lookup(entry=entry)
    assert again.result("Beispiel").episodes
    await async_remove_entry(hass, entry)
    assert await kind_store(hass, entry.entry_id).async_load() is None


async def test_title_change_during_lookup_is_followed_up(
    hass, netflix_http, freezer, lookup
):
    queue, _ = netflix_http
    started, late = asyncio.Event(), hass.loop.create_future()
    queue.append((started, late))
    kinds, _ = await lookup()
    kinds.watch(FILM)
    freezer.tick(11)
    async_fire_time_changed(hass)
    await asyncio.wait_for(started.wait(), 2)
    kinds.watch(Candidate("test.app", "Nummer zwei", None))
    freezer.tick(11)
    async_fire_time_changed(hass)
    queue.extend([found(), found(), found(show("Nummer zwei"))])
    late.set_result(found(movie()))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert kinds.result("Beispiel") == Result((None,))
    assert kinds.result("Nummer zwei") == Result(shows=(None,))
    assert not queue


async def test_oversized_answer_is_rejected(hass, netflix_http):
    netflix_http[0].append(Response(" " * (2 * 1024 * 1024 + 1)))
    with pytest.raises(TmdbError):
        await TmdbClient(async_get_clientsession(hass), TOKEN).check()


def art(row, name="bild"):
    return {**row, "poster_path": f"/{name}.jpg"}


@pytest.mark.parametrize(
    "answers, kind, expected",
    [
        ([found(), found(art(show()))], "tvshow", "found"),
        ([found(art(movie())), found()], "movie", "found"),
        # Only the poster of the wanted kind counts.
        ([found(art(movie())), found()], "tvshow", "no_unique_poster"),
        # Two exact matches, or a single one without a usable poster.
        (
            [found(), found(art(show()), art(show(identifier=3), "anders"))],
            "tvshow",
            "no_unique_poster",
        ),
        (
            [found(), found(art(show()), show(identifier=3))],
            "tvshow",
            "no_unique_poster",
        ),
        ([found(), found(show())], "tvshow", "no_unique_poster"),
        (
            [found(), found(show() | {"poster_path": "//fremd.example/bild.jpg"})],
            "tvshow",
            "no_unique_poster",
        ),
        ([found(), found()], "movie", "no_unique_poster"),
        # A similar title is not a match.
        ([found(), found(art(show("Beispiel 2")))], "tvshow", "no_unique_poster"),
    ],
)
async def test_poster_needs_one_exact_match(
    hass, netflix_http, freezer, lookup, answers, kind, expected
):
    queue, calls = netflix_http
    queue.extend(answers)
    kinds, entry = await lookup()
    assert kinds.poster("Beispiel", kind) == (None, "pending")
    kinds.watch(FILM)
    await settle(hass, freezer)
    url = "https://image.tmdb.org/t/p/w780/bild.jpg" if expected == "found" else None
    assert kinds.poster("Beispiel", kind) == (url, expected)
    again, _ = await lookup(entry=entry)
    assert again.poster("Beispiel", kind) == (url, expected)
    # The searches already contain the posters.
    assert len(calls) == 2


async def test_poster_of_a_shared_and_of_a_shortened_title(
    hass, netflix_http, freezer, lookup
):
    queue, _ = netflix_http
    queue.extend(
        [
            found(art(movie(), "film")),
            found(art(show(), "serie")),
            Response('{"runtime": 100}'),
            Response('{"episode_run_time": [45]}'),
        ]
    )
    kinds, _ = await lookup()
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert kinds.poster("Beispiel", "movie")[0].endswith("/film.jpg")
    assert kinds.poster("Beispiel", "tvshow")[0].endswith("/serie.jpg")
    queue.extend([found(), found(), found(art(show("Kurz"))), found()])
    kinds.watch(Candidate("test.app", "Kurz: Eins", None))
    await settle(hass, freezer)
    assert kinds.poster("Kurz: Eins", "tvshow")[1] == "found"


async def test_earlier_hit_stays_valid_and_gains_its_poster_once(
    hass, netflix_http, freezer, lookup
):
    queue, calls = netflix_http
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    earlier = Result((100,), (99,), True)
    await kind_store(hass, entry.entry_id).async_save(
        {
            "titles": {
                f"{hass.config.language}|beispiel": {
                    "movies": [100],
                    "shows": [99],
                    "short": False,
                    "episodes": True,
                    "content": ["test.app", "1"],
                    "checked_at": dt_util.utcnow().isoformat(),
                }
            }
        }
    )
    freezer.tick(1)
    kinds, _ = await lookup(entry=entry)
    queue.append(Response(status=503))
    kinds.watch(FILM)
    await settle(hass, freezer)
    # A failed search loses nothing.
    assert kinds.result("Beispiel") == earlier
    assert kinds.poster("Beispiel", "tvshow") == (None, "lookup_failed")
    queue.extend(
        [
            found(movie()),
            found(art(show())),
            Response('{"runtime": 100}'),
            Response('{"episode_run_time": [99]}'),
        ]
    )
    await settle(hass, freezer, 301)
    assert kinds.poster("Beispiel", "tvshow")[1] == "found"
    # The learned episode change survives the refresh.
    assert decide(kinds.result("Beispiel"), 6000) == ("tvshow", "episode_change")
    count = len(calls)
    kinds.watch(None)
    kinds.watch(FILM)
    await settle(hass, freezer)
    assert len(calls) == count
