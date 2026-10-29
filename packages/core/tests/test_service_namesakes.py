"""Metrics of several services under one name (knowledge/service_namesakes.py): told apart
by their tables, the words they share given to the registry's count, or to none
(2026-10-28: one service's device count, the registry's synonyms on it, was read for a
question naming no service). Synthetic tables only."""

from datetime import UTC, datetime

from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.knowledge.name_collisions import names_of
from core.knowledge.service_namesakes import registry_counts, table_services, told_apart

SHAPE = ["id", "model", "customer", "os", "patched", "enrolled"]


def devices(name: str, label: str, columns=SHAPE) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}", source_id="s", database="dw", name=name, role="dimension",
        label=label, key_columns=["id"], key_verified=True,
        columns=[ColumnKnowledge(name=c, type="string", role="identifier" if c == "id"
                                 else "attribute") for c in columns],
    )  # fmt: skip


def plain(name: str, label: str, *columns: str, role="event") -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}", source_id="s", database="dw", name=name, role=role, label=label,
        columns=[ColumnKnowledge(name=c, type="string", role="other") for c in columns],
    )  # fmt: skip


def count(table: str, name: str, label: str, *synonyms: str, target="id", **extra):
    return MetricKnowledge(
        id=f"dw.{table}.{name}", name=name, label=label, synonyms=list(synonyms),
        table=f"dw.{table}", aggregation="count_distinct", target_column=target,
        time_column=None, **extra,
    )  # fmt: skip


def joined(child: str, parent: str, pair=("id", "id"), cardinality="1:1", coverage=1.0):
    return JoinKnowledge(
        id=f"{child}->{parent}", child_table=f"dw.{child}", parent_table=f"dw.{parent}",
        pairs=[list(pair)], cardinality=cardinality, inner_safe=True, coverage=coverage,
    )  # fmt: skip


def service(name: str, *tables: str) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=f"서비스 {name}", refers=[TermRef(table=f"dw.{t}") for t in tables],
        source="source-context:s:1", added_by="ctx", added_at=datetime.now(UTC),
    )  # fmt: skip


INSTANCES = ("hub_devices", "alpha_devices_us", "alpha_devices_eu", "bravo_devices")

METRICS = [
    count("hub_devices", "devices", "기기 수", "기기 대수"),
    # Two region copies of one service: one label, the registry's words on them.
    count("alpha_devices_us", "devices", "단말 수", "기기 수", "단말 대수", "알파 단말"),
    count("alpha_devices_eu", "devices", "단말 수", "기기 수", "알파 단말"),
    count("bravo_devices", "devices", "단말 수", "디바이스 수", "기기 수", "단말 대수"),
    # A flattened child of one service's devices: its parents having a group.
    count("alpha_devices_us_groups", "devices", "단말 수", "기기 수", target="_parent_id"),
    # Two services' error logs: a word of both, counting no instances.
    count("alpha_errors", "errors", "오류 수", "에러 건수", target="code"),
    count("bravo_errors", "errors", "에러 건수", target="code"),
    # A label of the region copies alone: told apart by the region.
    count("alpha_devices_us", "systems", "OS 종류 수", target="os"),
    count("alpha_devices_eu", "systems", "OS 종류 수", target="os"),
    # A word of one service alone stays where it is.
    count("bravo_devices", "patched", "패치 단말 수", "패치 기기", target="patched"),
]


def knowing(*, joins=True, metrics=METRICS, **extra) -> KnowledgeSnapshot:
    tables = [
        devices("hub_devices", "기기 등록 현황"),
        devices("alpha_devices_us", "Alpha 단말(US)"),
        devices("alpha_devices_eu", "Alpha 단말(EU)"),
        devices("bravo_devices", "Bravo 단말", ["id", "serial", "owner"]),
        plain("alpha_devices_us_groups", "단말 그룹", "_parent_id", "value", role="other"),
        plain("alpha_errors", "Alpha 오류 로그", "code", "at"),
        plain("bravo_errors", "Bravo 오류 로그", "code", "at"),
    ]
    links = [
        joined("alpha_devices_us", "hub_devices"),
        joined("alpha_devices_eu", "hub_devices"),
        joined("bravo_devices", "hub_devices"),
        # The registry's rows found in one service only: no registry of it.
        joined("hub_devices", "bravo_devices", coverage=0.4),
    ]
    child = joined("alpha_devices_us_groups", "alpha_devices_us", ("_parent_id", "id"), "N:1")
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=tables, joins=[*(links if joins else []), child], code_domains=[],
        concepts=[
            Concept(
                name="device", label="단말",
                bindings=[
                    ConceptBinding(table=f"dw.{t}", columns=["id"], identity=True)
                    for t in INSTANCES
                ],
            )
        ],
        metrics=list(metrics),
        terms=[
            service("common", "hub_devices"),
            service("alpha", "alpha_devices_us", "alpha_devices_eu", "alpha_errors"),
            service("bravo", "bravo_devices", "bravo_errors"),
        ],
        **extra,
    )  # fmt: skip


