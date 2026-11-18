"""Only validated IDs are reusable; scopes, exact inputs and provider transforms isolate them."""

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.models.forced_tool import ForcedToolAsOutput
from adapters.models.observed import ObservedClient
from core.model_budget import using_budget
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.linking import pick_tables
from core.query.table_pick_cache import TablePickCache, digest
from core.response_language import ResponseLanguageClient
from core.stopping import Cancelled, Spent, StoppedClient

sys.path.insert(0, str(Path(__file__).parent))
from test_linking import KNOWLEDGE


def response(tables, *, name="record_tables", stop="tool_use"):
    return {
        "output": {
            "message": {"content": [{"toolUse": {"name": name, "input": {"tables": tables}}}]}
        },
        "usage": {"inputTokens": 11, "outputTokens": 2},
        "stopReason": stop,
    }


class Choosing:
    def __init__(self, tables=None, **options):
        self.tables = ["dw.sales"] if tables is None else tables
        self.options = options
        self.calls = []

    def table_pick_cache_key(self, request):
        return self, digest(request)

    def converse(self, **request):
        self.calls.append(request)
        return response(self.tables, **self.options)


def pick(client, cache, **kwargs):
    return pick_tables(
        kwargs.pop("question", "count sales"),
        kwargs.pop("snapshot", KNOWLEDGE),
        client,
        kwargs.pop("model_id", "model"),
        cache=cache,
        scope_key=kwargs.pop("scope_key", "project:visible:all"),
        **kwargs,
    )


def test_only_ids_are_retained_and_hits_never_charge_old_tokens():
    client, cache = Choosing(), TablePickCache()
    first, first_spent = Spent(), Spent()
    ids, tokens = pick(StoppedClient(client, lambda: False, first), cache)
    assert ids == ["dw.sales"] and tokens["input"] == 11
    assert first.tokens["input"] == 11
    ids.append("dw.hidden")
    again, tokens = pick(StoppedClient(client, lambda: False, first_spent), cache)
    assert again == ["dw.sales"] and tokens == {} and first_spent.tokens == {}
    assert len(client.calls) == 1


def test_exact_prompt_model_limit_and_offered_catalog_are_separate():
    client, cache = Choosing(), TablePickCache()
    pick(client, cache)
    pick(client, cache, question="count  sales")
    pick(client, cache, model_id="another-model")
    pick(client, cache, most=1)
    pick(client, cache, among=["dw.sales"])
    assert len(client.calls) == 5
    pick(client, cache)
    assert len(client.calls) == 5


def test_project_scope_and_offered_catalog_isolate_reuse():
    client, cache = Choosing(), TablePickCache()
    pick(client, cache)
    pick(client, cache, scope_key="project:denied:column")
    changed = KNOWLEDGE.model_copy(deep=True)
    changed.tables[0].columns = changed.tables[0].columns[:-1]
    pick(client, cache, snapshot=changed)
    moved = KNOWLEDGE.model_copy(update={"project_id": "other-project"})
    pick(client, cache, snapshot=moved)
    # A column change does not alter this table-only prompt; downstream reads use it fresh.
    assert len(client.calls) == 3
    hidden = KNOWLEDGE.model_copy(update={"tables": KNOWLEDGE.tables[1:]})
    ids, _ = pick(client, cache, snapshot=hidden, scope_key="limited")
    assert ids == []  # Never return the old cached table after access changes.


@pytest.mark.parametrize(
    "tables,options",
    [
        ([], {}),
        (["dw.sales", "dw.sales"], {}),
        (["dw.sales", "dw.hidden"], {}),
        (["dw.sales", 1], {}),
        (["dw.sales"], {"name": "other_tool"}),
        (["dw.sales"], {"stop": "max_tokens"}),
    ],
)
def test_invalid_or_incomplete_outputs_are_never_cached(tables, options):
    client, cache = Choosing(tables, **options), TablePickCache()
    pick(client, cache)
    pick(client, cache)
    assert len(client.calls) == 2


def test_oversized_selection_is_returned_as_before_but_not_cached():
    client, cache = Choosing(["dw.sales", "dw.events"]), TablePickCache()
    assert pick(client, cache, most=1)[0] == ["dw.sales"]
    pick(client, cache, most=1)
    assert len(client.calls) == 2


def test_failure_is_not_cached_and_cancellation_also_applies_on_a_hit():
    client, cache = Choosing(), TablePickCache()
    pick(client, cache)
    with pytest.raises(Cancelled):
        pick(StoppedClient(client, lambda: True), cache)
    assert len(client.calls) == 1

    class Failed(Choosing):
        def table_pick_cache_key(self, request):
            return self, digest(request)

        def converse(self, **request):
            self.calls.append(request)
            raise RuntimeError("provider unavailable")

    failed = Failed()
    for _ in range(2):
        with pytest.raises(RuntimeError):
            pick(failed, cache)
    assert len(failed.calls) == 2


def test_unknown_forwarding_wrappers_opt_out_instead_of_skipping_hidden_configuration():
    class Unknown:
        def __init__(self, client):
            self.client = client

        def __getattr__(self, name):
            return getattr(self.client, name)

        def converse(self, **request):
            return self.client.converse(**request)

    client, cache = Choosing(), TablePickCache()
    pick(Unknown(client), cache)
    pick(Unknown(client), cache)
    assert len(client.calls) == 2


