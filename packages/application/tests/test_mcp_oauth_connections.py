from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from application.mcp_oauth.connections import (
    CODE_SECONDS,
    AccountDisabled,
    AuditContext,
    ConnectionLimit,
    Connections,
    Scope,
    connection_key,
    owner_key,
)
from application.mcp_oauth.state import Change, MemoryStateStore

CONTEXT = AuditContext(actor_type="user", actor_id="alice", request_id="request-test")
RESOURCE = "https://knoria.example/api/mcp"


@pytest.fixture
def setup():
    now = [1000]
    store = MemoryStateStore()
    return Connections(store, lambda: now[0]), store, now


def reserve(service, owner="alice", scope=None):
    return service.reserve(owner, "external-client", RESOURCE, scope or Scope(mode="all"), CONTEXT)


def activate(store, connection):
    snapshot = store.read(connection_key(connection.id))
    assert store.commit(
        [
            Change(
                snapshot.key,
                snapshot.version,
                connection.model_copy(
                    update={"status": "active", "expires_at": connection.created_at + 3600}
                ).model_dump(mode="json"),
            )
        ]
    )


def test_empty_or_implicit_scope_never_means_all():
    with pytest.raises(ValidationError):
        Scope(mode="selected")
    with pytest.raises(ValidationError):
        Scope.model_validate({})
    with pytest.raises(ValidationError):
        Scope(mode="all", project_ids=("p1",))
    with pytest.raises(ValidationError):
        Scope(mode="selected", project_ids=("p1", "p1"))


def test_each_authorization_has_its_own_connection_even_for_same_client_and_scope(setup):
    service, store, _ = setup
    first, second = reserve(service), reserve(service)
    assert first.id != second.id
    activate(store, first)
    activate(store, second)
    assert service.revoke("alice", first.id, CONTEXT)
    assert service.active(first.id) is None
    assert service.active(second.id) is not None
    assert service.owner("alice")[1].connections == (second.id,)


def test_all_connections_are_owner_revocable_without_project_membership(setup):
    service, store, _ = setup
    connection = reserve(service)
    activate(store, connection)
    assert not service.revoke("bob", connection.id, CONTEXT)
    assert service.active(connection.id) is not None
    assert service.revoke("alice", connection.id, CONTEXT)
    assert service.revoke("alice", connection.id, CONTEXT)  # Does not decrement twice.
    assert service.owner("alice")[1].connections == ()
    assert service.active(connection.id) is None


def test_parallel_authorizations_cannot_exceed_fifty_including_all_scope(setup):
    service, _, _ = setup

    def attempt(_):
        try:
            return reserve(service)
        except ConnectionLimit:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        found = list(pool.map(attempt, range(60)))
    assert len([connection for connection in found if connection]) == 50
    assert len(service.owner("alice")[1].connections) == 50
    with pytest.raises(ConnectionLimit):
        reserve(service, scope=Scope(mode="selected", project_ids=("p1",)))
    # Another owner has their own budget.
    assert reserve(service, owner="bob")
    first = next(connection for connection in found if connection)
    service.revoke("alice", first.id, CONTEXT)
    assert reserve(service).id != first.id
    assert len(service.owner("alice")[1].connections) == 50


def test_abandoned_code_reservations_expire_without_waiting_for_dynamo_ttl(setup):
    service, store, now = setup
    first = reserve(service)
    now[0] += CODE_SECONDS
    assert service.listed("alice", CONTEXT) == []
    assert service.owner("alice")[1].connections == ()
    assert service.get(first.id)[1].status == "expired"
    assert store.read(connection_key(first.id)) is not None  # Retained for audit/review.
    assert reserve(service).id != first.id


def test_owner_epoch_revokes_every_token_and_disable_blocks_new_consents(setup):
    service, store, _ = setup
    first = reserve(service)
    activate(store, first)
    service.revoke_all("alice", CONTEXT)
    assert service.active(first.id) is None
    second = reserve(service)
    assert second.owner_epoch > first.owner_epoch
    activate(store, second)
    service.revoke_all("alice", CONTEXT, disable=True)
    assert service.active(second.id) is None
    with pytest.raises(AccountDisabled):
        reserve(service)


def test_missing_owner_or_connection_is_never_unrestricted(setup):
    service, store, _ = setup
    connection = reserve(service)
    activate(store, connection)
    owner = store.read(owner_key("alice"))
    assert store.commit([Change(owner.key, owner.version, None)])
    assert service.active(connection.id) is None
    assert service.active("missing") is None


def test_quick_reenable_and_late_status_preserve_new_grants(
    setup,
):
    service, store, _ = setup
    old = reserve(service)
    activate(store, old)
    snapshot, owner = service.owner("alice")
    store.commit(
        [
            Change(
                snapshot.key,
                snapshot.version,
                owner.model_copy(update={"upstream_revision": 100}).model_dump(mode="json"),
            )
        ]
    )
    assert service.active(old.id)
    service.synchronize_identity("alice", CONTEXT, enabled=True, revision=300)
    assert service.active(old.id) is None
    new = reserve(service)
    activate(store, new)
    service.synchronize_identity("alice", CONTEXT, enabled=False, revision=200)
    assert service.active(new.id)
    service.synchronize_identity("alice", CONTEXT, enabled=True, revision=300)
    assert service.active(new.id)


def test_consumed_consent_cannot_reserve_a_second_connection(setup):
    service, store, _ = setup
    from application.mcp_oauth.connections import ConcurrentState
    from application.mcp_oauth.state import Key

    key = Key("CONSENT#test")
    assert store.commit([Change(key, None, {"consumed": False})])
    consent = store.read(key)
    change = Change(key, consent.version, {"consumed": True})
    service.reserve("alice", "app", RESOURCE, Scope(mode="all"), CONTEXT, additional=[change])
    with pytest.raises(ConcurrentState):
        service.reserve("alice", "app", RESOURCE, Scope(mode="all"), CONTEXT, additional=[change])
    assert len(service.owner("alice")[1].connections) == 1
