"""Exercise the app session with synthetic device reports."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.title_resolver.session import Session, Signal

NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)
HOLD = timedelta(seconds=180)


def app(name, state="playing"):
    return Signal(state, f"test.{name}", name)


class Device:
    def __init__(self):
        self.session = Session(HOLD)
        self.now = NOW

    def report(self, signal, after=0):
        self.now += timedelta(seconds=after)
        self.session.feed(signal, self.now)
        active = self.session.active
        return (active.app_name if active else None), self.session.held


@pytest.fixture
def device():
    return Device()


def test_old_paused_session_is_not_active_after_power_on(device):
    assert device.report(app("Old", "paused")) == (None, False)
    assert device.report(app("Old", "idle"), 300) == (None, False)
    assert device.report(app("Old")) == ("Old", False)


@pytest.mark.parametrize(
    "foreign",
    [
        app("Old", "paused"),
        app("Old", "idle"),
        Signal("idle"),
        Signal("playing"),
        Signal("unknown"),
        Signal("unavailable"),
        Signal("unknown", "test.A", "A"),
    ],
)
def test_hold_until_deadline(device, foreign):
    device.report(app("A"))
    assert device.report(foreign, 5) == ("A", True)
    assert device.session.active.state == (
        "paused" if foreign.state in ("paused", "idle") else "playing"
    )
    assert device.report(foreign, 140) == ("A", True)
    assert device.report(app("A", "idle")) == ("A", False)
    # The next absence gets its own full time.
    assert device.report(foreign, 1) == ("A", True)
    assert device.report(foreign, 179) == ("A", True)
    name, held = device.report(foreign, 1)
    assert not held and name in (None, "") and name != "A"


@pytest.mark.parametrize("before", ["paused", "idle"])
@pytest.mark.parametrize("foreign", ["paused", "idle", "unknown", "unavailable"])
def test_resting_status_stays_during_hold(device, before, foreign):
    device.report(app("A"))
    device.report(app("A", before), 1)
    assert device.report(Signal(foreign), 1) == ("A", True)
    assert device.session.active.state == before


def test_lost_connection_keeps_the_last_status_within_one_hold(device):
    device.report(app("A"))
    for state, expected in (
        ("unknown", "playing"),
        ("paused", "paused"),
        ("unavailable", "paused"),
    ):
        assert device.report(Signal(state), 10) == ("A", True)
        assert device.session.active.state == expected
    device.report(app("A"), 1)
    assert device.session.active.state == "playing"


def test_changing_foreign_reports_do_not_extend_the_hold(device):
    device.report(app("A"))
    device.report(app("Old", "paused"))
    for foreign in (Signal("idle"), app("Other", "paused"), Signal("unknown")):
        assert device.report(foreign, 50) == ("A", True)
    assert device.report(app("Old", "paused"), 30) == (None, False)


def test_playing_app_takes_over_immediately_even_during_hold(device):
    device.report(app("A"))
    assert device.report(app("B"), 1) == ("B", False)
    device.report(Signal("idle"), 1)
    assert device.report(app("A"), 1) == ("A", False)


@pytest.mark.parametrize("state", ["off", "standby"])
def test_power_off_ends_hold_and_forgets_played_apps(device, state):
    device.report(app("A"))
    assert device.report(app("Old", "paused"), 1) == ("A", True)
    assert device.report(Signal(state), 1) == (None, False)
    assert device.report(app("A", "paused"), 1) == (None, False)


def test_previously_played_app_does_not_return_as_a_ghost(device):
    device.report(app("A"))
    device.report(app("B"), 10)
    assert device.report(app("A", "paused"), 10) == ("B", True)
    assert device.report(app("A", "paused"), 179) == ("B", True)
    assert device.report(app("A", "paused"), 1) == (None, False)
    for state in ("paused", "idle", "unknown"):
        assert device.report(app("A", state), 300) == (None, False)
        assert device.report(app("B", state), 300) == (None, False)
    assert device.report(app("A"), 1) == ("A", False)


def test_airplay_then_back_to_the_previously_paused_app(device):
    device.report(app("A"))
    device.report(app("A", "paused"), 10)
    assert device.report(app("AirPlay"), 10) == ("AirPlay", False)
    assert device.report(app("A", "paused"), 60) == ("AirPlay", True)
    # A ghost looks the same, so A only returns once it plays again.
    assert device.report(app("A", "paused"), 180) == (None, False)
    assert device.report(app("A"), 5) == ("A", False)


@pytest.mark.parametrize("state", ["paused", "idle"])
def test_active_app_stays_active_while_it_rests_itself(device, state):
    device.report(app("A"))
    for _ in range(3):
        assert device.report(app("A", state), 600) == ("A", False)
        assert device.session.active.state == state


def test_report_with_only_the_name_is_still_the_same_app(device):
    device.report(app("A"))
    assert device.report(Signal("paused", None, "A"), 1) == ("A", False)
