"""The S3 Vectors search index: the filter as the service reads it (and its 100 constraints),
an index per project made on its first write, the text fields with their analyzers' copies,
and three orders asked at once, each as the other indexes return it."""

from typing import Any

import pytest
from botocore.exceptions import ClientError

from adapters.persistence import s3vectors_search as s3v
from adapters.persistence.search_index import DIMENSION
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
    holds,
)

VECTOR = [1.0] + [0.0] * (DIMENSION - 1)


def missing(operation: str) -> ClientError:
    return ClientError({"Error": {"Code": "NotFoundException", "Message": "no"}}, operation)


class Service:
    """The service's stand-in: indexes made, vectors held, filters applied as the service
    does (an array value passes $eq/$in when any element does), its limits refused."""

    def __init__(self) -> None:
        self.indexes: dict[str, dict[str, Any]] = {}
        self.vectors: dict[str, dict[str, dict[str, Any]]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_index(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("get_index", kw))
        if kw["indexName"] not in self.indexes:
            raise missing("GetIndex")
        return {"index": self.indexes[kw["indexName"]]}

    def create_index(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("create_index", kw))
        config = kw["metadataConfiguration"]
        assert len(config["textSearchConfigurations"]) <= 10
        assert len(config["nonFilterableMetadataKeys"]) <= 10
        self.indexes[kw["indexName"]] = kw
        self.vectors[kw["indexName"]] = {}
        return {}

    def put_vectors(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("put_vectors", kw))
        assert len(kw["vectors"]) <= 500
        if kw["indexName"] not in self.indexes:
            raise missing("PutVectors")
        for v in kw["vectors"]:
            self.vectors[kw["indexName"]][v["key"]] = v
        return {}

    def delete_vectors(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("delete_vectors", kw))
        if kw["indexName"] not in self.indexes:
            raise missing("DeleteVectors")
        for key in kw["keys"]:
            self.vectors[kw["indexName"]].pop(key, None)
        return {}

    def get_vectors(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("get_vectors", kw))
        assert len(kw["keys"]) <= 100
        if kw["indexName"] not in self.indexes:
            raise missing("GetVectors")
        held = self.vectors[kw["indexName"]]
        return {
            "vectors": [
                {"key": k, "metadata": held[k]["metadata"]} for k in kw["keys"] if k in held
            ]
        }

    def query_vectors(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(("query_vectors", kw))
        assert s3v.constraints(kw.get("filter", {})) <= 100
        assert kw["topK"] <= 10_000
        if kw["indexName"] not in self.indexes:
            raise missing("QueryVectors")
        found = [
            v
            for v in self.vectors[kw["indexName"]].values()
            if passes(kw.get("filter"), v["metadata"])
        ]
        if "queryTexts" in kw:

            def score(v):
                return sum(
                    str(v["metadata"].get(t["metadataKey"], "")).count(t["text"].split()[0])
                    for t in kw["queryTexts"]
                )

            ranked = sorted((v for v in found if score(v)), key=lambda v: -score(v))
            out = [
                {
                    "key": v["key"],
                    "metadata": v["metadata"],
                    "scores": {"bm25Scores": [{"score": float(score(v))}]},
                }
                for v in ranked
            ]
        else:
            out = [{"key": v["key"], "metadata": v["metadata"], "distance": 0.25} for v in found]
        start = int(kw.get("nextToken") or 0)
        page = out[start : start + min(100, kw["topK"])]
        token = str(start + 100) if start + 100 < min(len(out), kw["topK"]) else None
        return {"vectors": page, **({"nextToken": token} if token else {})}


def passes(expression: Any, fields: dict[str, Any]) -> bool:
    if not expression:
        return True
    for key, value in expression.items():
        if key == "$and":
            return all(passes(p, fields) for p in value)
        if key == "$or":
            return any(passes(p, fields) for p in value)
        held = fields.get(key)
        values = held if isinstance(held, list) else ([] if held is None else [held])
        (op, arg), = value.items()  # fmt: skip
        if op == "$exists":
            return (key in fields) == arg
        if op == "$eq":
            return arg in values
        if op == "$ne":
            return arg not in values
        if op == "$in":
            return any(v in arg for v in values)
        if op == "$nin":
            return not any(v in arg for v in values)
    raise AssertionError(expression)


@pytest.fixture
def service(monkeypatch):
    held = Service()
    monkeypatch.setattr(s3v.boto3, "client", lambda *a, **k: held)
    return held


def record(key: str, **fields: Any) -> SearchRecord:
    return SearchRecord(key, {"project_id": key.split("#")[0], **fields}, VECTOR)


def test_the_filter_reads_as_the_service_does_and_a_not_passes_a_record_without_the_field():
    expression = All((
        Eq("project_id", "p"),
        Not(In("required_tables", ("a", "b"))),
        Not(AnyOf((Eq("segment", 1), Eq("kind", "card")))),
    ))  # fmt: skip
    said = s3v.translated(expression)
    for fields in (
        {"project_id": "p"},
        {"project_id": "p", "required_tables": ["c"], "segment": 2},
        {"project_id": "p", "required_tables": ["a", "c"]},
        {"project_id": "p", "segment": 1},
        {"project_id": "q"},
    ):
        assert passes(said, fields) == holds(expression, fields), fields
    # Each value one constraint, each Not's missing-field check one more.
    assert s3v.constraints(said) == 1 + (1 + 2) + 2 * 2


def test_an_index_is_made_for_each_project_the_first_time_it_is_written(service):
    put = s3v.S3VectorsPut("bucket")
    put(
        DOCUMENTS,
        [record("p1#d#1#0", text="원문", context="문맥"), record("p2#d#1#0", text="x", context="")],
    )
    put(DOCUMENTS, [record("p1#d#1#1", text="둘째", context="")])
    made = [kw["indexName"] for op, kw in service.calls if op == "create_index"]
    assert made == ["documents-v1-p1", "documents-v1-p2"]
    kept = service.vectors["documents-v1-p1"]["p1#d#1#0"]["metadata"]
    # The text and its Japanese copy, each searched by its analyzer.
    assert kept["text"] == kept["text__ja"] == "원문"
    config = service.indexes["documents-v1-p1"]["metadataConfiguration"]
    assert {"metadataKey": "text", "language": "ko"} in config["textSearchConfigurations"]
    with pytest.raises(ValueError, match="its project"):
        put(DOCUMENTS, [SearchRecord("p1#d#1#2", {"project_id": "p2"}, VECTOR)])


def test_words_meaning_and_hits_come_back_as_the_other_indexes_give_them(service):
    s3v.S3VectorsPut("bucket")(
        KNOWLEDGE,
        [
            record("p#metric#a#1", kind="metric", item_id="a", labels="재방문율 / Return rate",
                   text="재방문율 정의", aliases=["재방문율"], required_tables=[]),
            record("p#metric#b#1", kind="metric", item_id="b", labels="매출", text="매출 정의",
                   aliases=["매출"], required_tables=["t2"]),
        ],
    )  # fmt: skip
    query = s3v.S3VectorsQuery("bucket")
    found = query(
        KNOWLEDGE,
        SearchQuery(
            filter=All((Eq("project_id", "p"), Not(In("required_tables", ("t2",))))),
            text="재방문율",
            text_fields=("labels", "text"),
            vector=VECTOR,
            size=10,
        ),
    )
    assert [h.key for h in found.words] == ["p#metric#a#1"]
    assert [h.key for h in found.meaning] == ["p#metric#a#1"]
    # Meaning as LanceDB scores it (1 - the cosine distance); the copies not returned.
    assert found.meaning[0].score == 0.75
    assert "labels__std" not in found.words[0].fields and found.words[0].fields["kind"] == "metric"
    asked = [kw for op, kw in service.calls if op == "query_vectors" and "queryTexts" in kw]
    keys = [t["metadataKey"] for t in asked[0]["queryTexts"]]
    # Korean, standard and English copies; the Japanese one only for a Japanese question.
    assert keys == ["labels", "labels__std", "labels__en", "text", "text__std", "text__en"]
    query(
        KNOWLEDGE,
        SearchQuery(filter=Eq("project_id", "p"), text="再訪問率", text_fields=("labels",)),
    )
    asked = [kw for op, kw in service.calls if op == "query_vectors" and "queryTexts" in kw]
    assert "labels__ja" in [t["metadataKey"] for t in asked[-1]["queryTexts"]]


def test_a_project_not_written_yet_has_no_hits_and_nothing_to_delete(service):
    query = s3v.S3VectorsQuery("bucket")
    found = query(DOCUMENTS, SearchQuery(filter=Eq("project_id", "new"), vector=VECTOR))
    assert (found.words, found.meaning) == ([], [])
    s3v.S3VectorsDelete("bucket")(DOCUMENTS, ["new#d#1#0"])
    assert not s3v.S3VectorsVisible("bucket")(DOCUMENTS, ["new#d#1#0"], Eq("project_id", "new"))


def test_a_page_of_hits_past_the_services_hundred_is_read_on(service):
    s3v.S3VectorsPut("bucket")(
        DOCUMENTS, [record(f"p#d#1#{n}", text="x", context="") for n in range(150)]
    )
    found = s3v.S3VectorsQuery("bucket")(
        DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), vector=VECTOR, size=130)
    )
    assert len(found.meaning) == 130 and len({h.key for h in found.meaning}) == 130


