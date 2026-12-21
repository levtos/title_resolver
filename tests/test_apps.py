"""Exercise one synthetic report per app rule."""

import pytest

from custom_components.title_resolver.apps import Media, find, read
from custom_components.title_resolver.session import Signal


def media(name, title=None, second=None, content_id=None, app_id="test.unlisted"):
    signal = Signal("playing", app_id, name, title, second, content_id)
    app = find(signal)
    return app, read(app, signal)


def episode(name, series, season, number):
    return Media(name, series, season, number, kind="tvshow", reason="episode_pattern")


@pytest.mark.parametrize(
    "app, second",
    [
        ("Disney+", "S3:F4 Folge Vier"),
        ("Prime Video", "S3 F4 Folge Vier"),
        ("Prime Video", "Staffel 3, Folge 4 Folge Vier"),
    ],
)
def test_episode_notations_are_equal(app, second):
    rule, result = media(app, "Serie", second)
    assert result == episode("Folge Vier", "Serie", 3, 4)
    assert rule.lookup


def test_wrapped_double_episode_is_recognized():
    signal = Signal.read(
        "playing",
        {
            "app_name": "Disney+",
            "media_title": "Serie\r\nZusatz",
            "media_artist": "S1:F1 Teil A\n Teil  B",
        },
    )
    assert read(find(signal), signal) == episode("Teil A Teil B", "Serie Zusatz", 1, 1)


def test_blank_fields_count_as_missing():
    signal = Signal.read("playing", {"app_id": " \n", "media_title": "\n"})
    assert (signal.app_id, signal.title) == (None, None)


def test_episode_without_a_name_keeps_the_series_as_title():
    assert media("Disney+", "Serie", "S1:F2")[1] == episode("Serie", "Serie", 1, 2)


@pytest.mark.parametrize("app", ["Disney+", "Prime Video"])
def test_empty_second_field_is_not_called_a_film(app):
    rule, result = media(app, "Titel")
    assert result == Media("Titel")
    assert rule.lookup


@pytest.mark.parametrize(
    "title, second, content_id, expected",
    [
        (
            "Serie - Teil - Folge",
            None,
            "GN_EP1",
            Media("Folge", "Serie - Teil", kind="tvshow", reason="content_id"),
        ),
        (
            "Film - Untertitel",
            None,
            "GN_MV1",
            Media("Film - Untertitel", kind="movie", reason="content_id"),
        ),
        ("Serie Staffel 1", None, "GN_SEASON1", Media(ignored=True)),
        (
            "Sendung - Live",
            "Sender",
            None,
            Media("Sendung - Live", channel="Sender", kind="other", reason="app_rule"),
        ),
        ("Unklar - Titel", None, None, Media("Unklar - Titel")),
    ],
)
def test_magenta(title, second, content_id, expected):
    assert media("MagentaTV", title, second, content_id)[1] == expected


@pytest.mark.parametrize(
    "app",
    ["TV", "RTL+", "ARD Mediathek", "ZDF", "Plex", "Joyn", "Infuse", "Swiftfin", "Neu"],
)
def test_titles_with_dashes_are_not_split_by_default(app):
    rule, result = media(app, "Serie - Mit Strich")
    assert result == Media("Serie - Mit Strich")
    assert rule.lookup


@pytest.mark.parametrize(
    "app, kind", [("YouTube", "other"), ("Podcasts", "other"), ("Musik", "music")]
)
def test_second_field_is_the_parent(app, kind):
    assert media(app, "Stück", "Kanal")[1] == Media(
        "Stück", artist="Kanal", kind=kind, reason="app_rule"
    )


def test_apps_without_titles():
    assert media("Fitness", "Kurs")[1] == Media(kind="other", reason="app_rule")
    assert media("ARD Mediathek")[1] == Media()
    assert media("stashyTV", "Privat")[1] == Media()


@pytest.mark.parametrize(
    "app, app_id",
    [
        ("stashyTV", "test.unlisted"),
        ("AirPlay", "com.apple.TVAirPlay"),
        ("Anderer Name", "com.apple.TVAirPlay"),
        ("Fotos", "test.unlisted"),
        ("Photos", "test.unlisted"),
        ("Netflix", "com.netflix.Netflix"),
        ("Fitness", "test.unlisted"),
        (None, None),
    ],
)
def test_titles_that_never_leave_home_assistant(app, app_id):
    assert not media(app, "Titel", app_id=app_id)[0].lookup
