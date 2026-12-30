"""What a text's containment matched, read over the rows the answer counts.

A `like` of one term contained ('%diabetes%') is read as that term's word (query/words.py), so
"Prediabetes" is not counted for "diabetes". The values the term is in are read over the same rows
as the answer (its other conditions, period, joins and the person's rules: the spec compiled with
the column as its breakdown): the values holding the term as a word are said
(filter.matched_values); where some hold it only inside a longer word, the question is asked back
with a count for each reading (counted by the spec itself, each time with the values as an exact
list), the values of each listed, so the person can also narrow further. Picked, the reply is the
exact list (chosen_values). Counted with prediabetes, "당뇨병 환자" would be several times the
patients meant.
"""

import json
from collections.abc import Callable, Sequence

from core.query.asked_words import asked
from core.query.notes import Note, note
from core.query.spec import (
    Clarification,
    Condition,
    ConditionTree,
    Dimension,
    Measure,
    Option,
    QuerySpec,
    TermRef,
)
from core.query.words import contained_term, in_another_number, is_word_of

# A probe past this many distinct values is not read whole: the answer stands as compiled
# (the term as a word), never a reading of part of the values.
PROBE_MOST = 1000
# The values an option or a note lists; past it, how many more.
SHOWN = 20
# A picked reading, as the conversation's choices carry it (conversation_state.chosen_of).
VALUES = "values:"

RunSpec = Callable[[QuerySpec], list[list[str | None]] | None]


def chosen_marker(ref: TermRef, term: str) -> str:
    """A picked reading as the conversation carries it: the term it was asked of (the
    question back's, contained_term's form), its table and column, the values picked."""
    return VALUES + json.dumps(
        [term.strip().lower(), ref.table, ref.column, sorted(ref.values)], ensure_ascii=False
    )


def _picked(chosen: Sequence[str]) -> dict[tuple[str, str, str], list[str]]:
    """(term, table, column) -> the values picked for that term. A reading picked for one
    term is never another's on the same column."""
    found: dict[tuple[str, str, str], list[str]] = {}
    for c in chosen:
        if not c.startswith(VALUES):
            continue
        try:
            term, table, column, values = json.loads(c[len(VALUES) :])
        except ValueError, TypeError:
            continue
        found[(str(term), str(table), str(column))] = [str(v) for v in values]
    return found


def _likes(spec: QuerySpec) -> list[tuple[int | None, int, Condition]]:
    """Each like of one term contained: (its measure's index or None for the spec's, its
    index among those filters, the condition). A like inside a tree (cond.tree) is none
    of them: its values are read over rows the rest of its tree chooses, not over the
    answer's rows without it, and it is left as written."""
    lists: list[tuple[int | None, list[Condition | ConditionTree]]] = [
        (None, spec.filters),
        *((m, measure.filters) for m, measure in enumerate(spec.measures)),
    ]
    return [
        (m, i, c)
        for m, filters in lists
        for i, c in enumerate(filters)
        if isinstance(c, Condition)
        and c.op == "like"
        and isinstance(c.value, str)
        and contained_term(c.value)
    ]


def _with(spec: QuerySpec, at: tuple[int | None, int], condition: Condition | None) -> QuerySpec:
    """`spec` with the condition at `at` replaced (None: taken out)."""
    m, i = at
    if m is None:
        filters = list(spec.filters)
        filters[i : i + 1] = [condition] if condition is not None else []
        return spec.model_copy(update={"filters": filters})
    measures = list(spec.measures)
    own = list(measures[m].filters)
    own[i : i + 1] = [condition] if condition is not None else []
    measures[m] = measures[m].model_copy(update={"filters": own})
    return spec.model_copy(update={"measures": measures})


