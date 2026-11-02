from datetime import UTC, datetime

import pytest

from application.projects.access import Role
from application.projects.repository import InMemoryProjectRepository, Project
from application.realtime import (
    PROTOCOL,
    SEND_TRIES,
    Authority,
    Change,
    Gone,
    InMemoryRegistry,
    Selection,
    Service,
    Subscription,
    Topic,
    Transient,
    Unreachable,
    issue_ticket,
)
from application.refusals import Refused
from core.query.firewall import DataScope


@pytest.fixture
def realtime():
    projects = InMemoryProjectRepository()
    now = datetime.now(UTC)
    projects.create(
        Project(id="p", name="project", description="", created_at=now, updated_at=now), "alice"
    )
    projects.add_member("p", "bob", Role.VIEWER)
    sent, closed, clock = [], [], [100]
    registry = InMemoryRegistry()
    service = Service(
        registry,
        Authority(projects),
        lambda id, message: sent.append((id, message)),
        closed.append,
        lambda: clock[0],
    )
    return service, projects, sent, closed, clock


def connected(service, user="alice", id="one"):
    ticket, until = issue_ticket(service.registry, user, 500, now=100)
    assert until == 500
    service.connect(id, f"{PROTOCOL}, {ticket}")
    return ticket


def subscribe(service, id="one", kinds=("question",), project="p", revision=1):
    service.subscribe(
        id,
        Selection(
            action="subscribe",
            revision=revision,
            subscriptions=[
                Subscription(
                    project_id=project,
                    topics=[Topic(kind=kind) for kind in kinds],
                    grant="forged",
                )
            ],
        ),
    )


def event(kind="question", *, user="alice", id="event", resource="q"):
    return Change(id=id, project_id="p", kind=kind, resource_id=resource, user=user)


def test_connection_ticket_is_single_use_short_lived_and_bound_to_verified_expiry(realtime):
    service, _, _, _, clock = realtime
    ticket = connected(service)
    with pytest.raises(Refused) as error:
        service.connect("replay", f"{PROTOCOL}, {ticket}")
    assert error.value.status_code == 401
    token, _ = issue_ticket(service.registry, "alice", 500, now=100)
    clock[0] = 161
    with pytest.raises(Refused):
        service.connect("expired", f"{PROTOCOL}, {token}")
    with pytest.raises(Refused):
        issue_ticket(service.registry, "alice", 0, now=100)
    with pytest.raises(Refused):
        service.connect("no-protocol", ticket)


def test_private_notifications_never_cross_users_or_projects(realtime):
    service, _, sent, _, _ = realtime
    connected(service)
    connected(service, "bob", "two")
    subscribe(service)
    subscribe(service, "two")
    sent.clear()
    service.deliver([event(), event(id="other-project").model_copy(update={"project_id": "other"})])
    assert sent == [("one", event().message())]
    assert "user" not in sent[0][1]


def test_partial_scope_rejects_source_topics_without_blocking_own_questions(realtime):
    service, projects, sent, _, _ = realtime
    projects.set_scope("p", "bob", DataScope(tables=frozenset({"dw.allowed"})))
    connected(service, "bob")
    subscribe(service, kinds=("question", "knowledge", "analysis", "source_context"))
    stored = service.registry.get("one")
    assert {t.kind for t in stored.subscriptions[0].topics} == {"question", "knowledge"}
    assert stored.subscriptions[0].grant != "forged"
    assert sent[-1][1]["rejected"][0]["topics"] == [
        {"kind": "analysis", "resource_id": ""},
        {"kind": "source_context", "resource_id": ""},
    ]
    sent.clear()
    service.deliver([event("analysis"), event(user="bob")])
    assert sent == [("one", event(user="bob").message())]


def test_nonmember_receives_no_subscription_or_data(realtime):
    service, _, sent, _, _ = realtime
    connected(service, "outsider")
    subscribe(service, kinds=("question", "knowledge"))
    assert not service.registry.get("one").subscriptions
    assert sent[-1][1]["rejected"]
    sent.clear()
    service.deliver([event(user="outsider"), event("knowledge")])
    assert sent == []


def test_access_change_wins_even_before_the_membership_stream_record_arrives(realtime):
    service, projects, sent, closed, _ = realtime
    connected(service, "bob")
    subscribe(service, kinds=("question", "document"))
    projects.set_scope("p", "bob", DataScope(tables=frozenset({"dw.allowed"})))
    sent.clear()
    service.deliver([event(user="bob")])
    assert sent == [("one", {"type": "access_changed", "project_id": "p"})]
    assert closed == ["one"]
    assert service.registry.get("one") is None


def test_membership_removed_between_role_and_scope_revokes_only_its_connection(
    realtime, monkeypatch
):
    service, projects, sent, closed, _ = realtime
    connected(service, "bob")
    subscribe(service)
    now = datetime.now(UTC)
    projects.create(
        Project(id="other", name="other", description="", created_at=now, updated_at=now), "bob"
    )
    connected(service, "bob", "two")
    subscribe(service, id="two", project="other")
    sent.clear()
    get = projects.get

    def get_then_close(project):
        found = get(project)
        if project == "p":
            projects.close(project)
        return found

    monkeypatch.setattr(projects, "get", get_then_close)
    other = event(user="bob", id="other-event").model_copy(update={"project_id": "other"})
    assert service.deliver([event(user="bob"), other]) == set()
    assert ("one", {"type": "access_changed", "project_id": "p"}) in sent
    assert ("two", other.message()) in sent
    assert not any(id == "one" and message["type"] == "changed" for id, message in sent)
    assert closed == ["one"]
    assert service.registry.get("two") is not None


