"""An agent's final words say its data results' figures as they are, or leave them out.

The results are computed and shown as they are; the words beside them are a model's, and of
81 rows they called the second the highest (2026-12-03). They are held to every data result
the turn read (core.query.said_figures). Most say nothing in doubt and cost nothing. When some
do, those sentences alone go back once, with what the results hold of them computed by code;
what comes back is held again, and a sentence still in doubt is left out, with those after it
that say figures of the rows only it named: the result it misread stays on the screen. A row
left out of a table leaves a line of dots, or the rows beside it would be taken for all there
are.
"""

import json
import logging
import re
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from typing import Any

from mcp_contract.views import answer_view

from application.questions.agent_context import compacted, gathered, size
from application.questions.agent_models import AgentTurn
from application.questions.agent_words import handed, tool_results, untrusted
from application.questions.answer_grounding import AnswerSection, rendered
from application.questions.comparison_amounts import comparison
from core import prompts
from core.query.said_figures import Doubt, Results, Table, table_rule

log = logging.getLogger(__name__)
REVIEW_TOKENS = 1_500
REVIEW_TOOL = {
    "toolSpec": {
        "name": "record_sentences",
        "description": "Each listed sentence as it should read.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "sentences": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "number": {"type": "integer"},
                                "text": {"type": "string"},
                                "arithmetic": {"type": "string"},
                            },
                            "required": ["number", "text", "arithmetic"],
                        },
                    }
                },
                "required": ["sentences"],
            }
        },
    }
}
# What of a data result its writer may say a number from besides its rows. Its ids, times
# and sizes are the host's: a number found among those is no figure.
WORDS = ("message", "reason", "sql", "notes", "evidence", "period", "data_coverage", "row_count")
# The earlier turns whose data results a new one is given, how much of them in all, and
# what of each: its id at least, then as many of the rest as there is room for (the facts
# computed, the engine's words, its rows).
EARLIER_TURNS = 2
EARLIER_BYTES = 8_000
FACTS = ("question_id", "total_rows", "row_count", "column_extremes", "value_counts")
GIVEN = (*FACTS, "message", "columns", "rows")
# Said when nothing of an answer could be held to its results, and none of those is this turn's.
UNSAID = {
    "ko": "이 설명이 결과와 맞는지 확인하지 못해 적지 않았습니다. 정확한 값은 결과 표에 있습니다.",
    "en": "This could not be checked against the results, so it is left out. "
    "The result table has the exact values.",
    "ja": "この説明が結果と合うか確認できなかったため、記載していません。"
    "正確な値は結果の表にあります。",
}
# Between the sections of one answer held as one text. No line of any is taken with it.
BETWEEN = "\n\x1e\n"
_CELL = re.compile(r"(?:\\\||[^|])+")
_DOTS = re.compile(r"[|\s]*…[|\s…]*")


def table_of(result: Mapping[str, Any]) -> Table | None:
    """An answered data result as its description may speak of it."""
    rows = result.get("rows")
    if result.get("status") != "answered" or not isinstance(rows, list) or not rows:
        return None
    return Table(
        reference=str(result.get("question_id") or ""),
        question=str(result.get("part_question") or ""),
        sql="" if result.get("sql_truncated") else str(result.get("sql") or ""),
        columns=result.get("columns") or [],
        rows=rows,
        extremes=result.get("column_extremes") or [],
        counts=result.get("value_counts") or [],
        # Every row of the result is here: none beyond a limit, none on another page.
        whole=not result.get("data_truncated")
        and result.get("rows_available", len(rows)) == len(rows),
    )


def stored_table(project_id: str, question: Mapping[str, Any]) -> Table | None:
    """A data question's whole stored result, its cells as its writer is shown them."""
    view = answer_view(project_id, dict(question))
    table = table_of(view)
    while table is not None and view.get("next_offset") is not None:
        view = answer_view(project_id, dict(question), offset=view["next_offset"])
        table = replace(table, rows=[*table.rows, *view["rows"]], whole=not view["data_truncated"])
    return table


