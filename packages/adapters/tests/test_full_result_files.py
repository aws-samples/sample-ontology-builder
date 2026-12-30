"""Where the files of whole results are kept (adapters/persistence/full_result_files.py): beside
the question they are of, downloaded by an address of a few minutes, and erased with every version
of them. And the run that makes one, started in the worker."""

import io
import json
from datetime import UTC, datetime
from email.message import Message
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
from moto import mock_aws

from adapters.execution import question_starters
from adapters.persistence.full_result_files import S3FullResultFiles, attachment
from application.questions.full_result import folder
from application.questions.question_starters import full_result_event
from application.questions.question_store import (
    AnsweredScope,
    FullResult,
    Question,
    question_folder,
)

BUCKET = "artifacts"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        client = boto3.client("s3")
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-northeast-2"}
        )
        client.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
        yield client


def test_a_file_is_stored_and_addressed_as_a_download_for_a_while(s3):
    files = S3FullResultFiles(BUCKET)
    key = folder("p", "q", "full-1") + "rows.csv"
    files.put(key, io.BytesIO("\ufeff주문\n1".encode()))
    kept = s3.get_object(Bucket=BUCKET, Key=key)
    assert kept["Body"].read().decode() == "\ufeff주문\n1"
    assert kept["ContentType"] == "text/csv; charset=utf-8"

    address = urlsplit(files.address(key, "주문별 금액.csv", 300))
    # For the bucket's own region: another host's answer is a redirect the signature forbids.
    assert address.hostname == f"{BUCKET}.s3.ap-northeast-2.amazonaws.com"
    assert address.path == f"/{key}"
    asked = {k: v[0] for k, v in parse_qs(address.query).items()}
    assert asked["X-Amz-Expires"] == "300" and asked["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
    assert asked["response-content-disposition"] == attachment("주문별 금액.csv")
    assert asked["response-cache-control"] == "private, no-store"


@pytest.mark.parametrize(
    "filename",
    [
        "orders.csv",
        "주문별 금액은?.csv",
        'a "quoted", 50% one; two.csv',
        "two\r\nSet-Cookie: x=1\nlines.csv",
        "../../etc/passwd.csv",
        "back\\slash.csv",
    ],
)
def test_a_questions_words_name_the_file_and_nothing_else_of_the_header(filename):
    header = attachment(filename)
    assert header.isascii() and header.isprintable()
    read = Message()
    read["Content-Disposition"] = header
    # The name of RFC 6266 is the file's; the plain one beside it is harmless where that is unread.
    assert read.get_content_disposition() == "attachment"
    assert parse_qs("n=" + header.split("filename*=UTF-8''")[1])["n"] == [filename]
    plain = header.split('filename="')[1].split('"; ')[0]
    assert not set(plain) & set('"\\%/\r\n')


def test_a_run_replaced_or_a_question_deleted_leaves_no_version(s3):
    files = S3FullResultFiles(BUCKET)
    for run in ("full-1", "full-2"):
        for body in (b"first", b"second"):
            files.put(folder("p", "q", run) + "rows.csv", io.BytesIO(body))
    body = question_folder("p", "q") + "body.json"
    s3.put_object(Bucket=BUCKET, Key=body, Body=b"{}")

    def kept():
        found = s3.list_object_versions(Bucket=BUCKET, Prefix="projects/")
        return {v["Key"] for v in [*found.get("Versions", []), *found.get("DeleteMarkers", [])]}

    files.delete_prefix(folder("p", "q", "full-1"))
    assert kept() == {folder("p", "q", "full-2") + "rows.csv", body}
    # A new run erases what those before it left, and not the question's own bodies.
    files.delete_prefix(folder("p", "q"))
    assert kept() == {body}
    # They lie in the folder the question's deletion erases (conversation_deletion).
    assert folder("p", "q").startswith(question_folder("p", "q"))


def test_a_run_is_started_in_the_worker_without_waiting_and_told_which(monkeypatch):
    calls = []

    class Client:
        def invoke(self, **request):
            calls.append(request)

    monkeypatch.setattr(question_starters.boto3, "client", lambda name: Client())
    question = Question(
        id="q",
        project_id="p",
        conversation_id="c",
        question="Each order",
        asked_by="asker",
        asked_at=NOW,
        status="answered",
        full_result=FullResult(
            id="full-1", started_at=NOW, sql_sha256="0", within=AnsweredScope(), titles=["주문"]
        ),
    )
    question_starters.LambdaQuestionStarter("chat-questions").full_result(question)
    [call] = calls
    assert (call["FunctionName"], call["InvocationType"]) == ("chat-questions", "Event")
    told = {"action": "full_result", "project_id": "p", "question_id": "q", "run": "full-1"}
    # The same as one made in the process is told (InlineQuestionStarter).
    assert (
        json.loads(call["Payload"])
        == told
        == {"action": "full_result"} | full_result_event(question)
    )