def by_table(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], MetricKnowledge]:
    return {(m.table.removeprefix("dw."), m.name): m for m in snapshot.metrics}


def test_a_flattened_child_is_its_parent_s_service_and_the_registry_is_found_by_its_joins():
    known = knowing()
    services = table_services(known)
    assert services["dw.alpha_devices_us_groups"] == "alpha"
    assert "dw.alpha_devices_us_groups" in services and "dw.hub_devices" in services
    assert registry_counts(known)["device"].id == "dw.hub_devices.devices"
    # No service's rows found in it: no registry.
    assert registry_counts(knowing(joins=False)) == {}


def test_words_of_several_services_go_to_the_registry_s_count_and_namesakes_are_told_apart():
    known = knowing()
    out = by_table(told_apart(known, (t.id for t in known.tables)))
    hub = out[("hub_devices", "devices")]
    # Its service tells it apart; its own words kept, the device counts' shared words its own.
    assert hub.label == "기기 수 · common"
    assert hub.synonyms == ["기기 대수", "기기 수", "단말 수", "단말 대수"]
    us = out[("alpha_devices_us", "devices")]
    # Two tables of its service, one no copy of it: its label's words, never its name.
    assert us.label == "단말 수 · Alpha 단말 US"
    # A word its region's copy alone shares stays: which copy is asked (family_choice).
    assert us.synonyms == ["알파 단말"]
    assert out[("alpha_devices_eu", "devices")].label == "단말 수 · Alpha 단말 EU"
    # Region copies alone: the service and the region.
    systems = out[("alpha_devices_us", "systems")]
    assert (systems.label, systems.synonyms) == ("OS 종류 수 · alpha US", ["OS 종류 수"])
    assert out[("alpha_devices_eu", "systems")].label == "OS 종류 수 · alpha EU"
    bravo = out[("bravo_devices", "devices")]
    assert (bravo.label, bravo.synonyms) == ("단말 수 · bravo", ["디바이스 수"])
    child = out[("alpha_devices_us_groups", "devices")]
    assert (child.label, child.synonyms) == ("단말 수 · 단말 그룹", [])
    # A word of two services with no registry's count stays where it is: it is asked back.
    assert out[("alpha_errors", "errors")] == known.metrics[5]
    errors = out[("bravo_errors", "errors")]
    assert (errors.label, errors.synonyms) == ("에러 건수 · bravo", ["에러 건수"])
    # One service's own word is left as it is.
    assert out[("bravo_devices", "patched")] == known.metrics[-1]
    # The shared device words name the registry's count alone; no label holds a table name.
    named = [m for m in out.values() if "단말 수" in names_of(m) or "기기 수" in names_of(m)]
    assert [m.id for m in named] == [hub.id]
    assert not [m for m in out.values() if m.table.removeprefix("dw.") in m.label]


def test_with_no_registry_the_shared_words_stay_where_they_are():
    known = knowing(joins=False)
    out = by_table(told_apart(known, (t.id for t in known.tables)))
    hub = out[("hub_devices", "devices")]
    assert (hub.label, hub.synonyms) == ("기기 수 · common", ["기기 대수", "기기 수"])
    bravo = out[("bravo_devices", "devices")]
    assert bravo.synonyms == ["디바이스 수", "기기 수", "단말 대수", "단말 수"]


def test_once_told_apart_nothing_changes_again():
    known = knowing()
    once = told_apart(known, (t.id for t in known.tables))
    assert told_apart(once, (t.id for t in once.tables)) == once


def test_metrics_a_person_named_or_of_tables_not_analysed_are_left_as_they_are():
    edits = [{"kind": "metric.update", "metric": "dw.bravo_devices.devices", "label": "단말 수"}]
    known = knowing(edits=edits)
    out = by_table(told_apart(known, ["dw.hub_devices", "dw.bravo_devices"]))
    assert out[("bravo_devices", "devices")] == known.metrics[3]
    assert out[("alpha_devices_us", "devices")] == known.metrics[1]
    # The registry's count analysed is given the words all the same.
    assert "단말 수" in out[("hub_devices", "devices")].synonyms