def results_read(
    messages: Sequence[dict[str, Any]], question: str
) -> tuple[Results, dict[str, Table | None]]:
    """What a turn's transcript gave its writer: the data results, what the person said, and
    all else. Its own words are not among them (a composed answer comes back as a tool's
    result). Apart: the results whose rows it does not hold whole (cut to its bound, one page
    of several, compacted since), by their ids, each as far as it is here."""
    tables: dict[str, Table] = {}
    cut: dict[str, Table | None] = {}
    asked, told = [question], []
    comparisons = []

    def take(result: Any, comparable: bool = True) -> None:
        if not isinstance(result, dict) or result.get("status") == "grounded_answer":
            return
        comparable = comparable and not any(
            result.get(k)
            for k in (
                "withheld",
                "unconfirmed",
                "cancel_requested",
                "tool_error",
                "truncated",
                "data_truncated",
            )
        )
        if comparable and (pair := comparison(result)):
            comparisons.append(pair)
        parts = result.get("part_results") or []
        for part in parts:
            take(part, comparable)
        table, id = table_of(result), str(result.get("question_id") or "")
        if id and len(result.get("rows") or []) < (result.get("rows_available") or 0):
            cut[id] = table
        elif table is not None:
            tables[id or f"result {len(tables)}"] = table
        among = {k: result.get(k) for k in WORDS} if table or parts else result
        told.append(json.dumps(among, ensure_ascii=False))

    for given in handed(messages):
        for earlier in given.pop("earlier_conversation", None) or []:
            asked.append(str(earlier.get("question", "")))
            told.append(str(earlier.get("answer", "")))
            told += [
                json.dumps({**result, "question_id": ""}, ensure_ascii=False)
                for result in earlier.get("results") or []
            ]
        asked += [json.dumps(given.pop(key), ensure_ascii=False) for key in SAID if key in given]
        take(given.pop("user_clarification_result", None))
        told.append(json.dumps(given, ensure_ascii=False))
    for result in tool_results(messages):
        take(result)
    return (
        Results(list(tables.values()), "\n".join(asked), "\n".join(told), comparisons),
        {id: table for id, table in cut.items() if id not in tables},
    )


# What the host puts before the question that the person said.
SAID = ("original_question", "user_clarification")


def earlier_results(
    project_id: str, questions: Iterable[Mapping[str, Any]], room: int
) -> list[dict[str, Any]]:
    """An earlier turn's data results as a new turn is given them, within `room` bytes: the
    facts computed of each and, when they are few, its rows. What that turn said of them is
    its own words, right or not; a follow-up reads the results here, or whole by their ids.
    `questions` are the turn's data questions as the API serves this person them."""
    found: list[dict[str, Any]] = []
    for question in questions:
        view = answer_view(project_id, dict(question))
        if view["status"] != "answered" or view.get("withheld"):
            continue
        kept = compacted(view, keep_rows=True)
        for keys in (GIVEN, GIVEN[:-2], FACTS, FACTS[:1]):
            given = {key: kept[key] for key in keys if key in kept}
            if size([*found, given]) <= room:
                found.append(given)
                break
    return found


@dataclass(frozen=True)
class Sentence:
    """One thing the words say that is in doubt, `number` its place among them."""

    number: int
    start: int
    end: int
    text: str
    doubts: list[Doubt]


def in_doubt(text: str, found: Sequence[Doubt]) -> list[Sentence]:
    spans = sorted({(d.start, d.end) for d in found})
    return [
        Sentence(n, start, end, text[start:end], [d for d in found if d.start == start])
        for n, (start, end) in enumerate(spans, 1)
    ]


def review_request(question: str, text: str, sentences: Sequence[Sentence]) -> str:
    """What the writer is asked again: those sentences, each with the results' facts."""
    return prompts.text("question/figures/review").format(
        answer=untrusted({"question": question, "answer": text.replace(BETWEEN, "\n\n")}),
        sentences=untrusted(
            [
                {
                    "number": s.number,
                    "text": s.text,
                    "doubts": [{"why": d.kind, "said": d.said, **d.facts} for d in s.doubts],
                }
                for s in sentences
            ]
        ),
    )


