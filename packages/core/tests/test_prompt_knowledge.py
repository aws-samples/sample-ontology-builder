from datetime import UTC, datetime

import pytest

from core.analysis.json_text import JsonField
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import CodeDomain, MetricKnowledge, TermKnowledge, TermRef, ValueLabel
from core.query.firewall import DataScope, visible
from core.query.held import HeldDefinition
from core.query.prompt_knowledge import FEW_VALUES, description_shown, detail, needed_tables
from core.query.row_scope import RowScope
from packages.core.tests.test_query_semantics import column, join, snapshot, table


def test_selected_resources_add_paths_without_the_whole_neighbourhood():
    def item(id):
        return table(id, [column("id", "string", "identifier")])

    known = snapshot(
        [item("d.a"), item("d.b"), item("d.bridge"), *[item(f"d.noise{i}") for i in range(100)]],
        [
            join("d.a", "d.bridge", ("id", "id")),
            join("d.b", "d.bridge", ("id", "id")),
            *[join("d.a", f"d.noise{i}", ("id", "id")) for i in range(100)],
        ],
    )
    assert needed_tables(known, ["d.a", "d.b"], "") == {"d.a", "d.b", "d.bridge"}


def test_only_relevant_definitions_and_requested_codes_are_shown_but_execution_stays_whole():
    root = table(
        "d.events",
        [
            column("id", "string", "identifier"),
            column("status", "string", "code", code_domain="codes"),
        ],
    )
    known = snapshot([root], [])
    known.code_domains = [
        CodeDomain(
            id="codes",
            table=root.id,
            code_column="status",
            label_column=None,
            values={str(i): f"Label {i}" for i in range(500)},
        )
    ]
    known.metrics = [
        MetricKnowledge(
            id="count",
            name="count",
            label="Count",
            table=root.id,
            aggregation="count",
            target_column=None,
            time_column=None,
            filters=[{"column": "status", "op": "=", "value": "310"}],
        )
    ]
    known.terms = [
        TermKnowledge(
            term=name,
            meaning="Description " * 50,
            refers=[],
            source="approved",
            added_by="owner",
            added_at=datetime.now(UTC),
        )
        for name in ["Revenue", *[f"Unrelated {i}" for i in range(700)]]
    ]
    known._source_context = {
        "tables": {root.id: {"service": "Service"}},
        "collections": [],
        "terms": [
            {
                "term": "Revenue",
                "source": "approved",
                "available": False,
                "requirement": "resource",
                "tables": [],
                "collections": [],
                "evidence": [],
            }
        ],
    }
    before = known.model_dump_json()
    shown = detail(known, [root.id], "Revenue for status 499")
    assert [t.term for t in shown.terms] == ["Revenue"]
    assert {"499", "310"} <= shown.code_domains[0].values.keys()
    assert "100" not in shown.code_domains[0].values
    assert shown._source_context["terms"][0]["available"] is False
    assert known.model_dump_json() == before and len(known.terms) == 701


def test_a_default_filter_on_a_shown_table_stays_visible_unnamed():
    orders = table(
        "d.orders",
        [column("id", "string", "identifier"), column("customer", "string", "dimension")],
    )
    other = table("d.other", [column("id", "string", "identifier")])
    known = snapshot([orders, other], [])

    def term(name, refers):
        return TermKnowledge(
            term=name,
            meaning="",
            refers=refers,
            default_filter=True,
            source="approved",
            added_by="owner",
            added_at=datetime.now(UTC),
        )

    known.terms = [
        term("ours", [TermRef(table=orders.id, column="customer", values=["C1"])]),
        term("elsewhere", [TermRef(table=other.id, column="id", values=["X"])]),
    ]
    shown = detail(known, [orders.id], "how many orders last week")
    assert [t.term for t in shown.terms] == ["ours"]
    compact = detail(known, [orders.id], "how many orders last week", compact=True)
    assert "customer" in {c.name for c in compact.tables[0].columns}


