import io
import json

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from adapters.models.document_embeddings import DIMENSIONS, MODEL, DocumentEmbeddings


def body(text, purpose):
    return json.dumps(
        {
            "schemaVersion": "nova-multimodal-embed-v1",
            "taskType": "SINGLE_EMBEDDING",
            "singleEmbeddingParams": {
                "embeddingPurpose": purpose,
                "embeddingDimension": DIMENSIONS,
                "text": {"truncationMode": "NONE", "value": text},
            },
        }
    )


def response(vector, **extra):
    encoded = json.dumps({"embeddings": [{"embedding": vector, **extra}]}).encode()
    return {
        "body": StreamingBody(io.BytesIO(encoded), len(encoded)),
        "contentType": "application/json",
    }


def client():
    return boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def test_embedding_requests_are_bounded_and_query_vectors_are_reused():
    service = DocumentEmbeddings()
    service.client = client()
    with Stubber(service.client) as stub:
        for purpose in ("GENERIC_INDEX", "TEXT_RETRIEVAL"):
            stub.add_response(
                "invoke_model",
                response([0.1] * DIMENSIONS),
                {
                    "modelId": MODEL,
                    "contentType": "application/json",
                    "accept": "application/json",
                    "body": body("문서", purpose),
                },
            )
        assert len(service("문서", "GENERIC_INDEX")) == DIMENSIONS
        first = service("문서", "TEXT_RETRIEVAL")
        second = service("문서", "TEXT_RETRIEVAL")
        assert first == second and first is not second
        stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    "vector,extra",
    [
        ([0.1], {}),
        ([float("nan")] * DIMENSIONS, {}),
        ([0.1] * DIMENSIONS, {"truncatedCharLength": 5}),
    ],
)
def test_incomplete_or_invalid_embeddings_are_refused(vector, extra):
    service = DocumentEmbeddings()
    service.client = client()
    with Stubber(service.client) as stub:
        stub.add_response("invoke_model", response(vector, **extra))
        with pytest.raises(ValueError):
            service("문서", "GENERIC_INDEX")


def test_oversized_or_empty_inputs_are_refused_before_a_client_is_created():
    service = DocumentEmbeddings()
    with pytest.raises(ValueError):
        service("x" * 8193, "GENERIC_INDEX")
    with pytest.raises(ValueError):
        service(" ", "TEXT_RETRIEVAL")
    assert "client" not in service.__dict__
