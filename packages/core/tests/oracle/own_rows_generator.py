"""Questions that ask of the counted table's own rows (definition table rows_in.own, D66): whether
whoever a row is of has another a month later, one in days of its own, or rows that come to so
much. Drawn separately, so existing survey seeds keep their meaning.

The world is one table of stays and whom it is known to be of. Each stay has a number: a key
verified, or counted unique, over the whole table; one that repeats there, or was not counted; one
counted in the newest of its dated partitions alone, which the analysis says tells a row by itself,
or with its day; or the table is a daily snapshot, a row a lodger a day. A stay names a hut, by
itself or with the number of the bunk in it, the hut first given, the lodger, a warden and the stay
it was moved from; it was paid for or not, a code. Which of these are rows of a table known is
drawn, a hut now and then only where it stands north. Notes may refer to a stay, which says nothing
of whose the stay is.

What is asked stands on the question, on a figure, on a breakdown or among the conditions of a row
(D62), and states nobody, the table itself or another one. The figures count the rows, their
numbers or one of those they name, or add up, alone or by one of them; now and then two are named.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
)
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _join, _table, day_of

STAYS, HUTS, BUNKS, WARDENS = "o.stays", "o.huts", "o.bunks", "o.wardens"
LODGERS, KINDS = "o.lodgers", "o.kinds"  # the kinds of a code the stays hold
NOTES = "o.notes"  # each of a stay
# How a stay is numbered (NUMBERED), and whose it is known to be.
NUMBERED = ("key", "unique", "repeated", "uncounted", "event", "dated", "daily")
DATED = ("event", "dated", "daily")
KNOWN_OF = (
    (),
    ("hut",),
    ("hut",),
    ("warden",),
    ("lodger",),
    ("bunk",),
    ("itself",),
    ("kind",),
    ("north",),
    ("notes",),
    ("hut", "kind"),
    ("hut", "north", "notes"),
    ("hut", "first"),
    ("hut", "bunk"),
    ("hut", "itself"),
    ("hut", "lodger"),
    ("hut", "warden"),
    ("hut", "bunk", "first", "warden", "itself"),
)
# What the stays are known to refer to where the notes of them are asked of (of_a_note): whether
# another stay was moved from a note's, by the one relation of the stays with themselves, by none
# where there is none, or two of them.
NOTED = (
    ("notes", "itself"),
    ("notes", "itself"),
    ("hut", "notes", "itself"),
    ("lodger", "notes", "itself"),
    ("notes",),
    ("hut", "notes"),
    ("notes", "itself", "after"),
)
ONE_EACH = ("key", "unique", "event")  # a number that names one stay
ASKS = ("having", "later", "own", "range", "nothing")
PLACES = ("question", "figure", "breakdown", "condition")
NAMES = ("lodger", "hut_id", "bunk_no", "first_id", "warden_id", "moved_from")

DAYS = [date(2026, 2, 10), date(2026, 2, 28), date(2026, 3, 1), date(2026, 3, 15), date(2026, 4, 2)]
MONTHS = [
    (date(2026, 2, 1), date(2026, 2, 28)),
    (date(2026, 3, 1), date(2026, 3, 31)),
    (date(2026, 2, 1), date(2026, 3, 31)),
    (date(2026, 3, 15), date(2026, 3, 15)),
]


def own_rows_world(c: Chooser, numbered: str, known: tuple[str, ...] | None = None) -> World:
    known = known or c.pick(KNOWN_OF)
    features = {f"own.numbered.{numbered}", f"own.of.{'+'.join(known) or 'nobody'}"}
    huts = [(h, c.pick(["north", "south"])) for h in ("h1", "h2", "h3")]
    bunks = [(h, n, c.pick(["upper", "lower"])) for h, _ in huts for n in ("1", "2")]
    dated = numbered in DATED
    stays: list[tuple] = []
    once_a_day = set()  # who, or what number, is not twice in one partition
    for i in range(c.int(0, 14)):
        slept, lodger = c.pick(DAYS), c.pick(["ann", "bo", "cy", "di", None])
        number = f"s{i}"
        if numbered in ("repeated", "uncounted", "dated") and stays and c.chance(0.4):
            number = c.pick(stays)[0]
        told_by = {"dated": number, "daily": lodger}.get(numbered, i)
        if told_by is None or (slept, told_by) in once_a_day:
            continue
        once_a_day.add((slept, told_by))
        stays.append(
            (
                number,
                c.pick(["h1", "h1", "h2", "h3", "h9", None]),
                c.pick(["1", "2", None]),
                c.pick(["h1", "h2", "h3"]),
                lodger,
                c.pick(["w1", "w2", None]),
                c.pick([None, "s0", "s1", "s2"]),
                c.pick([1, 2, 3, None]),
                c.pick(["y", "n", None]),
                slept.isoformat() if dated else None if c.chance(0.1) else slept,
            )
        )
    days = sorted(r[-1] for r in stays if r[-1] is not None)
    told = {
        "key": {"key_columns": ["stay_id"], "key_verified": True},
        "unique": {"key_columns": ["lodger", "slept_on"], "unique_sets": [["stay_id"]]},
        "repeated": {"key_columns": ["stay_id"], "counted_not_unique": [["stay_id"]]},
        "uncounted": {},
        "event": {"key_columns": ["slept_on", "stay_id"], "key_verified": True},
        "dated": {"key_columns": ["slept_on", "stay_id"], "key_verified": True},
        "daily": {"key_columns": ["slept_on", "lodger"], "key_verified": True},
    }[numbered]
    if dated:
        newest, first = (days[-1], days[0]) if days else ("2026-04-02", "2026-02-10")
        told |= {
            "temporal_partition_keys": ["slept_on"],
            "latest_partition": {"slept_on": newest},
            "earliest_partition": {"slept_on": first},
        }
    if numbered in ("event", "dated"):
        told["grain_columns"] = ["stay_id"] if numbered == "event" else ["slept_on", "stay_id"]
    elif numbered == "daily":
        # (A snapshot's may be said without its day: a lodger is in every day's all the same.)
        told["grain_columns"] = c.pick([[], ["lodger"], ["slept_on", "lodger"]])
    keyed: dict[str, Any] = {"role": "dimension", "key_verified": True}
    tables = [
        _table(
            STAYS,
            [
                *(_col(n, "string", "identifier") for n in ("stay_id", "hut_id", "bunk_no")),
                *(_col(n, "string", "identifier") for n in ("first_id", "lodger", "warden_id")),
                _col("moved_from", "string", "identifier"),
                _col("beds", "bigint", "measure"),
                _col("paid", "string", "code"),
                _col("slept_on", "string" if dated else "date", "time", partition_key=dated),
            ],
            role="snapshot" if numbered == "daily" else "event",
            **told,
        ),
        _table(
            HUTS,
            [_col("hut_id", "string", "identifier"), _col("side", "string", "code")],
            key_columns=["hut_id"],
            **keyed,
        ),
        _table(
            BUNKS,
            [
                _col("hut_id", "string", "identifier"),
                _col("bunk_no", "string", "identifier"),
                _col("place", "string", "code"),
            ],
            key_columns=["hut_id", "bunk_no"],
            **keyed,
        ),
        _table(
            WARDENS, [_col("warden_id", "string", "identifier")], key_columns=["warden_id"], **keyed
        ),
        _table(LODGERS, [_col("lodger", "string", "identifier")], key_columns=["lodger"], **keyed),
        _table(KINDS, [_col("paid", "string", "code")], key_columns=["paid"], **keyed),
        _table(
            NOTES,
            [_col("note_id", "string", "identifier"), _col("stay_id", "string", "identifier")],
            key_columns=["note_id"],
            **keyed,
        ),
    ]
    relations = {
        "hut": _join(STAYS, HUTS, [("hut_id", "hut_id")], False),
        "bunk": _join(STAYS, BUNKS, [("hut_id", "hut_id"), ("bunk_no", "bunk_no")], False),
        "first": _join(STAYS, HUTS, [("first_id", "hut_id")], False).model_copy(
            update={"id": "the hut first given"}
        ),
        "warden": _join(STAYS, WARDENS, [("warden_id", "warden_id")], False),
        "lodger": _join(STAYS, LODGERS, [("lodger", "lodger")], False),
        "itself": _join(STAYS, STAYS, [("moved_from", "stay_id")], False),
        "after": _join(STAYS, STAYS, [("bunk_no", "stay_id")], False).model_copy(
            update={"id": "the stay it came after"}
        ),
        "kind": _join(STAYS, KINDS, [("paid", "paid")], False),
        "north": _join(STAYS, HUTS, [("hut_id", "hut_id")], False).model_copy(
            update={"id": "the hut in the north", "parent_conditions": [("side", "north")]}
        ),
        "notes": _join(NOTES, STAYS, [("stay_id", "stay_id")], False),
    }
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=tables,
        joins=[j for k, j in relations.items() if k in known],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    rows = {STAYS: stays, HUTS: huts, BUNKS: bunks, WARDENS: [("w1",), ("w2",)]}
    rows |= {LODGERS: [("ann",), ("bo",), ("cy",)], KINDS: [("y",), ("n",)]}
    rows[NOTES] = [("n1", "s0"), ("n2", "s0"), ("n3", "s2")]
    return World(snapshot, rows, features)


def _asked(c: Chooser, ask: str, w: World, feats: set[str], dates: Sequence[str] = ()) -> RowsIn:
    """What is asked of the stays of whoever a stay is of. Of stays that hold several `dates`, now
    and then by days of its own on one of them: a condition's, or its period's."""
    known = {j.parent_table for j in w.snapshot.joins if not j.parent_conditions}
    others = [t for t in (HUTS, WARDENS, LODGERS) if t in known]
    subject = c.pick([None, None, None, STAYS, *others[:1]])
    whom = "no one" if subject is None else "itself" if subject == STAYS else "another"
    feats |= {f"own.asks.{ask}", f"own.states.{whom}"}
    said: dict[str, Any] = {"present": c.chance(0.7)}
    if c.chance(0.4):
        said["filters"] = [Condition(table=STAYS, column="paid", op="=", value="y")]
    if ask == "later":
        said |= {"date": "slept_on", "of": ColumnRef(table=STAYS, column="slept_on")}
        said |= {"grain": c.pick(["month", "week", "day"]), "after": c.pick([1, 1, 2])}
    elif ask == "range":
        start = c.pick([1, -20, 0])
        said |= {"date": "slept_on", "of": ColumnRef(table=STAYS, column="slept_on")}
        said |= {"start_days": start, "end_days": start + c.pick([5, 20, 40])}
    elif ask == "own":
        start, end = c.pick(MONTHS)
        named = c.pick(dates) if dates and c.chance(0.5) else None
        on = ColumnRef(table=STAYS, column=named) if named else None
        said["period"] = Period(start=start, end=end, column=on)
        feats |= {f"own.period.{named}"} if named else set()
    if dates and c.chance(0.5):
        (start, end), column = c.pick(MONTHS), c.pick(dates)
        op, value = c.pick([("between", [start, end]), (">=", start), ("<=", end)])
        days = [str(v) for v in value] if isinstance(value, list) else str(value)
        of_days = Condition(table=STAYS, column=column, op=op, value=days)
        said["filters"] = [*said.get("filters", []), of_days]
        feats.add(f"own.days.{column}")
    if ask == "having" or (ask == "own" and c.chance(0.4)):
        how, column = c.pick(
            [("count", None), ("count", None), ("max", "beds"), ("count_distinct", "paid")]
        )
        limit: dict[str, Any] = {"op": c.pick([">=", ">", "<", "="]), "value": c.pick([1, 2, 3])}
        said["having"] = RowsHaving(aggregation=how, column=column, **limit)
    if ask in ("having", "nothing"):
        said["within"] = c.pick(["question", "ever"])
    return RowsIn(table=STAYS, subject=subject, **said)


def own_rows_example(c: Chooser, numbered: str, ask: str, dates: Sequence[str] = ()) -> Example:
    w = own_rows_world(c, numbered)
    feats: set[str] = set()
    # A condition on a row asks of no range of days (D63).
    place = c.pick([p for p in PLACES if (p, ask) != ("condition", "range")])
    rows = _asked(c, ask, w, feats, dates)
    feats.add(f"own.in.{place}")
    whom = c.pick([None, "lodger", *NAMES])
    figures: list[Measure] = []
    for i in range(c.int(1, 2)):
        column = c.pick([None, "stay_id", whom, whom])
        column = c.pick(NAMES) if c.chance(0.1) else column
        how = "count" if column is None else "count_distinct"
        if c.chance(0.2):
            how, column = "sum", "beds"
        if any((m.aggregation, m.column) == (how, column) for m in figures):
            continue
        feats.add(f"own.counts.{column if how == 'count_distinct' else how}")
        figures.append(Measure(table=STAYS, aggregation=how, column=column, label=f"n{i}"))
    by = c.pick([None, None, "paid", "stay_id", whom, whom])
    by = c.pick(NAMES) if c.chance(0.1) else by
    dimensions = [Dimension(table=STAYS, column=by, label="by")] if by else []
    feats |= {f"own.by.{by}"} if by else set()
    spec: dict[str, Any] = {"measures": figures, "dimensions": dimensions}
    if place == "question":
        spec["rows_in"] = [rows]
    elif place == "figure":
        figures[-1] = figures[-1].model_copy(update={"rows_in": [rows]})
    elif place == "breakdown":
        whose = rows.model_copy(update={"present": True})
        dimensions.append(Dimension(table=STAYS, rows_in=whose, label="has"))
    else:
        beside = Condition(table=STAYS, column="paid", op="=", value="n")
        leaf = ConditionTree(thing_rows=rows)
        spec["filters"] = [ConditionTree(any_of=[beside, leaf]) if c.chance(0.5) else leaf]
    if c.chance(0.5):
        start, end = c.pick(MONTHS)
        spec["period"] = Period(start=start, end=end)
    return Example(w, QuerySpec(answerable=True, **spec), feats | w.features)


def of_a_note(c: Chooser, numbered: str) -> Example:
    """Notes counted, each of a stay, of one nobody knows or of none, and asked whether another stay
    was moved from the one each is of (definition table rows_in.naming): where the spec says it is
    asked of the stay itself, else whether that stay is there. Now and then the stays are counted
    beside them, under the one condition."""
    known = c.pick(NOTED)
    w = own_rows_world(c, numbered, known)
    feats = {f"note.of.{'+'.join(known)}", f"note.numbered.{numbered}"}
    numbers = [r[0] for r in w.rows[STAYS]] + ["s0", "s1", "s90", None]
    notes = [(f"n{i}", c.pick(numbers), c.pick([1, 2, 5, None])) for i in range(c.int(0, 9))]
    pages = _col("pages", "bigint", "measure")
    tables = [
        t.model_copy(update={"columns": [*t.columns, pages]}) if t.id == NOTES else t
        for t in w.snapshot.tables
    ]
    w = replace(
        w,
        snapshot=w.snapshot.model_copy(update={"tables": tables}),
        rows={**w.rows, NOTES: notes},
    )
    said: dict[str, Any] = {"present": c.chance(0.4), "within": c.pick(["question", "ever"])}
    said["subject"] = c.pick([STAYS, STAYS, STAYS, None])
    feats.add(f"note.states.{'itself' if said['subject'] else 'no one'}")
    if c.chance(0.3):
        said["filters"] = [Condition(table=STAYS, column="paid", op="=", value="y")]
        feats.add("note.of the one moved")
    rows = RowsIn(table=STAYS, **said)
    figures = [
        c.pick(
            [
                Measure(table=NOTES, aggregation="count", label="n0"),
                Measure(table=NOTES, aggregation="sum", column="pages", label="n0"),
                Measure(table=NOTES, aggregation="count_distinct", column="stay_id", label="n0"),
            ]
        )
    ]
    place = c.pick(PLACES)
    if place != "condition" and c.chance(0.3):
        figures.append(Measure(table=STAYS, aggregation="count", label="n1"))
        feats.add("note.beside the stays")
    # By what its stay is only where a number names one, and it is no partition's row (rows of a
    # table kept by the day are read beside no others): a note is of one stay.
    one = numbered in ONE_EACH and numbered not in DATED
    named = [None, None, "stay_id", *(["paid"] if one else [])]
    by = c.pick(named) if len(figures) == 1 else None
    of = NOTES if by == "stay_id" else STAYS
    dimensions = [Dimension(table=of, column=by, label="by")] if by else []
    spec: dict[str, Any] = {"measures": figures, "dimensions": dimensions}
    if place == "question":
        spec["rows_in"] = [rows]
    elif place == "figure":
        figures[0] = figures[0].model_copy(update={"rows_in": [rows]})
    elif place == "breakdown":
        whose = rows.model_copy(update={"present": True})
        dimensions.append(Dimension(table=STAYS, rows_in=whose, label="has"))
    else:
        beside = Condition(table=NOTES, column="pages", op="=", value="5")
        leaf = ConditionTree(thing_rows=rows)
        spec["filters"] = [ConditionTree(any_of=[beside, leaf]) if c.chance(0.5) else leaf]
    return Example(w, QuerySpec(answerable=True, **spec), feats | {f"note.in.{place}"})


def of_a_note_draws(each: int, seed: int = 0) -> list[tuple[int, str, Example]]:
    """Each way a stay is numbered, so many times: (seed, how it is numbered, the question)."""
    return [
        (at, numbered, of_a_note(RandomChooser(at), numbered))
        for i, numbered in enumerate(NUMBERED)
        for at in range(seed + i, seed + i + each * len(NUMBERED), len(NUMBERED))
    ]


def own_rows_draws(
    each: int, seed: int = 0, chooser: Callable[[int], Chooser] = RandomChooser
) -> list[tuple[int, str, str, Example]]:
    """Each way a stay is numbered with each thing asked, so many times: (seed, how it is
    numbered, what is asked, the question)."""
    cases = [(numbered, ask) for numbered in NUMBERED for ask in ASKS]
    return [
        (at, numbered, ask, own_rows_example(chooser(at), numbered, ask))
        for i, (numbered, ask) in enumerate(cases)
        for at in range(seed + i, seed + i + each * len(cases), len(cases))
    ]


THREE_DATES = ("slept_on", "booked_on", "paid_on")


def _of_dates(w: World, c: Chooser, dates: Sequence[str] = THREE_DATES) -> World:
    """The world where a stay holds more dates than the day slept: the day booked, and the day
    paid."""
    stays = w.snapshot.table(STAYS)
    apart = [(c.int(0, 40), c.int(0, 9)) for _ in w.rows[STAYS]]
    kept = [c.pick(DAYS) if r[-1] is None else day_of(r[-1]) for r in w.rows[STAYS]]
    rows = [
        (*r, *[d - timedelta(days=before), d + timedelta(days=after)][: len(dates) - 1])
        for r, d, (before, after) in zip(w.rows[STAYS], kept, apart, strict=True)
    ]
    more = [_col(name, "date", "time") for name in dates[1:]]
    held = stays.model_copy(update={"columns": [*stays.columns, *more]})
    tables = [held if t.id == STAYS else t for t in w.snapshot.tables]
    snapshot = w.snapshot.model_copy(update={"tables": tables})
    return replace(w, snapshot=snapshot, rows={**w.rows, STAYS: rows})


def of_two_dates(ex: Example, c: Chooser) -> Example:
    """The question asked of no period, over stays kept in a partition for each day that hold two
    dates more: no date of theirs is read, so which is not asked (definition table rows_in.time)."""
    world = _of_dates(ex.world, c)
    return Example(world, ex.spec.model_copy(update={"period": None}), ex.features)


def of_two_dates_draws(each: int, seed: int = 0) -> list[tuple[int, str, str, Example]]:
    """Stays kept by the day, asked of all but days of their own, so many times each."""
    cases = [(numbered, ask) for numbered in DATED for ask in ASKS if ask != "own"]
    draws = []
    for i, (numbered, ask) in enumerate(cases):
        for at in range(seed + i, seed + i + each * len(cases), len(cases)):
            c = RandomChooser(at)
            draws.append((at, numbered, ask, of_two_dates(own_rows_example(c, numbered, ask), c)))
    return draws


def of_a_named_date(c: Chooser, numbered: str, ask: str) -> Example:
    """The question asked in a period of one of the two or three dates a stay holds: it is named on
    it, or the stays are told apart by its months. Whose stays are asked of are read by the same
    date, unless what is asked says another (definition table rows_in.time)."""
    dates = c.pick([THREE_DATES, THREE_DATES, THREE_DATES[:2]])
    ex = own_rows_example(c, numbered, ask, dates)
    (start, end), on = c.pick(MONTHS), c.pick(dates)
    said: dict[str, Any] = {"period": Period(start=start, end=end)}
    if c.chance(0.7):
        said["period"] = Period(start=start, end=end, column=ColumnRef(table=STAYS, column=on))
        how = "period"
    else:
        month = Dimension(table=STAYS, column=on, time_grain="month", label="month")
        said["dimensions"] = [*ex.spec.dimensions, month]
        how = "month"
    features = ex.features | {f"own.read.{how}.{on}", f"own.dates.{len(dates)}"}
    return Example(_of_dates(ex.world, c, dates), ex.spec.model_copy(update=said), features)


def of_a_named_date_draws(each: int, seed: int = 0) -> list[tuple[int, str, str, Example]]:
    """Each way a stay is numbered with each thing asked, so many times."""
    cases = [(numbered, ask) for numbered in NUMBERED for ask in ASKS]
    return [
        (at, numbered, ask, of_a_named_date(RandomChooser(at), numbered, ask))
        for i, (numbered, ask) in enumerate(cases)
        for at in range(seed + i, seed + i + each * len(cases), len(cases))
    ]
