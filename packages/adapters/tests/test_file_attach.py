"""An operator's collection composed into one upload object (S3Composer): every piece's
bytes in order, each ending a line; large ones copied by S3 in parts of 5 MiB at least,
gzip ones decompressed; a collection over its bound, or a piece changed, leaves nothing."""

import gzip
import json

import boto3
import pytest
from moto import mock_aws

from adapters.warehouse.file_attach import MIN_PART, S3Composer
from application.projects.csv_import import InMemoryUploadRepository
from application.projects.file_attach import (
    OPERATOR_LIMITS,
    AttachRequest,
    ComposeFailed,
    SourcePiece,
    attach,
)
from core.sources.json_files import JSON_LIMITS, JsonLimits

COPIES, LAKE = "copies", "lake"


@pytest.fixture
def s3(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        client = boto3.client("s3")
        for bucket in (COPIES, LAKE):
            client.create_bucket(
                Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
            )
        yield client


def put(s3, key, body):
    s3.put_object(Bucket=COPIES, Key=key, Body=body)
    return SourcePiece(bucket=COPIES, key=key, size=len(body))


def lines(n, tag, width=0):
    pad = "x" * width
    return b"".join(json.dumps({"id": f"{tag}{i}", "pad": pad}).encode() + b"\n" for i in range(n))


def composed(s3, key="out.jsonl"):
    return s3.get_object(Bucket=LAKE, Key=key)["Body"].read()


def leftovers(s3):
    return s3.list_multipart_uploads(Bucket=LAKE).get("Uploads", [])


def test_small_pieces_are_joined_each_ending_a_line_and_a_bom_dropped(s3):
    first = put(s3, "a.jsonl", b'\xef\xbb\xbf{"id": 1}\n{"id": 2}')  # no final newline
    second = put(s3, "b.json", b'{"id": 3}\n')
    size = S3Composer(LAKE, client=s3).compose([first, second], "out.jsonl", 10**6)
    assert composed(s3) == b'{"id": 1}\n{"id": 2}\n{"id": 3}\n'
    assert size == len(composed(s3))


def test_a_large_piece_is_copied_by_s3_between_small_ones_in_order(s3):
    small = 3 * MIN_PART
    head = put(s3, "head.jsonl", lines(10, "h"))
    big = lines(4000, "b", width=4000)[:-1]  # about 16 MiB, no final newline
    assert len(big) > small
    large = put(s3, "big.json", big)
    tail = put(s3, "tail.jsonl", lines(3, "t"))
    copied = []
    real = s3.upload_part_copy

    def counted(**kwargs):
        copied.append(kwargs["CopySourceRange"])
        return real(**kwargs)

    s3.upload_part_copy = counted
    S3Composer(LAKE, small=small, client=s3).compose([head, large, tail], "out.jsonl", 10**9)
    assert composed(s3) == lines(10, "h") + big + b"\n" + lines(3, "t")
    assert copied  # the large piece's middle went by S3, not through memory
    for spec in copied:
        start, end = map(int, spec.removeprefix("bytes=").split("-"))
        assert end - start + 1 >= MIN_PART
    assert not leftovers(s3)


def test_a_gzip_piece_is_decompressed_every_member_and_joined_to_plain_ones(s3):
    members = gzip.compress(lines(2, "g")) + gzip.compress(lines(2, "m"))
    zipped = put(s3, "old.jsonl.gz", members)
    plain = put(s3, "new.jsonl", lines(2, "p"))
    S3Composer(LAKE, client=s3).compose([zipped, plain], "out.jsonl", 10**6)
    assert composed(s3) == lines(2, "g") + lines(2, "m") + lines(2, "p")


def test_over_the_bound_nothing_is_left_even_when_found_while_decompressing(s3):
    zipped = put(s3, "z.jsonl.gz", gzip.compress(lines(500, "z")))
    with pytest.raises(ComposeFailed, match="over 1000 bytes"):
        S3Composer(LAKE, client=s3).compose([zipped], "out.jsonl", 1000)
    assert "Contents" not in s3.list_objects_v2(Bucket=LAKE)
    assert not leftovers(s3)


@pytest.mark.parametrize("body", [b'[{"id": 1}]', b' \n [{"id": 1}]'])
def test_a_json_array_is_not_joined_to_another_file(s3, body):
    array = put(s3, "array.json", body)
    other = put(s3, "other.jsonl", b'{"id": 2}\n')
    with pytest.raises(ComposeFailed, match="array"):
        S3Composer(LAKE, client=s3).compose([array, other], "out.jsonl", 10**6)
    # Alone, an array is one file as uploaded: prepared as such.
    S3Composer(LAKE, client=s3).compose([array], "alone.json", 10**6)
    assert composed(s3, "alone.json") == body + b"\n"


def test_a_piece_whose_size_changed_since_the_plan_is_refused(s3):
    piece = put(s3, "a.jsonl", b'{"id": 1}\n')
    with pytest.raises(ComposeFailed, match="not 99"):
        S3Composer(LAKE, client=s3).compose(
            [piece.model_copy(update={"size": 99})], "out.jsonl", 10**6
        )
    assert not leftovers(s3)


def test_attach_records_an_upload_with_the_operator_bound_and_refuses_before_copying(s3):
    uploads = InMemoryUploadRepository()
    piece = put(s3, "a.jsonl", b'{"id": 1}\n')
    request = AttachRequest(name="things_eu.jsonl", pieces=[piece])
    upload = attach(
        uploads, S3Composer(LAKE, client=s3), "project-1", request, "owner", OPERATOR_LIMITS
    )
    assert uploads.get("project-1", upload.id) == upload
    assert upload.key == f"uploads/project-1/{upload.id}/things_eu.jsonl"
    assert (upload.size, upload.json_input_bytes) == (10, OPERATOR_LIMITS.bytes)
    assert composed(s3, upload.key) == b'{"id": 1}\n'

    class Never:
        def compose(self, pieces, key, limit):
            raise AssertionError("composed")

    with pytest.raises(ComposeFailed, match="over the 5 limit"):
        attach(uploads, Never(), "project-1", request, "owner", JsonLimits(bytes=5))


def test_the_operator_bound_raises_the_input_alone():
    assert OPERATOR_LIMITS.bytes == 3 * 1024**3 // 2
    assert JSON_LIMITS.bytes == 1024**3  # a browser's file
    kept = {k: v for k, v in vars(OPERATOR_LIMITS).items() if k != "bytes"}
    assert kept == {k: v for k, v in vars(JSON_LIMITS).items() if k != "bytes"}


@pytest.mark.parametrize("name", ["../x.jsonl", "a/b.jsonl", "x.json", "_x.jsonl", "x.jsonl.gz"])
def test_an_upload_name_is_a_plain_table_stem(name):
    with pytest.raises(ValueError):
        AttachRequest(name=name, pieces=[SourcePiece(bucket=COPIES, key="k", size=1)])
