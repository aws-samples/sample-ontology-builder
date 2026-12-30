"""Catalog evidence for a currently clarified output the first writer left unbound."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from core.knowledge.model import KnowledgeSnapshot
from core.query.requested_entity import _items, _person_sentences, current_display_words
from core.query.spec import QuerySpec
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


def requested_score_fields(question: str, fitted: Fitted) -> dict:
    """Find a recorded score and its requested classification in the visible SQL catalog."""
    words = set(re.findall(r"[a-z]+", question.casefold()))
    categories = words & _CATEGORY_WORDS
    if "score" not in words or not categories:
        return {}
    if words & {"omit", "exclude", "ignore", "without", "instead", "threshold", "thresholds"}:
        return {}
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
                if not tokens or not re.search(
                    r"(?<!\w)" + r"[\s_-]*".join(tokens) + r"(?!\w)", question, re.I
                ):
                    continue
                for category in sorted(categories):
                    field = fields.get(prefix + "_" + category)
                    if field and field["type"] == "text":
                        matches.append(
                            {
                                "table": table["table"],
                                "column": column["name"],
                                "score": score["sql"],
                                "classification": field["sql"],
                            }
                        )
    if len(matches) != 1:
        return {}
    return {
        "stored_score_fields": {
            **matches[0],
            "usage": (
                "These measured fields store the score and its classification on the same source "
                "row. When reporting what was recorded, read both from that row. Apply a threshold "
                "formula if the person asks for a calculated classification."
            ),
        }
    }