def put_right(
    text: str, sentences: Sequence[Sentence], back: Any, results: Results
) -> tuple[str, int]:
    """`text` with each sentence in doubt as its writer now says it (`back`: the review
    tool's input), and how many are left out: one not said again, or still in doubt, and what
    is said of nobody without it."""
    items = back.get("sentences") if isinstance(back, dict) else None
    said = {
        item["number"]: item
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and isinstance(item.get("number"), int)
    }
    again = [str(said.get(s.number, {}).get("text") or "").strip() for s in sentences]
    out = {i for i, words in enumerate(again) if not words}
    # Held once more as a whole: a row called the highest is right beside who is.
    written, spans = _replaced(text, sentences, _without(again, sentences, out))
    left = results.doubts(written)
    for i, (sentence, (start, end)) in enumerate(zip(sentences, spans, strict=True)):
        arithmetic = str(said.get(sentence.number, {}).get("arithmetic") or "")
        seen = {d.said for d in sentence.doubts if d.kind in {"chosen", "tied"}}
        if any(
            not (d.kind in {"chosen", "tied"} and d.said in seen)
            and not (d.kind == "unfounded" and results.worked_out(d.said, arithmetic))
            for d in left
            if start <= d.start < end
        ):
            out.add(i)
    return _left_out(text, sentences, again, out, results)


def _left_out(
    text: str,
    sentences: Sequence[Sentence],
    again: Sequence[str],
    out: Collection[int],
    results: Results,
) -> tuple[str, int]:
    """`text` with each sentence as `again` has it but for those `out`, and without what these
    leave hanging (Results.left_hanging); and how many that leaves out."""
    if not out:
        return _replaced(text, sentences, again)[0], 0
    hanging = results.left_hanging(text, {(sentences[i].start, sentences[i].end) for i in out})
    said = [
        *zip(sentences, _without(again, sentences, out), strict=True),
        *((Sentence(0, start, end, text[start:end], []), "") for start, end in hanging),
    ]
    said.sort(key=lambda each: each[0].start)
    held = _replaced(text, [each for each, _ in said], [words for _, words in said])[0]
    return _tidied(held), len(out) + len(hanging)


def _without(
    again: Sequence[str], sentences: Sequence[Sentence], out: Collection[int]
) -> list[str]:
    """`again` with nothing in the place of those left `out`, or dots where one is a row of a
    table: a line that says a figure of a row there is."""
    rows = {
        i: _CELL.sub(" … ", sentences[i].text.strip())
        for i in out
        if sentences[i].text.lstrip().startswith("|")
        and any(d.kind == "paired" for d in sentences[i].doubts)
    }
    return [rows.get(i, "") if i in out else words for i, words in enumerate(again)]


def _tidied(text: str) -> str:
    """If every row was withheld, withhold the orphan headings and alignment line too. Rows
    withheld one after another leave one line of dots."""

    def section(words: str) -> str:
        lines = words.split("\n")
        kept: list[str] = []
        at = 0
        while at < len(lines):
            end = at + 1
            if "|" in lines[at] and end < len(lines) and table_rule(lines[end]):
                while end < len(lines) and "|" in lines[end]:
                    end += 1
                rows = lines[at + 2 : end]
                dots = [bool(_DOTS.fullmatch(row)) for row in rows]
                if not all(dots):
                    kept += lines[at : at + 2]
                    kept += [
                        row for i, row in enumerate(rows) if not (i and all(dots[i - 1 : i + 1]))
                    ]
            else:
                kept.append(lines[at])
            at = end
        return "\n".join(kept)

    # An empty section must keep its place until words and references are rejoined.
    return BETWEEN.join(section(words) for words in text.split(BETWEEN))


def _replaced(
    text: str, sentences: Sequence[Sentence], again: Sequence[str]
) -> tuple[str, list[tuple[int, int]]]:
    """`text` with each sentence said as `again` has it, and where each now stands; a line
    left with nothing but its mark goes with its sentence."""
    out, spans, at = "", [], 0
    for sentence, new in zip(sentences, again, strict=True):
        out += text[at : sentence.start]
        at = sentence.end
        if not new:
            line = out.rfind("\n") + 1
            rest = text.find("\n", at)
            rest = len(text) if rest < 0 else rest
            if not re.search(r"\w", re.sub(r"^\s*\d+[.)]", "", out[line:]) + text[at:rest]):
                # Nothing else on the line: its mark and its end go too.
                out, at = out[:line], min(rest + 1, len(text))
            else:
                at += len(text[at:]) - len(text[at:].lstrip(" "))
        spans.append((len(out), len(out) + len(new)))
        out += new
    return out + text[at:], spans


