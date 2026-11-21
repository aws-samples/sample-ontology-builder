"""A recording read from its transcript: Amazon Transcribe's output (its words, each with
its time and speaker) cut into segments of a few minutes, each line a speaker's turn with
when it starts.

A segment's text is its lines, `[mm:ss S1] words`: the time a turn starts and who speaks
(S1, S2 … as the transcript labels them; none when it labels no one). Each line is a
block with its start and end in seconds, so a quote's moment is the line it is in.
"""

import json
from typing import Any, Literal

from core.documents.model import Block, Segment

# The media types a transcript is given to prepare as, for the recording it is of: what
# the recording was converted into, as an Office file into its modern form.
TRANSCRIPT_TYPES: dict[str, str] = {
    "audio": "application/vnd.knoria.transcript.audio+json",
    "video": "application/vnd.knoria.transcript.video+json",
}
# A segment is cut at a turn once it is this long or holds this much text: a few minutes
# of talk, short enough to read and seek in, long enough to keep a discussion together.
SEGMENT_SECONDS = 180.0
SEGMENT_CHARACTERS = 2400
# A turn of one speaker runs on until another speaks or the speaker pauses this long; a
# long one is lined at a sentence's end past LINE_SECONDS, and at any word past
# LONGEST_LINE_SECONDS, so a moment in a monologue is still near its line's start.
PAUSE_SECONDS = 2.5
LINE_SECONDS = 30.0
LONGEST_LINE_SECONDS = 90.0
ENDS = (".", "?", "!", "\u3002", "\uff1f", "\uff01")  # and the full-width forms
# Languages written without spaces between their words.
UNSPACED = ("ja", "zh")


def transcript_type(media_type: str) -> str | None:
    """The type a recording's transcript is prepared as, None for what is no recording."""
    kind = media_type.split("/", 1)[0]
    return TRANSCRIPT_TYPES.get(kind)


def clock(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    return (
        f"{hours}:{rest // 60:02d}:{rest % 60:02d}"
        if hours
        else f"{rest // 60:02d}:{rest % 60:02d}"
    )


class _Turn:
    def __init__(self, speaker: str, start: float) -> None:
        self.speaker, self.start, self.end, self.words = speaker, start, start, []

    def line(self, spaced: bool) -> str:
        text = ""
        for word, punctuation in self.words:
            text += word if punctuation or not spaced or not text else " " + word
        who = f" {self.speaker}" if self.speaker else ""
        return f"[{clock(self.start)}{who}] {text}"


def _turns(results: dict[str, Any]) -> list[_Turn]:
    speakers: dict[str, str] = {}

    def named(label: str | None) -> str:
        # spk_0, spk_1 … as S1, S2 …, in the order they first speak.
        return speakers.setdefault(label, f"S{len(speakers) + 1}") if label else ""

    turns: list[_Turn] = []
    for item in results.get("items", []):
        content = (item.get("alternatives") or [{}])[0].get("content", "")
        if not content:
            continue
        if item.get("type") == "punctuation":
            if turns:
                turns[-1].words.append((content, True))
            continue
        start, end = float(item["start_time"]), float(item["end_time"])
        speaker = named(item.get("speaker_label"))
        last = turns[-1] if turns else None
        ran = start - last.start if last else 0.0
        ended = bool(last and last.words and last.words[-1][1] and last.words[-1][0] in ENDS)
        if (
            last is None
            or last.speaker != speaker
            or start - last.end > PAUSE_SECONDS
            or (ended and ran > LINE_SECONDS)
            or ran > LONGEST_LINE_SECONDS
        ):
            last = _Turn(speaker, start)
            turns.append(last)
        last.words.append((content, False))
        last.end = end
    return turns


def transcript_segments(data: bytes, kind: Literal["audio", "video"]) -> list[Segment]:
    """The transcript's turns, cut into segments at turns, each its time span."""
    transcript = json.loads(data)
    results = transcript.get("results", {})
    language = str(results.get("language_code") or "")
    spaced = not language.startswith(UNSPACED)
    segments: list[Segment] = []
    lines: list[Block] = []

    def cut() -> None:
        if not lines:
            return
        start, end = lines[0].start_s or 0.0, lines[-1].end_s or 0.0
        segments.append(
            Segment(
                index=len(segments),
                kind=kind,
                start_s=start,
                end_s=end,
                title=f"{clock(start)}-{clock(end)}",
                text="\n".join(b.text for b in lines),
                source_text="\n".join(b.text for b in lines),
                blocks=list(lines),
            )
        )
        lines.clear()

    for turn in _turns(results):
        line = Block(text=turn.line(spaced), start_s=turn.start, end_s=turn.end)
        if lines and (
            turn.end - (lines[0].start_s or 0.0) > SEGMENT_SECONDS
            or sum(len(b.text) + 1 for b in lines) + len(line.text) > SEGMENT_CHARACTERS
        ):
            cut()
        lines.append(line)
    cut()
    return segments
