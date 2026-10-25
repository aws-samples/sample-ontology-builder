"""A figure cut at a threshold the data does not state: the other readings of it beside it.

An interpretation writes a figure of "late" or "large" as a comparison of a measure with a
number it chose (`arr_delay > 0`), and says itself when that number is not settled ("지연의
기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다"). Which threshold the business means is
not in the data; answered from the one the model wrote, a question saying none reads one
silently (2026-10-23 flights: "지연된 항공편 비율" read as 0 minutes, 39.49%, where 15
minutes reads 23.71%).

Here, at publish, for each valid metric comparing a measure column with a number its
catalog does not state (the column's source description), the metric's other readings are
added beside it: one per number the catalog states for the column, then those its own
words (its description and unknowns) and the column's interpretation name, and always the
literal reading (0, the comparison of the sign alone), at most MAX_READINGS. Never a
number of a domain's convention written here: the candidates are the knowledge's own
words. Each is the metric with that one number
changed, its label saying it, named by the metric's names too, so the words collide and
the pair is measured (definitions.threshold_pairs) and asked (metric_choice.threshold_choice).
"""

import re

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TableKnowledge

MAX_READINGS = 3
_COMPARED = frozenset({">", ">=", "<", "<="})
_NUMBER = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\d.])")


def _number(value: object) -> float | None:
    if isinstance(value, list) or value is None:
        return None
    try:
        return float(str(value))
    except ValueError:
        return None


def _numbers(texts: list[str]) -> list[float]:
    return [float(n) for t in texts for n in _NUMBER.findall(t or "")]


