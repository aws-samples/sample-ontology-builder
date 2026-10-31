"""Compact guard reads preserve full-turn authority, cancellation and CAS semantics."""

import json
from types import SimpleNamespace

import pytest

from application.questions.agent_store import TurnChanged, TurnGuard, read_guard
from application.refusals import Refused
from packages.adapters.tests.test_agent_recovery import (
    kind as kind,
)
from packages.adapters.tests.test_agent_recovery import (
    request,
    service,
    with_child,
)
from packages.adapters.tests.test_agent_store import repo as repo
from packages.adapters.tests.test_agent_store import store as store
from packages.adapters.tests.test_agent_store import turn


def test_every_new_write_has_a_matching_compact_guard(repo):
    original = repo.create(turn("guard-write"))
    assert repo.guard("p", original.id) == TurnGuard.of(original)
    original.lease = "worker-lease"
    original.status = "running"
    repo.save(original)
    assert repo.guard("p", original.id) == TurnGuard.of(original)
    original.cancel_requested = True
    repo.save(original)
    assert repo.guard("p", original.id).cancel_requested
    assert repo.guard("p", "absent") is None


def test_dynamo_guard_uses_small_consistent_projection_without_full_json(store, monkeypatch):
    original = turn("large-guard")
    original.messages = [{"role": "user", "content": [{"text": "x" * 105_000}]}]
    store.create(original)
    seen = []
    get = store._table.get_item

    def read(**kwargs):
        result = get(**kwargs)
        seen.append((kwargs, result))
        return result

    monkeypatch.setattr(store._table, "get_item", read)
    monkeypatch.setattr(
        store, "get", lambda *_: pytest.fail("Valid guard must not fetch full JSON")
    )
    assert store.guard("p", original.id) == TurnGuard.of(original)
    assert len(seen) == 1 and seen[0][0]["ConsistentRead"] is True
    item = seen[0][1]["Item"]
    assert set(item) == {"guard", "revision", "user"}
    assert len(json.dumps(item, default=str).encode()) < 1000
    assert "messages" not in json.dumps(item, default=str)


@pytest.mark.parametrize(
    "corruption",
    [
        "legacy",
        "missing",
        "boolean",
        "revision",
        "project",
        "id",
        "owner-missing",
        "owner-invalid",
        "owner-mismatch",
    ],
)
def test_missing_malformed_or_stale_metadata_falls_back_to_full_turn(
    store, monkeypatch, corruption
):
    original = store.create(turn("fallback"))
    key = {"PK": "PROJECT#p", "SK": "AGENTTURN#fallback"}
    item = store._table.get_item(Key=key, ConsistentRead=True)["Item"]
    if corruption == "legacy":
        item.pop("guard")
    elif corruption == "missing":
        item["guard"].pop("cancel_requested")
    elif corruption == "boolean":
        item["guard"]["cancel_requested"] = "false"
    elif corruption == "revision":
        item["guard"]["revision"] = original.revision + 1
    elif corruption == "project":
        item["guard"]["project_id"] = "another-project"
    elif corruption == "owner-missing":
        item.pop("user")
    elif corruption == "owner-invalid":
        item["user"] = 42
    elif corruption == "owner-mismatch":
        item["user"] = "another-user"
    else:
        item["guard"]["id"] = "another-turn"
    store._table.put_item(Item=item)
    get = store.get
    calls = []

    def full(*args):
        calls.append(args)
        return get(*args)

    monkeypatch.setattr(store, "get", full)
    assert store.guard("p", original.id) == TurnGuard.of(original)
    assert calls == [("p", original.id)]
    # The next ordinary writer restores complete metadata without migrating old records.
    store.save(original)
    calls.clear()
    assert store.guard("p", original.id) == TurnGuard.of(original)
    assert calls == []


@pytest.mark.parametrize("requester", ["alice", "bob"])
def test_cross_user_guard_cannot_override_full_turn_ownership(store, requester):
    store.create(turn("owner"))
    key = {"PK": "PROJECT#p", "SK": "AGENTTURN#owner"}
    item = store._table.get_item(Key=key, ConsistentRead=True)["Item"]
    item["guard"]["user"] = "bob"
    store._table.put_item(Item=item)
    assert store.guard("p", "owner").user == "alice"
    # Even a requester matching the corrupted guard cannot adopt its false owner.
    assert read_guard(store, "p", "owner", user=requester).user == "alice"


def test_legacy_repository_without_guard_remains_supported():
    original = turn("legacy")
    repo = SimpleNamespace(get=lambda *_: original)
    assert read_guard(repo, "p", original.id) == TurnGuard.of(original)


def test_service_guard_checks_current_membership_before_reading_metadata(kind, monkeypatch):
    agent = service(kind)
    original = request(agent, 1)
    assert agent.guard("p", original.id, "alice") == TurnGuard.of(original)
    monkeypatch.setattr(agent.turns, "guard", lambda *_: pytest.fail("Read before membership"))
    with pytest.raises(Refused) as error:
        agent.guard("p", original.id, "bob")
    assert error.value.status_code == 404
    agent.projects.close("p")
    with pytest.raises(Refused) as error:
        agent.guard("p", original.id, "alice")
    assert error.value.status_code == 404


def test_guard_read_finishes_terminal_cleanup_through_the_full_path(kind):
    agent = service(kind)
    original, child = with_child(agent)
    original.status = "failed"
    original.cleanup_pending = True
    agent.turns.save(original)
    guard = agent.guard("p", original.id, "alice")
    assert guard.status == "failed" and not guard.cleanup_pending
    assert agent.questions.get("p", child).cancel_requested
    assert guard == TurnGuard.of(agent.turns.get("p", original.id))


def test_checkpoint_uses_guard_to_reload_cancellation_without_full_json(kind, monkeypatch):
    agent = service(kind)
    original = agent.claim(request(agent, 1))
    cancel = agent.turns.get("p", original.id)
    cancel.cancel_requested = True
    agent.turns.save(cancel)
    full_get = agent.turns.get
    monkeypatch.setattr(agent.turns, "get", lambda *_: pytest.fail("Checkpoint fetched full JSON"))
    agent.save(original, project=False)
    monkeypatch.setattr(agent.turns, "get", full_get)
    saved = full_get("p", original.id)
    assert saved.cancel_requested and saved.status == "cancelled"
    assert saved.revision > cancel.revision and saved.cleanup_pending


@pytest.mark.parametrize("change", ["lease", "cancel"])
def test_change_after_guard_read_still_fails_cas_without_overwriting_new_writer(
    kind, monkeypatch, change
):
    agent = service(kind)
    original = agent.claim(request(agent, 1))
    guard = agent.turns.guard
    advanced = False

    def racing(*args):
        nonlocal advanced
        before = guard(*args)
        if not advanced:
            advanced = True
            current = agent.turns.get("p", original.id)
            if change == "lease":
                current.lease = "new-worker"
            else:
                current.cancel_requested = True
            agent.turns.save(current)
        return before

    monkeypatch.setattr(agent.turns, "guard", racing)
    with pytest.raises(TurnChanged):
        agent.save(original, project=False)
    current = agent.turns.get("p", original.id)
    assert current.lease == "new-worker" if change == "lease" else current.cancel_requested