def test_a_filter_past_the_services_constraints_is_refused_before_it_is_sent(service):
    too_many = In("document_version", tuple(f"d{n}#1" for n in range(101)))
    with pytest.raises(s3v.FilterTooLarge):
        s3v.S3VectorsQuery("bucket")(
            DOCUMENTS, SearchQuery(filter=All((Eq("project_id", "p"), too_many)), vector=VECTOR)
        )
    assert not [op for op, _ in service.calls if op == "query_vectors"]


def test_visible_is_every_key_held_with_fields_the_filter_passes(service):
    s3v.S3VectorsPut("bucket")(DOCUMENTS, [record("p#d#1#0", text="x", context="", current=False)])
    visible = s3v.S3VectorsVisible("bucket")
    assert visible(DOCUMENTS, ["p#d#1#0"], Eq("project_id", "p"))
    assert not visible(DOCUMENTS, ["p#d#1#0"], All((Eq("project_id", "p"), Eq("current", True))))
    assert not visible(DOCUMENTS, ["p#d#1#0", "p#d#1#1"], Eq("project_id", "p"))


def test_a_search_is_held_to_one_project_and_an_index_name_is_the_services():
    with pytest.raises(ValueError, match="one project"):
        s3v.project_of(In("project_id", ("a", "b")))
    assert s3v.index_name(KNOWLEDGE, "project-e56c29eaac31") == "knowledge-v1-project-e56c29eaac31"
    with pytest.raises(ValueError):
        s3v.index_name(DOCUMENTS, "Bad_Project")
    assert s3v.japanese("再訪問率は") and s3v.japanese("ひらがな")
    assert not s3v.japanese("재방문율") and not s3v.japanese("Return rate")


