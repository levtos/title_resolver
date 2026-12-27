"""Verify that the existing searches supply identifiers independently of posters."""

import pytest

from custom_components.title_resolver.const import CONF_TMDB_TOKEN

from .test_apple_tv import configure, report, wait
from .test_home_assistant import Response
from .test_home_assistant import netflix_http as netflix_http
from .test_runtime_reliability import active as active
from .test_tmdb import TOKEN, found, movie, show


@pytest.mark.parametrize(
    ("answers", "kind", "identifier"),
    [
        ([found(movie()), found()], "movie", 1),
        ([found(), found(show())], "tvshow", 2),
        ([found(), found(show(), show(identifier=3))], "tvshow", None),
    ],
)
async def test_unique_tmdb_id(
    hass, active, netflix_http, freezer, answers, kind, identifier
):
    queue, calls = netflix_http
    await report(hass, "off")
    queue.append(Response("{}"))
    await configure(hass, active.config_entry, {CONF_TMDB_TOKEN: TOKEN})

    before = len(calls)
    queue.extend(answers)
    await report(
        hass,
        "playing",
        {"app_id": "test.video", "media_title": "Beispiel", "media_duration": 6000},
    )
    tv, _ = await wait(hass, freezer, 11)
    assert tv.attributes["media_kind"] == kind
    if identifier is None:
        assert "tmdb_id" not in tv.attributes
    else:
        assert tv.attributes["tmdb_id"] == identifier
    assert len(calls) == before + 2
