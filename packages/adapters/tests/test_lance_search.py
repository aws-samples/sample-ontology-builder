"""The LanceDB adapter against a recorded Lambda client: what it sends the search service
(the filter as its structure, records in batches), and how a refusal differs from the
service failing (never "no hits"). The service's own behaviour is tested in Rust
(packages/search_service/tests/store.rs)."""

import io
import json

import pytest

from adapters.persistence import lance_search as module
from adapters.persistence.search_backends import backend, search_index
from adapters.persistence.search_index import SearchUnavailable
from application.search.search_index import (
    DOCUMENTS,
    KNOWLEDGE,
    All,
    AnyOf,
    Eq,
    In,
    Not,
    SearchQuery,
    SearchRecord,
)
from application.settings import Settings


class Client:
    def __init__(self, answers):
        self.answers = list(answers)
        self.sent = []

    def invoke(self, FunctionName, Payload):
        self.sent.append((FunctionName, json.loads(Payload)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        body, error = answer if isinstance(answer, tuple) else (answer, None)
        response = {"Payload": io.BytesIO(json.dumps(body).encode())}
        if error:
            response["FunctionError"] = error
        return response


def wired(cls, answers, **kwargs):
    made = cls("knoria-search", **kwargs)
    made.service.client = Client(answers)
    return made


def test_the_filter_is_sent_as_its_structure_never_as_sql():
    expression = All(
        (
            Eq("project_id", "p"),
            Not(In("required_tables", ("hr.salaries",))),
            AnyOf((Eq("kind", "metric"), Eq("kind", "term"))),
        )
    )
    assert module.wire(expression) == {
        "op": "all",
        "parts": [
            {"op": "eq", "field": "project_id", "value": "p"},
            {
                "op": "not",
                "part": {"op": "in", "field": "required_tables", "values": ["hr.salaries"]},
            },
            {
                "op": "any",
                "parts": [
                    {"op": "eq", "field": "kind", "value": "metric"},
                    {"op": "eq", "field": "kind", "value": "term"},
                ],
            },
        ],
    }


def test_records_go_in_batches_with_their_vectors():
    records = [
        SearchRecord(f"p#k{i}", {"project_id": "p", "text": "본문"}, [0.5] * 1024)
        for i in range(module.BATCH + 3)
    ]
    put = wired(module.LancePut, [{"written": module.BATCH}, {"written": 3}])
    put(DOCUMENTS, records)
    (_, first), (_, second) = put.service.client.sent
    assert first["call"] == "put" and first["index"] == DOCUMENTS
    assert len(first["records"]) == module.BATCH and len(second["records"]) == 3
    assert len(first["records"][0]["vector"]) == 1024


def test_one_search_is_three_orders_and_hits_carry_their_fields():
    hit = {"key": "p#metric#a", "score": 0.9, "fields": {"item_id": "m"}}
    query = wired(module.LanceQueryCall, [{"words": [hit], "meaning": [hit], "exact": []}])
    found = query(
        KNOWLEDGE,
        SearchQuery(
            filter=Eq("project_id", "p"),
            text="청솔지표",
            text_fields=("labels", "text"),
            exact=("청솔지표",),
            exact_fields=("aliases",),
            vector=[0.1] * 1024,
            size=5,
        ),
    )
    assert [h.key for h in found.words] == ["p#metric#a"] and found.meaning[0].score == 0.9
    ((_, sent),) = query.service.client.sent
    assert sent["query"]["filter"] == {"op": "eq", "field": "project_id", "value": "p"}
    assert sent["query"]["exact_fields"] == ["aliases"] and sent["query"]["size"] == 5


def test_a_refusal_is_an_error_and_a_failing_service_is_never_no_hits():
    refused = wired(module.LanceQueryCall, [{"error": "no field x", "refused": True}])
    with pytest.raises(RuntimeError, match="refused"):
        refused(
            DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x", text_fields=("text",))
        )
    failing = wired(module.LanceQueryCall, [({"errorMessage": "commit conflict"}, "Unhandled")])
    with pytest.raises(SearchUnavailable):
        failing(
            DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x", text_fields=("text",))
        )
    visible = wired(module.LanceVisible, [{"visible": False}, {"visible": True}])
    assert not visible(DOCUMENTS, ["p#a"], Eq("project_id", "p"))
    assert visible(DOCUMENTS, ["p#a"], Eq("project_id", "p"))
    assert visible(DOCUMENTS, [], Eq("project_id", "p"))  # nothing to find: asked nothing


def settings(**fields):
    # Only what the backend choice reads (no environment, no other setting checked).
    return Settings.model_construct(
        **{"search_backend": "", "search_function_name": "", "search_endpoint": "", **fields}
    )


def test_the_install_s_backend_decides_the_adapter(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    lance = settings(search_backend="lancedb", search_function_name="knoria-search")
    made = search_index(lance, search=True, delete=True)
    assert backend(lance) == "lancedb"
    assert isinstance(made.search, module.LanceQueryCall)
    assert isinstance(made.delete, module.LanceDelete)
    with pytest.raises(PermissionError):
        made.put(DOCUMENTS, [])  # not handed: refused, as on OpenSearch
    legacy = settings(search_endpoint="https://abc123example.aoss.ap-northeast-2.on.aws")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    assert backend(legacy) == "opensearch"
    assert backend(settings()) == "" and search_index(settings(), search=True) is None
    assert backend(settings(search_backend="lancedb")) == ""  # no function named


def test_retokenizing_asks_the_service_for_one_project_s_index():
    retokenize = wired(module.LanceRetokenize, [{"retokenized": 12}])
    assert retokenize(KNOWLEDGE, "p") == 12
    ((_, sent),) = retokenize.service.client.sent
    assert sent == {"call": "retokenize", "index": KNOWLEDGE, "project": "p"}
