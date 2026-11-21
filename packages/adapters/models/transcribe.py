"""Amazon Transcribe, in the account and region the worker runs in, as the document
pipeline's speech to text (application.documents.transcription.Transcriber).

The recording is copied (server side, the version analyzed) to a plain key in the same
bucket, transcribed from there into the bucket, and the copy and the job are deleted once
the transcript is in. The service reads and writes with the worker's own access.
"""

from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.documents.transcription import Transcription

RUNS_AS = {"AwsTranscriber": ("worker",)}
# Who said what, up to this many speakers.
MOST_SPEAKERS = 10
# What the service answers for a job it does not have.
NO_JOB = {"BadRequestException", "NotFoundException"}


class AwsTranscriber:
    def __init__(self, bucket: str, client: Any = None, s3: Any = None) -> None:
        self._bucket = bucket
        self._client = client or boto3.client("transcribe")
        self._s3 = s3 or boto3.client("s3")

    def status(self, job: str) -> Transcription:
        try:
            found = self._client.get_transcription_job(TranscriptionJobName=job)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in NO_JOB:
                return Transcription("absent")
            raise
        state = found["TranscriptionJob"]["TranscriptionJobStatus"]
        if state == "COMPLETED":
            return Transcription("done")
        if state == "FAILED":
            return Transcription("failed", found["TranscriptionJob"].get("FailureReason", ""))
        return Transcription("running")

    def start(
        self,
        job: str,
        *,
        original: str,
        version: str | None,
        media: str,
        media_format: str,
        output: str,
        languages: tuple[str, ...],
    ) -> None:
        source: dict[str, str] = {"Bucket": self._bucket, "Key": original}
        if version:
            source["VersionId"] = version
        self._s3.copy_object(Bucket=self._bucket, Key=media, CopySource=source)
        spoken: dict[str, Any] = (
            {"IdentifyLanguage": True, "LanguageOptions": list(languages)}
            if len(languages) > 1
            else {"LanguageCode": languages[0]}
        )
        try:
            self._client.start_transcription_job(
                TranscriptionJobName=job,
                Media={"MediaFileUri": f"s3://{self._bucket}/{media}"},
                MediaFormat=media_format,
                OutputBucketName=self._bucket,
                OutputKey=output,
                Settings={"ShowSpeakerLabels": True, "MaxSpeakerLabels": MOST_SPEAKERS},
                **spoken,
            )
        except ClientError as error:
            # Begun already (an ask retried): the job is the same file's.
            if error.response.get("Error", {}).get("Code") != "ConflictException":
                raise

    def forget(self, job: str, media: str) -> None:
        self._s3.delete_object(Bucket=self._bucket, Key=media)
        try:
            self._client.delete_transcription_job(TranscriptionJobName=job)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in NO_JOB:
                raise
