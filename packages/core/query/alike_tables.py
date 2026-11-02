"""An answer read from a table another table shares its label with says so, and names the
other: whether the model asked which was meant or took one, the reader sees the choice.

Two tables under one label (knowledge/labels.py: a game's user master and its region's)
are both what a question naming the game by itself may mean, and the knowledge does not
say which. A model asked about it asks back at times and takes one at others, as its
sampling goes; an answer it took one for is right of that one and silent about the
other. Here the answer says it (table.alike), decided after the spec is settled, so
that it is said every time, never left to the sampling.

The question tells them apart when its words name the table read (its name, or a word
of its name the others' lack) or a term the spec used points at it: then the answer is
of the table asked for, and nothing is said. A question naming the other is answered
from this one all the same, and said.

Tables alike in structure (labels.table_families: one per game of a template) are more:
each holds its own game's rows, so reading one the question did not pick is a figure of
another scope (tables of one concept in different services, with other names and
columns, are service_choice's). Before such a spec is compiled (family_choice): a
question naming one member is answered from it, whichever the model read; one naming
none is answered from the family's default (a person's term, default_scope), said; with
no default it is asked back, the members its options. Never one picked silently, never
all summed: a spec reading several on purpose is answered as it asks. A question naming
the family by its own name and no member is asked so before any spec is written
(family_asked, no model call); the check after the spec stays for what only the spec
says.

A family a person confirmed is one population in parts (knowledge/partitions.py: region
copies holding different customers, a table a year) is the exception to "never all
summed": a question naming no member means them all, so its spec reads the member with
the others combined (QuerySpec.combined, 정의 표 family.combined), said by the plan
(table.combined), and is never asked which. One naming a member reads that one. An
answer another path gave that read one member of it for a question naming none is a
part of the figure asked: refused (table.partition_part), never asked back.
"""

import json
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import BaseModel

from core.knowledge.labels import alike_groups, name_words, note_names, table_families
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.partitions import confirmed
from core.knowledge.time_partitions import time_partitioned
from core.query.asked_words import asked
from core.query.execution_policy import policy
from core.query.notes import Note, note
from core.query.spec import (
    AssumedTerm,
    Clarification,
    DatePoint,
    During,
    Option,
    QuerySpec,
    RowsIn,
    Window,
)
from core.query.value_probe import Probe, one_holder

_selection: ContextVar[tuple[str, tuple[str, ...]] | None] = ContextVar(
    "selected_query_scope", default=None
)


@contextmanager
def selected_scope(question: str, chosen: Sequence[str]) -> Iterator[None]:
    token = _selection.set((question, tuple(chosen)))
    try:
        yield
    finally:
        _selection.reset(token)


def execution_selection() -> tuple[str, tuple[str, ...]] | None:
    return _selection.get() if policy().flow else None


