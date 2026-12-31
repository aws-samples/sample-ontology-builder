"""The question's words that narrow which rows count, and whether the query keeps them by
what was given.

A word that narrows the rows by a quality, a state or a kind ("high-pressure" flows,
"risky" routes, "intensive" monitoring) is answered by a condition only some given thing
defines: a column's value or its label, a term, a metric's or a document's definition, the
person's answer. Nothing defining it, the writer guessed a value or a cut-off, or left the
word out and counted every row (BIRD-Interact lite 2026-12-04: six turns answered so, a
value guessed, a pattern no one said matched, a top five of every row).

A path that writes its own query (the model's SQL, its SPARQL, its QuerySpec) records,
before the query, each such word in the question's words and what in the catalog keeps the
rows it means (`by`: the columns its condition reads, or the term or the metric that
defines it). The record is the model's reading; what the code decides is read from it and
from the query's conditions as untold_values reads them, never from the question's words:

- a word recorded that no condition of the query reads, by none of the columns it was
  recorded by, nor carried by a term or a metric the query uses, is unread: dropped. A
  term a spec says it used and holds nothing of (term_applied) carries none: "active
  customers", of the term "logged in within the last 7 days", were answered with every
  customer's sales (2026-12-23: 4 of 32), the spec naming the term and no condition;
- a word whose condition compares its column with a number nothing given writes is a
  cut-off guessed (a text value nothing says is untold_values' own finding). A day as far
  from the day asked as the word's own definition says ("active: logged in within the last
  7 days") writes that definition's number, whatever its digits are (counted_days), and one
  the word says by the calendar ("who joined in 2026": from 2026-01-01, before 2027-01-01)
  writes the word's (period_coverage.says_day);
- a word of a condition a follow-up takes out of the answer before it, as its writer lists it
  (spec_edit), narrows nothing ("without the app channel"): the spec that no longer holds it is
  the one asked for (taken_out).

Either goes back to the writer once, with its own send-back, told to keep the rows by
what is given or, with nothing given defining the word, to ask it back (`undefined`,
`clarify`) rather than guess it or leave it out. The second reading is taken as written:
the question's words may mean what it wrote. A word the data plainly carries (a value of
its column the question says, by its letters or its label) is read as written and never
sent back.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
)
from core.query.notes import Note, note

if TYPE_CHECKING:
    from core.query.spec import QuerySpec
    from core.query.untold_values import Given, Kept

# How a writer asks a word back, by its path: the SQL's and the SPARQL's `undefined`, the
# QuerySpec's `clarify`.
ASK_UNDEFINED = "그 말을 undefined에 적어"
ASK_CLARIFY = "clarify(kind term, reads_as condition)로 그 말을"


class Restricting(BaseModel):
    words: str = Field(
        description=(
            "질문(과 사용자가 되물음에 답한 말)이 세거나 보일 행을 성질·상태·종류로 좁히는 말 "
            "하나, 그 말 그대로 (예: '위험한', '고압', '집중 감시 중인', 'active')"
        )
    )
    by: list[str] = Field(
        default=[],
        description=(
            "그 말이 뜻하는 행을 거르는 조건이 읽는 카탈로그 컬럼(table.column; SPARQL은 그 "
            "property IRI), 또는 그 말을 정의한 terms의 term이나 지표 id. 거르지 못하면 비움"
        ),
    )


RESTRICTING_FIELD = (
    "질문이 세거나 보일 행을 성질·상태·종류로 좁히는 말마다 하나씩, 쿼리를 쓰기 전에 "
    "적습니다. 숫자나 날짜로 직접 말한 조건, 기간, 순서·순위(가장 높은, 상위 n개)는 넣지 "
    "않습니다. 없으면 비움"
)

Why = Literal["unread", "guessed"]


@dataclass(frozen=True)
class Unkept:
    """A restricting word the query does not keep by what was given, and why; `guessed`,
    the conditions comparing with a number nothing given writes."""

    record: Restricting
    why: Why
    guessed: tuple[str, ...] = ()


def _named(
    snapshot: KnowledgeSnapshot, name: str, table: TableKnowledge, column: ColumnKnowledge
) -> bool:
    """Whether `name` (a recorded `by`) names the column: its name, table.column, its
    table's id with it, or its property IRI (with its brackets or not)."""
    from core.knowledge.rdf import column_property

    wanted = name.strip().strip("<>").casefold()
    column_name = column.name.casefold()
    return wanted in {
        column_name,
        f"{table.name}.{column.name}".casefold(),
        f"{table.id}.{column.name}".casefold(),
        f"{table.database}.{table.name}.{column.name}".casefold(),
        str(column_property(snapshot, table.id, column.name)).casefold(),
    }


