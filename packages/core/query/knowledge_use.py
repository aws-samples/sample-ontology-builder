"""What became of the knowledge on a question's way to its answer, written on its trace.

A published definition can still not count: the search misses it, the prompt leaves it out,
the writer passes it by, or the SQL computes something else. Each is another defect with
another remedy, and an answer alone tells none of them apart. So each step says which items
it had:

- knowledge.found: those the question names or its person taught (`named`), and those the
  knowledge search found (`searched`), past the size linking is for;
- knowledge.given: those a writer's prompt showed in full, each with the digest of what it
  said then: a definition changed since is another digest, whichever version was searched;
- knowledge.used: those the answer computes: the metrics its spec names (`named`), those its
  SQL computes as they are defined (`computed`), and of the definitions the question is read
  with (told_parts.in_hand) and the approved terms it says, those its SQL holds to (`held`)
  and does not, with why (`unheld`).

An item is said by its key (`key`), never by a customer's word (execution_trace): whoever may
read the knowledge reads the names back (application.questions.knowledge_path). Nothing here
changes what is asked, run or answered, and nothing it fails at does."""

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Iterator
from functools import wraps
from typing import Any

from core.analysis.interpret import Filter, condition_key
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query.execution_trace import mark, observing
from core.query.prompt_knowledge import read_for_question
from core.query.ratios import Counted, aggregates
from core.query.seeds import Seeds
from core.query.seeds import named as seeds_named
from core.query.spec import QuerySpec
from core.query.told_parts import Told, asked_words, in_hand, unheld
from core.query.trim import Fitted
from core.query.untold_values import Kept, sql_conditions

log = logging.getLogger(__name__)

FOUND, GIVEN, USED = "knowledge.found", "knowledge.given", "knowledge.used"


def key(kind: str, name: str) -> str:
    """An item as a trace says it: its kind and the digest of its id or word."""
    return f"{kind}:{hashlib.sha256(name.encode()).hexdigest()[:12]}"