def selection_payload(snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    selection = execution_selection()
    if selection is None or not selection[1]:
        return {}
    choices = []
    for family in table_families(snapshot.tables):
        ids = [t.id for t in family]
        selected = _chosen_of(ids, selection[1])
        if selected is not None:
            choices.append(
                {
                    "family": ids,
                    "selected": selected.removeprefix(EACH).split(","),
                    "source": "prior_user_choice",
                }
            )
    return (
        {
            "confirmed_scope": choices,
            "scope_policy": (
                "Apply prior user choices only to their listed family. An explicit change "
                "in the current question replaces the prior choice. Shared customer/code "
                "tables and verified joins remain available. Keep metrics, dimensions and "
                "filters in the same selected scope; never silently mix family members."
            ),
        }
        if choices
        else {}
    )


def all_scopes(words: str) -> bool:
    # User intent supersedes a previous choice; this never filters table names.
    if any(negative in words for negative in ("아니", "제외", "not ", "except ", "以外", "除")):
        return False
    return any(
        phrase in words
        for phrase in (
            "모든 지역",
            "전체 지역",
            "지역별 비교",
            "지역마다",
            "모든 범위",
            "all regions",
            "across regions",
            "each region",
            "all scopes",
            "全地域",
            "地域ごと",
            "すべての地域",
        )
    )


def _table_fields(model: BaseModel) -> set[str]:
    """Typed table references, not columns/literals with similarly named fields.

    RowsIn.subject is a table; Funnel/Step.subject and Gap.per are columns.
    """
    fields = {"table"} & type(model).model_fields.keys()
    if isinstance(model, RowsIn):
        fields.add("subject")
    if isinstance(model, Window | DatePoint | During):
        fields.add("per")
    return fields


def _read(snapshot: KnowledgeSnapshot, spec: QuerySpec, *, scope_refs: bool = False) -> list[str]:
    """The tables the answer's figures and groups are read from, in order; with
    `scope_refs`, the tables its conditions, nested figures and windows read too. Never
    the tables a term it assumed or a question back refers to."""
    metrics = {m.id: m for m in snapshot.metrics}
    tables: list[str] = [spec.records_from.table] if spec.records_from is not None else []
    for measure in spec.measures:
        metric = metrics.get(measure.metric) if measure.metric else None
        tables += [t for t in (metric.table if metric else measure.table,) if t]
        below = measure.divide_by or (metric.divide_by if metric else None)
        if below and below in metrics:
            tables.append(metrics[below].table)
    tables += [d.table for d in spec.dimensions if d.table and d.table != "over"]
    if scope_refs:
        # Filters, nested measures and windows also read a scope, even when they
        # contribute no output column.
        def visit(value: Any) -> None:
            # What a term refers to (an assumed term, a question back's options) is no
            # table read: a term naming every member would hide the one a spec reads.
            if isinstance(value, TermRef | AssumedTerm | Clarification):
                return
            if isinstance(value, BaseModel):
                for field in _table_fields(value):
                    ref = getattr(value, field)
                    if isinstance(ref, str):
                        tables.append(ref)
                for _, child in value:
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(spec)
    return list(dict.fromkeys(t for t in tables if t != "over"))


def _named(table_id: str, others: list[str], snapshot: KnowledgeSnapshot, words: str) -> bool:
    """Whether the question's words name the table: its name, or a word of it the
    others' names lack."""
    table = snapshot.table(table_id)
    if table.name.lower() in words:
        return True
    theirs = {w for o in others for w in name_words(snapshot.table(o).name)}
    return any(w in words for w in name_words(table.name) if w not in theirs and len(w) > 2)


def _marks(table_id: str, others: list[str], snapshot: KnowledgeSnapshot) -> list[str]:
    """The words of a table's name and label that tell it from `others`: none of theirs,
    and in none of their labels written without spaces (a label spaced another way)."""
    table = snapshot.table(table_id)
    theirs = {w for o in others for w in name_words(snapshot.table(o).name)}
    written = [re.sub(r"\s+", "", snapshot.table(o).label.lower()) for o in others]
    minimum = 1 if policy().flow else 2
    own = [w for w in name_words(table.name) if w not in theirs and len(w) > minimum]
    own += [
        w
        for w in name_words(table.label)
        if len(w) > 1 and w not in theirs and not any(w in label for label in written)
    ]
    return list(dict.fromkeys(own))


# Two-letter English words a lower-case region or country mark may be read as.
ENGLISH_WORDS = frozenset(
    [
        "am",
        "an",
        "as",
        "at",
        "be",
        "by",
        "do",
        "go",
        "he",
        "if",
        "in",
        "is",
        "it",
        "me",
        "my",
        "no",
        "of",
        "on",
        "or",
        "so",
        "to",
        "up",
        "us",
        "we",
    ]
)
# What makes "us" the pronoun: a verb or a preposition right before it.
PRONOUN_BEFORE = (
    r"\b(?:show|tell|give|send|help|let|get|bring|email|for|to|with|of|from|about|by)\s+$"
)


def _mentioned(mark: str, words: str, original: str = "") -> bool:
    if len(mark) == 2 and mark.isascii():
        if not mark.isalpha():
            return re.search(rf"(?<![a-z0-9_]){re.escape(mark)}(?![a-z0-9_])", words) is not None
        # Lower-casing loses the difference between an abbreviation and a word
        # ("show us", "it", "in"). A mark counts when it is written as one: in capitals
        # (in a sentence not all in capitals), beside a region word, or in a question
        # written in Hangul (a Latin two-letter word there is an abbreviation: "us 고객
        # 수"). "us" after a verb or preposition is the pronoun first ("tell us region…").
        # In lower case in an English sentence: a mark that is no English word ("eu",
        # "kr") counts; "us" counts unless a verb or preposition makes it the pronoun
        # ("show us", "for us"); another English word ("in", "it") cannot be told from
        # the word and replaces no choice.
        hangul = re.search(r"[가-힣]", original) is not None
        # A sentence all in capitals says nothing by its case.
        shouting = original.upper() == original
        boundary = rf"(?<![a-zA-Z0-9_]){re.escape(mark)}(?![a-zA-Z0-9_])"
        for match in re.finditer(boundary, original, re.IGNORECASE):
            before, after = original[: match.start()].lower(), original[match.end() :].lower()
            if match.group() == mark.upper() and not shouting:
                return True
            if mark == "us" and re.search(PRONOUN_BEFORE, before):
                continue
            if (
                re.search(r"\b(?:region|지역|리전)\s*[:=]?\s*$", before)
                or re.match(r"\s+(?:region\b|지역|리전)", after)
                or hangul
                or mark not in ENGLISH_WORDS
                or mark == "us"
            ):
                return True
        return False
    return mark in words


def _words_of(snapshot: KnowledgeSnapshot, table_id: str) -> set[str]:
    table = snapshot.table(table_id)
    return {w for w in [*name_words(table.name), *name_words(table.label)] if len(w) > 2}


def named_values(
    snapshot: KnowledgeSnapshot,
    words: str,
    spec: QuerySpec | None = None,
    original: str | None = None,
) -> set[tuple[str, str, str]]:
    """(table, column, value) the question names a value by: the refers of the project's
    terms it says or its spec used, and its spec's conditions of one value or a list."""
    used = set(spec.used_terms) if spec else set()
    refs = {
        (ref.table, ref.column, value)
        for term in snapshot.terms
        if term.term in used
        or any(
            w.strip()
            and (
                _mentioned(w.lower(), words, original)
                if original is not None
                else w.lower() in words
            )
            for w in [term.term, *term.synonyms]
        )
        for ref in term.refers
        if ref.table and ref.column
        for value in ref.values
    }

    def conditions(found: Any) -> None:
        if isinstance(found, dict):
            if {"table", "column", "op", "value"} <= found.keys() and found["op"] in ("=", "in"):
                values = found["value"] if isinstance(found["value"], list) else [found["value"]]
                refs.update((found["table"], found["column"], str(v)) for v in values)
            for value in found.values():
                conditions(value)
        elif isinstance(found, list):
            for value in found:
                conditions(value)

    if spec is not None:
        conditions(json.loads(spec.model_dump_json()))
    return refs


def _scoped(
    snapshot: KnowledgeSnapshot, ids: list[str], refs: set[tuple[str, str, str]]
) -> set[str]:
    """The members whose measured scope value (knowledge/discriminator.py) the question
    names: a term's or a condition's table, column and value."""
    return {
        i
        for i in ids
        for v in snapshot.table(i).scope_values
        if (v.table, v.column, v.value) in refs
    }


def _picked(
    snapshot: KnowledgeSnapshot,
    ids: list[str],
    words: str,
    termed: set[str],
    scoped: set[str] | None = None,
    original: str = "",
) -> list[str]:
    """The members of a family the question picks: the one a term it used refers to, or
    its words name (the table's name, or a word of its name or label the others lack);
    else the several a word of theirs fewer than all members have (a game two of them
    belong to); else none. A term picks only through what it refers to, never through
    the words of its meaning; a code value a term or a condition names picks the member
    measured to hold it (`scoped`), after those."""
    # A term referring to every member (a service's name over its region copies) picks
    # none of them: the question's words may still.
    termed = set() if set(ids) <= termed else termed
    one = [
        i
        for i in ids
        if i in termed
        or _mentioned(snapshot.table(i).name.lower(), words, original)
        or any(
            _mentioned(w, words, original) for w in _marks(i, [o for o in ids if o != i], snapshot)
        )
    ]
    if len(one) == 1:
        return one
    # Failing a person's term and the question's words, a value it names that a member
    # was measured to hold (its scope value), one member's alone.
    measured = sorted((scoped or set()) & set(ids))
    if not one and len(measured) == 1:
        return measured
    common = set.intersection(*(_words_of(snapshot, i) for i in ids))
    some = [i for i in ids if any(w in words for w in _words_of(snapshot, i) - common)]
    return some if 0 < len(some) < len(ids) else []


def _termed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The tables a term the spec used points at."""
    return {
        ref.table
        for term in snapshot.terms
        if term.term in spec.used_terms
        for ref in term.refers
        if ref.table
    }


def _defaults(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, str]]:
    """Family member -> (the family's default table, the term that makes it one)."""
    found: dict[str, tuple[str, str]] = {}
    for family in table_families(snapshot.tables):
        ids = {t.id for t in family}
        named = [
            (ref.table, term.term)
            for term in snapshot.terms
            if term.default_scope
            for ref in term.refers
            if ref.table in ids
        ]
        if len(named) == 1:  # more than one is refused where a person sets it (edit.py)
            found.update({i: (named[0][0], named[0][1]) for i in ids})
    return found


def alike_tables(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> list[Note]:
    """For each table the answer reads that shares its label or its structure with others
    the question does not tell it apart from, a note naming them (table.alike); the
    family's default, read for a question naming none, says it is (table.default_scope)."""
    groups = {t.id: g for g in alike_groups(snapshot.tables) for t in g}
    if not groups:
        return []
    words = (question or "").lower()
    termed = _termed(snapshot, spec)
    defaults = _defaults(snapshot)
    shown = note_names(snapshot)
    said: list[Note] = []
    for table_id in _read(snapshot, spec):
        group = groups.get(table_id)
        if group is None or table_id in spec.combined:
            # Read combined with its family: the plan says so (table.combined).
            continue
        others = [t.id for t in group if t.id != table_id]
        if _picked(snapshot, [t.id for t in group], words, termed, original=question or "") == [
            table_id
        ]:
            continue
        others_said = ", ".join(shown[o] for o in others)
        if defaults.get(table_id, ("", ""))[0] == table_id:
            term = defaults[table_id][1]
            said.append(
                note("table.default_scope", table=shown[table_id], others=others_said, term=term)
            )
            continue
        said.append(note("table.alike", table=shown[table_id], others=others_said))
    return said


def _retarget(snapshot: KnowledgeSnapshot, spec: QuerySpec, old: str, new: str) -> QuerySpec | None:
    """`spec` reading table `new` where it read `old`, its twin: each reference to the
    table, and each of its metrics as the twin's of the same name. None when the twin
    lacks one of them: then it is not the same question of another scope."""
    metrics = {m.id: m for m in snapshot.metrics}
    mapped: dict[str, str] = {}

    def metric_to(metric_id: str) -> str:
        metric = metrics.get(metric_id)
        if metric is None or metric.table != old:
            return metric_id
        if metric_id in mapped:
            if not mapped[metric_id]:
                raise LookupError(metric_id)
            return mapped[metric_id]
        # A metric name alone isn't a mapping. Every calculation field must agree,
        # including the denominator's corresponding definition and time semantics.
        mapped[metric_id] = ""  # reject cycles rather than guessing a denominator
        denominator = metric_to(metric.divide_by) if metric.divide_by else None
        candidates = [
            m.id
            for m in snapshot.metrics
            if m.table == new
            and m.name == metric.name
            and m.aggregation == metric.aggregation
            and m.target_column == metric.target_column
            and m.filters == metric.filters
            and m.time_column == metric.time_column
            and m.time_semantics == metric.time_semantics
            and m.divide_by == denominator
            and m.status == metric.status
        ]
        if len(candidates) != 1:
            raise LookupError(metric_id)
        mapped[metric_id] = candidates[0]
        return candidates[0]

    def moved(value: Any) -> Any:
        if isinstance(value, BaseModel):
            if (
                getattr(value, "table", None) == old
                and isinstance(column := getattr(value, "column", None), str)
                and column
            ):
                old_columns = {c.name: c.type for c in snapshot.table(old).columns}
                new_columns = {c.name: c.type for c in snapshot.table(new).columns}
                if column not in old_columns or new_columns.get(column) != old_columns[column]:
                    raise LookupError(column)
            table_fields = _table_fields(value)
            updates = {}
            for key, child in value:
                if key in table_fields and child == old:
                    updates[key] = new
                elif key in {"metric", "divide_by"} and isinstance(child, str):
                    updates[key] = metric_to(child)
                else:
                    updates[key] = moved(child)
            return value.model_copy(update=updates)
        if isinstance(value, list):
            return [moved(v) for v in value]
        return value

    try:
        return QuerySpec.model_validate(moved(spec).model_dump(mode="json"))
    except LookupError:
        return None


# A pick of every member at once (the option "범위마다 따로 보기"), as the conversation
# carries it (conversation_state.chosen_of): EACH and the members, comma-joined.
EACH = "each:"


def _ask(term: str, ids: list[str], shown: dict[str, str], each: bool = False) -> Clarification:
    """Which of `ids` the question means, asked back, each an option; `each`: one more,
    every member's figure apart, never summed (a figure per member is right for every
    aggregation; a total across members is not one, a person counted in two)."""
    options = [
        Option(
            label=shown[i],
            description=asked("table_rows", options="", word=shown[i]),
            refers=[TermRef(table=i)],
        )
        for i in ids
    ]
    if each and len(ids) > 1:
        options.append(
            Option(
                label=asked("each_scope", options=""),
                description=asked("each_scope_description", options=""),
                refers=[TermRef(table=i) for i in ids],
            )
        )
    return Clarification(
        kind="choice",
        term=term,
        question=asked("range", options=", ".join(shown[i] for i in ids)),
        options=options,
    )


def _each_spec(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table_id: str,
    ids: list[str],
    shown: dict[str, str],
) -> QuerySpec | None:
    """`spec`'s figures once per member of the family, each labelled with its member, side
    by side: where every figure is of the member read and nothing else of the spec is
    (no breakdown, condition, ranking or figure made of others on it). None: not so."""
    metrics = {m.id: m for m in snapshot.metrics}

    def of(m: Any) -> str | None:
        metric = metrics.get(m.metric) if m.metric else None
        return metric.table if metric else m.table

    if (
        spec.over is not None
        or spec.funnel is not None
        or spec.top is not None
        or spec.top_per_group is not None
        or any(d.table == table_id for d in spec.dimensions)
        or any(f.table == table_id for f in spec.filters)
        or any(m.derive is not None or of(m) != table_id for m in spec.measures)
    ):
        return None
    measures = []
    for member in ids:
        moved = spec if member == table_id else _retarget(snapshot, spec, table_id, member)
        if moved is None:
            return None
        measures += [
            m.model_copy(update={"label": f"{m.label} ({shown[member]})"}) for m in moved.measures
        ]
    return spec.model_copy(update={"measures": measures})


def family_choice(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None = None,
    chosen: Sequence[str] = (),
    *,
    probe: Probe | None = None,
    said: list[Note] | None = None,
) -> tuple[QuerySpec, Clarification | None]:
    """The spec reading the member of each family its question picked (_picked) or,
    picking none, the one the person picked earlier in the conversation (`chosen`), else
    the family's default; otherwise the question to ask back, the members it narrowed to
    (or all) its options. A spec reading several members is left as it asks. `chosen`
    holds only members of the snapshot given, which is the person's view: a choice never
    reaches a table their scope keeps from them."""
    families = {t.id: f for f in table_families(snapshot.tables) for t in f}
    if not families:
        return spec, None
    words = (question or "").lower()
    termed = _termed(snapshot, spec)
    refs = named_values(snapshot, words, spec, question or "")
    defaults = _defaults(snapshot)
    partitioned = confirmed(snapshot)
    timed = time_partitioned(snapshot)
    shown = note_names(snapshot)
    for table_id in _read(snapshot, spec, scope_refs=policy().flow):
        family = families.get(table_id)
        if family is None:
            continue
        ids = [t.id for t in family]
        read = _read(snapshot, spec, scope_refs=policy().flow)
        if table_id not in read:
            continue  # An earlier correction already moved this reference.
        selected = _chosen_of(ids, chosen)
        if sum(i in read for i in ids) > 1:
            # A model mixing a selected metric with another member's filter is not
            # a multi-region user request. Explicitly named multiple members and
            # the "each" choice continue to work.
            if (
                not policy().flow
                or selected is None
                or selected.startswith(EACH)
                or all_scopes(words)
            ):
                continue
            explicit = [
                i
                for i in ids
                if any(
                    _mentioned(w, words, question or "")
                    for w in _marks(i, [o for o in ids if o != i], snapshot)
                )
                or _mentioned(snapshot.table(i).name.lower(), words, question or "")
            ]
            if len(explicit) > 1:
                continue
            target = explicit[0] if explicit else selected
            for old in [i for i in ids if i in read and i != target]:
                changed = _retarget(snapshot, spec, old, target)
                if changed is None:
                    return spec, _ask(shown[old], ids, shown)
                spec = changed
            continue
        picked = _picked(snapshot, ids, words, termed, _scoped(snapshot, ids, refs), question or "")
        if policy().flow and selected is not None:
            # A model's used_terms/filters cannot overwrite the person's selection.
            user_terms = {
                ref.table
                for term in snapshot.terms
                if any(
                    w.strip() and _mentioned(w.lower(), words, question or "")
                    for w in [term.term, *term.synonyms]
                )
                for ref in term.refers
                if ref.table
            }
            picked = _picked(
                snapshot,
                ids,
                words,
                user_terms,
                _scoped(snapshot, ids, named_values(snapshot, words, original=question or "")),
                question or "",
            )
        if (
            table_id in timed
            and selected is None
            and not any(
                _mentioned(snapshot.table(i).name.lower(), words, question or "") for i in ids
            )
        ):
            # One table cut by time (time_partitions): a period the question says picks
            # rows, read across the members, never a member by the words of its label
            # ("2023년" is in "2023년 1월 결제" and eleven more).
            picked = []
        if not picked and selected is None and table_id not in partitioned:
            # A value the question names (or its default filter) held by one member only,
            # known whole or measured (value_probe): that member, said why. Not of a
            # family confirmed one population in parts: its members are read combined
            # with the value's condition (below), the figure whole whichever holds it;
            # one member read for it would be a part the gate refuses (family_gate).
            held = one_holder(snapshot, ids, refs, question or "", probe, spec)
            if held is not None:
                picked = [held[0]]
                if said is not None:
                    said.append(
                        note(
                            "table.picked_by_value",
                            table=shown[held[0]],
                            others=", ".join(shown[i] for i in ids if i != held[0]),
                            column=held[1],
                            value=held[2],
                        )
                    )
        if picked == [table_id]:
            continue
        if (
            policy().flow
            and selected is None
            and not picked
            and table_id not in _read(snapshot, spec)
            and _joins_decide(
                snapshot,
                table_id,
                ids,
                set(read),
                {
                    t.id
                    for t in snapshot.tables
                    if t.id in read
                    and (
                        t.id in termed
                        or t.id in chosen
                        or _mentioned(t.name.lower(), words, question or "")
                    )
                }
                if table_id in defaults
                else None,
            )
        ):
            continue
        target = picked[0] if len(picked) == 1 else None
        if policy().flow and all_scopes(words):
            target = EACH + ",".join(ids)
        if target is None and not picked:
            target = _chosen_of(ids, chosen)
        if target is None and not picked and table_id in partitioned:
            # One population in parts, no part named: all of them, combined.
            from core.query.partitioned_scope import primary_tables

            roots = primary_tables(snapshot, spec)
            # A joined parent's counterpart is verified by the plan, not counted
            # as a second independent population.
            if (
                table_id not in roots
                and any(root in partitioned for root in roots)
                and _joins_decide(snapshot, table_id, ids, set(read), None)
            ):
                continue
            if table_id not in spec.combined:
                spec = spec.model_copy(update={"combined": [*spec.combined, table_id]})
            continue
        if target is not None and target.startswith(EACH):
            # Every member apart, as the person picked: a figure per member, labelled.
            apart = _each_spec(snapshot, spec, table_id, ids, shown)
            if apart is not None:
                return apart, None
            target = None
        if target is None and not picked and table_id in defaults:
            target = defaults[table_id][0]
        if target == table_id:
            continue
        moved = _retarget(snapshot, spec, table_id, target) if target else None
        if moved is not None:
            spec = moved
            continue
        term = next((m.label for m in spec.measures if m.label), shown[table_id])
        options = picked if len(picked) > 1 else ids
        each = _each_spec(snapshot, spec, table_id, options, shown) is not None
        return spec, _ask(term, options, shown, each=each)
    return spec, None


def _stem(family: list[TableKnowledge]) -> list[str]:
    """The words every member's label shares when what each label has beyond them holds
    that member's own mark ("KC 라이선스(EU)", "KC 라이선스(US)": kc, 라이선스): the family's
    own name, in the first label's order. A member's mark is a word of its table name no
    other member's name has (kme_profiles_eu: eu); a label may say more beside it ("KME
    등록 프로파일(US)": 등록), so a relabel adding a qualifier keeps the family's name
    (U review No 14). None: a member without a label, a label whose own words hold no
    mark of its member (labels apart otherwise), or no shared word."""
    labels = [name_words(t.label) for t in family]
    if not all(labels):
        return []
    common = set.intersection(*(set(words) for words in labels))
    names = [set(name_words(t.name)) for t in family]
    for i, words in enumerate(labels):
        own = set(words) - common
        if len(own) == 1:
            continue  # apart by its one mark
        marks = names[i] - set().union(*(n for j, n in enumerate(names) if j != i))
        if not own & marks:
            return []
    return [w for w in dict.fromkeys(labels[0]) if w in common and len(w) > 1]


def family_asked(
    snapshot: KnowledgeSnapshot, question: str, chosen: Sequence[str] = ()
) -> Clarification | None:
    """Before any spec is written, the question family_choice would ask back of a question
    that names a family by its own name (_stem: every word its members' labels share)
    and no member of it, which knowledge alone decides: the family is no population in
    parts, has no default and no member picked earlier (`chosen`), the question says not
    all of them (all_scopes), names no member, no term or value that picks one (_picked),
    and no other table whose label holds the family's name in more words. None when it
    names none, or more than one such family (a spec decides then, family_choice after
    it, as before)."""
    words = question.lower()
    if not words or all_scopes(words):
        return None
    families = table_families(snapshot.tables)
    if not families:
        return None
    partitioned = confirmed(snapshot)
    defaults = _defaults(snapshot)
    refs = named_values(snapshot, words, original=question)
    termed = {
        ref.table
        for term in snapshot.terms
        if any(
            w.strip() and _mentioned(w.lower(), words, question)
            for w in [term.term, *term.synonyms]
        )
        for ref in term.refers
        if ref.table
    }
    asked: list[tuple[list[str], list[str]]] = []
    for family in families:
        ids = [t.id for t in family]
        if any(i in partitioned or i in defaults for i in ids) or _chosen_of(ids, chosen):
            continue
        stem = _stem(family)
        if not stem or not all(_mentioned(w, words, question) for w in stem):
            continue
        longer = any(
            t.id not in ids
            and set(stem) < set(own := name_words(t.label))
            and all(_mentioned(w, words, question) for w in own)
            for t in snapshot.tables
        )
        if longer or _picked(snapshot, ids, words, termed, _scoped(snapshot, ids, refs), question):
            continue
        if one_holder(snapshot, ids, refs, question, None) is not None:
            continue  # a value it names is held by one member: the spec reads it
        asked.append((stem, ids))
    if len(asked) != 1:
        return None
    [(stem, ids)] = asked
    return _ask(" ".join(stem), ids, note_names(snapshot))


def family_gate(
    snapshot: KnowledgeSnapshot,
    question: str,
    tables: set[str],
    used_terms: list[str] | None = None,
    chosen: Sequence[str] = (),
    *,
    spec: QuerySpec | None = None,
    probe: Probe | None = None,
) -> tuple[Clarification | None, Note | None]:
    """For an answer any path gave (QuerySpec, Ontop, SQL a model wrote), from the tables
    its SQL read: the question to ask back when it read one member of a family that the
    question did not pick (_picked: a term it used or names refers to it, its words name
    it), that the tables it read joining it do not decide (each joins it and no other
    member: one game's own table; in a family with a default, one the question picked
    too), and that is not the family's default; the members the question narrowed to (or
    all) its options. Else the default's note when it read the
    default for a question naming none. The one decision every path's answer passes.

    It decides as family_choice did: the values named are the question's, its `spec`'s
    conditions and the default filters the question keeps; a member that alone holds one
    of them (one_holder, known whole or measured by `probe`) is the question's pick. A
    family confirmed one population in parts is read combined either way."""
    families = {t.id: f for f in table_families(snapshot.tables) for t in f}
    words = (question or "").lower()
    used = set(used_terms or [])
    termed = {
        ref.table
        for term in snapshot.terms
        if term.term in used
        or any(
            w.strip() and _mentioned(w.lower(), words, question)
            for w in [term.term, *term.synonyms]
        )
        for ref in term.refers
        if ref.table
    }
    refs = named_values(snapshot, words, spec, original=question)
    defaults = _defaults(snapshot)
    partitioned = confirmed(snapshot)
    # A table cut by time read for the plan's period: only the members it overlaps were
    # read (plan/combined.py), a part of the family by design, not a pick to ask about.
    timed = time_partitioned(snapshot) if spec is not None and spec.period is not None else set()
    shown = note_names(snapshot)
    said: Note | None = None
    for table_id in sorted(tables):
        family = families.get(table_id)
        if family is None or table_id in timed:
            continue
        ids = [t.id for t in family]
        if sum(i in tables for i in ids) > 1:
            selected = _chosen_of(ids, chosen)
            explicit = [
                i
                for i in ids
                if any(
                    _mentioned(w, words, question)
                    for w in _marks(i, [o for o in ids if o != i], snapshot)
                )
                or _mentioned(snapshot.table(i).name.lower(), words, question)
            ]
            if (
                policy().flow
                and selected is not None
                and not selected.startswith(EACH)
                and len(explicit) < 2
                and not all_scopes(words)
            ):
                return _ask(shown[table_id], ids, shown), None
            continue
        picked = _picked(snapshot, ids, words, termed, _scoped(snapshot, ids, refs), question)
        if policy().flow and _chosen_of(ids, chosen) is not None:
            user_terms = {
                ref.table
                for term in snapshot.terms
                if any(
                    w.strip() and _mentioned(w.lower(), words, question)
                    for w in [term.term, *term.synonyms]
                )
                for ref in term.refers
                if ref.table
            }
            picked = _picked(
                snapshot, ids, words, user_terms, _scoped(snapshot, ids, refs), question
            )
        if picked == [table_id]:
            continue
        if not picked and _chosen_of(ids, chosen) == table_id and not all_scopes(words):
            # The member the person picked earlier in the conversation: said, not asked.
            said = note("table.chosen_before", table=shown[table_id])
            continue
        others = [i for i in ids if i != table_id]
        if _joins_decide(
            snapshot,
            table_id,
            ids,
            tables,
            {
                t.id
                for t in snapshot.tables
                if t.id in tables
                and (
                    t.id in termed or t.id in chosen or _mentioned(t.name.lower(), words, question)
                )
            }
            if table_id in defaults
            else None,
        ):
            # Reached through tables it read that join it and no other member (a game's own
            # character table to that game's user master, for its rules): they decided it.
            # One joining several members (a fact across games) decides nothing.
            continue
        if not picked and table_id in partitioned:
            # A part of one population read for a question naming none: not the figure
            # asked, and not a choice to ask back (their rows together are).
            parts = [i for i in partitioned[table_id] if i not in tables]
            return None, note(
                "table.partition_part",
                table=shown[table_id],
                others=", ".join(shown[o] for o in parts),
            )
        if not picked and table_id not in partitioned:
            # A value the question (its spec, a default it keeps) names that this member
            # alone holds: picked by it, as family_choice picked it (table.picked_by_value).
            held = one_holder(snapshot, ids, refs, question, probe, spec)
            if held is not None and held[0] == table_id:
                continue
        if not picked and defaults.get(table_id, ("", ""))[0] == table_id:
            said = note(
                "table.default_scope",
                table=shown[table_id],
                others=", ".join(shown[o] for o in others),
                term=defaults[table_id][1],
            )
            continue
        return _ask(shown[table_id], picked if len(picked) > 1 else ids, shown), None
    return None, said


def _joins_decide(
    snapshot: KnowledgeSnapshot,
    parent: str,
    family: list[str],
    read: set[str],
    explicit: set[str] | None,
) -> bool:
    """The same unambiguous existing join proof before compilation and after SQL.

    A child that joins two family members cannot determine which scope was intended.
    When a project has a default, only an explicit child selection can override it.
    """
    children = {
        j.child_table
        for j in snapshot.joins
        if j.parent_table == parent
        and j.child_table in read - set(family)
        and (explicit is None or j.child_table in explicit)
    }
    return bool(children) and all(
        not any(
            j.child_table == child and j.parent_table in set(family) - {parent}
            for j in snapshot.joins
        )
        for child in children
    )


def selected_conflict(
    snapshot: KnowledgeSnapshot, question: str, tables: set[str], chosen: Sequence[str]
) -> Clarification | None:
    """Only enforce families actually selected. Unrelated/common tables stay available."""
    related = {
        t.id
        for family in table_families(snapshot.tables)
        if _chosen_of([t.id for t in family], chosen) is not None
        for t in family
    }
    asked, _ = family_gate(snapshot, question, tables & related, chosen=chosen)
    return asked


def _chosen_of(ids: list[str], chosen: Sequence[str]) -> str | None:
    """The member of a family (`ids`) picked earlier in the conversation, the latest; or
    EACH, its members joined, where every member apart was."""
    for c in reversed(chosen):
        if c in ids or (c.startswith(EACH) and set(c.removeprefix(EACH).split(",")) <= set(ids)):
            return c
    return None


def chosen_notes(
    snapshot: KnowledgeSnapshot, notes: list[Note], tables: set[str], chosen: Sequence[str]
) -> list[Note]:
    """The answer's notes with a family member read because the person picked it earlier
    in the conversation said so (table.chosen_before), in place of what the compilers say
    of a member the question did not name (table.alike, table.default_scope)."""
    families = {t.id: [m.id for m in f] for f in table_families(snapshot.tables) for t in f}
    shown = note_names(snapshot)
    picks = {t: _chosen_of(families[t], chosen) for t in sorted(tables) if t in families}
    used = [t for t, c in picks.items() if c == t]
    apart = [t for t, c in picks.items() if c is not None and c.startswith(EACH)]
    if not used and not apart:
        return notes
    named = {shown[t] for t in [*used, *apart]}
    kept = [
        n
        for n in notes
        if not (n.code in ("table.alike", "table.default_scope") and n.params.get("table") in named)
    ]
    said = [note("table.chosen_before", table=shown[t]) for t in used]
    if apart:
        said.append(note("table.each", tables=", ".join(shown[t] for t in apart)))
    return [*kept, *(n for n in said if n not in kept)]