class Provider:
    def __init__(self):
        self.calls = []
        self.meta = SimpleNamespace(
            endpoint_url="provider-one", region_name="region-one", config=None
        )

    def converse(self, **request):
        self.calls.append(copy.deepcopy(request))
        return {
            "output": {"message": {"content": [{"text": json.dumps({"tables": ["dw.sales"]})}]}},
            "usage": {"inputTokens": 11, "outputTokens": 2},
            "stopReason": "end_turn",
        }


def test_language_forced_output_ttl_and_provider_configuration_are_in_the_key():
    provider, cache = Provider(), TablePickCache()
    base = ForcedToolAsOutput(ObservedClient(provider))
    pick(StoppedClient(ResponseLanguageClient(base, "ko"), lambda: False), cache)
    pick(StoppedClient(ResponseLanguageClient(base, "ko"), lambda: False), cache)
    assert len(provider.calls) == 1
    assert "outputConfig" in provider.calls[0] and "toolConfig" not in provider.calls[0]
    assert "Korean" in provider.calls[0]["system"][-1]["text"]
    pick(ResponseLanguageClient(base, "en"), cache)
    assert len(provider.calls) == 2
    provider.meta.endpoint_url = "provider-two"
    pick(ResponseLanguageClient(base, "en"), cache)
    assert len(provider.calls) == 3
    model = "global.anthropic.claude-sonnet-5-5"
    with using_policy(ExecutionPolicy(ttl="5m")):
        pick(base, cache, model_id=model)
    with using_policy(ExecutionPolicy(ttl="1h")):
        pick(base, cache, model_id=model)
    assert len(provider.calls) == 5
    another = Provider()
    pick(ForcedToolAsOutput(ObservedClient(another)), cache, model_id=model)
    assert len(another.calls) == 1


def test_hits_do_not_reserve_a_provider_budget():
    class Budget:
        def __init__(self):
            self.started = 0

        def reserve_model(self, request):
            self.started += 1
            return self.started

        def finish_model(self, ticket, response):
            pass

    provider, cache, budget = Provider(), TablePickCache(), Budget()
    base = ForcedToolAsOutput(ObservedClient(provider))
    with using_budget(budget):
        pick(base, cache)
        pick(base, cache)
    assert budget.started == 1 and len(provider.calls) == 1


def test_cache_is_bounded_expires_and_does_not_keep_large_id_lists():
    now = [0.0]
    cache = TablePickCache(capacity=2, ttl=5, clock=lambda: now[0])
    cache.put("a", ["one"])
    cache.put("b", ["two"])
    assert cache.get("a") == ("one",)
    cache.put("c", ["three"])
    assert cache.get("b") is None
    now[0] = 6
    assert cache.get("a") is None and cache.get("c") is None
    cache.put("large", [str(i) for i in range(33)])
    assert cache.get("large") is None


def test_parallel_misses_do_not_hold_a_cache_lock_over_provider_work():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    rendezvous = Barrier(2, timeout=2)

    class Parallel(Choosing):
        def table_pick_cache_key(self, request):
            return self, digest(request)

        def converse(self, **request):
            self.calls.append(request)
            rendezvous.wait()
            return response(["dw.sales"])

    client, cache = Parallel(), TablePickCache()
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: pick(client, cache), range(2)))
    assert [value[0] for value in results] == [["dw.sales"], ["dw.sales"]]
    assert len(client.calls) == 2
    assert pick(client, cache) == (["dw.sales"], {})


def test_reused_table_pick_still_ranks_and_expands_the_current_knowledge():
    from core.knowledge.model import TermKnowledge, TermRef
    from core.query.linking import link

    client, cache = Choosing(), TablePickCache()
    before = link(
        "special words", KNOWLEDGE, client, "model", most=1, cache=cache, scope_key="same"
    )
    changed = KNOWLEDGE.model_copy(deep=True)
    changed.terms.append(
        TermKnowledge(
            term="special words",
            meaning="event kinds",
            source="",
            added_by="viewer",
            added_at="2026-11-01T12:00:00Z",
            refers=[TermRef(table="dw.events", column="kind", values=[])],
        )
    )
    after = link("special words", changed, client, "model", most=1, cache=cache, scope_key="same")
    uncached = link("special words", changed, Choosing(), "model", most=1)
    assert len(client.calls) == 1
    assert after.tables == uncached.tables
    assert after.ranked == uncached.ranked
    assert "dw.events" not in before.tables and "dw.events" in after.tables
    assert after.tokens == {}


def test_generated_ids_are_offered_by_alias_and_read_back_to_the_ids():
    hexed = "table_" + "a" * 32
    other = "table_" + "b" * 32
    known = KNOWLEDGE.model_copy(
        update={
            "tables": [
                KNOWLEDGE.tables[0].model_copy(update={"id": hexed}),
                KNOWLEDGE.tables[1].model_copy(update={"id": other}),
                *KNOWLEDGE.tables[2:],
            ]
        }
    )
    client, cache = Choosing(["T1", "T9", other]), TablePickCache()
    tables, _ = pick(client, cache, snapshot=known)
    offered = json.loads(client.calls[0]["system"][1]["text"].removeprefix("TABLES "))
    assert [line[0] for line in offered[:2]] == ["T0", "T1"]
    assert hexed not in client.calls[0]["system"][1]["text"]
    # T1 is the second table; T9 and an id written out are no alias offered: left out.
    assert tables == [other]
    # Not cached: the answer named what was not offered. A clean pick is, by its ids.
    client = Choosing(["T1", "T0"])
    assert pick(client, cache, snapshot=known)[0] == [other, hexed]
    client.tables = ["T0"]
    assert pick(client, cache, snapshot=known)[0] == [other, hexed]
    assert len(client.calls) == 1
