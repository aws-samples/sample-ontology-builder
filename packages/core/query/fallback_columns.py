"""Catalog evidence for a currently clarified output the first writer left unbound."""

import json
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from core.knowledge.model import KnowledgeSnapshot
from core.query.requested_entity import _items, _person_sentences, current_display_words
from core.query.spec import QuerySpec
from core.query.told_parts import Told, Unheld, _flat, _written_in, column_names_read
from core.query.trim import Fitted

_clarified: ContextVar[frozenset[str]] = ContextVar("fallback_column_words", default=frozenset())


def _names(question: str, spec: QuerySpec | None) -> frozenset[str]:
    if spec is None or not spec.answerable:
        return frozenset()
    names = {
        o.asked.strip().casefold()
        for o in spec.outputs
        if o.form == "value" and not o.column.strip() and not o.needs.strip() and o.asked.strip()
    }
    if not names:
        return frozenset()
    words = current_display_words(question)
    if len(words) < 2:
        return frozenset()
    # The writer's previous interpretation alone is insufficient. Keep only an
    # item explicitly requested for display and discussed in the most recent reply.
    items = {
        item.removeprefix("the ")
        for sentence in _person_sentences(words)
        for item in _items(sentence)
    }
    latest = _person_sentences(words[-1:])
    if any(
        re.search(
            r"\b(?:omit|exclude|skip|drop|remove|forget|instead|scratch that|hold off|"
            r"do not (?:show|display|include)|don't (?:show|display|include)|"
            r"only|alone|leave out|no need to (?:show|display|include))\b",
            sentence,
        )
        for sentence in latest
    ):
        return frozenset()
    if len(latest) == 1:
        confirmed = {item.removeprefix("the ") for item in _items(latest[0])}
    else:
        confirmed = set()
    # A scalar definition sometimes continues with "It is ... shown next to ...".
    # Keep the display instruction attached to the same subject. Other fields in
    # its paragraph can have their own display instructions.
    for paragraph in words[-1].split("\n\n"):
        sentences = _person_sentences([paragraph])
        if not sentences:
            continue
        for name in names & items:
            if not re.match(rf"(?:the )?{re.escape(name)}(?!\w)", sentences[0]):
                continue
            evidence = [sentences[0]]
            if len(sentences) > 1 and re.match(r"it(?: is|'s) ", sentences[1]):
                evidence.append(sentences[1])
            if any(
                re.search(
                    r"\b(?:shown|displayed|returned|listed) (?:next to|alongside|beside|"
                    r"separately|as (?:a |its own )?column|in (?:a |its own )?column)\b",
                    sentence,
                )
                and not re.search(r"\b(?:not|never|if|unless)\b|n't\b", sentence)
                for sentence in evidence
            ):
                confirmed.add(name)
    return frozenset(names & items & confirmed)


@contextmanager
def clarified_outputs(question: str, spec: QuerySpec | None) -> Iterator[frozenset[str]]:
    names = _names(question, spec)
    token = _clarified.set(names)
    try:
        yield names
    finally:
        _clarified.reset(token)


def catalog_matches(snapshot: KnowledgeSnapshot, fitted: Fitted) -> dict[str, object]:
    names = _clarified.get()
    if not names:
        return {}
    # Resolve labels within the caller's visible snapshot. A repeated label stays
    # ambiguous even if compact linking shows only one of its tables to the writer.
    named: dict[str, list[tuple[str, str]]] = {}
    for table in snapshot.tables:
        for column in table.columns:
            label = column.label.strip().casefold()
            if label in names:
                named.setdefault(label, []).append((f"{table.database}.{table.name}", column.name))
    unique = {places[0] for places in named.values() if len(places) == 1}
    if not unique:
        return {}
    # Read the exact SQL catalog sent to this writer. Its row rules, field
    # visibility and bounded table selection apply to the hint as well.
    matches = [
        {"table": table["table"], "column": col["name"], "label": col["label"]}
        for table in _visible_tables(fitted)
        for col in table["columns"]
        if (table["table"], col["name"]) in unique
        and col["type"].casefold().split("(", 1)[0].strip() in {"string", "varchar", "char"}
    ]
    if not matches:
        return {}
    return {
        "catalog_matches_in_current_reply": matches,
        "catalog_match_guidance": (
            "These stored columns match words in the latest clarification. Read the person's "
            "current instructions to decide whether and how each belongs in the result."
        ),
    }


