"""A family a person confirmed partitioned stays one family over a re-analysis that reads
one member's role otherwise (the model's reading), so the person's ruling is carried:
synthetic tables only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.knowledge.merge import replace_source
from core.knowledge.model import FamilyPartition
from core.knowledge.partitions import partition_problems

EU, US = "d.devices_eu", "d.devices_us"


def copy(id_, role, *, extra=False):
    columns = [
        column("id", "string", "identifier"),
        column("model", "string", "dimension"),
        column("state", "string", "code"),
        column("created", "timestamp", "time"),
        column("customer", "string", "identifier"),
        column("owner", "string", "identifier"),
    ]
    if extra:
        columns += [column(f"note_{i}", "string", "attribute") for i in range(3)]
    return table(id_, columns, role=role, key_columns=["id"], key_verified=True, rows=100)


MEASURED = FamilyPartition(members=[EU, US], key="id", held={EU: 40, US: 60}, shared=0)


def knowledge(eu, us, **extra):
    return snapshot([eu, us], **extra).model_copy(update={"analysis_runs": ["run-1"]})


def test_a_member_read_with_another_role_keeps_the_confirmed_family():
    active = knowledge(
        copy(EU, "dimension"), copy(US, "dimension"), partitioned_families=[MEASURED]
    )
    fresh = knowledge(copy(EU, "dimension"), copy(US, "snapshot"))
    merged = replace_source(active, fresh, "s")
    assert {t.id: t.role for t in merged.tables} == {EU: "dimension", US: "dimension"}
    assert partition_problems(merged, [EU, US], MEASURED) == []


@pytest.mark.parametrize("confirmed_before", [False, True], ids=["unconfirmed", "columns differ"])
def test_no_role_is_given_where_no_person_confirmed_or_the_columns_changed(confirmed_before):
    active = knowledge(
        copy(EU, "dimension"),
        copy(US, "dimension"),
        partitioned_families=[MEASURED] if confirmed_before else [],
    )
    fresh = knowledge(copy(EU, "dimension"), copy(US, "snapshot", extra=confirmed_before))
    merged = replace_source(active, fresh, "s")
    assert {t.id: t.role for t in merged.tables}[US] == "snapshot"