def chosen_values(spec: QuerySpec, chosen: Sequence[str]) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each like the person answered a reading of earlier read as the values
    they picked, said; as it was otherwise."""
    picked = _picked(chosen)
    notes: list[Note] = []
    for m, i, c in reversed(_likes(spec)):
        values = picked.get((contained_term(str(c.value)) or "", c.table or "", c.column))
        if not values:
            continue
        exact = c.model_copy(update={"op": "in", "value": values})
        spec = _with(spec, (m, i), exact)
        notes.append(note("filter.matched_picked", pattern=str(c.value), values=_listed(values)))
    return spec, notes


def _listed(values: list[str], *, display: bool = False) -> str:
    shown = ", ".join(values[:SHOWN])
    if len(values) <= SHOWN:
        return shown
    more = len(values) - SHOWN
    return shown + (
        asked("more_values", options="", count=str(more)) if display else f" 외 {more}개"
    )


# A breakdown of at most this many groups is said group by group in an option's count.
GROUPS_SAID = 6


def _figure(rows: list[list[str | None]] | None) -> str:
    """One answer's figure: its value when it is one, each group's when a breakdown of a
    few groups ("F 3, M 3"), else how many rows it has."""
    if rows is None:
        return "?"
    if len(rows) == 1 and len(rows[0]) == 1:
        return str(rows[0][0])
    if rows and len(rows) <= GROUPS_SAID and all(len(r) == 2 for r in rows):
        return ", ".join(f"{r[0]} {r[1]}" for r in rows)
    return asked("result_rows", options="", count=str(len(rows)))


# A reading sent back once with the values its containment matched (answer.py): the
# question's own words read against the data's values, an exact list of those it means.
SENT_BACK = (
    "조건 {conditions}이(가) 이 컬럼에서 측정한 값 가운데 맞은 값입니다(카탈로그에 값 목록이 "
    "없어도 이 값들은 데이터에 있습니다). 질문이 뜻하는 값만 골라 그 값들을 그대로 나열한 "
    "조건(op in)으로 다시 답하세요. 질문의 말이 여러 낱말이면(예: 2형과 당뇨처럼 종류와 "
    "대상) 조건에 빠진 말까지 이 값들로 걸러 모두에 맞는 값만 고르세요. 모두가 질문이 뜻하는 "
    "값이면 같은 조건으로 답하세요."
)


def sent_back(seen: list[tuple[str, list[str]]]) -> str | None:
    """What a reading is sent back with: each containment matching more than one value,
    with those values; None when none does (one value read is the one meant)."""
    many = [(p, v) for p, v in seen if len(v) > 1]
    if not many:
        return None
    said = "; ".join(f"'{p}' → {json.dumps(v[:SHOWN], ensure_ascii=False)}" for p, v in many)
    return SENT_BACK.format(conditions=said)


def _probed(
    spec: QuerySpec, at: tuple[int | None, int], c: Condition, run: RunSpec
) -> list[list[str | None]] | None:
    """The distinct values of the condition's column over the answer's rows (the spec
    without the condition, broken down by the column): their rows, None when not read. A
    condition read by a relationship from the rows counted (`via`) is read by it from them,
    as the spec's others are: of its own table alone there is no such way."""
    m, i = at
    taken = _with(spec, (m, i), None)
    counted = Measure(table=c.table, aggregation="count", label="n")
    if c.via:
        figures = taken.measures if m is None else [taken.measures[m]]
        own = next((x for x in figures if x.derive is None), None)
        counted = own.model_copy(update={"label": "n", "filters": []}) if own else counted
    probe = taken.model_copy(
        update={
            "measures": [counted],
            "dimensions": [Dimension(table=c.table, column=c.column, via=c.via, label="v")],
            "top": None,
            "offset": 0,
            "compare": [],
            "top_per_group": None,
            "time_sense": "unstated",
        }
    )
    if m is not None:
        probe = probe.model_copy(update={"filters": [*probe.filters, *taken.measures[m].filters]})
    return run(probe)


def _held(rows: list[list[str | None]], term: str) -> tuple[list[str], list[str]]:
    """The values holding `term` (whatever its case), and those of them holding it as a
    word. Where some do, a longer number with its digits in it is another one, never a reading
    of it (bay 12, of a question of bay 2)."""
    values = sorted({str(r[0]) for r in rows if r and r[0] is not None})
    held = [v for v in values if term in v.lower()]
    words = [v for v in held if is_word_of(term, v)]
    if words:
        held = [v for v in held if not in_another_number(term, v)]
    return held, words


