"""Questions of a date chosen among several of a row (definition table date.chosen), made of those
the other generators draw: a date one of them names is taken for a choice among two or three
columns of its table, whose rows hold what makes it so. Every shape of a question they draw is one
of these then, and the older draws keep their meaning.

A question is changed so (as_chosen):

- the date is one its period, its bucket, a condition, an order or anything else of it names, or
  the one its period is on unsaid;
- `first_of`: the columns before the one that holds it hold nothing, those after it a date or
  nothing; `latest_of` and `earliest_of`: the others one no later, or no earlier; nothing in one at
  least where the row had no date;
- the columns are of the date's own type, or a mix of a DATE, a TIMESTAMP and texts of two forms,
  read by their days;
- the date itself goes from the table, or stays there beside them (always where a metric counts by
  it), and some of what named it still does.
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.query.spec import QuerySpec
from oracle import date_generator, generator
from oracle.generator import Chooser, Example, RandomChooser, day_of

KINDS = ("first_of", "latest_of", "earliest_of")
FORMS = ("date", "timestamp", "iso", "compact")

SOURCES: dict[str, Callable[[Chooser], Example]] = {
    "survey": generator.example,
    "ranged": generator.ranged_example,
    "rostered": generator.rostered_example,
    "over": generator.over_example,
    "first_value": generator.first_value_over_example,
    "top_share": generator.top_share_example,
    "expression": generator.expression_example,
    "elapsed": generator.elapsed_example,
    "condition": generator.condition_example,
    "typed": generator.typed_example,
    "during": generator.during_example,
    "partitioned": generator.partitioned_example,
    "parent": generator.parent_date_example,
    "over_condition": generator.over_condition_example,
    "steps": generator.step_example,
    "across": generator.across_example,
    "gap": generator.gap_own_example,
    "when_missing": generator.when_missing_example,
    "overall": generator.overall_example,
    "row_pick": generator.row_pick_example,
    "rank": generator.rank_example,
    "formula": generator.formula_example,
    "chain": generator.chain_example,
    "beyond": generator.beyond_example,
    "own_bucket": generator.own_bucket_example,
    "one_row": generator.one_row_example,
    "median": generator.median_example,
    "sense": generator.sense_example,
    "days_said": lambda c: generator.days_said_example(c, c.pick(generator.DAYS_SAID_KINDS)),
    "spanned": lambda c: generator.spanned_example(c, c.pick(generator.SPANNED_KINDS))[0],
    "moment": lambda c: date_generator.date_example(c, "moment"),
    "elsewhere": lambda c: date_generator.date_example(c, c.pick(["elsewhere", "stepped"])),
}


def _dates(example: Example) -> dict[tuple[str, str], ColumnKnowledge]:
    """The dates of the tables that can be taken for a choice: none a partition is cut by, or a
    key, a join, a name or a rule reads."""
    snapshot = example.world.snapshot
    kept = {(j.child_table, c) for j in snapshot.joins for c, _ in j.pairs}
    kept |= {(j.parent_table, p) for j in snapshot.joins for _, p in j.pairs}
    kept |= {(j.child_table, j.aligned_on[0]) for j in snapshot.joins if j.aligned_on}
    kept |= {(j.parent_table, j.aligned_on[1]) for j in snapshot.joins if j.aligned_on}
    found = {}
    for t in snapshot.tables:
        own = {*t.key_columns, *t.temporal_partition_keys, *t.latest_partition, *t.grain_columns}
        own |= {name for unique in t.unique_sets for name in unique}
        for column in t.columns:
            dated = column.role == "time" or column.type.startswith(("date", "timestamp"))
            if not dated or column.partition_key or column.excludes_rows_when:
                continue
            if column.name not in own and (t.id, column.name) not in kept:
                found[t.id, column.name] = column
    return found


def _places(node: Any, table: str | None = None) -> Iterator[tuple[dict, str, str | None]]:
    """Each place of a spec's JSON that names a column: what holds it, under which key, and the
    table it is of."""
    if isinstance(node, dict):
        table = node.get("table") or table
        for key, value in node.items():
            if key in ("column", "by") and isinstance(value, str):
                yield node, key, table
            else:
                yield from _places(value, table)
    elif isinstance(node, list):
        for value in node:
            yield from _places(value, table)


def as_chosen(c: Chooser, example: Example) -> Example | None:
    """The question with one of its dates a choice among others of its table; None where it is of
    none that can be."""
    spec = example.spec.model_dump(mode="json")
    dates = _dates(example)
    named = {(table, node[key]) for node, key, table in _places(spec)} & {*dates}
    period, counted = spec.get("period"), [*spec["measures"], *spec["dimensions"]][:1]
    unsaid = counted[0].get("table") if period and not period.get("column") and counted else None
    if unsaid is not None:
        # The one date of the table counted, which the period is on unsaid: said.
        own = [name for of, name in dates if of == unsaid]
        if len(own) == 1:
            named.add((unsaid, own[0]))
    if not named:
        return None
    table, name = c.pick(sorted(named))
    if unsaid == table:
        period["column"] = {"table": table, "column": name}
    snapshot = example.world.snapshot
    kind, count = c.pick(KINDS), c.int(2, 3)
    by_metric = any(
        m.table == table and name in (m.time_column, *(f.column for f in m.filters))
        for m in snapshot.metrics
    )
    stays = by_metric or c.chance(0.3)
    # A table read with others of its family is cut as they are: each holds the same columns.
    family = next((f.members for f in snapshot.partitioned_families if table in f.members), [table])
    alike = c.chance(0.6)
    forms = [None if alike else c.pick(FORMS) for _ in range(count)]
    tables, rows = {t.id: t for t in snapshot.tables}, dict(example.world.rows)
    for member in family:
        known = tables[member]
        column = next(x for x in known.columns if x.name == name)
        columns, held = _split(c, column, known, rows.get(member, []), kind, forms)
        at = [x.name for x in known.columns].index(name)
        kept = [*known.columns] if stays else [*known.columns[:at], *known.columns[at + 1 :]]
        tables[member] = known.model_copy(update={"columns": [*kept, *columns]})
        old = rows.get(member, [])
        rows[member] = [
            (*(r if stays else (*r[:at], *r[at + 1 :])), *h) for r, h in zip(old, held, strict=True)
        ]
    among = [f"{name}_{'abc'[i]}" for i in range(count)]
    chosen = f"{kind}({','.join(among)})"
    for node, key, of in _places(spec):
        if of in family and node[key] == name and (not stays or c.chance(0.8)):
            node[key] = chosen
            node.update({k: _marked(v) for k, v in node.items() if k == "value"})
    world = replace(
        example.world,
        snapshot=snapshot.model_copy(update={"tables": [*tables.values()]}),
        rows=rows,
    )
    features = {*example.features, f"chosen_{kind}", "date_kept" if stays else "date_gone"}
    return Example(world, QuerySpec.model_validate(spec), features)


def _marked(value: Any) -> Any:
    """A condition's days as a date is asked them, where its column wrote them without marks."""
    if isinstance(value, list):
        return [_marked(v) for v in value]
    if isinstance(value, str) and len(value) == 8 and value.isdigit():
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    return value