def _digest(said: Any) -> str:
    return hashlib.sha256(
        json.dumps(said, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:8]


def metric_said(m: MetricKnowledge) -> str:
    """The digest of what a metric computes, whatever words it is described in."""
    filters = sorted(str(condition_key(f)) for f in m.filters)
    return _digest(
        [m.table, m.aggregation, m.target_column, m.time_column, filters, m.divide_by]
        + ([m.denominator_scope] if m.denominator_scope else [])
    )


def term_said(t: TermKnowledge) -> str:
    """The digest of what a term means: its words and what it refers to."""
    return _digest([t.meaning, [r.model_dump(mode="json") for r in t.refers]])


def said_now(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Each metric and term of `snapshot` by its key, with the digest of what it says."""
    return {
        **{key("metric", m.id): metric_said(m) for m in snapshot.metrics if m.status == "valid"},
        **{key("term", t.term): term_said(t) for t in snapshot.terms},
    }


def _quietly[**P](record: Callable[P, None]) -> Callable[P, None]:
    """Recorded only on a trace, and never at the answer's cost."""

    @wraps(record)
    def run(*args: P.args, **kwargs: P.kwargs) -> None:
        if not observing():
            return
        try:
            record(*args, **kwargs)
        except Exception:
            log.exception("knowledge_use.unrecorded step=%s", record.__name__)

    return run


def _keys(items: Seeds) -> list[str]:
    return [
        *(key("metric", i) for i in sorted(items.metrics)),
        *(key("term", i) for i in sorted(items.terms)),
        *(key("concept", i) for i in sorted(items.concepts)),
    ]


@_quietly
def found(snapshot: KnowledgeSnapshot, named: Seeds, searched: Seeds, tables: int) -> None:
    mark(
        FOUND,
        version=snapshot.version,
        named=_keys(named),
        searched=_keys(searched),
        tables=tables,
    )


@_quietly
def given(path: str, prompt: Fitted) -> None:
    """What the writer of `path` is asked with. A prompt of the whole catalog says only this
    question's own terms (the rest are the version's); one of the question's tables, all."""
    shown = prompt.shown
    if shown is None:
        return
    held = said_now(shown)
    if not prompt.linked:
        own = {key("term", t.term) for t in shown.terms if read_for_question(t)}
        held = {k: v for k, v in held.items() if k in own}
    mark(
        GIVEN,
        path=path,
        version=shown.version,
        linked=prompt.linked,
        items=held,
        metrics=sum(m.status == "valid" for m in shown.metrics),
        terms=len(shown.terms),
        tables=len(shown.tables),
        dropped=list(prompt.dropped),
    )


def _named_metrics(value: Any, known: frozenset[str]) -> Iterator[str]:
    if isinstance(value, dict):
        for name, inner in value.items():
            if name == "metric" and isinstance(inner, str) and inner in known:
                yield inner
            else:
                yield from _named_metrics(inner, known)
    elif isinstance(value, list):
        for inner in value:
            yield from _named_metrics(inner, known)


def _kept(condition: Filter, kept: Iterable[Kept], beside: str) -> bool:
    """Whether the SQL keeps rows by a metric's own condition: one of its conditions on that
    column with those values, or written inside the aggregate (`beside`)."""
    _, _, values = condition_key(condition)
    wanted = {str(v).casefold() for v in values}
    column = condition.column.casefold()
    for k in kept:
        if any(c.name.casefold() == column for _, c in k.columns):
            written = {v.casefold() for v in (*k.texts, *k.numbers)}
            if wanted <= written or not wanted:
                return True
    inside = beside.casefold()
    return column in inside and all(v in inside for v in wanted)


def computed(snapshot: KnowledgeSnapshot, sql: str) -> set[str]:
    """The metrics `sql` computes as they are defined, by id: an aggregate of theirs over
    their column (every row of their table, for a count of rows), their rows kept by their own
    conditions; a ratio's, with its denominator's too."""
    made: dict[tuple[str, str], list[Counted]] = {}
    for a in aggregates(sql):
        made.setdefault((a.aggregation, (a.column or a.rows_from).casefold()), []).append(a)
    if not made:
        return set()
    kept = sql_conditions(snapshot, sql)
    tables = {t.id: f"{t.database}.{t.name}" for t in snapshot.tables}
    found: set[str] = set()
    valid = [m for m in snapshot.metrics if m.status == "valid" and m.table in tables]
    for m in valid:
        physical = tables[m.table]
        place = f"{physical}.{m.target_column}" if m.target_column else physical
        for a in made.get((m.aggregation, place.casefold()), ()):
            if all(_kept(f, kept, a.condition) for f in m.filters):
                found.add(m.id)
                break
    return {m.id for m in valid if m.id in found and (not m.divide_by or m.divide_by in found)}


def _approved(snapshot: KnowledgeSnapshot) -> list[Told]:
    """The approved terms the question says by name, each in its document's own words where
    it was adopted from one: no answer is sent back for them (told_parts.in_hand)."""
    said = [t for q in asked_words()[:1] for t in sorted(seeds_named(snapshot, q).terms)]
    terms = {t.term: t for t in snapshot.terms if not read_for_question(t)}
    return [
        Told(t.term, str((t.document_definition or {}).get("meaning") or t.meaning), document=True)
        for t in (terms[w] for w in said if w in terms)
    ]


@_quietly
def used(path: str, snapshot: KnowledgeSnapshot, sql: str, spec: QuerySpec | None) -> None:

    known = frozenset(m.id for m in snapshot.metrics)
    named = (
        set(_named_metrics(spec.model_dump(mode="json"), known))
        if spec is not None and path == "queryspec"
        else set()
    )
    told = [*in_hand(snapshot), *_approved(snapshot)]
    missing: dict[str, list[str]] = {}
    for u in unheld(told, (), sql, snapshot):
        if u.kind != "mapping":  # a value no one gave, of no definition
            why = missing.setdefault(key("term", u.term), [])
            why.append(u.kind)
    mark(
        USED,
        path=path,
        version=snapshot.version,
        named=sorted(key("metric", i) for i in named),
        computed=sorted(key("metric", i) for i in computed(snapshot, sql)),
        held=sorted({key("term", t.term) for t in told} - missing.keys()),
        unheld={k: sorted(set(why)) for k, why in sorted(missing.items())},
    )