def fragment_values(
    spec: QuerySpec, run: RunSpec, seen: list[tuple[str, list[str]]] | None = None
) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each like whose term is a word of none of the values holding it (a
    fragment the writer cut out of a word, '%iabetes mellitus type 2%') read as those
    values exactly, said: contained, as written, never a word it is not. As it was
    otherwise (its values not read, or the term a word of some: match_check). `seen`,
    when given, gets each fragment holding more than one value instead, left as it is:
    which of them the question means is the writer's to read again (answer.py), never
    every one taken silently ('%ype 2%' would take type-2 complications too)."""
    notes: list[Note] = []
    for m, i, c in reversed(_likes(spec)):
        term = contained_term(str(c.value))
        assert term is not None
        rows = _probed(spec, (m, i), c, run)
        if rows is None or len(rows) > PROBE_MOST:
            continue
        held, words = _held(rows, term)
        if not held or words:
            continue
        if seen is not None and len(held) > 1:
            seen.append((str(c.value), held))
            continue
        spec = _with(spec, (m, i), c.model_copy(update={"op": "in", "value": held}))
        notes.append(
            note(
                "filter.matched_values",
                column=c.column,
                pattern=str(c.value),
                n=str(len(held)),
                values=_listed(held),
            )
        )
    return spec, notes


def match_check(
    spec: QuerySpec,
    run: RunSpec,
    seen: list[tuple[str, list[str]]] | None = None,
    ask: bool = True,
) -> tuple[list[Note], Clarification | None]:
    """The notes saying what each like of `spec` matched over the answer's rows, and the
    question back when some values hold its term only inside a longer word; nothing when
    its values are not read (a failure, too many: the answer stands as compiled).
    `seen`, when given, gets each like's pattern and every value holding its term. `ask`
    False: never the question back (the values are read again first, answer.py)."""
    notes: list[Note] = []
    for m, i, c in _likes(spec):
        term = contained_term(str(c.value))
        assert term is not None
        rows = _probed(spec, (m, i), c, run)
        if rows is None or len(rows) > PROBE_MOST:
            continue
        held, words = _held(rows, term)
        inside = [v for v in held if v not in words]
        if not held:
            continue
        if seen is not None:
            seen.append((str(c.value), held))
        if not inside or not words or not ask:
            # One reading only (every value holds it as a word, or none: a fragment,
            # fragment_values): said, never asked with fewer than two options.
            notes.append(
                note(
                    "filter.matched_values",
                    column=c.column,
                    pattern=str(c.value),
                    n=str(len(words or held)),
                    values=_listed(words or held),
                )
            )
            continue
        as_words = run(_with(spec, (m, i), c.model_copy(update={"op": "in", "value": words})))
        as_held = run(_with(spec, (m, i), c.model_copy(update={"op": "in", "value": held})))
        ref = TermRef(table=c.table, column=c.column)
        # Two readings, each of values the other is not: words, and words with the
        # values holding the term only inside a longer word.
        options = [
            Option(
                label=asked("whole_word_option", options="", word=term, count=_figure(as_words)),
                description=_listed(words, display=True),
                meaning=f"'{term}'가 낱말로 든 값: {_listed(words)}",
                refers=[ref.model_copy(update={"values": words})],
            ),
            Option(
                label=asked(
                    "substring_option",
                    options="",
                    count=_figure(as_held),
                    values=_listed(inside[:3], display=True),
                ),
                description=_listed(held, display=True),
                meaning=f"'{term}'가 든 모든 값: {_listed(held)}",
                refers=[ref.model_copy(update={"values": held})],
            ),
        ]
        return notes, Clarification(
            kind="choice",
            term=term,
            question=asked(
                "substring", options="", word=term, values=_listed(inside[:3], display=True)
            ),
            options=options,
        )
    return notes, None