async def hold(
    turn: AgentTurn,
    results: Results,
    ask: Callable[[str, dict[str, Any], int], Awaitable[Any]],
) -> None:
    """The turn's final words, and each section's, held to `results`. `ask` is one short
    model call made to answer by a tool; None from it (no call left, a failure) leaves out
    what is in doubt."""
    sections = turn.answer_sections
    questions = {
        c.question_id: str(c.arguments.get("question") or "")
        for c in turn.calls
        if c.name == "ask" and c.question_id and c.status == "completed"
    }
    # A follow-up may compare two already-visible answers. Use only the
    # association the writer was given, never text fetched from an older record.
    for given in handed(turn.messages):
        for previous in given.get("earlier_conversation") or []:
            returned = previous.get("results") or []
            if len(returned) == 1 and (key := returned[0].get("question_id")):
                questions.setdefault(key, str(previous.get("question") or ""))
    if sections or questions:
        # A split parent refers to its own returned parts, not every result
        # the conversation contains. Keep unrelated citations out of scope.
        children = {
            str(given["question_id"]): [
                str(part["question_id"])
                for part in given["part_results"]
                if isinstance(part, dict) and part.get("question_id")
            ]
            for given in tool_results(turn.messages)
            if isinstance(given, dict) and given.get("question_id") and given.get("part_results")
        }
        results = replace(
            results,
            section_sources=tuple(
                frozenset(
                    key
                    for ref in s.get("references", [])
                    if ref.get("id")
                    for key in [ref["id"], *children.get(ref["id"], [])]
                )
                for s in sections
            ),
            tables=[
                replace(t, question=questions[t.reference])
                if not t.question and t.reference in questions
                else t
                for t in results.tables
            ],
        )
    text = BETWEEN.join(str(s.get("text", "")) for s in sections) if sections else turn.text
    sentences = in_doubt(text, results.doubts(text))
    if not sentences:
        return
    back = await ask(review_request(turn.question, text, sentences), REVIEW_TOOL, REVIEW_TOKENS)
    held, left_out = put_right(text, sentences, back, results)
    kinds = ",".join(sorted({d.kind for s in sentences for d in s.doubts}))
    log.info(
        "agent.figures turn=%s sentences=%d left_out=%d kinds=%s",
        turn.id,
        len(sentences),
        left_out,
        kinds,
    )
    if not re.search(r"\w", held) or (sections and len(held.split(BETWEEN)) != len(sections)):
        # Never put unrelated fallback figures under the first section's citations.
        language = (turn.response_language or "ko")[:2]
        if sections:
            turn.answer_sections = []
            turn.text = UNSAID.get(language, UNSAID["en"])
            return
        held = "\n\n".join(gathered(turn.messages)) or UNSAID.get(language, UNSAID["en"])
    if not sections:
        turn.text = held.strip()
        return
    texts = held.split(BETWEEN)
    turn.answer_sections = [
        {**section, "text": said.strip()}
        for section, said in zip(sections, texts, strict=True)
        if said.strip()
    ]
    turn.text = rendered(
        [AnswerSection.model_validate(s) for s in turn.answer_sections],
        turn.response_language or "ko",
    )


def shown_so_far(text: str, results: Results) -> str:
    """`text` as it is being written, without what is in doubt: it is seen once settled. A
    number is not judged before its last digit is there."""
    if not results.tables:
        return text
    end = len(text.rstrip())
    found = [
        d for d in results.doubts(text) if d.kind == "chosen" or (d.kind != "tied" and d.end < end)
    ]
    sentences = in_doubt(text, found)
    if not sentences:
        return text
    return _left_out(text, sentences, [""] * len(sentences), range(len(sentences)), results)[0]
