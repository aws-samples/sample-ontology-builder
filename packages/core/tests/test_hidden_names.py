"""What a person may not see is named nowhere beside it.

A column kept from a person (DataScope.denied_columns), or a table, is left out of the knowledge
they are shown (firewall.visible) with what reads it. Its name stands in more places than those:
what was measured of another column by it, the id of a join through it, a field of the JSON it
holds. Synthetic throughout: whatever has a name with `hush` in it is kept from the person."""

import copy
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table
from test_row_identity import _known_with_identity, _sales_rows
from test_visible_fields import _filled

from core.analysis.interpret import Filter
from core.analysis.json_text import JsonField
from core.knowledge.model import (
    STORED,
    CodeSet,
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    ConceptRelation,
    DefinitionPair,
    FamilyPartition,
    Individual,
    KnowledgeSnapshot,
    Meaning,
    MeaningDecision,
    MetricKnowledge,
    NameCollision,
    PartitionLag,
    RowIdentity,
    ScopeValue,
    SummaryMatch,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.knowledge.row_identity import IdentityWithheld
from core.knowledge.sql import metric_sql
from core.query.direct import catalog
from core.query.firewall import DataScope, visible
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import Dimension, InnerQuery, Measure, QuerySpec
from core.sources.value_semantics import ValueDecision, ValueResolution

# Each text place of a table's knowledge, and of a column's, that holds no column's name: words
# said of it or read of its source, values of the data, digests, who proposed it. The rest are
# held to what the person may see. A field added to either is one or the other before it is shown.
NAMES_NO_COLUMN = {
    TableKnowledge: "id source_id source_name database name label description grain "
    # The keys of a partition are no column a scope can keep (it would hide which days there are).
    "latest_partition{} latest_partition earliest_partition{} earliest_partition storage_format "
    "scan_floor_proposal.shapes scan_floor_proposal.run scan_floor_samples.sql_digest "
    "scan_floor_samples.kind scan_floor_samples.seen scan_floor_samples.layout file_layout "
    "files_digest newest_date earliest_date partition_lag.first partition_lag.last "
    "proposed_row_identities.marker proposed_row_identities.groups row_identities.marker "
    "row_identities.groups i18n{} i18n.label i18n.description i18n.basis",
    ColumnKnowledge: "type label description source_description unit outcomes.operation "
    "outcomes.success outcomes.failure empty_means.rows empty_means.count_label "
    "source_value_meanings{} no_value_marker proposed_no_value_marker "
    "proposed_no_value_marker_by declined_no_value_markers value_observations.value "
    "value_decisions.project_id value_decisions.value value_decisions.basis "
    "value_decisions.rule_id value_resolutions.value value_resolutions.claims.text "
    "value_resolutions.rule_id value_resolutions.basis no_value_groups excludes_rows_when "
    "proposed_exclusion proposed_exclusion_by declined_exclusions "
    "proposed_exclusion_scope_reason proposed_exclusion_scope_by values value_dynamics{} "
    "value_fills{} "
    "json_fields.path json_fields.values i18n{} i18n.label i18n.description i18n.basis",
}
HUSHED = "hush_code"
KEPT = DataScope(denied_columns=frozenset({f"dw.sales.{HUSHED}", "dw.people.hush_no"}))


def _put(node, text, new):
    if isinstance(node, dict):
        return {(new if k == text else k): _put(v, text, new) for k, v in node.items()}
    if isinstance(node, list):
        return [_put(v, text, new) for v in node]
    return new if node == text else node


@pytest.mark.parametrize("model", NAMES_NO_COLUMN, ids=lambda m: m.__name__)
def test_each_text_of_a_table_leaves_a_kept_columns_name_out_or_holds_no_columns(model):
    sales = table(
        "dw.sales",
        [column("code", "string", "code"), column(HUSHED, "string", "dimension")],
    )
    stored = snapshot([sales]).model_dump(mode="json")
    texts: dict[str, str] = {}
    made = _filled(model, "", texts)
    shown = set()
    for place, text in texts.items():
        field = place.split(".")[0].removesuffix("{}")
        # The columns themselves are the other model's; what a column is called is its own.
        if (model, field) in {(TableKnowledge, "columns"), (ColumnKnowledge, "name")}:
            continue
        known = copy.deepcopy(stored)
        item = known["tables"][0]
        item = item["columns"][0] if model is ColumnKnowledge else item
        item[field] = _put(made[field], text, HUSHED)
        seen = visible(KnowledgeSnapshot.model_validate(known, context=STORED), KEPT)
        if HUSHED in seen.model_dump_json():
            shown.add(place)
    assert shown == set(NAMES_NO_COLUMN[model].split())


def _world() -> KnowledgeSnapshot:
    """Sales by who bought, tied to people: beside what the person may see, the same thing said
    of a column kept from them in each place the knowledge names one."""
    resolutions = [
        ValueResolution(value="-", substitute_identifier="card"),
        ValueResolution(value="0", substitute_identifier=HUSHED),
    ]
    sales = table(
        "dw.sales",
        [
            column("day", "date", "time"),
            column("card", "string", "identifier"),
            column(
                "buyer",
                "string",
                "identifier",
                no_value_groups={"region": ["n"], HUSHED: ["1"]},
                value_resolutions=resolutions,
            ),
            column("region", "string", "code"),
            column("amount", "double", "measure"),
            column(HUSHED, "string", "code"),
        ],
        column_bytes={"region": 10, HUSHED: 20},
        partition_lag={
            name: PartitionLag(min_days=0, max_days=1, first="a", last="b", rows=5)
            for name in ("day", HUSHED)
        },
        row_identities=[
            RowIdentity(
                column="buyer",
                marker="-",
                instead="card",
                groups={"region": ["n"], HUSHED: ["1"]},
            ),
            RowIdentity(column=HUSHED, marker="-", instead="card"),
        ],
        scope_values=[
            ScopeValue(table=t, column=c, value="v", containment=1.0, margin=1.0, entities=9)
            for t, c in (("dw.people", "grade"), ("dw.people", "hush_no"), ("dw.hush", "grade"))
        ],
        unverified={
            "key": f"line 1: {HUSHED} cannot be resolved",
            "join:dw.sales->dw.people": "timed out",
            "join:dw.sales->dw.hush": "timed out",
            "exclusion:region": "timed out",
            f"exclusion:{HUSHED}": "timed out",
        },
    )
    people = table(
        "dw.people",
        [
            column("person", "string", "identifier"),
            column("grade", "string", "code"),
            column("hush_no", "string", "identifier"),
        ],
        role="dimension",
    )
    hush = table("dw.hush", [column("person", "string", "identifier")], role="dimension")
    met = join("dw.sales", "dw.people", ("buyer", "person")).model_copy(
        update={
            "scope_coverage": {
                "dw.sales.region=n,s": 0.9,
                f"dw.sales.{HUSHED}=1": 0.8,
                "dw.people.hush_no=1": 0.7,
            }
        }
    )
    hidden = join("dw.sales", "dw.hush", ("buyer", "person"))

    def counted(name: str, on: str) -> MetricKnowledge:
        return MetricKnowledge(
            id=f"{on}.{name}",
            name=name,
            label=name,
            table=on,
            aggregation="count",
            target_column=None,
            time_column=None,
        )

    metrics = [counted("bought", "dw.sales"), counted("known", "dw.people")]
    pair = (metrics[0].id, metrics[1].id)
    ids = ["dw.sales.buyer", f"dw.sales.{HUSHED}", "dw.people.hush_no", "dw.hush.person"]

    def bound(through: str) -> ConceptBinding:
        return ConceptBinding(table="dw.sales", columns=["buyer"], join=through)

    def tied(name: str, through: str) -> ConceptRelation:
        return ConceptRelation(
            id=name,
            subject="sale",
            object="person",
            table="dw.sales",
            columns=["buyer"],
            join=through,
        )

    return snapshot([sales, people, hush], [met, hidden], metrics).model_copy(
        update={
            "concepts": [
                Concept(
                    name="person", label="Person", identifiers=ids, bindings=[bound(hidden.id)]
                ),
                Concept(name="sale", label="Sale", bindings=[bound(met.id)]),
            ],
            "concept_relations": [tied("r1", met.id), tied("r2", hidden.id)],
            "definition_pairs": [
                DefinitionPair(metrics=pair, summary=SummaryMatch(column=c, groups=3, matched=3))
                for c in ("dw.people.grade", "dw.people.hush_no")
            ],
        }
    )


def test_what_was_measured_by_a_kept_column_is_shown_without_it():
    scope = DataScope(
        tables=frozenset({"dw.sales", "dw.people"}), denied_columns=KEPT.denied_columns
    )
    known = _world()
    seen = visible(known, scope)
    # Nowhere at all; each place says what it said of the columns they see.
    assert "hush" in known.model_dump_json() and "hush" not in seen.model_dump_json()
    sales = seen.table("dw.sales")
    buyer = next(c for c in sales.columns if c.name == "buyer")
    assert buyer.no_value_groups == {"region": ["n"]}
    assert [r.substitute_identifier for r in buyer.value_resolutions] == ["card", None]
    assert sales.column_bytes == {"region": 10}
    assert list(sales.partition_lag) == ["day"]
    assert sales.row_identities == [
        RowIdentity(column="buyer", marker="-", instead="card", groups={"region": ["n"]})
    ]
    assert [(v.table, v.column) for v in sales.scope_values] == [("dw.people", "grade")]
    # What was not counted is said; why, in the engine's words, may name any column it read.
    assert sales.unverified == dict.fromkeys(
        ("key", "join:dw.sales->dw.people", "exclusion:region"), ""
    )
    assert [j.scope_coverage for j in seen.joins] == [{"dw.sales.region=n,s": 0.9}]
    person, sale = seen.concepts
    assert person.identifiers == ["dw.sales.buyer"]
    # Bound and related as before; through what join is said of one they see.
    assert [b.join for c in (person, sale) for b in c.bindings] == [None, "dw.sales->dw.people"]
    assert {r.id: r.join for r in seen.concept_relations} == {
        "r1": "dw.sales->dw.people",
        "r2": None,
    }
    assert [p.summary and p.summary.column for p in seen.definition_pairs] == [
        "dw.people.grade",
        None,
    ]


# What the number of a member is called in a shop's sales, in the base language and in another.
CALLED = {
    "en": ("member number", "会員番号"),
    "ko": ("회원 번호", "member number"),
    "ja": ("会員番号", "회원 번호"),
}


def _called(names: list[str], others: list[str]) -> KnowledgeSnapshot:
    """Each kind of item that has other names, called by `names`, and by `others` in another
    language; and a choice between two figures that go by each of them."""
    now = datetime(2026, 12, 28, tzinfo=UTC)
    i18n = {"en": TextForm(label="Number", synonyms=others, origin="generated", basis="b")}
    called = {"synonyms": names, "i18n": i18n}
    known = _world()
    [bought, count] = known.metrics
    decided = MeaningDecision(decided_by="kim", decided_at=now, evidence=["said so"])
    meaning = Meaning(id="m", alt_labels={"en": others, "ko": names}, decision=decided)
    words = dict.fromkeys(n.strip().casefold() for n in names if n.strip())  # as they are kept
    ties = [NameCollision(word=n, metrics=[bought.id, "dw.sales.again"]) for n in words]
    sales = known.table("dw.sales")
    sales.columns = [c.model_copy(update=called) if c.name == "buyer" else c for c in sales.columns]
    of = {"added_by": "kim", "added_at": now, "source": "kim"}
    again = bought.model_copy(update={"id": "dw.sales.again", "name": "again", **called})
    return known.model_copy(
        update={
            "metrics": [bought.model_copy(update=called), again, count],
            "concepts": [c.model_copy(update=called) for c in known.concepts],
            "individuals": [Individual(name="the desk", **called, **of)],
            "terms": [TermKnowledge(term="number", meaning="who", meaning_id="m", **called, **of)],
            "meanings": [meaning],
            "name_collisions": ties,
        }
    )


def _names(seen: KnowledgeSnapshot) -> list[list[str]]:
    """What each item of `_called` is called, one after another."""
    buyer = next(c for c in seen.table("dw.sales").columns if c.name == "buyer")
    metrics = [m for m in seen.metrics if m.name in ("bought", "again")]
    items = [buyer, *metrics, *seen.concepts, *seen.individuals, *seen.terms]
    [meaning] = seen.meanings
    return [
        *(i.synonyms for i in items),
        *(i.i18n["en"].synonyms for i in items),
        *meaning.alt_labels.values(),
    ]


def _choices(seen: KnowledgeSnapshot) -> list[str]:
    return [c.word for c in seen.name_collisions]


@pytest.mark.parametrize("language", CALLED)
def test_no_other_item_is_called_by_the_name_of_a_kept_column(language):
    """`hush_no` among what a sale's member is called said that the members have such a column, on
    every screen and in what a question is asked with (9 of 832 synonyms, 2026-12-28)."""
    word, other = CALLED[language]
    written = ["hush_no", " HUSH_NO ", "people.hush_no", "dw.people.hush_no"]
    known = _called([written[0], word, *written[1:]], [other, *written])
    scope = DataScope(
        tables=frozenset({"dw.sales", "dw.people"}), denied_columns=KEPT.denied_columns
    )
    seen = visible(known, scope)
    assert "hush" not in seen.model_dump_json().casefold()
    told = _names(seen)
    assert len(told) == 7 * 2 + 2 and {tuple(names) for names in told} == {(word,), (other,)}
    assert _choices(seen) == [word]
    # The version is as it was, and so is what a person is shown who may read the column, or one
    # of that name in another table: it is then a name of theirs.
    whole = visible(known, DataScope(tables=frozenset({"dw.sales", "dw.people"})))
    assert (_names(whole), _choices(whole)) == (_names(known), _choices(known))
    people = known.table("dw.people")
    also = people.model_copy(update={"id": "dw.staff", "name": "staff"})
    known = known.model_copy(update={"tables": [*known.tables, also]})
    scope = DataScope(
        tables=frozenset({"dw.sales", "dw.people", "dw.staff"}), denied_columns=KEPT.denied_columns
    )
    seen = visible(known, scope)
    assert (_names(seen), _choices(seen)) == (_names(known), _choices(known))


@pytest.mark.parametrize(
    ("names", "theirs"),
    [
        # A name that is a word too, whole and not in a longer one.
        (["grade", "top grade", "min. grade", "grades"], ["top grade", "min. grade", "grades"]),
        (["Grade", "people.grade", "dw.people.grade"], []),
        # The fields of a JSON column are read of it: by their own names and after its own.
        (["state", "body.state", 'body["a.b"]', "calls.body.state", "body"], []),
        (["the state", "a.c", "St. b", "", " "], ["the state", "a.c", "St. b", "", " "]),
    ],
)
def test_a_name_is_a_kept_columns_whole_or_after_what_the_column_is_in(names, theirs):
    known = _called(names, names)
    [calls] = _json_world().tables
    calls = calls.model_copy(update={"columns": [c for c in calls.columns if c.name == "body"]})
    known = known.model_copy(update={"tables": [*known.tables, calls]})
    kept = frozenset({"dw.people.grade", "dw.people.hush_no", f"{CALLS}.body"})
    seen = visible(known, DataScope(denied_columns=kept))
    assert {tuple(each) for each in _names(seen)} == {tuple(theirs)}
    assert _choices(seen) == [name.casefold() for name in theirs if name.strip()]
    # A field of a name they have in a column of theirs is theirs; not one said of the kept one.
    sales = known.table("dw.sales")
    sales.columns.append(column("state", "string", "code"))
    if "state" in names:
        told = _names(visible(known, DataScope(denied_columns=kept)))
        assert {tuple(each) for each in told} == {("state",)}


def test_a_word_two_figures_are_still_called_by_is_asked_of_whatever_column_has_the_name():
    """Taken out of their other names it is what their labels say: shown as it was, and one of the
    two is not to be picked in silence."""
    known = _called(["grade"], [])
    kept = DataScope(denied_columns=frozenset({"dw.people.grade"}))
    seen = visible(known, kept)
    assert (_choices(known), _choices(seen)) == (["grade"], [])
    labelled = [m.model_copy(update={"label": "Grade"}) for m in known.metrics[:2]]
    known = known.model_copy(update={"metrics": [*labelled, *known.metrics[2:]]})
    seen = visible(known, kept)
    assert _choices(seen) == ["grade"] and all(m.synonyms == [] for m in seen.metrics)


def test_and_all_of_it_is_there_for_a_person_kept_from_none_of_it():
    known = _world()
    seen = visible(known, DataScope(tables=frozenset({"dw.sales", "dw.people", "dw.hush"})))
    for name in ("tables", "joins", "concepts", "definition_pairs"):
        assert getattr(seen, name) == getattr(known, name), name
    assert [r.join for r in seen.concept_relations] == [r.join for r in known.concept_relations]


def test_why_a_table_was_not_counted_is_told_where_nothing_of_it_is_kept():
    [sales, *_] = visible(_world(), DataScope(tables=frozenset({"dw.sales"}))).tables
    assert sales.unverified == {
        "key": f"line 1: {HUSHED} cannot be resolved",
        "exclusion:region": "timed out",
        f"exclusion:{HUSHED}": "timed out",
    }


CALLS = "table_" + "c" * 32


def _json_world() -> KnowledgeSnapshot:
    """What a person said of the fields of a JSON column, and of a plain one that is named as if
    it were a field of it."""

    def field(name: str, *values: str) -> JsonField:
        return JsonField(path=[name], kind="text", seen=9, values=list(values))

    def said(word: str, of: str, value: str) -> TermKnowledge:
        return TermKnowledge(
            term=word,
            meaning=word,
            refers=[TermRef(table=CALLS, column=of, values=[value])],
            source="user",
            added_by="u",
            added_at="2026-12-01T00:00:00Z",
        )

    def counted(name: str, *kept: Filter, of: str | None = None) -> MetricKnowledge:
        return MetricKnowledge(
            id=f"{CALLS}.{name}",
            name=name,
            label=name,
            table=CALLS,
            aggregation="count_distinct" if of else "count",
            target_column=of,
            filters=list(kept),
            time_column=None,
        )

    calls = table(
        "dw.calls",
        [
            column("call", "string", "identifier"),
            column(
                "body",
                "string",
                "attribute",
                json_fields=[field("state", "secret"), field("a.b", "secret")],
            ),
            column("body.plain", "string", "code"),
            column("bodywork", "string", "code"),
        ],
    ).model_copy(update={"id": CALLS})
    names = ["body.state", 'body["a.b"]', "body.plain", "bodywork"]
    values = ["secret", "secret", "open", "open"]
    decided = ValueDecision(
        project_id="p",
        value="-",
        meaning="missing",
        basis="b",
        members=[f"{CALLS}.{n}" for n in names],
    )
    calls.columns[0] = calls.columns[0].model_copy(update={"value_decisions": [decided]})
    return snapshot(
        [calls],
        metrics=[
            *(
                counted(f"where{i}", Filter(column=n, op="=", value=v))
                for i, (n, v) in enumerate(zip(names, values, strict=True))
            ),
            *(counted(f"of{i}", of=n) for i, n in enumerate(names)),
        ],
    ).model_copy(
        update={
            "terms": [
                said(f"word{i}", n, v) for i, (n, v) in enumerate(zip(names, values, strict=True))
            ],
            "concepts": [
                Concept(
                    name="state",
                    label="State",
                    identifiers=[f"{CALLS}.{n}" for n in names],
                    bindings=[ConceptBinding(table=CALLS, columns=[n]) for n in names],
                )
            ],
            "code_sets": [
                CodeSet(
                    id="s",
                    name="s",
                    table=CALLS,
                    code_column="bodywork",
                    key=[],
                    codes=["open"],
                    columns=[f"{CALLS}.{n}" for n in names],
                )
            ],
        }
    )


def test_what_is_said_of_a_field_of_a_kept_json_column_is_kept_with_it():
    """The field is read of the column, by a name of the column's and its own: a term's value of
    it is a value of the column."""
    known = _json_world()
    seen = visible(known, DataScope(denied_columns=frozenset({f"{CALLS}.body"})))
    text = seen.model_dump_json()
    assert "secret" not in text and "body.state" not in text and "a.b" not in text
    assert [t.term for t in seen.terms] == ["word2", "word3"]
    assert [m.name for m in seen.metrics] == ["where2", "where3", "of2", "of3"]
    # A column of its own by that name is no field of it.
    own = [f"{CALLS}.body.plain", f"{CALLS}.bodywork"]
    [state] = seen.concepts
    assert state.identifiers == own
    assert [b.columns for b in state.bindings] == [["body.plain"], ["bodywork"]]
    assert seen.code_sets[0].columns == own
    call = next(c for c in seen.table(CALLS).columns if c.name == "call")
    assert call.value_decisions[0].members == own


def test_the_fields_of_a_json_column_they_may_see_are_theirs():
    known = _json_world()
    seen = visible(known, DataScope(denied_columns=frozenset({f"{CALLS}.bodywork"})))
    assert [t.term for t in seen.terms] == ["word0", "word1", "word2"]
    assert [m.name for m in seen.metrics] == ["where0", "where1", "where2", "of0", "of1", "of2"]
    fields = [f"{CALLS}.body.state", f'{CALLS}.body["a.b"]', f"{CALLS}.body.plain"]
    assert seen.concepts[0].identifiers == fields
    call = next(c for c in seen.table(CALLS).columns if c.name == "call")
    assert call.value_decisions[0].members == fields


def test_a_family_cut_by_a_day_kept_from_them_is_read_whole():
    """Its ranges say which member holds which days: a question can hold none of them to a day it
    may not read, and all the members are read (plan/combined.py)."""
    parts = [
        table(
            f"dw.part{i}",
            [
                column("id", "string", "identifier"),
                column("hush_day", "date", "time"),
                column("n", "double", "measure"),
            ],
        )
        for i in (1, 2)
    ]
    family = FamilyPartition(
        members=[p.id for p in parts],
        key="id",
        held=dict.fromkeys((p.id for p in parts), 9),
        shared=0,
        ranges={p.id: ["2026-01-01", "2026-01-31"] for p in parts},
        ranged_by="hush_day",
    )
    known = snapshot(parts).model_copy(update={"partitioned_families": [family]})
    # Kept in one member is kept of the family: its ranges are said of them all by one name.
    for kept in ({"dw.part1.hush_day"}, {"dw.part2.hush_day", "dw.part1.hush_day"}):
        [left] = visible(known, DataScope(denied_columns=frozenset(kept))).partitioned_families
        assert (left.ranges, left.ranged_by) == ({}, "")
        assert (left.members, left.key, left.held) == (family.members, "id", family.held)
    some = DataScope(denied_columns=frozenset({"dw.part1.n"}))
    assert visible(known, some).partitioned_families == [family]


# Who a row is where its own identifier holds a placeholder is said by another one: here that
# other is kept from the person asking (test_row_identity: `-` on the rows of segment C).
WITHHELD = DataScope(denied_columns=frozenset({"dw.sales.alt_ref"}))
WHO = {"table": "dw.sales", "column": "account_ref"}
ROWS = Measure(table="dw.sales", column="amount", aggregation="count", label="rows")


def _asked(**said) -> QuerySpec:
    return QuerySpec(answerable=True, **said)


@pytest.mark.parametrize(
    "spec",
    [
        _asked(measures=[Measure(**WHO, aggregation="count_distinct", label="subjects")]),
        _asked(measures=[ROWS], dimensions=[Dimension(**WHO, label="who")]),
        _asked(
            over=InnerQuery(measures=[ROWS], dimensions=[Dimension(**WHO, label="who")]),
            measures=[Measure(table="over", aggregation="count", label="subjects")],
        ),
    ],
    ids=["counted", "broken_down", "counted_over"],
)
def test_who_the_rows_are_is_not_counted_where_what_says_it_is_kept_from_them(spec):
    """Counted by the column alone, the rows of all the others would be one subject's: a wrong
    number, given to this person only."""
    seen = visible(_known_with_identity(), WITHHELD)
    assert "alt_ref" not in seen.model_dump_json()
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(seen, spec, today_is=date(2026, 7, 30))
    assert refused.value.code == "identity.unsaid"
    assert refused.value.params == {"table_label": "dw.sales", "column_label": "account_ref"}


def test_what_does_not_depend_on_who_the_rows_are_is_answered():
    known = _known_with_identity()
    seen = visible(known, WITHHELD)

    def answered(**said) -> set[tuple]:
        plan = compile_plan(seen, _asked(measures=[ROWS], **said), today_is=date(2026, 7, 30))
        own, _ = answer_rows(plan, _ran(loaded(known, _sales_rows()), plan.sql))
        return {tuple(row) for row in own}

    by_segment = Dimension(table="dw.sales", column="segment", label="segment")
    assert answered(dimensions=[by_segment]) == {("A", 2), ("B", 1), ("C", 4)}
    # One subject named: the rows holding its reference, whoever the others are of.
    assert answered(filters=[{**WHO, "op": "=", "value": "u1"}]) == {(2,)}
    # A label of the rows that say none is a group of its own, of no one of them.
    none = [{"when": {**WHO, "op": "=", "value": "-"}, "label": "none"}]
    labels = {"branches": none, "otherwise": "said"}
    by_said = Dimension(table="dw.sales", label="said", labels=labels)
    assert answered(dimensions=[by_said]) == {("none", 4), ("said", 3)}


def test_the_model_that_writes_sql_is_offered_no_count_of_them():
    """The catalog of the SQL path says how such a column is counted, by the other's name: kept
    from them, the column, what is joined by it and what counts it are not offered at all."""
    known = _known_with_identity()
    people = table("dw.people", [column("ref", "string", "identifier")], role="dimension")
    notes = table("dw.notes", [column("ref", "string", "identifier")])
    subjects = MetricKnowledge(
        id="dw.sales.subjects",
        name="subjects",
        label="subjects",
        table="dw.sales",
        aggregation="count_distinct",
        target_column="account_ref",
        time_column=None,
    )
    bought = subjects.model_copy(
        update={
            "id": "dw.sales.bought",
            "name": "bought",
            "label": "bought",
            "aggregation": "count",
            "target_column": None,
        }
    )
    known = known.model_copy(
        update={
            "tables": [*known.tables, people, notes],
            "joins": [
                join("dw.sales", "dw.people", ("account_ref", "ref")),
                join("dw.notes", "dw.sales", ("ref", "account_ref")),
                join("dw.notes", "dw.people", ("ref", "ref")),
            ],
            "metrics": [subjects, bought],
        }
    )

    def offered(given: KnowledgeSnapshot) -> tuple[set[str], list[str], list[str]]:
        told = catalog(given)
        [sales] = [t for t in told["tables"] if t["table"] == "dw.sales"]
        names = {c["name"] for c in sales["columns"]}
        joins = [f"{j['from']}->{j['to']}" for j in told["joins"]]
        return names, joins, [m["label"] for m in told["metrics"]]

    whole, held = offered(known), offered(visible(known, WITHHELD))
    assert "account_ref" in whole[0]
    assert whole[1] == ["dw.sales->dw.people", "dw.notes->dw.sales", "dw.notes->dw.people"]
    assert whole[2] == ["subjects", "bought"]
    assert held == (whole[0] - {"account_ref", "alt_ref"}, whole[1][2:], ["bought"])
    assert "alt_ref" not in str(catalog(visible(known, WITHHELD)))
    with pytest.raises(IdentityWithheld):
        metric_sql(visible(known, WITHHELD), subjects)
