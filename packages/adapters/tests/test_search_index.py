"""The search collection's adapter, against a recorded HTTP session: what it sends (signed
for aoss, the payload's hash beside it), how the filter is said, and how an absent index
differs from a failing service."""

import json

import pytest

from adapters.persistence import search_index as module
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

ENDPOINT = "https://abc123example.ap-northeast-2.aoss.amazonaws.com"


class Response:
    def __init__(self, status, body=None):
        self.status_code = status
        self.content = json.dumps(body).encode() if body is not None else b""


class Session:
    def __init__(self, answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, request):
        self.sent.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setattr(module.time, "sleep", lambda _: None)


def wired(cls, answers, **kwargs):
    made = cls(ENDPOINT, **kwargs)
    made.collection.http = Session(answers)
    return made


def body(request):
    return request.body.decode() if isinstance(request.body, bytes) else request.body


def test_the_filter_is_said_as_bool_clauses_and_not_is_must_not():
    expression = All(
        (
            Eq("project_id", "p"),
            In("document_version", ("a#1", "b#2")),
            Not(In("required_tables", ("hidden",))),
            AnyOf((Eq("kind", "metric"), Eq("kind", "term"))),
        )
    )
    assert module.translate(expression) == {
        "bool": {
            "filter": [
                {"term": {"project_id": "p"}},
                {"terms": {"document_version": ["a#1", "b#2"]}},
                {"bool": {"must_not": [{"terms": {"required_tables": ["hidden"]}}]}},
                {
                    "bool": {
                        "should": [{"term": {"kind": "metric"}}, {"term": {"kind": "term"}}],
                        "minimum_should_match": 1,
                    }
                },
            ]
        }
    }


def test_writes_are_signed_bulk_lines_with_their_own_ids_and_create_the_index_once():
    put = wired(
        module.SearchPut, [Response(404), Response(200, {}), Response(200, {"errors": False})]
    )
    put(DOCUMENTS, [SearchRecord("p#d#1#0", {"project_id": "p", "text": "본문"}, [0.5] * 1024)])
    head, create, bulk = put.collection.http.sent
    assert (head.method, head.url) == ("HEAD", f"{ENDPOINT}/{DOCUMENTS}")
    mapping = json.loads(body(create))["mappings"]["properties"]
    assert mapping["embedding"]["dimension"] == 1024
    assert mapping["text"]["fields"]["ko"]["analyzer"] == "nori"
    lines = [json.loads(line) for line in body(bulk).strip().split("\n")]
    assert lines[0] == {"index": {"_index": DOCUMENTS, "_id": "p#d#1#0"}}
    assert lines[1]["text"] == "본문" and len(lines[1]["embedding"]) == 1024
    for request in (head, create, bulk):
        assert "aoss" in request.headers["Authorization"]
        assert request.headers["x-amz-content-sha256"]
    # The index is known made: the next write goes straight to _bulk.
    put.collection.http.answers.append(Response(200, {"errors": False}))
    put(DOCUMENTS, [SearchRecord("p#d#1#1", {"project_id": "p"}, None)])
    assert put.collection.http.sent[-1].url.endswith("/_bulk")


def test_a_bulk_error_on_any_record_fails_the_write():
    put = wired(
        module.SearchPut,
        [
            Response(200),
            Response(
                200,
                {
                    "errors": True,
                    "items": [{"index": {"status": 400, "error": {"type": "mapper"}}}],
                },
            ),
        ],
    )
    with pytest.raises(RuntimeError, match="not written"):
        put(DOCUMENTS, [SearchRecord("k", {"project_id": "p"})])


def test_one_search_is_three_requests_under_the_same_filter_and_vectors_never_return():
    hit = {"_id": "k", "_score": 2.0, "_source": {"project_id": "p"}}
    query = wired(
        module.SearchQueryCall,
        [Response(200, {"hits": {"hits": [hit]}}) for _ in range(3)],
    )
    scope = Eq("project_id", "p")
    found = query(
        KNOWLEDGE,
        SearchQuery(
            filter=scope,
            text="청솔지표",
            text_fields=("labels", "text"),
            exact=("청솔지표",),
            exact_fields=("aliases",),
            vector=[0.1] * 1024,
            size=5,
        ),
    )
    assert [h.key for h in found.words] == ["k"] and found.meaning and found.exact
    bodies = [json.loads(body(r)) for r in query.collection.http.sent]
    assert all(b["_source"] == {"excludes": ["embedding"]} for b in bodies)
    words = next(b for b in bodies if "bool" in b["query"] and "must" in b["query"]["bool"])
    assert words["query"]["bool"]["filter"] == [{"term": {"project_id": "p"}}]
    assert "labels.ko" in words["query"]["bool"]["must"][0]["multi_match"]["fields"]
    near = next(b for b in bodies if "knn" in b["query"])
    assert near["query"]["knn"]["embedding"]["filter"] == {"term": {"project_id": "p"}}


def test_an_index_never_written_has_no_hits_but_a_failing_service_is_never_no_hits():
    query = wired(module.SearchQueryCall, [Response(404, {"error": "no such index"})])
    found = query(
        DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x", text_fields=("text",))
    )
    assert found.words == []
    failing = wired(module.SearchQueryCall, [Response(503), Response(503), Response(503)])
    with pytest.raises(module.SearchUnavailable):
        failing(
            DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x", text_fields=("text",))
        )
    refused = wired(module.SearchQueryCall, [Response(400, {"error": "bad"})])
    with pytest.raises(RuntimeError, match="refused"):
        refused(
            DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x", text_fields=("text",))
        )


def test_visibility_is_a_search_for_the_keys_under_the_filter():
    seen = wired(
        module.SearchVisible,
        [
            Response(200, {"hits": {"hits": [{"_id": "a"}]}}),
            Response(200, {"hits": {"hits": [{"_id": "a"}, {"_id": "b"}]}}),
        ],
    )
    assert not seen(DOCUMENTS, ["a", "b"], Eq("project_id", "p"))
    assert seen(DOCUMENTS, ["a", "b"], Eq("project_id", "p"))
    sent = json.loads(body(seen.collection.http.sent[0]))
    assert {"ids": {"values": ["a", "b"]}} in sent["query"]["bool"]["filter"]


def test_deleting_a_missing_key_or_from_an_unwritten_index_is_free():
    delete = wired(
        module.SearchDelete,
        [Response(200, {"items": [{"delete": {"status": 404}}]}), Response(404)],
    )
    delete(DOCUMENTS, ["gone"])
    delete(DOCUMENTS, ["never"])


def test_only_a_collection_endpoint_is_accepted():
    for wrong in (
        "http://abc.ap-northeast-2.aoss.amazonaws.com",
        "https://example.com",
        f"{ENDPOINT}/x",
    ):
        with pytest.raises(ValueError):
            module.SearchQueryCall(wrong)
    assert module.SearchQueryCall(ENDPOINT).collection.region == "ap-northeast-2"
    # A NextGen collection's endpoint, as CloudFormation gives it (measured 2026-11-17).
    nextgen = module.SearchQueryCall("https://tcj8example.aoss.ap-northeast-2.on.aws")
    assert nextgen.collection.region == "ap-northeast-2"
    assert nextgen.collection.origin == "https://tcj8example.aoss.ap-northeast-2.on.aws"
    for wrong in ("https://x.aoss.on.aws", "https://aoss.ap-northeast-2.on.aws"):
        with pytest.raises(ValueError):
            module.SearchQueryCall(wrong)
