import base64
import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from mcp_contract.data import encoded

from application.projects.access import Role
from core.query.firewall import DataScope
from knoria_api.knowledge_read_cache import KnowledgeReadCache
from packages.apps.api.tests.test_project_graph_review import publish_snapshot


def test_compressed_read_is_lossless_cached_and_rechecks_permissions(
    app, client, as_user, monkeypatch
):
    project = client.post(
        "/projects", json={"name": "Lossless knowledge"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(app, project)
    root = f"/projects/{project}/knowledge/pages"
    plain = client.get(root, headers=as_user("alice")).json()["data"]
    import knoria_api.knowledge as module

    original_seen = module._seen
    monkeypatch.setattr(
        module, "_seen", lambda *_: (_ for _ in ()).throw(AssertionError("rebuilt cached read"))
    )
    headers = {**as_user("alice"), "accept": "application/vnd.knoria.knowledge.gzip+json"}
    compressed = client.get(root, headers=headers)
    assert compressed.status_code == 200, compressed.text
    page = compressed.json()
    assert page["encoding"] == "base64-gzip-json" and page["next_offset"] is None
    assert json.loads(gzip.decompress(base64.b64decode(page["chunk"]))) == plain
    assert client.get(root, headers=headers).json() == page
    app.state.projects.add_member(project, "limited", Role.VIEWER)
    app.state.projects.set_scope(project, "limited", DataScope(tables=frozenset()))
    # A different scope must not hit the owner cache.
    monkeypatch.setattr(module, "_seen", original_seen)
    limited = client.get(root, headers={**as_user("limited"), "accept": headers["accept"]}).json()
    assert (
        json.loads(gzip.decompress(base64.b64decode(limited["chunk"])))["snapshot"]["tables"] == []
    )
    app.state.projects.close(project)
    assert client.get(root, headers=as_user("limited")).status_code == 404


def test_concurrent_pages_share_one_build_and_cache_has_a_byte_budget():
    cache = KnowledgeReadCache(budget=12)
    started, release = Event(), Event()
    calls = []

    def build():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return b"12345678"

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cache.get, "first", build)
        assert started.wait(5)
        second = pool.submit(cache.get, "first", build)
        # An unrelated read is not blocked by another snapshot being built.
        assert cache.get("other", lambda: b"ok") == b"ok"
        release.set()
        assert first.result() == second.result() == b"12345678"
    assert calls == [1]
    cache.get("third", lambda: b"abcdefgh")
    assert cache.size <= 12 and "first" not in cache.values


def test_compressed_pages_reuse_the_cached_entry_when_raw_json_exceeds_the_cache_budget(
    app, client, as_user, monkeypatch
):
    import knoria_api.knowledge as module

    project = client.post(
        "/projects", json={"name": "Large raw snapshot"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(app, project)
    root = f"/projects/{project}/knowledge/pages"
    plain = client.get(root, headers=as_user("alice")).json()["data"]
    raw = encoded(plain)
    compressed = gzip.compress(raw, compresslevel=1, mtime=0)
    # Reproduce a >32MB raw snapshot with a small deterministic budget. Only the
    # compressed bytes plus their decoded length can fit, never the raw JSON.
    budget = len(compressed) + 8
    assert budget < len(raw)
    app.state.knowledge_read_cache = KnowledgeReadCache(budget=budget)
    monkeypatch.setattr(module, "PAGE_BYTES", max(1, len(compressed) // 2))
    builds = []
    original_seen = module._seen

    def seen(*args):
        builds.append(1)
        return original_seen(*args)

    monkeypatch.setattr(module, "_seen", seen)
    headers = {**as_user("alice"), "accept": "application/vnd.knoria.knowledge.gzip+json"}
    first = client.get(root, headers=headers)
    assert first.status_code == 200
    page = first.json()
    assert page["decoded_bytes"] == len(raw)
    assert page["next_offset"] is not None
    assembled = bytearray(base64.b64decode(page["chunk"]))
    revision = page["revision"]
    while page["next_offset"] is not None:
        response = client.get(
            root,
            params={"offset": page["next_offset"], "revision": revision},
            headers=headers,
        )
        assert response.status_code == 200
        page = response.json()
        assert page["revision"] == revision and page["decoded_bytes"] == len(raw)
        assembled.extend(base64.b64decode(page["chunk"]))
    assert bytes(assembled) == compressed
    assert gzip.decompress(assembled) == raw
    assert client.get(root, headers=headers).json() == first.json()
    assert builds == [1]
    cache = app.state.knowledge_read_cache
    assert cache.size <= budget and len(cache.values) == 1


@pytest.mark.parametrize("changed", ["version", "scope", "membership"])
def test_cached_compressed_pages_do_not_bypass_current_version_or_permissions(
    app, client, as_user, monkeypatch, changed
):
    import knoria_api.knowledge as module

    project = client.post(
        "/projects", json={"name": "Current compressed view"}, headers=as_user("alice")
    ).json()["id"]
    publish_snapshot(app, project)
    monkeypatch.setattr(module, "PAGE_BYTES", 64)
    headers = {**as_user("alice"), "accept": "application/vnd.knoria.knowledge.gzip+json"}
    root = f"/projects/{project}/knowledge/pages"
    first = client.get(root, headers=headers).json()
    assert first["next_offset"] is not None
    if changed == "version":
        publish_snapshot(app, project, version=2)
    elif changed == "scope":
        app.state.projects.set_scope(project, "alice", DataScope(tables=frozenset()))
    else:
        app.state.projects.close(project)
    response = client.get(
        root,
        params={"offset": first["next_offset"], "revision": first["revision"]},
        headers=headers,
    )
    assert response.status_code == (404 if changed == "membership" else 409)
    assert "chunk" not in response.json()
