from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from application.mcp_oauth.state import MemoryStateStore
from knoria_mcp.oauth_client_cache import MetadataUnavailable, cache_key
from knoria_mcp.oauth_clients import Clients

from .test_oauth_clients import CLIENT, ISSUER, metadata


def configured(store, now, fetch, hosts=None, documents=None):
    return Clients(
        store,
        now,
        ISSUER,
        fetch,
        metadata_hosts=hosts or {"agent.example"},
        metadata_documents=documents
        or (
            {CLIENT, CLIENT + "/missing", CLIENT + "/other"}
            | ({"https://other.example/doc"} if hosts and "other.example" in hosts else set())
        ),
    )


@pytest.mark.parametrize("url", [CLIENT, "https://evil.example/doc", "https://127.0.0.1/doc"])
def test_empty_allowlist_rejects_before_any_storage_or_network_io(url):
    class NoIO(MemoryStateStore):
        def read(self, *args):
            pytest.fail("Unapproved CIMD must not touch storage")

    def fetch(*args):
        pytest.fail("Unapproved CIMD must not touch the network")

    clients = Clients(NoIO(), lambda: 1000, ISSUER, fetch)
    with pytest.raises(ValueError):
        clients.get(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://agent.example.evil.test/doc",
        "https://sub.agent.example/doc",
        "https://agent.example./doc",
        "https://agent.example:444/doc",
        "https://agent.example@evil.example/doc",
        "http://agent.example/doc",
        "https://agent.example/doc#",
        "https://agent.example/doc?next=evil",
    ],
)
def test_only_the_exact_approved_host_is_eligible(url):
    clients = configured(MemoryStateStore(), lambda: 1000, lambda _: pytest.fail("fetch"))
    if url.startswith("http://"):
        assert clients.get(url) is None
    else:
        with pytest.raises(ValueError):
            clients.get(url)


def test_bad_path_does_not_block_good_document_on_same_host():
    now, calls = [1000], []

    def fetch(url):
        calls.append(url)
        if url != CLIENT:
            raise ValueError("404")
        return metadata()

    clients = configured(MemoryStateStore(), lambda: now[0], fetch)
    assert clients.get(CLIENT)
    now[0] += 601
    with pytest.raises(MetadataUnavailable):
        clients.get(CLIENT + "/missing")
    assert clients.get(CLIENT)
    assert calls == [CLIENT, CLIENT + "/missing", CLIENT]


def test_busy_host_returns_stale_immediately_and_cannot_block_another_host():
    entered, release = Event(), Event()
    now = [1000]

    def fetch(url):
        if now[0] > 1000 and url == CLIENT:
            entered.set()
            assert release.wait(5)
        return metadata(client_id=url)

    clients = configured(
        MemoryStateStore(), lambda: now[0], fetch, {"agent.example", "other.example"}
    )
    original = clients.get(CLIENT)
    now[0] += 301
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(clients.get, CLIENT)
        try:
            assert entered.wait(2)
            assert clients.get(CLIENT) == original
            with pytest.raises(MetadataUnavailable):
                clients.get(CLIENT + "/other")
            assert clients.get("https://other.example/doc")
        finally:
            release.set()
        assert pending.result()


def test_document_capacity_is_operator_configuration_and_does_not_grow_a_directory():
    store, now, calls = MemoryStateStore(), [1000], []
    documents = {f"https://agent.example/{i}" for i in range(16)}

    def fetch(url):
        calls.append(url)
        return metadata(client_id=url)

    clients = configured(store, lambda: now[0], fetch, documents=documents)
    for url in sorted(documents):
        assert clients.get(url)
    with pytest.raises(ValueError):
        clients.get("https://agent.example/overflow")
    with pytest.raises(ValueError):
        configured(
            store, lambda: now[0], fetch, documents=documents | {"https://agent.example/overflow"}
        )
    assert len(calls) == 16
    state = store.read(cache_key("host", "agent.example"))
    assert "documents" not in state.value
    replacement = configured(
        store, lambda: now[0], fetch, documents={"https://agent.example/replacement"}
    )
    assert replacement.get("https://agent.example/replacement")
    with pytest.raises(ValueError):
        replacement.get("https://agent.example/0")


def test_token_lookup_never_fetches_expired_metadata():
    now, calls = [1000], []
    clients = configured(
        MemoryStateStore(), lambda: now[0], lambda url: calls.append(url) or metadata()
    )
    assert clients.get(CLIENT)
    now[0] += 601
    with pytest.raises(MetadataUnavailable):
        clients.get(CLIENT, fetch_allowed=False)
    assert calls == [CLIENT]


@pytest.mark.parametrize(
    "hosts", [{"*.example"}, {"EXAMPLE.com"}, {"example.com."}, {"127.0.0.1"}, {"example.com:443"}]
)
def test_invalid_operator_host_configuration_fails_closed(hosts):
    with pytest.raises(ValueError):
        Clients(MemoryStateStore(), lambda: 1000, ISSUER, lambda _: {}, metadata_hosts=hosts)


def test_arbitrary_paths_on_approved_host_cannot_take_the_host_lease():
    clients = configured(
        MemoryStateStore(), lambda: 1000, lambda _: pytest.fail("Unexpected fetch")
    )
    for number in range(100):
        with pytest.raises(ValueError):
            clients.get(f"https://agent.example/unreviewed/{number}", ip_fingerprint=str(number))
    assert clients.store.read(cache_key("host", "agent.example")) is None