def _split(
    c: Chooser,
    column: ColumnKnowledge,
    table: TableKnowledge,
    old: list[tuple],
    kind: str,
    forms: list[str | None],
) -> tuple[list[ColumnKnowledge], list[tuple]]:
    """The columns a date is chosen among, each of a form (None: the date's own), and what each
    holds of every row of the table."""
    timed = column.type.startswith("timestamp")
    text = "compact" if any(len(str(v)) == 8 for v in column.values) else "iso"
    own = "timestamp" if timed else "date" if column.type.startswith("date") else text
    of = [form or own for form in forms]
    by_day = {*of} != {"timestamp"}
    at = [x.name for x in table.columns].index(column.name)
    held: list[tuple] = []
    for row in old:
        each = _each(c, kind, len(of), _moment(row[at]))
        held.append(tuple(_written(c, v, f, by_day) for v, f in zip(each, of, strict=True)))
    columns = []
    for i, form in enumerate(of):
        seen = [h[i] for h in held if h[i] is not None]
        columns.append(
            ColumnKnowledge(
                name=f"{column.name}_{'abc'[i]}",
                type=form if form in ("date", "timestamp") else "string",
                role="time",
                label=f"{column.label or column.name} {i + 1}",
                values=[*dict.fromkeys(seen)][:20] if form in ("iso", "compact") else [],
            )
        )
    return columns, held


def _moment(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        day = day_of(value)
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day)


def _each(c: Chooser, kind: str, count: int, there: datetime | None) -> list[datetime | None]:
    """What the columns hold where `there` is the one chosen of them."""
    any_day = there or datetime(2026, 2, 15)

    def another(least: int, most: int) -> datetime:
        return any_day + timedelta(days=c.int(least, most))

    at = c.int(0, count - 1)
    if kind == "first_of":
        if there is None:
            return [None] * count
        after = [None if c.chance(0.4) else another(-40, 40) for _ in range(count - at - 1)]
        return [*([None] * at), there, *after]
    if there is None:
        return [None if i == at or c.chance(0.3) else another(-40, 40) for i in range(count)]
    span = (-40, 0) if kind == "latest_of" else (0, 40)
    return [there if i == at else another(*span) for i in range(count)]


def _written(c: Chooser, value: datetime | None, form: str, by_day: bool) -> Any:
    """A moment as a column of a form holds it; one read by its day alone at any hour of it."""
    if value is None:
        return None
    if form == "timestamp":
        day = datetime(value.year, value.month, value.day)
        return day + timedelta(minutes=c.int(0, 1439)) if by_day else value
    day = date(value.year, value.month, value.day)
    if form == "date":
        return day
    return day.isoformat() if form == "iso" else f"{day:%Y%m%d}"


def chosen_example(c: Chooser, source: str | None = None) -> Example:
    """A question of `source` (a key of SOURCES; any) with one of its dates a choice."""
    draw = SOURCES[source or c.pick(sorted(SOURCES))]
    for _ in range(200):
        drawn = as_chosen(c, draw(c))
        if drawn is not None:
            return drawn
    raise AssertionError(f"no question of {source} names a date that can be a choice")


def chosen_draws(n: int, seed: int = 0) -> Iterator[tuple[int, str, Example]]:
    """`n` questions, each source in its turn."""
    names = sorted(SOURCES)
    for i in range(n):
        name = names[i % len(names)]
        yield i, name, chosen_example(RandomChooser(seed * 1_000_003 + i), name)