def _written(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def threshold(metric: MetricKnowledge, table: TableKnowledge) -> tuple[int, float] | None:
    """The one filter of `metric` comparing a measure column with a number (its index, the
    number), when there is one such filter."""
    roles = {c.name: c.role for c in table.columns}
    found = [
        (i, n)
        for i, f in enumerate(metric.filters)
        if f.op in _COMPARED
        and roles.get(f.column) == "measure"
        and (n := _number(f.value)) is not None
    ]
    return found[0] if len(found) == 1 else None


def readings(
    snapshot: KnowledgeSnapshot,
    metric: MetricKnowledge,
    peers: list[MetricKnowledge] | None = None,
) -> list[float]:
    """The other thresholds `metric` may be read at (module docstring), in order. `peers`:
    the knowledge's other metrics (default: the snapshot's); those comparing the same column
    of the table, or a parallel one (parallel: the other side of one measure), give their
    thresholds and their words' numbers too: a column's readings are the measure's,
    whichever figure compares it (2026-10-25 flights v6: a new "출발
    지연 비율" at 0, beside "출발 지연 편수(15분 초과)", got no 15-minute reading and was
    answered without the threshold asked)."""
    table = next((t for t in snapshot.tables if t.id == metric.table), None)
    if table is None or metric.status != "valid":
        return []
    found = threshold(metric, table)
    if found is None:
        return []
    at, value = found
    column = next(c for c in table.columns if c.name == metric.filters[at].column)
    stated = _numbers([column.source_description])
    if value in stated:
        return []  # the catalog states it: the figure is defined
    # The catalog's numbers first, then the interpretation's own words, then the literal.
    said = _numbers([metric.description, *metric.unknowns, column.description])
    alike: list[float] = []
    for other in peers if peers is not None else snapshot.metrics:
        if other.id == metric.id or other.table != metric.table or other.status != "valid":
            continue
        on = threshold(other, table)
        compared = other.filters[on[0]].column if on is not None else None
        if on is not None and (
            compared == column.name or parallel(table, column.name, compared or "")
        ):
            alike += [on[1], *_numbers([other.description, *other.unknowns])]
    candidates = [*stated, *said, *alike, 0.0]
    out: list[float] = []
    for n in candidates:
        if n != value and n not in out:
            out.append(n)
    return out[:MAX_READINGS]


_READING = re.compile(r"^(.+)_at_\d+(?:_\d+)?$")


def _reading_of(name: str) -> str | None:
    """The metric name a reading's name was made from (with_threshold_readings), if it is one."""
    found = _READING.match(name)
    return found.group(1) if found else None


def _published_bases(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None
) -> tuple[list[MetricKnowledge], set[tuple[str, str]]]:
    """The published version's threshold metrics of the tables `snapshot` analysed again,
    on those tables' ids here, that this analysis did not write itself, and the (table,
    name) of every published metric there: a published metric outlives a re-analysis
    (merge), and its readings are made from it as from a new one. Ratios are not: what
    they divide by is the published version's."""
    if published is None:
        return [], set()
    here = {(t.database, t.name): t.id for t in snapshot.tables}
    moved = {
        t.id: here[(t.database, t.name)] for t in published.tables if (t.database, t.name) in here
    }
    names = {(moved[m.table], m.name) for m in published.metrics if m.table in moved}
    own = {(m.table, m.name) for m in snapshot.metrics}
    bases = [
        m.model_copy(update={"table": moved[m.table], "id": f"{moved[m.table]}.{m.name}"})
        for m in published.metrics
        if m.table in moved
        and m.status == "valid"
        and m.divide_by is None
        and (moved[m.table], m.name) not in own
    ]
    return bases, names


def with_threshold_readings(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """`snapshot` with each threshold metric's other readings beside it (module docstring);
    a ratio over one of them is read again over the same denominator. `published`: the
    active version, whose threshold metrics this analysis did not write again (it keeps
    them) are read at their other readings too, unless it holds those already: the same
    metric and column give the same readings whichever run interpreted the table
    (2026-10-24 flights v4: the run that did not write "도착 지연 운항 건수" made no
    15-minute reading of the one it kept)."""
    taken = {m.id for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    bases, held = _published_bases(snapshot, published)
    every = [*snapshot.metrics, *bases]
    named = {(m.table, m.name) for m in every} | held
    added: list[MetricKnowledge] = []
    for metric in every:
        if (
            _reading_of(metric.name) is not None
            and (metric.table, _reading_of(metric.name)) in named
        ):
            continue  # a reading itself, of a metric beside it: never read again
        table = tables.get(metric.table)
        found = threshold(metric, table) if table is not None else None
        if found is None:
            continue
        at, _ = found
        f = metric.filters[at]
        column = next(c for c in table.columns if c.name == f.column)  # type: ignore[union-attr]
        for n in readings(snapshot, metric, every):
            written = _written(n)
            name = f"{metric.name}_at_{written.replace('.', '_')}"
            id_ = f"{metric.table}.{name}"
            if id_ in taken or (metric.table, name) in named:
                continue
            taken.add(id_)
            filters = list(metric.filters)
            filters[at] = f.model_copy(update={"value": written})
            added.append(
                metric.model_copy(
                    update={
                        "id": id_,
                        "name": name,
                        "label": f"{metric.label} ({column.label or column.name} {f.op} {written})",
                        "synonyms": list(dict.fromkeys([metric.label, *metric.synonyms])),
                        "filters": filters,
                        "unknowns": [],
                        "proposed": None,
                        "proposed_by": None,
                        "i18n": {},
                    }
                )
            )
    if not added:
        return snapshot
    return snapshot.model_copy(update={"metrics": [*snapshot.metrics, *added]})


def _words(label: str) -> list[str]:
    return re.findall(r"[0-9A-Za-z가-힣]+", label.lower())


def parallel(table: TableKnowledge, a: str, b: str) -> bool:
    """Whether two measure columns of a table are one measure of two sides: of one type,
    their labels of as many words, the last (what they measure: "지연" of "출발 지연" and
    "도착 지연") one, the others not. Read from the labels the knowledge gives them."""
    if a == b:
        return False
    by = {c.name: c for c in table.columns}
    x, y = by.get(a), by.get(b)
    if x is None or y is None or x.role != "measure" or y.role != "measure" or x.type != y.type:
        return False
    wx, wy = _words(x.label or ""), _words(y.label or "")
    return len(wx) == len(wy) >= 2 and wx[-1] == wy[-1] and wx != wy


def side(table: TableKnowledge, column: str) -> set[str]:
    """The words a column's label says beside what it measures: its side ("출발")."""
    by = {c.name: c for c in table.columns}
    words = _words(by[column].label or "") if column in by else []
    return set(words[:-1])


def _on_column(
    metric: MetricKnowledge, column: str, other: str, every: list[MetricKnowledge]
) -> MetricKnowledge | None:
    """`metric` with every reference to `column` read on `other`: the column it computes,
    each condition, and what it divides by (a metric of the knowledge computing that, read
    on `other` too); None when one cannot be carried (its time column, or a denominator no
    metric computes so). Review 4f37d263e No 1: a copy that moved only the condition
    averaged the source column (6.67 for 20)."""
    if metric.time_column == column:
        return None
    moved = metric.model_copy(
        update={
            "target_column": other if metric.target_column == column else metric.target_column,
            "filters": [
                f.model_copy(update={"column": other}) if f.column == column else f
                for f in metric.filters
            ],
        }
    )
    over = next((m for m in every if m.id == metric.divide_by), None) if metric.divide_by else None
    if over is not None and (
        over.target_column == column or any(f.column == column for f in over.filters)
    ):
        wanted = _on_column(over.model_copy(update={"divide_by": None}), column, other, [])
        found = next(
            (
                m
                for m in every
                if wanted is not None and m.divide_by is None and _same_figure(m, wanted)
            ),
            None,
        )
        if found is None:
            return None
        moved = moved.model_copy(update={"divide_by": found.id})
    elif metric.divide_by and over is None:
        return None
    return moved


def _same_figure(a: MetricKnowledge, b: MetricKnowledge) -> bool:
    def key(m: MetricKnowledge) -> tuple:
        return (
            m.table,
            m.aggregation,
            m.target_column,
            m.time_column,
            m.divide_by,
            tuple(sorted(f.model_dump_json() for f in m.filters)),
        )

    return a.status == "valid" and key(a) == key(b)


def with_parallel_readings(
    snapshot: KnowledgeSnapshot, published: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """`snapshot` with each threshold metric read on the other side too: the same figure
    comparing a parallel column (parallel) the same way, where the knowledge compares that
    column so already (a metric of it at that comparison, this analysis's or the active
    version's), and no metric computes it already (2026-10-25 flights v7: "출발 지연 비율"
    beside no arrival rate; "지연" read as the departure's, 0.3909, never asked)."""
    tables = {t.id: t for t in snapshot.tables}
    bases, held = _published_bases(snapshot, published)
    every = [*snapshot.metrics, *bases]

    def compares(m: MetricKnowledge) -> tuple[str, str, str] | None:
        table = tables.get(m.table)
        found = threshold(m, table) if table is not None and m.status == "valid" else None
        if found is None:
            return None
        f = m.filters[found[0]]
        return f.column, f.op, str(f.value)

    def shape(m: MetricKnowledge, at: int) -> tuple:
        rest = sorted(x.model_dump_json() for i, x in enumerate(m.filters) if i != at)
        return (m.table, m.aggregation, m.target_column, m.time_column, m.divide_by, tuple(rest))

    seen = {c for m in every if (c := compares(m)) is not None}
    shapes = set()
    for m in every:
        c = compares(m)
        if c is not None:
            at = next(i for i, f in enumerate(m.filters) if f.column == c[0])
            shapes.add((shape(m, at), c[0], c[1], c[2]))
    names = {(m.table, m.name) for m in every} | held
    added: list[MetricKnowledge] = []
    for metric in snapshot.metrics:
        c = compares(metric)
        if c is None or _reading_of(metric.name) is not None:
            continue
        column, op, value = c
        table = tables[metric.table]
        at = next(i for i, f in enumerate(metric.filters) if f.column == column)
        for other in table.columns:
            if not parallel(table, column, other.name) or (other.name, op, value) not in seen:
                continue
            mapped = _on_column(metric, column, other.name, every)
            if mapped is None:
                continue  # a reference to the column it cannot carry over: no copy
            if (shape(mapped, at), other.name, op, value) in shapes or any(
                _same_figure(mapped, m) for m in every if m.table == metric.table
            ):
                continue  # computed already, under whatever name
            name = f"{metric.name}_on_{other.name}"
            if (metric.table, name) in names:
                continue
            mine = next(c for c in table.columns if c.name == column)
            label = (
                metric.label.replace(mine.label, other.label)
                if mine.label and mine.label in metric.label
                else f"{metric.label} ({other.label or other.name})"
            )
            added.append(
                mapped.model_copy(
                    update={
                        "id": f"{metric.table}.{name}",
                        "name": name,
                        "label": label,
                        "synonyms": [],
                        "unknowns": [],
                        "proposed": None,
                        "proposed_by": None,
                        "i18n": {},
                    }
                )
            )
            names.add((metric.table, name))
            shapes.add((shape(metric, at), other.name, op, value))
    if not added:
        return snapshot
    return snapshot.model_copy(update={"metrics": [*snapshot.metrics, *added]})
