"""A recording (an audio or video document) turned into text by a speech-to-text service,
before it is read as any document is (core.documents.transcript).

Only the speech becomes text here: what the words say is read by the document pipeline's
own model, as for every document. A project may turn it off (Project.transcribe_media).

The transcript is kept per file version: a file analyzed again is not transcribed again.
The service is given a copy of the recording under a plain key (the original's name may
be any), made from the version analyzed, and the copy is deleted once the transcript is in.
"""

import hashlib
import re
from dataclasses import dataclass
from typing import Literal, Protocol

from application.documents.document_store import document_prefix
from core.documents.model import Document

# What the service takes, by the type a recording is stored as: the copy's suffix and the
# service's name for its format. QuickTime (.mov) it does not take.
TRANSCRIBABLE: dict[str, tuple[str, str]] = {
    "audio/mpeg": (".mp3", "mp3"),
    "audio/wav": (".wav", "wav"),
    "audio/mp4": (".m4a", "mp4"),
    "audio/flac": (".flac", "flac"),
    "audio/ogg": (".ogg", "ogg"),
    "audio/webm": (".webm", "webm"),
    "video/mp4": (".mp4", "mp4"),
    "video/webm": (".webm", "webm"),
}
# A project's knowledge languages as the service names the speech it listens for.
SPOKEN: dict[str, str] = {"ko": "ko-KR", "en": "en-US", "ja": "ja-JP"}


def is_recording(document: Document) -> bool:
    return document.media_type.startswith(("audio/", "video/"))


def _tag(document: Document) -> str:
    return hashlib.sha256((document.file_version or "").encode()).hexdigest()[:16]


def _kept(document: Document) -> str:
    return f"{document_prefix(document.project_id, document.id)}/transcripts/{_tag(document)}"


def transcript_key(document: Document) -> str:
    """Where the transcript of the document's current file is kept."""
    return _kept(document) + ".json"


def media_key(document: Document) -> str:
    """The copy of the recording the service is given."""
    return _kept(document) + TRANSCRIBABLE[document.media_type][0]


def job_name(document: Document) -> str:
    """The service's job for the document's current file: one per file version, so asking
    again finds the job already begun."""
    return re.sub(r"[^0-9A-Za-z._-]", "-", f"knoria-{document.id}-{_tag(document)}")[:200]


@dataclass(frozen=True)
class Transcription:
    state: Literal["absent", "running", "done", "failed"]
    reason: str = ""


class Transcriber(Protocol):
    def status(self, job: str) -> Transcription: ...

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
        """Copy the original (that version) to `media`, and begin transcribing it into
        `output`, listening for `languages` (the service's codes)."""

    def forget(self, job: str, media: str) -> None:
        """The job and the copy of the recording deleted (the transcript is kept)."""
