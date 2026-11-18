"""Chinese or Japanese characters a Korean reply slipped into, found and put back in Hangul.

Asked for a device's services, the agent's reply began "该기기는" (Chinese) or "該当する기기는"
(Japanese) instead of "해당 기기는" in 5 of 10 runs of one captured request (2026-11-18): a
Sino-Korean word (해당, 該當) written in another language's characters. A language rule in
the prompt halved it (11 of 20 to 6 of 20), not more.

So the reply is read once more, without a model: in a Korean reply, a run of Han or Kana
characters that nothing the turn read holds (the question, the tools' results, a
document's words) and that stands outside quotes and code is a slip. Only when one is
found, a short call asks the Korean word each run meant in its sentence, and the run is
replaced by it; an answer it gives that is not Hangul is not used. A product name, a
quotation or a proper noun the material holds is kept as written.
"""

import json
import re
from collections.abc import Iterable
from typing import Any

# Han ideographs (with compatibility and extension A) and Kana.
_FOREIGN = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿]+")
_HANGUL = re.compile(r"[가-힣]")
# Quoted or code text a reply carries as written.
_KEPT = re.compile(r"`[^`]*`|\"[^\"]*\"|“[^”]*”|'[^']*'|「[^」]*」|『[^』]*』")
# A reply this short in Hangul is no Korean reply to read so.
_KOREAN_AT_LEAST = 10

REPAIR_TOOL = {
    "toolSpec": {
        "name": "record_hangul",
        "description": "The Korean word each listed run was meant to be, in Hangul.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "words": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "run": {"type": "string"},
                                "korean": {"type": "string"},
                            },
                            "required": ["run", "korean"],
                        },
                    }
                },
                "required": ["words"],
            }
        },
    }
}


def material(messages: Iterable[dict[str, Any]]) -> str:
    """Everything the turn was given to read: its user-side messages (the question, the
    tools' results), never what the model itself wrote."""
    return json.dumps(
        [m.get("content") for m in messages if m.get("role") == "user"], ensure_ascii=False
    )


def _open_spans(text: str) -> list[tuple[int, int]]:
    """The spans of `text` outside quotes and code (_KEPT): where a slip is read and put
    right; what is quoted or code is carried as written."""
    spans, at = [], 0
    for kept in _KEPT.finditer(text):
        spans.append((at, kept.start()))
        at = kept.end()
    spans.append((at, len(text)))
    return [(start, end) for start, end in spans if start < end]


def stray_runs(text: str, language: str | None, read: str) -> list[str]:
    """The runs of Han or Kana characters a Korean reply (`language` ko, or none and the
    reply mostly Hangul) has outside quotes and code that `read` does not hold."""
    if language not in (None, "ko") or len(_HANGUL.findall(text)) < _KOREAN_AT_LEAST:
        return []
    found = (
        run.group(0)
        for start, end in _open_spans(text)
        for run in _FOREIGN.finditer(text, start, end)
    )
    return list(dict.fromkeys(run for run in found if run not in read))


def repair_request(text: str, runs: list[str]) -> str:
    """What the repair call is asked: the runs and the sentences they stand in."""
    sentences = [s for s in re.split(r"(?<=[.!?。])\s+|\n+", text) if any(r in s for r in runs)]
    return (
        "In this Korean reply, these runs were written in Chinese or Japanese characters by "
        "mistake. For each run, give the Korean word (in Hangul) it was meant to be in its "
        "sentence, as record_hangul words; nothing else.\n"
        f"Runs: {json.dumps(runs, ensure_ascii=False)}\n"
        f"Sentences: {json.dumps(sentences[:10], ensure_ascii=False)}"
    )


def replacements(answer: Any, runs: list[str]) -> dict[str, str]:
    """The repair call's words for `runs`, each wholly Hangul (and spaces), or none."""
    words = answer.get("words") if isinstance(answer, dict) else None
    found: dict[str, str] = {}
    for item in words if isinstance(words, list) else []:
        if not isinstance(item, dict):
            continue
        run, korean = str(item.get("run", "")), str(item.get("korean", "")).strip()
        if run in runs and korean and re.fullmatch(r"[가-힣 ]+", korean):
            found[run] = korean
    return found


def replaced(text: str, words: dict[str, str]) -> str:
    """`text` with each run, where it stands outside quotes and code, replaced by its
    Korean word, a space kept before the Hangul that follows a word now ending it
    ("该기기" -> "해당 기기"). The same characters quoted or in code are left as written."""
    if not words:
        return text
    pattern = re.compile("|".join(re.escape(r) for r in sorted(words, key=len, reverse=True)))

    def put(piece: str) -> str:
        return pattern.sub(
            lambda m: words[m.group(0)] + (" " if _HANGUL.match(piece, m.end()) else ""),
            piece,
        )

    out, at = [], 0
    for start, end in _open_spans(text):
        out.append(text[at:start])
        out.append(put(text[start:end]))
        at = end
    out.append(text[at:])
    return "".join(out)
