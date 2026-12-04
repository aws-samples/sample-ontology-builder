"""The values a written query keeps rows by that nothing it was given asks for.

A condition on a value ("intcheck = 'Passed'") is the question's when the question, a
person's answer to a question asked back (a term of the conversation), a term or a
metric's definition, or the code's own scope (the question's periods, its family) says
that value; or when the value's label, as the knowledge holds it, is what the question
says. A value read from the catalog's examples of a column alone (its `values`) is no
one's condition: kept, it leaves out rows nobody left out (2026-12-04: a high-risk list
missing three of its top five to a check no one asked about). Read as structure: the
values the query compares a column with in a FILTER or a triple, each traced to those
texts by its own letters, never by the words around it.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from typing import Any

from rdflib import Literal, URIRef, Variable
from rdflib.namespace import XSD
from rdflib.plugins.sparql.parserutils import CompValue

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.rdf import column_property
from core.knowledge.sql import is_time

# The comparisons that keep rows by a value as it is written (a range, a pattern or a
# function of it is not read here).
_KEEPS = {"=", "!=", "IN", "NOT IN"}


def _folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


# Scripts that write no space between a word and what attaches to it (Hangul particles,
# kana, ideographs): a word ending in one is whole where the next letters begin.
_UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def _said(value: str, texts: Iterable[str]) -> bool:
    """Whether the value is written in one of the texts, as a whole (not inside a longer
    word: 'Y' is not said by 'Yes'); an edge in a script written without spaces needs no
    boundary ('통과' is said by '통과한')."""
    wanted = _folded(value).strip()
    if not wanted:
        return True
    before = "" if _UNSPACED.match(wanted[0]) else r"(?<![\w])"
    after = "" if _UNSPACED.match(wanted[-1]) else r"(?![\w])"
    pattern = re.compile(before + re.escape(wanted) + after)
    return any(pattern.search(_folded(t)) for t in texts)


def _told(snapshot: KnowledgeSnapshot, question: str, told: Iterable[str]) -> list[str]:
    """Everything a value of a condition may be said by: the question, the terms (the
    conversation's answers among them), the metrics' definitions, the source context and
    what the code put beside the question (its periods, its family's values)."""
    from core.query.grounding import catalog_context

    return [
        question,
        *told,
        *(json.dumps(t.model_dump(mode="json"), ensure_ascii=False) for t in snapshot.terms),
        *(
            json.dumps([f.model_dump(mode="json") for f in m.filters], ensure_ascii=False)
            for m in snapshot.metrics
        ),
        json.dumps(catalog_context(snapshot), ensure_ascii=False, default=str),
    ]


def _filters(algebra: Any) -> Iterator[CompValue]:
    """The comparisons of every FILTER (HAVING too) of the algebra."""
    from core.query.sparql import _nodes

    for node in _nodes(algebra):
        if node.name == "Filter":
            yield from (n for n in _nodes(node["expr"]) if n.name == "RelationalExpression")


def _compared(
    snapshot: KnowledgeSnapshot, algebra: Any
) -> list[tuple[TableKnowledge, ColumnKnowledge, Literal]]:
    """Each text value a column is kept by: a triple's object, or a FILTER's `=`, `!=`,
    IN or NOT IN of the column's variable."""
    from core.query.sparql import _nodes

    columns = {
        URIRef(str(column_property(snapshot, t.id, c.name))): (t, c)
        for t in snapshot.tables
        for c in t.columns
    }
    bound: dict[Variable, tuple[TableKnowledge, ColumnKnowledge]] = {}
    found: list[tuple[TableKnowledge, ColumnKnowledge, Literal]] = []
    for node in _nodes(algebra):
        if node.name in ("BGP", "TriplesBlock"):
            for _, p, o in node["triples"]:
                if p in columns and isinstance(o, Variable):
                    bound[o] = columns[p]
                elif p in columns and isinstance(o, Literal):
                    found.append((*columns[p], o))
    for node in _filters(algebra):
        left, op, right = node["expr"], node["op"], node["other"]
        if op not in _KEEPS:
            continue
        values = right if isinstance(right, list) else [right]
        if isinstance(left, Variable) and left in bound:
            found += [(*bound[left], v) for v in values if isinstance(v, Literal)]
        elif isinstance(right, Variable) and right in bound and isinstance(left, Literal):
            found.append((*bound[right], left))
    return [
        (table, column, value)
        for table, column, value in found
        if value.datatype in (None, XSD.string) and not column.partition_key and not is_time(column)
    ]


def _labelled(column: ColumnKnowledge, value: str, question: str) -> bool:
    """Whether the question says the value by its label (a code's display name or
    meaning, as the knowledge holds it)."""
    label = column.value_labels.get(value)
    return label is not None and _said_any((label.display, label.meaning), question)


def _said_any(names: Iterable[str], text: str) -> bool:
    return any(name.strip() and _said(name, [text]) for name in names)


def untold(
    snapshot: KnowledgeSnapshot, question: str, sparql: str, told: Iterable[str] = ()
) -> list[str]:
    """The conditions of the SPARQL on a value nothing given asks for, each as
    `column = 'value'`, in the order written; [] when it does not parse (its own check
    says so)."""
    from core.query.sparql import parse

    try:
        algebra = parse(sparql).algebra
    except Exception:  # the parser raises several kinds; the parse check says it
        return []
    texts = _told(snapshot, question, told)
    said: list[str] = []
    for table, column, value in _compared(snapshot, algebra):
        if _said(str(value), texts) or _labelled(column, str(value), question):
            continue
        written = f"{table.name}.{column.name} = '{value}'"
        if written not in said:
            said.append(written)
    return said


def repair(conditions: list[str]) -> str:
    """What the model is told of conditions nothing it was given asks for."""
    return (
        "질문, 사용자가 알려 준 답, 용어나 지표의 정의 어디에도 없는 값으로 행을 거릅니다: "
        + ", ".join(conditions)
        + ". 질문이 묻지 않은 조건이면 빼세요. 질문의 말이 그 값을 뜻한다면 그대로 두세요."
    )