def definitions(snapshot: KnowledgeSnapshot) -> set[str]:
    """The names a word may be carried by a definition under: the terms (their synonyms
    too) and the metrics (their ids and names)."""
    names = {t.term for t in snapshot.terms} | {s for t in snapshot.terms for s in t.synonyms}
    names |= {m.id for m in snapshot.metrics} | {m.name for m in snapshot.metrics}
    return {n.strip().casefold() for n in names if n.strip()}


def unkept(
    snapshot: KnowledgeSnapshot,
    given: Given,
    records: Sequence[Restricting],
    kept: Iterable[Kept],
    defined: Iterable[str] | None = None,
    applied: Callable[[str], bool] | None = None,
    placed: Iterable[str] = (),
) -> list[Unkept]:
    """Each recorded word (of the question's or a reply's own words) the query does not
    keep by what was given: read by no condition, carried by no definition the query
    uses (`defined`: their names; None, every term and metric of the knowledge) and
    applies (`applied`, of a name; None, each it uses), or kept by a number nothing given
    writes. `placed`: what the definitions whose rows the query keeps by their ids are
    called (held.names_of): a word recorded by one of these names, or itself one, is kept,
    whatever else the record says of it."""
    from core.query.document_statements import said

    conditions = list(kept)
    carriers = definitions(snapshot) if defined is None else {d.strip().casefold() for d in defined}
    by_id = {key for name in placed if (key := name.strip().casefold())}
    found: list[Unkept] = []
    for record in records:
        if not given.quotes(record.words):
            continue  # not the question's words: no reading of it to hold
        if any(b.strip().casefold() in by_id for b in record.by) or any(
            said(name, (record.words,)) for name in by_id
        ):
            continue
        carried = [b for b in record.by if b.strip().casefold() in carriers]
        if any(applied is None or applied(b) for b in carried):
            continue
        reading = [
            (k, table, column)
            for k in conditions
            if _keeps(snapshot, k, record)
            for table, column in k.columns
            if any(_named(snapshot, b, table, column) for b in record.by)
        ]
        if not reading:
            found.append(Unkept(record, "unread"))
            continue
        guessed = tuple(
            dict.fromkeys(
                f"{table.name}.{column.name} {k.op} {n}"
                for k, table, column in reading
                for n in made_up(snapshot, given, record.words, k)
            )
        )
        if guessed:
            found.append(Unkept(record, "guessed", guessed))
    return found


def _keeps(snapshot: KnowledgeSnapshot, kept: Kept, record: Restricting) -> bool:
    """Whether what keeps the rows and is no condition the writer wrote (kept_unwritten) may keep
    those a word means: a metric's own condition does where the metric goes by that word, and the
    period where the word is recorded by nothing but the column that is read on ("returned", by
    the day of return, and never "late", by that and the day it was due back)."""
    from core.query.document_statements import said

    if kept.period:
        return all(any(_named(snapshot, b, t, c) for t, c in kept.columns) for b in record.by)
    return not kept.called or said(record.words, kept.called)


def made_up(snapshot: KnowledgeSnapshot, given: Given, words: str, kept: Kept) -> list[str]:
    """The numbers a condition compares with that nothing given writes, as they are or in the unit
    their column is given in (kept_units.given_forms), nor `words` or what defines them count a
    day by (_counted): its writer's own."""
    from core.query.kept_units import given_forms

    read = [column for _, column in kept.columns]
    named = [(table.id, column.name) for table, column in kept.columns]

    def written(n: str) -> bool:
        return any(
            given.says_number(form, words, read) for form in (n, *given_forms(snapshot, named, n))
        )

    return [n for n in kept.numbers if not written(n) and not _counted(snapshot, words, kept.op, n)]


def taken_out(
    records: Sequence[Restricting], gone: Sequence[str], before: Sequence[Restricting]
) -> list[Restricting]:
    """The recorded words without those of a condition a follow-up takes out of the answer
    before it: `gone`, each part its writer lists as removed with nothing in its place, says the
    word, or names a column the word was recorded by in the spec shown (`before`), from which the
    record was carried."""
    from core.query.told_parts import spoken

    carried = {r.words for r in before}

    def out(r: Restricting) -> bool:
        columns = [b.rsplit(".", 1)[-1] for b in r.by] if r.words in carried else []
        return any(spoken(name, gone) for name in (r.words, *columns))

    return [r for r in records if not out(r)]