@pytest.mark.parametrize("count,duplicate", [(10, False), (11, False), (2, True)])
def test_expanded_metadata_keys_checked_before_index_creation_and_query(
    monkeypatch, count, duplicate
):
    keys = ["same" if duplicate else f"field{i}" for i in range(count)]
    monkeypatch.setitem(s3v.TEXTS, KNOWLEDGE, {"labels": [(key, None) for key in keys]})
    monkeypatch.setitem(s3v.EXACT, KNOWLEDGE, ())
    query = SearchQuery(filter=Eq("project_id", "test"), text="example", text_fields=("labels",))
    if count == 10:
        assert s3v.configuration(KNOWLEDGE)["nonFilterableMetadataKeys"] == keys
        assert [item["metadataKey"] for item in s3v.S3VectorsQuery._texts(KNOWLEDGE, query)] == keys
    else:
        with pytest.raises(ValueError, match="distinct metadata keys"):
            s3v.configuration(KNOWLEDGE)
        with pytest.raises(ValueError, match="distinct metadata keys"):
            s3v.S3VectorsQuery._texts(KNOWLEDGE, query)


@pytest.mark.parametrize("fields", [("aliases", "aliases"), tuple(f"key{i}" for i in range(11))])
def test_exact_query_validates_all_metadata_keys_before_search(service, fields):
    query = SearchQuery(filter=Eq("project_id", "p"), exact=("term",), exact_fields=fields)
    with pytest.raises(ValueError, match="distinct metadata keys"):
        s3v.S3VectorsQuery("bucket")(KNOWLEDGE, query)
    assert service.calls == []