def _visible_tables(fitted: Fitted) -> list[dict]:
    text = fitted.detail or fitted.text
    _, marker, body = ("\n" + text).partition("\nCATALOG ")
    return json.loads(body)["tables"] if marker else []


_CATEGORY_WORDS = {"severity", "category", "status", "grade", "rating", "class"}


@dataclass(frozen=True)
class _Recorded:
    """A figure and its class, as each row of a JSON column records them side by side."""

    table: str
    column: str
    # The SQL that reads each, and the names of the two fields (the last step of each path).
    score: str
    classification: str
    fields: frozenset[str]
    # What the figure is called, as a pattern; the classes its rows are seen to record.
    named: str
    classes: tuple[str, ...]


def _recorded_score(question: str, fitted: Fitted) -> _Recorded | None:
    """The one recorded score of the visible SQL catalog the question asks for together with
    its class; None where it asks for no such pair, or the catalog holds more than one."""
    words = set(re.findall(r"[a-z]+", question.casefold()))
    categories = words & _CATEGORY_WORDS
    if "score" not in words or not categories:
        return None
    if words & {"omit", "exclude", "ignore", "without", "instead", "threshold", "thresholds"}:
        return None
    matches = []
    for table in _visible_tables(fitted):
        for column in table["columns"]:
            fields = {f["field"]: f for f in column.get("json_fields", [])}
            for name, score in fields.items():
                if not name.endswith("_score") or score["type"] != "number":
                    continue
                prefix = name.removesuffix("_score")
                metric = prefix.rsplit(".", 1)[-1]
                tokens = re.findall(r"[a-z]+|[0-9]+", metric.casefold())
                named = r"(?<!\w)" + r"[\s_-]*".join(tokens) + r"(?!\w)"
                if not tokens or not re.search(named, question, re.I):
                    continue
                for category in sorted(categories):
                    field = fields.get(prefix + "_" + category)
                    if field and field["type"] == "text":
                        matches.append(
                            _Recorded(
                                table["table"],
                                column["name"],
                                score["sql"],
                                field["sql"],
                                frozenset(
                                    f.rsplit(".", 1)[-1].casefold() for f in (name, field["field"])
                                ),
                                named,
                                tuple(field.get("values", ())),
                            )
                        )
    return matches[0] if len(matches) == 1 else None


def requested_score_fields(question: str, fitted: Fitted) -> dict:
    """Find a recorded score and its requested classification in the visible SQL catalog."""
    found = _recorded_score(question, fitted)
    if found is None:
        return {}
    return {
        "stored_score_fields": {
            "table": found.table,
            "column": found.column,
            "score": found.score,
            "classification": found.classification,
            "usage": (
                "These measured fields store the score and its classification on the same source "
                "row. When reporting what was recorded, read both from that row. Apply a threshold "
                "formula if the person asks for a calculated classification."
            ),
        }
    }


def without_recorded_bounds(
    missing: Sequence[Unheld],
    question: str,
    fitted: Fitted,
    definitions: Sequence[Told],
    sql: str,
) -> list[Unheld]:
    """`missing` without the bounds a document puts a score in classes by, where `sql` reads
    the score and the class its row records, as its writer was told to (requested_score_fields):
    the class was given when the row was written, and nothing the SQL writes gives it. Told to
    write them, it classed the scores again, by bounds the records need not keep to. They are
    the numbers said beside a recorded class, and the classes quoted, in a document's definition
    that names the score and every class seen of it."""
    found = _recorded_score(question, fitted) if missing else None
    if found is None or not found.fields <= column_names_read(sql)[0]:
        return list(missing)
    classes = {_flat(c) for c in found.classes}
    defining = {
        d.term
        for d in definitions
        if d.document
        and re.search(found.named, f"{d.term}\n{d.words}", re.I)
        and all(_written_in(_flat(d.words), c) for c in classes)
    }

    def recorded(u: Unheld) -> bool:
        if u.kind == "value":
            return _flat(u.missing) in classes
        return u.kind == "number" and any(_written_in(_flat(u.words), c) for c in classes)

    return [u for u in missing if u.term not in defining or not recorded(u)]