def test_expiration_is_checked_on_delivery_and_heartbeat_not_just_connect(realtime):
    service, _, sent, closed, clock = realtime
    connected(service)
    subscribe(service)
    clock[0] = 501
    sent.clear()
    service.deliver([event()])
    assert not any(message.get("type") == "changed" for _, message in sent)
    assert closed == ["one"]
    with pytest.raises(Refused):
        service.heartbeat("one")


def test_stale_subscription_cannot_restore_an_unsubscribed_topic(realtime):
    service, _, sent, _, _ = realtime
    connected(service)
    subscribe(service)
    subscribe(service, kinds=("document",), revision=2)
    subscribe(service, kinds=("question",), revision=1)
    sent.clear()
    service.deliver([event(), event("document")])
    assert sent == [("one", event("document").message())]


def test_gone_connections_are_removed(realtime):
    service, _, _, _, _ = realtime
    connected(service)
    subscribe(service)

    def gone(*args):
        raise Gone()

    service.send = gone
    assert service.deliver([event()]) == set()
    assert service.registry.get("one") is None


def test_a_throttled_send_is_retried_briefly_then_the_connection_is_dropped(realtime):
    service, _, _, closed, _ = realtime
    connected(service)
    subscribe(service)
    waits, tries = [], []
    service.sleep = waits.append

    def throttled(id, message):
        tries.append(id)
        raise Transient()

    service.send = throttled
    assert service.deliver([event()]) == set()
    assert len(tries) == SEND_TRIES and len(waits) == SEND_TRIES - 1
    assert sum(waits) < 1
    # Dropped: its next ping is refused, and its client reconnects and reads again.
    assert service.registry.get("one") is None and closed == ["one"]
    with pytest.raises(Refused):
        service.heartbeat("one")


def test_a_send_throttled_once_goes_through_on_its_retry(realtime):
    service, _, sent, _, _ = realtime
    connected(service)
    subscribe(service)
    sent.clear()
    service.sleep = lambda seconds: None
    failures = [Transient()]

    def flaky(id, message):
        if failures:
            raise failures.pop()
        sent.append((id, message))

    service.send = flaky
    service.deliver([event()])
    assert sent == [("one", event().message())]
    assert service.registry.get("one") is not None


def test_a_forbidden_connection_is_dropped_without_retrying(realtime):
    service, _, _, closed, _ = realtime
    connected(service)
    subscribe(service)
    tries = []

    def forbidden(id, message):
        tries.append(id)
        raise Unreachable()

    service.send = forbidden
    service.sleep = lambda seconds: pytest.fail("a forbidden send is not retried")
    assert service.deliver([event()]) == set()
    assert tries == ["one"] and service.registry.get("one") is None and closed == ["one"]


def test_one_connection_failing_never_fails_the_others_or_the_batch(realtime):
    service, _, sent, _, _ = realtime
    connected(service, id="one")
    subscribe(service, id="one")
    connected(service, id="two")
    subscribe(service, id="two")
    sent.clear()
    send = service.send

    def broken_for_one(id, message):
        if id == "one":
            raise OSError("unexpected")
        send(id, message)

    service.send = broken_for_one
    assert service.deliver([event()]) == set()
    assert sent == [("two", event().message())]
    # Skipped, not dropped: an error that is neither gone, forbidden nor throttled.
    assert service.registry.get("one") is not None


def test_a_project_whose_subscribers_cannot_be_read_is_returned_to_retry(realtime):
    service, projects, sent, _, _ = realtime
    now = datetime.now(UTC)
    projects.create(
        Project(id="q", name="other", description="", created_at=now, updated_at=now), "alice"
    )
    connected(service)
    subscribe(service)
    sent.clear()
    members = service.registry.members

    def unavailable_for_q(project_id):
        if project_id == "q":
            raise OSError("throttled")
        return members(project_id)

    service.registry.members = unavailable_for_q
    other = event(id="elsewhere").model_copy(update={"project_id": "q"})
    assert service.deliver([event(), other]) == {"q"}
    assert sent == [("one", event().message())]


def test_coalescing_preserves_latest_invalidation_per_resource_and_keeps_payload_small(realtime):
    service, _, sent, _, _ = realtime
    connected(service)
    subscribe(service, kinds=("analysis_progress",))
    sent.clear()
    service.deliver(
        [event("analysis_progress", id=f"event-{n}", resource="run") for n in range(100)]
    )
    assert len(sent) == 1 and sent[0][1]["id"] == "event-99"
    assert set(sent[0][1]) == {"type", "id", "project_id", "kind", "resource_id", "related_id"}


def test_scope_changed_during_subscribe_is_rechecked_before_ack(realtime, monkeypatch):
    service, projects, sent, closed, _ = realtime
    connected(service, "bob")
    replace = service.registry.replace

    def changed_between(connection, expected):
        saved = replace(connection, expected)
        projects.set_scope("p", "bob", DataScope(tables=frozenset({"dw.visible"})))
        return saved

    monkeypatch.setattr(service.registry, "replace", changed_between)
    subscribe(service, kinds=("document",))
    assert sent == [("one", {"type": "access_changed", "project_id": "p"})]
    assert closed == ["one"] and service.registry.get("one") is None


def test_a_fully_denied_subscriber_detects_new_access_on_heartbeat(realtime):
    service, projects, sent, closed, _ = realtime
    connected(service, "bob")
    subscribe(service, kinds=("source_context",))
    assert sent[-1][1]["rejected"] and sent[-1][1]["grants"]["p"]
    projects.add_member("p", "bob", Role.EDITOR)
    service.heartbeat("one")
    assert sent[-1] == ("one", {"type": "access_changed", "project_id": "p"})
    assert closed == ["one"]
