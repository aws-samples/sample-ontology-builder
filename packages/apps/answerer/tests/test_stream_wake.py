"""When the agent stream reads a turn again unasked (agent_stream.wake_in)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from knoria_answerer.agent_stream import wake_in

NOW = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)


def turn(deadline: int, lease: int | None):
    return SimpleNamespace(
        deadline=NOW + timedelta(seconds=deadline),
        lease_until=None if lease is None else NOW + timedelta(seconds=lease),
    )


def test_the_stream_wakes_at_the_first_of_deadline_and_lease_still_ahead():
    assert wake_in(turn(300, 90), NOW, 15) == 90
    assert wake_in(turn(30, 90), NOW, 15) == 30
    assert wake_in(turn(30, None), NOW, 15) == 30


def test_a_deadline_passed_while_the_runner_still_holds_its_lease_waits_for_the_lease():
    # Was a wait of none (clamped to a millisecond): the turn read again at once, over
    # and over, for every viewer, until the lease ended.
    assert wake_in(turn(-5, 40), NOW, 15) == 40


def test_a_lease_ended_is_waited_on_until_it_lapses_then_a_heartbeat():
    # Taken over only past its grace (agent_store.LEASE_GRACE_SECONDS, 60 s).
    assert wake_in(turn(-5, -1), NOW, 15) == 59
    assert wake_in(turn(-5, -61), NOW, 15) == 15
    assert wake_in(turn(-5, None), NOW, 15) == 15
