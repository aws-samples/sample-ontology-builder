"""The relationship a question's asker chose when it asked which, kept while the question is
written again.

An option clicked resumes the spec that asked, and no model writes it (application join_selection).
An answer in words does not: "the second one, and only this year's" says more than which, so
the question is written again with it. The writer names no relationship then either, as a rule, and
the person was asked again what they had just answered; the answer was refused for it, or left to a
path that joins as it likes (2026-12-28: each of the 5 replies of three full runs that took one of
the relationships offered, all of them saying more than which).

Which one a reply takes is told by the model that reads it (terms.term_from_text), of the names
offered, or by its words where they are one of those names and no more. What the spec written again
reads of that table, from the same rows and by no relationship named, is then read by the one
chosen (`as_chosen`), as what was asked was (join_choice.apply). A relationship its writer names is
its own: it is told what was chosen. Where the spec says of the table what only two of its rows can
be (a buyer's country beside a receiver's), the choice is of the column it was asked of alone, and
the other is still to be asked.

It is written only where every figure is then read by it (`_of_every_figure`). Three of those five
asked for a figure of each of two tables. By the relationship chosen the rows of the one were
broken down by it, and those of the other, which belong to them, by the nearest of their own: one
group of five came to 2.55 where it is 2.52. Such a question is left as it was written, to a path
that is told which was chosen.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

from core.knowledge.identifiers import canonical_tables
from core.knowledge.likeness import plain
from core.knowledge.model import KnowledgeSnapshot
from core.query.join_choice import Read, _asked_with, apply, onward, read_from, references
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import join_path, relationships
from core.query.plan_only import Reads
from core.query.spec import Clarification, InnerQuery, JoinPathChoice, QuerySpec


@dataclass(frozen=True)
class Chosen:
    """A relationship chosen of those a question asked back: `of`, the spec it was asked of. In
    words, `said`, it is the option of that `name` and at that `place` (the first is 1)."""

    choice: JoinPathChoice
    of: QuerySpec
    said: str = ""
    name: str = ""
    place: int = 0


_chosen: ContextVar[tuple[Chosen, ...]] = ContextVar("relationships_chosen", default=())


@contextmanager
def chosen_by_asker(chosen: Sequence[Chosen]) -> Iterator[None]:
    """The relationships a question's asker chose, the oldest first, in hand while it is
    answered."""
    token = _chosen.set(tuple(chosen))
    try:
        yield
    finally:
        _chosen.reset(token)


def offered(asking: Clarification) -> list[str]:
    """The names of the relationships a question back offers; none where it asks another thing."""
    return [option.label for option in asking.options if option.join_path is not None]


def named(asking: Clarification, name: str) -> int | None:
    """Which of the relationships it offers is the one of that name, however it is spaced or
    punctuated; None where none is, or not one alone."""
    letters = plain(name)
    like = [
        place
        for place, option in enumerate(asking.options)
        if option.join_path is not None and plain(option.label) == letters
    ]
    return like[0] if len(like) == 1 else None


def taken(
    asking: Clarification, of: QuerySpec | None, option: int | None, said: str = ""
) -> Chosen | None:
    """What an answer to a question back chose: the relationship of its option at `option`; None
    where it is no such question, or none of its options."""
    if of is None or option is None or not 0 <= option < len(asking.options):
        return None
    one = asking.options[option]
    if one.join_path is None:
        return None
    return Chosen(one.join_path, of, said, one.label, option + 1)


def as_chosen(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` with what it reads by no relationship named, of a table its asker chose one to,
    read by that one."""
    chosen = _chosen.get()
    if not chosen:
        return spec
    read = canonical_tables(spec, snapshot.table_aliases)
    for one in chosen:
        try:
            if (field := _asked_of(snapshot, read, one)) is None:
                continue
            by_it = apply(snapshot, read, one.choice.model_copy(update={"field": field}))
        except KeyError, ValueError, PlanRefusal:
            continue  # The relationships are others since: it is asked again.
        if by_it != read and _of_every_figure(snapshot, read, by_it, one.choice.start):
            spec = read = by_it
    return spec


def _of_every_figure(
    snapshot: KnowledgeSnapshot, was: QuerySpec, now: QuerySpec, start: str
) -> bool:
    """Whether every figure reads by the relationship chosen what `now` does and `was` by none. A
    path named is of the rows it starts from, those of `start`: the rows of another counted table
    read the column by the nearest relationship they have (definition table across.via). Where
    they are of rows of `start` (the scans of the parcels, counted beside the parcels), that is to
    be the same one."""
    before = {path: ref.via for path, ref in references(was)}
    chosen = {path for path, ref in references(now) if ref.via != before[path]}
    return all(
        read.placed or f"{at}{read.path}" not in chosen or _by_it_too(snapshot, table, read.ref)
        for at, level in _levels(now)
        for table, reads in read_from(snapshot, level).items()
        if table != start
        for read in reads
    )