def term_applied(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, kept: Sequence[Kept], name: str
) -> bool:
    """Whether a spec saying it used the term of `name` to narrow its rows holds anything of
    it: a condition (`kept`) on a column it refers to or by a value of its own, or a number
    its meaning states. One of neither holds where the spec keeps rows by anything. A term
    whose rows are the code's to keep (a structure read, a definition held, a filter by
    default, a table it names alone), one its rows are kept without, and a metric (its own
    conditions) always hold."""
    from core.query.default_filter import _conditions
    from core.query.told_parts import spec_holds

    wanted = name.strip().casefold()

    def goes_by(term: TermKnowledge) -> bool:
        return wanted in {w.strip().casefold() for w in (term.term, *term.synonyms)}

    terms = [t for t in snapshot.terms if goes_by(t)]
    measures = [*spec.measures, *(spec.over.measures if spec.over else ())]
    without = [*spec.excluded_terms, *(t for m in measures for t in m.excluded_terms)]
    if not terms or wanted in {t.strip().casefold() for t in without}:
        return True
    conditions = _conditions(spec)
    of = snapshot.table_aliases
    read = {(of.get(c.table, c.table), c.column) for c in conditions}
    read |= {(table.id, column.name) for k in kept for table, column in k.columns}
    values = {str(v).casefold() for c in conditions for v in _listed(c.value)}
    for term in terms:
        if term.structure is not None or term.held is not None or term.default_filter:
            return True
        if any(r.table and not r.column for r in term.refers):
            return True
        columns = {(of.get(r.table, r.table), r.column) for r in term.refers if r.table}
        if columns & read or values & {v.casefold() for r in term.refers for v in r.values}:
            return True
        holds = spec_holds(snapshot, spec, term.meaning)
        if holds or (holds is None and not columns and (conditions or kept)):
            return True
    return False


def _listed(value: object) -> list[object]:
    return value if isinstance(value, list) else [value]


def _counted(snapshot: KnowledgeSnapshot, words: str, op: str, value: str) -> bool:
    """Whether `value` is a day no one had to make up: counted from the day asked by a length
    the word's definitions (told_parts.defining_numbers) or the word itself says, or the day
    asked itself, where the rows end."""
    from core.query.counted_days import counted_by, day_written, ends_now
    from core.query.period_coverage import says_day
    from core.query.told_parts import defining_numbers, numbers

    day = day_written(value)
    if day is None:
        return False
    if ends_now(op, day):
        return True
    said = {*defining_numbers(snapshot, words), *numbers(words)}
    if any(counted_by(n, (day,)) for n in said):
        return True
    # A bound begins a time on its day, or ends one on the day before; one that keeps the day
    # itself as its last, or leaves it out as its first, does so on the day after.
    begins = {day} if op in (">=", "<") else {day + timedelta(days=1)}
    if op not in (">=", "<", "<=", ">"):
        begins.add(day)
    return any(says_day(words, first) for first in begins)


def sent_notes(missed: Sequence[Unkept]) -> list[Note]:
    """The answer's note of each word sent back: the word, and the cut-off guessed for it."""
    return [
        note("sent_back.restricting_dropped", word=u.record.words)
        if u.why == "unread"
        else note(
            "sent_back.restricting_guessed", word=u.record.words, condition=", ".join(u.guessed)
        )
        for u in missed
    ]


# How what is sent back begins (a writer's loop tells its own send-back by it).
RESTRICTING_SAID = "질문이 행을 좁힌 말을 쿼리가 주어진 것으로 거르지 않습니다:"


def sent_back(missed: Sequence[Unkept], ask: str = ASK_UNDEFINED) -> str:
    """What the writer is told of the words its query does not keep by what was given;
    `ask`, how its path asks a word back (untold_values.ASK_*)."""
    lines = []
    for u in missed:
        if u.why == "unread":
            said = "이 말로 행을 거르는 조건이 쿼리에 없습니다"
        else:
            said = (
                f"{', '.join(u.guessed)}의 기준값은 질문, 사용자의 답, 용어·지표·문서의 정의 "
                "어디에도 없습니다"
            )
        lines.append(f"- '{u.record.words}': {said}")
    return (
        RESTRICTING_SAID
        + "\n"
        + "\n".join(lines)
        + "\n주어진 것(컬럼의 값과 그 라벨, terms, 지표·문서의 정의, 사용자의 답)이 그 뜻을 "
        "정하면 그대로 거르고 restricting의 by에 그 컬럼(또는 용어·지표)을 적으세요. 정한 "
        f"것이 없으면 기준을 지어내거나 그 말을 빼지 말고, answerable=false로 두고 {ask} "
        "되물으세요."
    )
