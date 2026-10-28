"""A service's region copies are linked together (service_choice.region_copies, used by
prompt_knowledge.needed_tables): a table needed brings its copies of the same service,
and a list flattened out of it brings each copy's list of the same name, never another
list alike in columns (2026-10-28: a device's records looked for in every service, its
EU copies left out of the prompt). Synthetic tables only."""

from datetime import UTC, datetime

from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.prompt_knowledge import needed_tables
from core.query.service_choice import region_copies


def device_table(name: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}", source_id="s", database="dw", name=name, role="dimension",
        columns=[
            ColumnKnowledge(name=c, type="string", role="attribute")
            for c in ("_record_id", "id", "state", "model", "firmware", "customer_id")
        ],
    )  # fmt: skip


def listed(name: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}", source_id="s", database="dw", name=name, role="event",
        columns=[
            ColumnKnowledge(name="_parent_id", type="string", role="identifier"),
            ColumnKnowledge(name="value", type="string", role="attribute"),
        ],
    )  # fmt: skip


def child(of: str, name: str) -> JoinKnowledge:
    return JoinKnowledge(
        id=name, child_table=f"dw.{name}", parent_table=f"dw.{of}",
        pairs=[("_parent_id", "_record_id")], cardinality="N:1", inner_safe=True,
    )  # fmt: skip


def service(name: str, *tables: str) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=f"서비스 {name}", refers=[TermRef(table=f"dw.{t}") for t in tables],
        source="source-context:s:1", added_by="ctx", added_at=datetime(2026, 1, 1, tzinfo=UTC),
    )  # fmt: skip


def knowing() -> KnowledgeSnapshot:
    tables = [
        device_table("kilo_devices_us"), device_table("kilo_devices_eu"),
        device_table("lima_devices"),
        listed("kilo_devices_us_serials"), listed("kilo_devices_eu_serials"),
        listed("kilo_devices_us_tags"), listed("kilo_devices_eu_tags"),
    ]  # fmt: skip
    joins = [
        child("kilo_devices_us", "kilo_devices_us_serials"),
        child("kilo_devices_eu", "kilo_devices_eu_serials"),
        child("kilo_devices_us", "kilo_devices_us_tags"),
        child("kilo_devices_eu", "kilo_devices_eu_tags"),
    ]
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime(2026, 1, 1, tzinfo=UTC),
        analysis_runs=[], tables=tables, joins=joins, code_domains=[], concepts=[], metrics=[],
        terms=[
            service("Kilo", "kilo_devices_us", "kilo_devices_eu"),
            service("Lima", "lima_devices"),
        ],
    )  # fmt: skip


def test_a_table_needed_brings_its_service_s_copies_and_their_lists_of_its_name():
    known = knowing()
    seeds = {"dw.kilo_devices_us", "dw.kilo_devices_us_serials"}
    assert region_copies(known, seeds) == {"dw.kilo_devices_eu", "dw.kilo_devices_eu_serials"}
    tables = needed_tables(known, sorted(seeds), "serial hash records")
    assert {"dw.kilo_devices_eu", "dw.kilo_devices_eu_serials"} <= tables
    # Another list alike in columns is no copy of this one; another service's alike table
    # is no copy at all.
    assert "dw.kilo_devices_eu_tags" not in tables and "dw.lima_devices" not in tables


def test_a_table_of_no_service_or_no_family_has_no_copies():
    known = knowing()
    assert region_copies(known, {"dw.lima_devices"}) == set()
    alone = known.model_copy(update={"terms": []})
    assert region_copies(alone, {"dw.kilo_devices_us", "dw.kilo_devices_us_serials"}) == set()
