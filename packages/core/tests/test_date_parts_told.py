"""What a question's writer is told of the parts of dates (query/intent/date-parts), which stand
in no catalog: the names there are, where they stand, and a night as either of two."""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from core.knowledge.date_parts import PARTS
from core.prompts import text
from core.query import intent
from core.query.spec import ConditionTree, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, run, snapshot, table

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
