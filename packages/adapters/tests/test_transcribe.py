"""Amazon Transcribe as the document pipeline's speech to text (adapters.models.transcribe)."""

import pytest
from botocore.exceptions import ClientError

from adapters.models.transcribe import AwsTranscriber


def refused(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


class Service:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.answer: dict | Exception = refused("BadRequestException")

    def get_transcription_job(self, **kw):
        self.calls.append(("get", kw))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def start_transcription_job(self, **kw):
        self.calls.append(("start", kw))
        if any(name == "start" for name, _ in self.calls[:-1]):
            raise refused("ConflictException")

    def delete_transcription_job(self, **kw):
        self.calls.append(("delete", kw))
        raise refused("BadRequestException")


class Bucket:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def copy_object(self, **kw):
        self.calls.append(("copy", kw))

    def delete_object(self, **kw):
        self.calls.append(("delete", kw))


def test_the_version_analyzed_is_copied_and_transcribed_into_the_bucket():
    service, bucket = Service(), Bucket()
    transcriber = AwsTranscriber("docs", client=service, s3=bucket)
    assert transcriber.status("knoria-d1-ab").state == "absent"
    for _ in range(2):  # asked again (a retried ask): the job begun is the one
        transcriber.start(
            "knoria-d1-ab",
            original="projects/p/documents/d1/original/회의.m4a",
            version="v7",
            media="projects/p/documents/d1/transcripts/ab.m4a",
            media_format="mp4",
            output="projects/p/documents/d1/transcripts/ab.json",
            languages=("ko-KR", "en-US"),
        )
    copy = bucket.calls[0][1]
    assert copy["CopySource"] == {
        "Bucket": "docs",
        "Key": "projects/p/documents/d1/original/회의.m4a",
        "VersionId": "v7",
    }
    started = next(kw for name, kw in service.calls if name == "start")
    assert started["Media"] == {
        "MediaFileUri": "s3://docs/projects/p/documents/d1/transcripts/ab.m4a"
    }
    assert started["OutputBucketName"] == "docs"
    assert started["OutputKey"] == "projects/p/documents/d1/transcripts/ab.json"
    assert started["IdentifyLanguage"] is True and started["LanguageOptions"] == ["ko-KR", "en-US"]
    assert started["Settings"]["ShowSpeakerLabels"] is True

    one = AwsTranscriber("docs", client=Service(), s3=Bucket())
    one.start(
        "j",
        original="o",
        version=None,
        media="m",
        media_format="mp3",
        output="t",
        languages=("ja-JP",),
    )
    started = next(kw for name, kw in one._client.calls if name == "start")
    assert started["LanguageCode"] == "ja-JP" and "IdentifyLanguage" not in started
    assert "VersionId" not in one._s3.calls[0][1]["CopySource"]


def test_its_states_and_what_is_forgotten():
    service, bucket = Service(), Bucket()
    transcriber = AwsTranscriber("docs", client=service, s3=bucket)
    service.answer = {"TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}}
    assert transcriber.status("j").state == "running"
    service.answer = {"TranscriptionJob": {"TranscriptionJobStatus": "COMPLETED"}}
    assert transcriber.status("j").state == "done"
    service.answer = {
        "TranscriptionJob": {"TranscriptionJobStatus": "FAILED", "FailureReason": "bad audio"}
    }
    failed = transcriber.status("j")
    assert (failed.state, failed.reason) == ("failed", "bad audio")
    service.answer = refused("AccessDeniedException")
    with pytest.raises(ClientError):
        transcriber.status("j")
    # The copy deleted, and the job (gone already: as good as deleted).
    transcriber.forget("j", "projects/p/documents/d1/transcripts/ab.m4a")
    assert bucket.calls == [
        ("delete", {"Bucket": "docs", "Key": "projects/p/documents/d1/transcripts/ab.m4a"})
    ]
