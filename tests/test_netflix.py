"""Tests for cookie isolation, profile bootstrap and history parsing."""

import pytest

from custom_components.title_resolver.netflix import (
    NetflixAuthError,
    NetflixResponseError,
    normalize_cookie,
    parse_history,
    parse_profile,
)


def history(*rows):
    """Build the web history envelope."""
    return {
        "jsonGraph": {
            "aui": {"viewingActivity": {"value": {"viewedItems": list(rows)}}}
        }
    }


def test_cookie_filters_unrelated_values():
    assert normalize_cookie(
        "Cookie: other=no; SecureNetflixId=fixture%3D; NetflixId=fixture"
    ) == ("NetflixId=fixture; SecureNetflixId=fixture%3D")


@pytest.mark.parametrize(
    "header",
    [
        "NetflixId=fixture",
        "NetflixId=one; NetflixId=two; SecureNetflixId=fixture",
        "NetflixId=fixture; SecureNetflixId=fixture\r\nX-Header: injected",
    ],
)
def test_invalid_cookie(header):
    with pytest.raises(ValueError):
        normalize_cookie(header)


def test_profile_uses_selected_model():
    profile = parse_profile(
        r'<script>{"userGuid":"unrelated","userInfo":{"data":{"name":"M\xFCller","userGuid":"PROFILE123"}}}</script>'
    )
    assert profile.name == "Müller"
    assert profile.guid == "PROFILE123"


def test_title_type_and_same_timestamp_repeat():
    row = {"movieID": 81234567, "date": 1796500000000, "title": "A title"}
    assert parse_history(history(row)).content_type is None
    episode = {
        **row,
        "episodeTitle": "A new episode",
        "series": 81234560,
        "seriesTitle": "Test series",
        "seasonDescriptor": "Staffel 2",
    }
    parsed = parse_history(history(episode, episode, row))
    assert parsed.title == "A new episode"
    assert parsed.content_type == "tvshow"
    assert parsed.season == 2
    assert parsed.episode is None
    assert parsed.row_count == 3
    assert parse_history(history({**row, "type": "movie"})).content_type == "movie"


def test_selects_latest_timestamp_from_unsorted_rows_and_keeps_api_order_on_ties():
    old = {"movieID": 1, "date": 1796500000000, "title": "Old"}
    latest = {"movieID": 2, "date": 1796500480000, "title": "Latest"}
    result = parse_history(
        history(old, {"date": 1796500500000}, latest, {**latest, "movieID": 3})
    )
    assert result.content_id == "2"
    assert result.history_row_index == 2
    assert result.history_first_time < result.history_time


@pytest.mark.parametrize(
    "value, expected",
    [(0, 0), (12.5, 12.5), (True, None), ("120", None), (float("nan"), None)],
)
def test_bookmark_diagnostic_accepts_only_finite_numbers(value, expected):
    row = {"movieID": 1, "date": 1796500000000, "title": "Title", "bookmark": value}
    assert parse_history(history(row)).bookmark == expected


def test_distinguishes_invalid_and_empty_history():
    assert parse_history(history()) is None
    with pytest.raises(NetflixResponseError):
        parse_history({"unexpected": "shape"})
    with pytest.raises(NetflixAuthError):
        parse_history(
            {
                "jsonGraph": {
                    "aui": {
                        "viewingActivity": {"$type": "error", "value": {"status": 401}}
                    }
                }
            }
        )
