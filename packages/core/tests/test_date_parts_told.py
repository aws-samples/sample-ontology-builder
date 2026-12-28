"""What a question's writer is told of the parts of dates (query/intent/date-parts), which stand
in no catalog: the names there are, where they stand, and a night as either of two."""

import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from core.knowledge.date_parts import PARTS
from core.prompts import text
from core.query import intent
from core.query.answer import answer
from core.query.spec import ConditionTree, Measure, QuerySpec
from core.query.untold_values import spec_conditions

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, on_duck, run, snapshot, table

TOLD = text("query/intent/date-parts")


def known(*kinds: tuple[str, str]):
    """A table with a column of each kind and role."""
    columns = [column(name, kind, role) for name, kind, role in kinds]
    return snapshot([table("db.t", [column("t_id", "string", "identifier"), *columns])])


def test_the_writer_is_told_of_them_where_a_table_has_a_date():
    for kind in ("date", "timestamp", "string"):
        assert TOLD in intent.system_for(known(("started", kind, "time")))
    without = known(("kind", "string", "code"), ("n", "bigint", "measure"))
    assert TOLD not in intent.system_for(without)
    # A request as it was before there were any.
    assert intent.system_for(without) == intent.system()


def test_what_it_names_are_the_parts_there_are():
    named = set(re.findall(r"`(?:<column>)?\.([a-z_]+)`", TOLD))
    assert named == set(PARTS)


def test_the_night_it_writes_is_read_as_the_night():
    written = TOLD[TOLD.index('{"any_of"') : TOLD.index("]}") + 2]
    night = ConditionTree.model_validate(json.loads(written))
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="db.t", aggregation="count", label="n")],
        filters=[night],
    )
    hours = (20, 21, 23, 0, 4, 5, 12)
    rows = {"db.t": [(f"t{h}", datetime(2031, 3, 5, h, 30)) for h in hours]}
    assert run(known(("started", "timestamp", "time")), spec, rows) == [(4,)]


@pytest.mark.parametrize(
    ("question", "words"),
    [
        ("주말에 시작한 것은 몇 개야?", "주말"),
        ("How many started on weekends?", "weekends"),
        ("週末に始まったのはいくつありますか", "週末"),
    ],
)
@pytest.mark.parametrize("by", [["db.t.started.day_of_week"], ["db.t.started"]])
def test_a_word_kept_by_a_part_of_a_date_is_kept(question, words, by):
    """Written as the writer is told to, its day of the week counts as what narrows the rows: it was
    sent back as a word no condition reads, and the answer said so."""
    snap = known(("started", "timestamp", "time"))
    on_weekends = {
        "table": "db.t",
        "column": "started.day_of_week",
        "op": "in",
        "value": ["6", "7"],
    }
    spec = {
        "answerable": True,
        "measures": [{"table": "db.t", "aggregation": "count", "label": "n"}],
        "filters": [on_weekends],
        "restricting": [{"words": words, "by": by}],
    }
    rows = {"db.t": [(f"t{d}", datetime(2031, 3, d, 9)) for d in range(1, 8)]}
    model = FakeModel(spec)
    found = answer(
        question,
        snap,
        client=model,
        model_id="m",
        today=date(2031, 4, 1),
        run_sql=on_duck(snap, rows),
    )
    assert found.status == "answered" and found.rows == [["2"]]
    assert len(model.calls) == 1
    assert not [n.code for n in found.notes if n.code.startswith("sent_back.")]
    [kept] = spec_conditions(snap, QuerySpec.model_validate(spec))
    assert {c.name for _, c in kept.columns} == {"started", "started.day_of_week"}


def test_a_word_no_part_of_a_date_was_written_for_is_still_sent_back():
    snap = known(("started", "timestamp", "time"), ("kind", "string", "code"))
    spec = {
        "answerable": True,
        "measures": [{"table": "db.t", "aggregation": "count", "label": "n"}],
        "restricting": [{"words": "weekends", "by": ["db.t.started.day_of_week"]}],
    }
    model = FakeModel(spec)
    answer(
        "How many started on weekends?",
        snap,
        client=model,
        model_id="m",
        today=date(2031, 4, 1),
        run_sql=on_duck(snap, {"db.t": []}),
    )
    assert len(model.calls) == 2
