"""The S3 Vectors adapter's requests, as the service's model takes them (botocore's Stubber
checks each against it; moto has no QueryVectors), and its index as Knoria-Data makes it."""

import re
from pathlib import Path

import boto3
import pytest
from botocore.stub import ANY, Stubber

from adapters.persistence import document_vectors
from adapters.persistence.document_vectors import VectorDelete, VectorPut, VectorQuery
from application.documents.document_vectors import NON_FILTERABLE, StoredVector

ARN = "arn:aws:s3vectors:ap-northeast-2:123456789012:bucket/documents/index/documents-nova2-1024"
ROOT = Path(__file__).parents[3]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")


def stub(adapter):
    client = boto3.client("s3vectors", region_name="ap-northeast-2")
    adapter._s3vectors = client
    return Stubber(client)


def vector(n):
    return StoredVector(
        f"project#document#3#{n}",
        [0.5] * 4,
        {
            "project_id": "project",
            "document_id": "document",
            "analysis_version": 3,
            "segment": 0,
            "start": n,
            "end": n + 1,
            "source_sha256": "0" * 64,
        },
    )


def test_puts_go_in_batches_the_service_takes():
    put = VectorPut(ARN)
    with stub(put) as stubber:
        for size in (500, 500, 1):
            stubber.add_response("put_vectors", {}, {"indexArn": ARN, "vectors": [ANY] * size})
        put([vector(n) for n in range(1001)])
        stubber.assert_no_pending_responses()


def test_a_put_vector_is_float32_data_with_its_metadata():
    put = VectorPut(ARN)
    with stub(put) as stubber:
        v = vector(0)
        stubber.add_response(
            "put_vectors",
            {},
            {
                "indexArn": ARN,
                "vectors": [{"key": v.key, "data": {"float32": v.data}, "metadata": v.metadata}],
            },
        )
        put([v])


def test_deletes_go_in_batches_the_service_takes():
    delete = VectorDelete(ARN, interactive=True)
    keys = [f"project#document#3#{n}" for n in range(750)]
    with stub(delete) as stubber:
        stubber.add_response("delete_vectors", {}, {"indexArn": ARN, "keys": keys[:500]})
        stubber.add_response("delete_vectors", {}, {"indexArn": ARN, "keys": keys[500:]})
        delete(keys)
        stubber.assert_no_pending_responses()


def test_a_query_asks_for_the_distance_and_metadata_under_its_filter():
    query = VectorQuery(ARN)
    expression = {"$and": [{"project_id": "project"}, {"document_id": "document"}]}
    with stub(query) as stubber:
        stubber.add_response(
            "query_vectors",
            {
                "vectors": [
                    {"key": "project#document#3#0", "distance": 0.25, "metadata": {"segment": 0}}
                ],
                "distanceMetric": "cosine",
            },
            {
                "indexArn": ARN,
                "topK": 30,
                "queryVector": {"float32": [0.5] * 4},
                "filter": expression,
                "returnMetadata": True,
                "returnDistance": True,
            },
        )
        [hit] = query([0.5] * 4, expression, 30)
    assert (hit.key, hit.distance, hit.metadata) == ("project#document#3#0", 0.25, {"segment": 0})


def test_a_query_that_does_not_answer_within_seconds_fails_the_search_in_time():
    # Embedding and query at their worst leave the segment reads time in the API's 29 s.
    from adapters.models.document_embeddings import QUERY_CONFIG as EMBEDDING

    def worst(config):
        # total_max_attempts counts the first; botocore's max_attempts would not.
        attempts = config.retries["total_max_attempts"]
        return attempts * (config.connect_timeout + config.read_timeout)

    assert worst(document_vectors.QUERY_CONFIG) + worst(EMBEDDING) <= 26


@pytest.mark.parametrize("arn", ["", "arn:aws:s3:::bucket", ARN.replace("/index/", "/")])
def test_a_client_is_made_only_for_a_vector_index(arn):
    with pytest.raises(ValueError, match="vector index ARN"):
        VectorQuery(arn)


def test_the_non_filterable_keys_are_those_the_index_is_made_with():
    stack = (ROOT / "packages/infra/stacks/data-stack.ts").read_text()
    [declared] = re.findall(r"nonFilterableMetadataKeys: \[([^\]]*)\]", stack)
    assert tuple(re.findall(r"'([a-z0-9_]+)'", declared)) == NON_FILTERABLE
