"""What a text's containment matched, read over the rows the answer counts.

A `like` of one term contained ('%diabetes%') is read as that term's word (query/words.py),
so "Prediabetes" is not counted for "diabetes". The values the term is in are read over
the same rows as the answer (its other conditions, period, joins and the person's rules:
the spec compiled with the column as its breakdown, review c550633f2 C6): the values
holding the term as a word are said (filter.matched_values); where some hold it only
inside a longer word, the question is asked back with a count for each reading (counted
by the spec itself, each time with the values as an exact list), the values of each
listed, so the person can also narrow further. Picked, the reply is the exact list
(chosen_values). 2026-10-22, Synthea: "당뇨병 환자" was 35 with prediabetes for 8.
"""

import json
from collections.abc import Callable, Sequence

from core.query.notes import Note, note
from core.query.spec import Clarification, Condition, Dimension, Measure, Option, QuerySpec, TermRef
from core.query.words import contained_term, is_word_of

# A probe past this many distinct values is not read whole: the answer stands as compiled
# (the term as a word), never a reading of part of the values.
PROBE_MOST = 1000
# The values an option or a note lists; past it, how many more.
SHOWN = 20
# A picked reading, as the conversation's choices carry it (conversation_state.chosen_of).
VALUES = "values:"

RunSpec = Callable[[QuerySpec], list[list[str | None]] | None]


def chosen_marker(ref: TermRef) -> str:
    return VALUES + json.dumps([ref.table, ref.column, sorted(ref.values)], ensure_ascii=False)


def _picked(chosen: Sequence[str]) -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for c in chosen:
        if not c.startswith(VALUES):
            continue
        try:
            table, column, values = json.loads(c[len(VALUES) :])
        except ValueError, TypeError:
            continue
        found[(str(table), str(column))] = [str(v) for v in values]
    return found


def _likes(spec: QuerySpec) -> list[tuple[int | None, int, Condition]]:
    """Each like of one term contained: (its measure's index or None for the spec's, its
    index among those filters, the condition)."""
    found = [
        (None, i, c)
        for i, c in enumerate(spec.filters)
        if c.op == "like" and isinstance(c.value, str) and contained_term(c.value)
    ]
    for m, measure in enumerate(spec.measures):
        found += [
            (m, i, c)
            for i, c in enumerate(measure.filters)
            if c.op == "like" and isinstance(c.value, str) and contained_term(c.value)
        ]
    return found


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
        values = picked.get((c.table or "", c.column))
        if not values:
            continue
        exact = c.model_copy(update={"op": "in", "value": values})
        spec = _with(spec, (m, i), exact)
        notes.append(note("filter.matched_picked", pattern=str(c.value), values=_listed(values)))
    return spec, notes


def _listed(values: list[str]) -> str:
    shown = ", ".join(values[:SHOWN])
    return shown + (f" 외 {len(values) - SHOWN}개" if len(values) > SHOWN else "")


def _figure(rows: list[list[str | None]] | None) -> str:
    """One answer's figure: its value when it is one, else how many rows it has."""
    if rows is None:
        return "?"
    if len(rows) == 1 and len(rows[0]) == 1:
        return str(rows[0][0])
    return f"{len(rows)}행"


def match_check(spec: QuerySpec, run: RunSpec) -> tuple[list[Note], Clarification | None]:
    """The notes saying what each like of `spec` matched over the answer's rows, and the
    question back when some values hold its term only inside a longer word; nothing when
    its values are not read (a failure, too many: the answer stands as compiled)."""
    notes: list[Note] = []
    for m, i, c in _likes(spec):
        term = contained_term(str(c.value))
        assert term is not None
        probe = _with(spec, (m, i), None).model_copy(
            update={
                "measures": [Measure(table=c.table, aggregation="count", label="n")],
                "dimensions": [Dimension(table=c.table, column=c.column, label="v")],
                "top": None,
                "offset": 0,
                "compare": [],
                "top_per_group": None,
                "time_sense": "unstated",
            }
        )
        if m is not None:
            probe = probe.model_copy(
                update={"filters": [*probe.filters, *_with(spec, (m, i), None).measures[m].filters]}
            )
        rows = run(probe)
        if rows is None or len(rows) > PROBE_MOST:
            continue
        values = sorted({str(r[0]) for r in rows if r and r[0] is not None})
        held = [v for v in values if term in v.lower()]
        words = [v for v in held if is_word_of(term, v)]
        inside = [v for v in held if v not in words]
        if not held:
            continue
        if not inside:
            notes.append(
                note(
                    "filter.matched_values",
                    column=c.column,
                    pattern=str(c.value),
                    n=str(len(words)),
                    values=_listed(words),
                )
            )
            continue
        as_words = (
            run(_with(spec, (m, i), c.model_copy(update={"op": "in", "value": words})))
            if words
            else [["0"]]
        )
        as_held = run(_with(spec, (m, i), c.model_copy(update={"op": "in", "value": held})))
        ref = TermRef(table=c.table, column=c.column)
        options = [
            *(
                [
                    Option(
                        label=f"'{term}'가 낱말로 든 값만 ({_figure(as_words)})",
                        description=_listed(words),
                        meaning=f"'{term}'가 낱말로 든 값: {_listed(words)}",
                        refers=[ref.model_copy(update={"values": words})],
                    )
                ]
                if words
                else []
            ),
            Option(
                label=f"다른 낱말 안에 든 값까지 ({_figure(as_held)}: {_listed(inside[:3])})",
                description=_listed(held),
                meaning=f"'{term}'가 든 모든 값: {_listed(held)}",
                refers=[ref.model_copy(update={"values": held})],
            ),
        ]
        return notes, Clarification(
            kind="choice",
            term=term,
            question=(
                f"'{term}'가 다른 낱말 안에만 든 값({_listed(inside[:3])})이 있습니다. "
                "어디까지 셀까요? 값을 골라 좁힐 수도 있습니다."
            ),
            options=options,
        )
    return notes, None
