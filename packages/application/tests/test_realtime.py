from datetime import UTC, datetime

import pytest

from application.projects.access import Role
from application.projects.repository import InMemoryProjectRepository, Project
from application.realtime import (
    PROTOCOL,
    Authority,
    Change,
    Gone,
    InMemoryRegistry,
    Selection,
    Service,
    Subscription,
    Topic,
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


def test_gone_connections_are_removed_and_transient_delivery_errors_are_retried(realtime):
    service, _, _, _, _ = realtime
    connected(service)
    subscribe(service)

    def unavailable(*args):
        raise OSError("network")

    service.send = unavailable
    with pytest.raises(OSError):
        service.deliver([event()])
    assert service.registry.get("one") is not None

    def gone(*args):
        raise Gone()

    service.send = gone
    service.deliver([event()])
    assert service.registry.get("one") is None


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