def _by_it_too(snapshot: KnowledgeSnapshot, table: str, ref: Reads) -> bool:
    """Whether the rows of another counted table reach a column by the path it is named by, from
    the first table on it that they lead to. Where they lead to none the column is their own."""
    starts = {join.id: join.child_table for join in snapshot.joins}
    for at, name in enumerate(ref.via):
        if ways := relationships(snapshot, table, starts[name]):
            theirs = {(*(j.id for j in way), *ref.via[at:]) for group in ways for way in group}
            own = relationships(snapshot, table, ref.table)
            return len(own) == 1 and any(tuple(j.id for j in way) in theirs for way in own[0])
    return True


def _levels(spec: QuerySpec) -> Iterator[tuple[str, QuerySpec | InnerQuery]]:
    """What counts rows of its own in a spec, and where its references are."""
    yield "", spec
    if spec.over is not None:
        yield "over.", spec.over


def _asked_of(snapshot: KnowledgeSnapshot, spec: QuerySpec, one: Chosen) -> str | None:
    """Where `spec` reads what the relationship chosen was asked of, or another column of that
    table it can be of too; None: nowhere, or it cannot be told which."""
    of, choice = canonical_tables(one.of, snapshot.table_aliases), one.choice
    asked = dict(references(of)).get(choice.field)
    if asked is None:
        return None
    here = _read_of(snapshot, spec, choice)
    if by_it := next((read for read in here if read.ref.via == choice.via), None):
        return by_it.path  # Its writer took it up: what else it is of is said of that row.
    if of_it := next((read for read in here if _is(read.ref, asked)), None):
        return of_it.path  # As it was asked of this very column, whatever its writer names.
    if not here or not all(_unsaid(snapshot, choice, read) for read in here):
        return None  # Its writer tells two of them apart: this may be the other.
    first, *others = here
    on = onward(first.ref, choice)
    if others and not _asked_with(snapshot, spec, choice.start, first.path, on):
        return None
    return first.path


def _is(ref: Reads, asked: Reads) -> bool:
    """Whether a column read is the one asked of: called as it was, or all said of it the same
    but the way it is reached by."""
    name = getattr(asked, "label", "")
    if name and ref.column == asked.column and getattr(ref, "label", "") == name:
        return True
    return ref.model_dump(exclude={"via"}) == asked.model_dump(exclude={"via"})


def _unsaid(snapshot: KnowledgeSnapshot, choice: JoinPathChoice, read: Read) -> bool:
    """Whether a column is read by no relationship named from the rows chosen for, or by one that
    is none the knowledge holds."""
    if read.ref.via == onward(read.ref, choice):
        return True
    try:
        join_path(snapshot, choice.start, read.ref.table, via=read.ref.via)
    except PlanRefusal as error:
        return error.code == "path.invalid"
    return False


def _read_of(snapshot: KnowledgeSnapshot, spec: QuerySpec, choice: JoinPathChoice) -> list[Read]:
    """What `spec` reads of the table chosen for from the rows it was: where it was asked of, the
    question or its inner query, else where the other does. Not what is read from other rows, by
    a relationship of theirs."""
    starts = {join.id: join.child_table for join in snapshot.joins}

    def of_these(read: Read) -> bool:
        via = read.ref.via
        theirs = bool(via) and starts.get(via[0], choice.start) != choice.start
        return read.ref.table == choice.table and (not theirs or via == onward(read.ref, choice))

    found: dict[str, list[Read]] = {}
    for at, level in _levels(spec):
        read = read_from(snapshot, level).get(choice.start, [])
        found[at] = [replace(r, path=f"{at}{r.path}") for r in read if of_these(r)]
    outer, inner = found[""], found.get("over.", [])
    return (inner or outer) if choice.field.startswith("over.") else (outer or inner)


def without_place(said: str) -> str:
    """A reply with what in it numbers the option it took left blank ("number 2 please"), its
    place or a number of its name: it says which, and is no value of theirs."""
    from core.query.told_parts import numbers, without_number

    for one in _chosen.get():
        if one.said and one.said == said:
            for number in (one.place, *numbers(one.name)):
                said = without_number(said, number)
            break
    return said