def _denominator_dependencies():
    numerator = table("d.numerator", [column("amount", "double", "measure")])
    denominator = table(
        "d.denominator",
        [
            column("id", "string", "identifier"),
            column("policy_id", "string", "identifier"),
            column("tenant", "string", "attribute", values=["tenant-a", "tenant-b"]),
        ],
        key_columns=["id"],
        key_verified=True,
    )
    policy = table(
        "d.policy",
        [
            column("id", "string", "identifier"),
            column("team", "string", "attribute", values=["team-a", "team-b"]),
            column("test_yn", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    unrelated = table("d.unrelated", [column("id", "string", "identifier")])
    known = snapshot(
        [numerator, denominator, policy, unrelated],
        [join(denominator.id, policy.id, ("policy_id", "id"))],
    )
    known.metrics = [
        MetricKnowledge(
            id="ratio",
            name="ratio",
            label="Ratio",
            table=numerator.id,
            aggregation="sum",
            target_column="amount",
            time_column=None,
            divide_by="denominator",
        ),
        MetricKnowledge(
            id="denominator",
            name="denominator",
            label="Denominator",
            table=denominator.id,
            aggregation="count",
            target_column=None,
            time_column=None,
        ),
    ]
    for name, target, field, value in [
        ("denominator tenant", denominator.id, "tenant", "tenant-a"),
        ("policy team", policy.id, "team", "team-a"),
        ("unrelated default", unrelated.id, "id", "unrelated-a"),
    ]:
        known.terms.append(
            TermKnowledge(
                term=name,
                meaning="Required default",
                refers=[TermRef(table=target, column=field, values=[value])],
                default_filter=True,
                source="synthetic",
                added_by="tester",
                added_at=datetime.now(UTC),
            )
        )
    return known


def test_defaults_on_added_denominator_and_rule_dependencies_remain_in_compact_detail():
    known = _denominator_dependencies()
    before = known.model_dump_json()
    shown = detail(known, ["d.numerator"], "conversion ratio", compact=True)
    assert {t.id for t in shown.tables} == {"d.numerator", "d.denominator", "d.policy"}
    assert {m.id for m in shown.metrics} == {"ratio", "denominator"}
    assert {t.term for t in shown.terms} == {"denominator tenant", "policy team"}
    assert all(t.default_filter for t in shown.terms)
    denominator = {c.name: c for c in shown.table("d.denominator").columns}
    policy = {c.name: c for c in shown.table("d.policy").columns}
    assert denominator["tenant"].values == ["tenant-a"]
    assert policy["team"].values == ["team-a"]
    assert policy["test_yn"].excludes_rows_when == "Y"
    assert shown.joins == known.joins
    assert known.model_dump_json() == before


def test_default_table_scope_on_a_late_dependency_is_kept_without_unrelated_terms():
    known = _denominator_dependencies()
    scope = known.terms[0].model_copy(
        update={
            "term": "preferred denominator",
            "default_filter": False,
            "default_scope": True,
            "refers": [TermRef(table="d.denominator")],
        }
    )
    known.terms.append(scope)
    shown = detail(known, ["d.numerator"], "conversion ratio")
    assert scope in shown.terms
    assert "unrelated default" not in {term.term for term in shown.terms}


def test_a_seeded_metric_is_kept_past_the_four_bm25_ranks_higher_on_its_table():
    from core.query.seeds import Seeds

    root = table("d.visits", [column("uid", "string", "identifier")])
    known = snapshot([root], [])
    known.metrics = [
        MetricKnowledge(
            id=f"m{i}",
            name=f"visit_count_{i}",
            label=f"visit count {i}",
            table=root.id,
            aggregation="count",
            target_column=None,
            time_column=None,
        )
        for i in range(8)
    ]
    question = "visit count by day"
    unseeded = {m.id for m in detail(known, [root.id], question).metrics}
    assert len(unseeded) == 4
    left_out = sorted({m.id for m in known.metrics} - unseeded)[0]
    seeded = detail(known, [root.id], question, seeds=Seeds(metrics=frozenset({left_out})))
    assert left_out in {m.id for m in seeded.metrics}


def test_a_seed_brings_its_table_and_column_and_one_outside_the_view_is_no_seed():
    from core.query.seeds import Seeds

    shown_table = table("d.a", [column("id", "string", "identifier")])
    other = table(
        "d.b", [column("id", "string", "identifier"), column("score", "double", "measure")]
    )
    known = snapshot([shown_table, other], [])
    picked = detail(
        known,
        [shown_table.id],
        "anything",
        compact=True,
        seeds=Seeds(columns=frozenset({"d.b.score", "d.hidden.secret"})),
    )
    assert {t.id for t in picked.tables} == {"d.a", "d.b"}
    assert "score" in {c.name for c in picked.table("d.b").columns}


def test_an_item_the_search_found_is_kept_where_its_table_is_shown_and_adds_no_other():
    from core.query.seeds import Seeds

    a = table("d.a", [column("id", "string", "identifier")])
    b = table("d.b", [column("id", "string", "identifier")])
    known = snapshot([a, b], [])
    known.metrics = [
        MetricKnowledge(
            id=f"{t}.m{i}",
            name=f"count_{i}",
            label=f"count {i}",
            table=t,
            aggregation="count",
            target_column=None,
            time_column=None,
        )
        for t in ("d.a", "d.b")
        for i in range(6)
    ]
    found = Seeds(metrics=frozenset({"d.a.m5", "d.b.m5"}))
    shown = detail(known, ["d.a"], "count", found=found)
    assert {t.id for t in shown.tables} == {"d.a"}
    assert "d.a.m5" in {m.id for m in shown.metrics}
    assert "d.b.m5" not in {m.id for m in shown.metrics}
    anchored = detail(known, ["d.a"], "count", found=Seeds(tables=frozenset({"d.b"})))
    assert {t.id for t in anchored.tables} == {"d.a", "d.b"}


def test_a_whole_table_keeps_every_column_and_a_joined_one_its_keys():
    a = table(
        "d.a",
        [
            column("id", "string", "identifier"),
            *[column(f"x{i}", "string", "attribute") for i in range(30)],
        ],
    )
    b = table(
        "d.b",
        [
            column("id", "string", "identifier"),
            *[column(f"y{i}", "string", "attribute") for i in range(30)],
        ],
    )
    known = snapshot([a, b], [])
    shown = detail(known, ["d.a", "d.b"], "anything", compact=True, whole=["d.a"])
    assert len(shown.table("d.a").columns) == 31
    assert len(shown.table("d.b").columns) < 31


def _claims():
    """Claims with their state, their town (more values than are always shown) and a JSON
    text of which one field's two values were all measured, another's only some."""
    trigger = column("trg", "string", "attribute")
    trigger.json_fields = [
        JsonField(
            path=["habitable"],
            kind="boolean",
            seen=9,
            values=["true", "false"],
            values_complete=True,
        ),
        JsonField(path=["note"], kind="text", seen=9, values=["wet"], values_complete=False),
    ]
    towns = [f"T{i}" for i in range(FEW_VALUES + 1)]
    claim = table(
        "d.claim",
        [
            column("id", "string", "identifier", values=["1", "2"]),
            column("state", "string", "code", values=["ST", "DC", "WD"]),
            column("town", "string", "dimension", values=towns),
            trigger,
        ],
    )
    branch = table(
        "d.branch",
        [
            column("id", "string", "identifier"),
            column("kind", "string", "code", values=["A", "B"]),
            column("tier", "string", "code", values=["X", "Y"]),
        ],
    )
    return snapshot([claim, branch], [])


def _values(known, question, **how):
    shown = detail(with_field_columns(known), ["d.claim", "d.branch"], question, **how)
    return {f"{t.id}.{c.name}": c.values for t in shown.tables for c in t.columns}


def test_a_category_of_few_values_is_shown_with_them_where_its_table_is_whole():
    # The question names no value: a column's few values and a JSON field's are shown alike.
    whole = _values(_claims(), "How many claims at each level?")
    assert whole["d.claim.state"] == ["ST", "DC", "WD"]
    assert whole["d.claim.trg.habitable"] == ["true", "false"]
    # A longer list is cut to what is asked, a field only some of whose values were seen
    # lists none, and an identifier's values name no category.
    assert whole["d.claim.town"] == whole["d.claim.trg.note"] == whole["d.claim.id"] == []
    assert _values(_claims(), "Claims of T3")["d.claim.town"] == ["T3"]
    # Of a table shown by its keys, only the column asked for.
    lean = _values(_claims(), "Claims by branch kind", compact=True, whole=["d.claim"])
    assert lean["d.claim.trg.habitable"] == ["true", "false"]
    assert lean["d.branch.kind"] == ["A", "B"]
    assert not lean.get("d.branch.tier")


def test_the_few_values_shown_are_only_those_the_person_may_read():
    asked = "How many claims at each level?"
    kept_from = DataScope(denied_columns=frozenset({"d.claim.trg"}))
    assert not [name for name in _values(visible(_claims(), kept_from), asked) if "trg" in name]
    one = DataScope(rows=(RowScope(table="d.claim", column="state", values=frozenset({"ST"})),))
    assert _values(visible(_claims(), one), asked)["d.claim.state"] == ["ST"]


def test_a_shown_code_column_says_its_codes_and_one_a_document_explains_is_shown():
    """A claim's states, listed in the handbook, were asked back: the short form showed the
    column without what its codes mean, or left it out (2026-12-24). A column whose codes a
    document explains is in the short form of its table; what the codes mean is written at
    every column shown, where they are few."""

    def coded(name, count):
        return column(
            name,
            "string",
            "code",
            values=[f"{name}{i}" for i in range(count)],
            value_labels={f"{name}{i}": ValueLabel(meaning=f"m{i}") for i in range(count)},
        )

    b = table(
        "d.b",
        [
            column("id", "string", "identifier"),
            coded("st", 6),
            coded("kd", 6),
            coded("rg", 40),
            *[column(f"y{i}", "string", "attribute") for i in range(30)],
        ],
        grain_columns=["id"],
    )
    a = table("d.a", [column("id", "string", "identifier")], grain_columns=["id"])
    known = snapshot([a, b], [join("d.a", "d.b", ("id", "id"))])
    known._document_labels = {"d.b.st": "Handbook.pdf", "d.b.rg": "Handbook.pdf"}
    shown = detail(known, ["d.a", "d.b"], "anything", compact=True, whole=["d.a"]).table("d.b")
    columns = {c.name: c for c in shown.columns}
    assert "st" in columns and "kd" not in columns
    assert {k: v.meaning for k, v in columns["st"].value_labels.items()} == {
        f"st{i}": f"m{i}" for i in range(6)
    }
    # Whose words they are is said beside a description written before the document was read.
    st = next(c for c in b.columns if c.name == "st").model_copy(
        update={"description": "A state code; its meanings are not documented."}
    )
    assert description_shown(known, b, st) == {
        "description": "A state code; its meanings are not documented.",
        "value_labels_from": "Handbook.pdf",
    }
    assert description_shown(known, b, st.model_copy(update={"description": ""})) == {
        "value_labels_from": "Handbook.pdf"
    }
    assert description_shown(known, b, next(c for c in b.columns if c.name == "kd")) == {}
    # A person of part of the data may not open it: a document says so, no name of it.
    theirs = known.model_copy()
    theirs._scoped = True
    assert description_shown(theirs, b, st)["value_labels_from"] == "a document"
    # Too many to write at every table: said where the table is shown whole.
    assert columns["rg"].value_labels == {}
    whole = detail(known, ["d.a", "d.b"], "anything", compact=True, whole=["d.b"]).table("d.b")
    assert len(whole.columns) == len(b.columns)
    assert len({c.name: c for c in whole.columns}["kd"].value_labels) == 6


@pytest.mark.parametrize("source", ["document:guide", "conversation:c1"])
def test_what_a_definition_is_computed_from_is_sent_though_its_words_name_none_of_it(source):
    """A document's definition of a word, read into a calculation on the catalog: a question
    saying the word was sent none of what it is computed from where the document's words name
    no column, so in a catalog of many tables its rows could not be counted by anything."""
    stay = table(
        "d.stay",
        [
            column("stay_id", "string", "identifier"),
            column("until", "date", "attribute"),
            column("left", "date", "attribute"),
            *[column(f"x{i}", "string", "attribute") for i in range(30)],
            column("extra", "string", "attribute"),
        ],
    )
    stay.columns[-1].json_fields = [JsonField(path=["fee", "waived"], kind="boolean", seen=9)]
    others = [
        table(f"d.t{i}", [column("id", "string", "identifier"), column("note", "string", "code")])
        for i in range(30)
    ]
    document = source.startswith("document:")
    left, until = ({"table": "d.stay", "column": c} for c in ("left", "until"))
    late = HeldDefinition.model_validate(
        {
            "id": "doc:late0000" if document else "d00000001",
            "term": "Late stay",
            "kind": "condition",
            "table": "d.stay",
            "condition": {
                "all_of": [
                    {"columns": {"column": left, "op": ">", "other": until}},
                    {"table": "d.stay", "column": "extra.fee.waived", "op": "=", "value": "false"},
                ]
            },
            "words": "a guest who left after the day booked to, no fee waived",
            "whole": True,
        }
    )
    term = TermKnowledge(
        term="Late stay",
        meaning="A guest who left after the day booked to, the fee not waived.",
        source=source,
        added_by="document" if document else "u",
        added_at=datetime.now(UTC),
        held=late.model_dump(mode="json"),
    )
    known = snapshot([stay, *others]).model_copy(update={"terms": [term]})
    question = "How many late stays were there?"
    assert needed_tables(known, [], question) == {"d.stay"}
    shown = detail(with_field_columns(known), ["d.stay"], question, compact=True).table("d.stay")
    names = {c.name for c in shown.columns}
    assert names >= {"left", "until", "extra.fee.waived"} and len(names) < 12
    # A word of the conversation the question does not say is none of its own, and a term
    # holding nothing is linked by what it refers to, as it was.
    other = "How many notes were there?"
    assert needed_tables(known, [], other) == ({"d.stay"} if document else set())
    bare = known.model_copy(update={"terms": [term.model_copy(update={"held": None})]})
    assert needed_tables(bare, [], question) == set()


@pytest.mark.parametrize("fields", [[], [JsonField(path=["fee"], kind="number", seen=9)]])
def test_the_date_a_definition_reads_a_part_of_is_sent(fields):
    """Its own words name no column: which hour, and that there is one, is told by the date."""
    walk = table(
        "d.walk",
        [
            column("walk_id", "string", "identifier"),
            column("began", "timestamp", "time"),
            column("ended", "timestamp", "time"),
            *[column(f"x{i}", "string", "attribute") for i in range(30)],
            column("extra", "string", "attribute", json_fields=fields),
        ],
    )
    late = {"table": "d.walk", "column": "began.hour_of_day", "op": ">=", "value": "20"}
    held = {"id": "doc:late0000", "term": "Late walk", "kind": "condition", "table": "d.walk",
            "condition": late, "words": "a walk after dark", "whole": True}  # fmt: skip
    term = TermKnowledge(
        term="Late walk",
        meaning="A walk after dark.",
        source="document:guide",
        added_by="document",
        added_at=datetime.now(UTC),
        held=HeldDefinition.model_validate(held).model_dump(mode="json"),
    )
    known = with_field_columns(snapshot([walk])).model_copy(update={"terms": [term]})
    shown = detail(known, ["d.walk"], "How many late walks?", compact=True).table("d.walk")
    names = {c.name for c in shown.columns}
    assert "began" in names and len(names) < 12
    assert not any(name.startswith("began.") for name in names)
    bare = known.model_copy(update={"terms": []})
    without = detail(bare, ["d.walk"], "How many late walks?", compact=True).table("d.walk")
    assert names - {c.name for c in without.columns} <= {"began"}
