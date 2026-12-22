"""Tables alike in structure, one per game of a template, are a family (labels.
table_families, from their columns alone); a question that does not pick a member is
never answered from one picked silently (alike_tables.family_choice): the member it
names, else the family's default (a person's term), said, else asked back. Synthetic."""

from datetime import UTC, datetime

import pytest

from core.knowledge.edit import EditError, TermAdd, TermUpdate, apply_change
from core.knowledge.labels import table_families
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.alike_tables import alike_tables, family_choice, family_gate
from core.query.spec import Dimension, Measure, QuerySpec, StatedScope
from core.query.stated_scopes import reading

GAMES = ("alpha", "bravo", "charlie")


def test_selected_member_also_controls_another_members_filter():
    from core.query.spec import Condition

    spec = asking("alpha").model_copy(
        update={"filters": [Condition(table="dw.bravo_user_mst", column="c00", op="=", value="x")]}
    )
    moved, clarification = family_choice(knowing(), spec, "NRU", ["dw.alpha_user_mst"])
    assert clarification is None
    assert moved.filters[0].table == "dw.alpha_user_mst"
    # A literal that happens to be an identifier must never be rewritten.
    spec.filters[0].value = "dw.bravo_user_mst"
    moved, clarification = family_choice(knowing(), spec, "NRU", ["dw.alpha_user_mst"])
    assert moved.filters[0].value == "dw.bravo_user_mst"


def test_selected_scope_gate_rejects_mixing_but_allows_shared_tables_and_comparisons():
    from core.query.alike_tables import selected_conflict

    tables = {"dw.alpha_user_mst", "dw.bravo_user_mst"}
    chosen = ["dw.alpha_user_mst"]
    assert selected_conflict(knowing(), "NRU", tables, chosen) is not None
    assert selected_conflict(knowing(), "alpha와 bravo 비교", tables, chosen) is None
    # Every region is the intent's reading of the words (stated_scopes), not a phrase list.
    every = StatedScope(reading="every", of="지역", kind="part", quote="전체 지역")
    with reading([every]):
        assert selected_conflict(knowing(), "전체 지역 NRU", tables, chosen) is None
    assert (
        selected_conflict(knowing(), "NRU", {"dw.alpha_user_mst", "shared.codes"}, chosen) is None
    )


def test_retarget_uses_exact_metric_definition_not_its_name_or_identifier_shape():
    known = knowing()
    known.metrics[0].id = "metric-alpha"
    known.metrics[1].id = "metric-bravo"
    spec = QuerySpec(answerable=True, measures=[Measure(metric="metric-bravo", label="NRU")])
    moved, clarification = family_choice(known, spec, "NRU", ["dw.alpha_user_mst"])
    assert clarification is None and moved.measures[0].metric == "metric-alpha"
    known.metrics[0].aggregation = "avg"
    _, clarification = family_choice(known, spec, "NRU", ["dw.alpha_user_mst"])
    assert clarification is not None


def test_explicit_region_change_overrides_prior_choice_without_substring_guessing():
    known = knowing(
        tables=[
            master("eu").model_copy(update={"label": "users"}),
            master("us").model_copy(update={"label": "users"}),
        ]
    ).model_copy(update={"metrics": [nru("eu"), nru("us")]})
    # A sentence all in capitals says nothing by its case: "US" is a part the intent named
    # (stated_scopes), not a word the code recognises.
    named = StatedScope(reading="named", of="US", kind="part", quote="US")
    with reading([named]):
        moved, clarification = family_choice(known, asking("eu"), "US NRU", ["dw.eu_user_mst"])
    assert clarification is None and moved.measures[0].metric == nru("us").id
    kept, clarification = family_choice(known, asking("eu"), "customer NRU", ["dw.eu_user_mst"])
    assert clarification is None and kept.measures[0].metric == nru("eu").id


def columns(n: int, *, extra: int = 0, kind: str = "string") -> list[ColumnKnowledge]:
    made = [ColumnKnowledge(name=f"c{i:02d}", type=kind, role="other") for i in range(n)]
    return made + [ColumnKnowledge(name=f"x{i}", type="string", role="other") for i in range(extra)]


def master(game: str, cols: list[ColumnKnowledge] | None = None, role: str = "snapshot"):
    return TableKnowledge(
        id=f"dw.{game}_user_mst", source_id="s", database="dw", name=f"{game}_user_mst",
        role=role, label=f"{game.upper()} 유저 마스터", columns=cols or columns(20),
    )  # fmt: skip


def nru(game: str) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"dw.{game}_user_mst.nru", name="nru", label="NRU", table=f"dw.{game}_user_mst",
        aggregation="count", target_column=None, filters=[], time_column=None,
    )  # fmt: skip


def knowing(*terms: TermKnowledge, tables=None) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=tables or [master(g) for g in GAMES], joins=[], code_domains=[], concepts=[],
        metrics=[nru(g) for g in GAMES], terms=list(terms),
    )  # fmt: skip


def default(game: str, word: str = "기본 게임") -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning="게임을 말하지 않으면 이 게임",
        refers=[TermRef(table=f"dw.{game}_user_mst")],
        source="test", added_by="alice", added_at=datetime.now(UTC), default_scope=True,
    )  # fmt: skip


def asking(game: str) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[Measure(metric=nru(game).id, label="NRU")])


def test_a_family_is_read_from_the_columns_alone_and_its_tolerance_is_one_column():
    assert [sorted(t.id for t in f) for f in table_families(knowing().tables)] == [
        [f"dw.{g}_user_mst" for g in GAMES]
    ]
    # One column a template adds, of 20: still one family (20/21 of the pairs alike).
    widened = [master("alpha"), master("bravo", columns(20, extra=1))]
    assert len(table_families(widened)) == 1
    # Two of 10 different (8/12 alike), another role, another type: no family.
    narrow = [master("alpha", columns(10)), master("bravo", columns(8, extra=2))]
    assert table_families(narrow) == []
    assert table_families([master("alpha"), master("bravo", role="event")]) == []
    assert table_families([master("alpha"), master("bravo", columns(20, kind="bigint"))]) == []
    # Two small dictionaries (a code and its name) are alike in structure and nothing else.
    assert table_families([master("alpha", columns(2)), master("bravo", columns(2))]) == []


def test_a_question_naming_no_member_is_asked_back_with_the_members_as_options():
    _, asked = family_choice(knowing(), asking("bravo"), "어제 NRU 알려줘")
    assert asked is not None and asked.kind == "choice"
    *members, each = asked.options
    assert [o.refers[0].table for o in members] == [f"dw.{g}_user_mst" for g in GAMES]
    # One more: every member apart, never summed (a figure per member).
    assert each.label == "범위마다 따로 보기" and len(each.refers) == len(GAMES)


def test_a_question_naming_a_member_is_answered_from_it_whichever_the_model_read():
    for read in GAMES:
        spec, asked = family_choice(knowing(), asking(read), "charlie 어제 NRU 알려줘")
        assert asked is None and [m.metric for m in spec.measures] == [nru("charlie").id]
    # The member asked for, said nothing of the others.
    assert alike_tables(knowing(), asking("charlie"), "charlie 어제 NRU") == []


def test_a_default_answers_a_question_naming_none_and_says_so_but_a_named_member_wins():
    known = knowing(default("alpha"))
    spec, asked = family_choice(known, asking("bravo"), "어제 NRU 알려줘")
    assert asked is None and [m.metric for m in spec.measures] == [nru("alpha").id]
    [said] = alike_tables(known, spec, "어제 NRU 알려줘")
    assert said.code == "table.default_scope" and said.params["term"] == "기본 게임"
    # Naming another member wins over the default.
    spec, asked = family_choice(known, asking("alpha"), "bravo NRU 알려줘")
    assert asked is None and [m.metric for m in spec.measures] == [nru("bravo").id]


def test_a_spec_reading_several_members_on_purpose_is_answered_as_it_asks():
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=nru("alpha").id, label="A"),
            Measure(metric=nru("bravo").id, label="B"),
        ],
    )
    assert family_choice(knowing(), both, "게임별 NRU") == (both, None)


def test_a_twin_without_the_metric_read_is_asked_back_not_answered_another_way():
    known = knowing(default("alpha"))
    known = known.model_copy(update={"metrics": [nru("bravo"), nru("charlie")]})
    _, asked = family_choice(known, asking("bravo"), "어제 NRU")
    assert asked is not None  # the default has no NRU of its own: not the same question


def test_one_default_per_family_and_a_default_names_a_member():
    known = apply_change(knowing(), TermAdd(term=default("alpha")))
    with pytest.raises(EditError, match=r"\[term.default_scope_taken\]"):
        apply_change(known, TermAdd(term=default("bravo", word="다른 기본")))
    plain = TermKnowledge(
        term="기본 2", meaning="m", refers=[TermRef(table="dw.charlie_user_mst")],
        source="t", added_by="a", added_at=datetime.now(UTC),
    )  # fmt: skip
    known = apply_change(known, TermAdd(term=plain))
    with pytest.raises(EditError, match=r"\[term.default_scope_taken\]"):
        apply_change(known, TermUpdate(term="기본 2", default_scope=True))
    lone = knowing(tables=[master("alpha"), master("solo", columns(7))])
    with pytest.raises(EditError, match=r"\[term.default_scope_no_family\]"):
        apply_change(lone, TermAdd(term=default("solo")))


def test_through_the_answer_a_family_member_not_picked_is_asked_and_a_default_answered():
    import sys
    from datetime import date
    from pathlib import Path

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import FakeModel

    def asked(known: KnowledgeSnapshot, question: str):
        return answer(
            question, known, client=FakeModel(asking("bravo").model_dump(mode="json")),
            model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["7"]], 0),
            today=date(2026, 7, 30),
        )  # fmt: skip

    none = asked(knowing(), "어제 NRU 알려줘")
    assert none.status == "needs_clarification" and none.sql == ""
    assert len(none.clarification.options) == 3 + 1  # the members, and every one apart
    named = asked(knowing(), "charlie NRU 알려줘")
    assert named.status == "answered" and "charlie_user_mst" in named.sql
    defaulted = asked(knowing(default("alpha")), "어제 NRU 알려줘")
    assert defaulted.status == "answered" and "alpha_user_mst" in defaulted.sql
    assert "table.default_scope" in {n.code for n in defaulted.notes}


def _through_a_later_path(
    known: KnowledgeSnapshot, question: str, engine: str, sql: str, first: dict | None = None
):
    """The QuerySpec cannot say the question (or passes it on as `first`); a later path
    (Ontop, SQL a model wrote) answers with `sql`, its own reading: the answer as the
    person gets it."""
    import sys
    from datetime import date
    from pathlib import Path as FilePath

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.path import Path, PathAnswer

    sys.path.insert(0, str(FilePath(__file__).parent))
    from test_query import FakeModel

    cannot = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}
    later = Path(
        engine=engine,
        run=lambda q, s, p: PathAnswer(status="answered", sql=sql, columns=["n"], rows=[["7"]]),
    )
    return answer(
        question, known, client=FakeModel(first or cannot), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["7"]], 0), today=date(2026, 7, 30),
        later=[later],
    )  # fmt: skip


@pytest.mark.parametrize("engine", ["ontop", "direct"])
def test_every_path_s_answer_from_a_member_not_picked_is_asked_back(engine):
    read_bravo = 'SELECT count(*) AS "n" FROM "dw"."bravo_user_mst"'
    asked = _through_a_later_path(knowing(), "어제 NRU 알려줘", engine, read_bravo)
    assert asked.status == "needs_clarification" and asked.rows == [] and asked.sql == ""
    assert len(asked.clarification.options) == 3
    [*_, unpicked] = asked.fallthrough
    assert (unpicked.engine, unpicked.kind) == (engine, "family.unpicked")
    assert "bravo_user_mst" in unpicked.sql  # what it would have answered, kept
    # A member the question names is answered; so is the default, said.
    named = _through_a_later_path(knowing(), "bravo NRU 알려줘", engine, read_bravo)
    assert named.status == "answered" and named.rows == [["7"]]
    read_alpha = read_bravo.replace("bravo", "alpha")
    by_default = _through_a_later_path(knowing(default("alpha")), "어제 NRU", engine, read_alpha)
    assert by_default.status == "answered"
    assert "table.default_scope" in {n.code for n in by_default.notes}
    # A member that is neither named nor the default, with a default set: asked back.
    off_default = _through_a_later_path(knowing(default("alpha")), "어제 NRU", engine, read_bravo)
    assert off_default.status == "needs_clarification"
    # A figure per member, on purpose: answered.
    both = f"{read_alpha} UNION ALL {read_bravo}"
    assert _through_a_later_path(knowing(), "게임별 NRU", engine, both).status == "answered"


@pytest.mark.parametrize("engine", ["ontop", "direct"])
@pytest.mark.parametrize("form", ["list", "object", None])
def test_only_a_calculation_no_spec_can_say_is_refused_over_the_member_a_later_path_read(
    engine, form
):
    """A later path read one member beside another table. Passed on for how its result is
    shown (a JSON output no column holds), which member is a question to ask; for a
    calculation no spec can say (None), picking one does not make it sayable."""
    region = TableKnowledge(
        id="dw.region", source_id="s", database="dw", name="region",
        role="snapshot", label="지역", columns=columns(6),
    )  # fmt: skip
    known = knowing(tables=[*(master(g) for g in GAMES), region])
    shown = {
        "answerable": True,
        "dimensions": [{"table": region.id, "column": "c00", "label": "지역"}],
        "measures": [{"table": region.id, "aggregation": "count", "label": "건수"}],
        "outputs": [
            {"asked": "지역", "column": "지역"},
            {"asked": "지역별 유저 목록", "column": "", "form": form},
        ],
    }
    sql = 'SELECT count(*) AS "n" FROM "dw"."region" r JOIN "dw"."bravo_user_mst" u ON 1=1'
    got = _through_a_later_path(known, "지역별 유저 목록", engine, sql, shown if form else None)
    assert got.rows == [] and got.sql == ""
    first, unpicked = got.fallthrough
    assert unpicked.kind == "family.unpicked"
    if form is None:
        assert first.kind == "shape" and got.clarification is None
        assert (got.status, got.message) == ("not_answerable", first.reason)
        return
    assert first.kind == "answer.asked_unshown"
    assert got.status == "needs_clarification" and len(got.clarification.options) == 3


def test_a_member_reached_through_a_table_that_joins_it_is_that_table_s_choice():
    """A game's own table (its characters) joins that game's user master for its rules:
    an answer from it reads the member without the question naming it, decided by the
    table it reads, and is answered."""
    from core.knowledge.model import JoinKnowledge

    characters = TableKnowledge(
        id="dw.alpha_character_mst", source_id="s", database="dw", name="alpha_character_mst",
        role="snapshot", label="캐릭터 마스터", columns=columns(6),
    )  # fmt: skip
    joined = JoinKnowledge(
        id="c->u", child_table=characters.id, parent_table="dw.alpha_user_mst",
        pairs=[("c00", "c00")], cardinality="N:1", inner_safe=True,
    )  # fmt: skip
    known = knowing(tables=[*(master(g) for g in GAMES), characters])
    known = known.model_copy(update={"joins": [joined]})
    sql = 'SELECT count(*) FROM "dw"."alpha_character_mst" c JOIN "dw"."alpha_user_mst" u ON 1=1'
    asked, _ = family_gate(known, "어제 캐릭터 AU", {characters.id, "dw.alpha_user_mst"})
    assert asked is None
    # The same member read alone is still not the question's choice.
    asked, _ = family_gate(known, "어제 AU", {"dw.alpha_user_mst"})
    assert asked is not None and sql
    # A fact across games joins every member: reading one through it decides nothing.
    sales = characters.model_copy(update={"id": "dw.sales", "name": "sales", "label": "매출"})
    across = [
        JoinKnowledge(
            id=f"s->{g}",
            child_table="dw.sales",
            parent_table=f"dw.{g}_user_mst",
            pairs=[("c00", "c00")],
            cardinality="N:1",
            inner_safe=True,
        )
        for g in GAMES
    ]
    known = knowing(tables=[*(master(g) for g in GAMES), sales])
    known = known.model_copy(update={"joins": across})
    asked, _ = family_gate(known, "어제 매출", {"dw.sales", "dw.alpha_user_mst"})
    assert asked is not None


def test_with_a_default_a_joining_table_decides_the_member_only_if_the_question_picked_it():
    """A path reading a game's own table and, through it, that game's user master, the
    question naming no game: the table it chose would decide the member. With a
    default, a joining table decides only if the question picked it: else the default is
    answered and said, another member asked back. Without one, as before."""
    from core.knowledge.model import JoinKnowledge

    def own(game: str, width: int) -> TableKnowledge:
        # Each game's own, of its own shape: no family of their own.
        return TableKnowledge(
            id=f"dw.{game}_character_mst", source_id="s", database="dw",
            name=f"{game}_character_mst", role="snapshot", label="캐릭터 마스터",
            columns=columns(width),
        )  # fmt: skip

    joins = [
        JoinKnowledge(
            id=f"{g}c->u",
            child_table=f"dw.{g}_character_mst",
            parent_table=f"dw.{g}_user_mst",
            pairs=[("c00", "c00")],
            cardinality="N:1",
            inner_safe=True,
        )
        for g in ("alpha", "bravo")
    ]
    tables = [*(master(g) for g in GAMES), own("alpha", 6), own("bravo", 12)]
    plain = knowing(tables=tables).model_copy(update={"joins": joins})
    known = knowing(default("alpha"), tables=tables).model_copy(update={"joins": joins})
    bravo = {"dw.bravo_character_mst", "dw.bravo_user_mst"}
    alpha = {"dw.alpha_character_mst", "dw.alpha_user_mst"}
    # No default: the joining table decides, as before.
    assert family_gate(plain, "어제 캐릭터 AU", bravo) == (None, None)
    # A default: another member through a table the question did not pick is asked back;
    asked, _ = family_gate(known, "어제 캐릭터 AU", bravo)
    assert asked is not None
    # the default through one is answered, said to be the default;
    asked, said = family_gate(known, "어제 캐릭터 AU", alpha)
    assert asked is None and said is not None and said.code == "table.default_scope"
    # a joining table the question names decides it.
    assert family_gate(known, "bravo_character_mst 기준 어제 캐릭터 AU", bravo) == (None, None)


def test_a_label_word_names_a_member_and_one_two_share_narrows_the_ask_to_them():
    """A member's label has words the others' lack (a game's Korean name): the question
    saying one picks it; two members sharing it (a game and its region's) are the ones
    asked between. A term picks only through what it refers to, never its meaning."""
    labelled = {
        "alpha": "알파 유저 마스터", "bravo": "브라보 유저 마스터", "charlie": "브라보 유저마스터",
    }  # fmt: skip
    tables = [master(g).model_copy(update={"label": labelled[g]}) for g in GAMES]
    known = knowing(tables=tables)
    spec, asked = family_choice(known, asking("bravo"), "알파 NRU 알려줘")
    assert asked is None and [m.metric for m in spec.measures] == [nru("alpha").id]
    _, asked = family_choice(known, asking("alpha"), "브라보 NRU 알려줘")
    assert [o.refers[0].table for o in asked.options if len(o.refers) == 1] == [
        "dw.bravo_user_mst", "dw.charlie_user_mst",
    ]  # fmt: skip
    # The gate narrows alike, on any path.
    asked, _ = family_gate(known, "브라보 NRU", {"dw.alpha_user_mst"})
    assert [o.refers[0].table for o in asked.options] == [
        "dw.bravo_user_mst", "dw.charlie_user_mst",
    ]  # fmt: skip
    # A term naming a member only in its meaning picks nothing.
    worded = TermKnowledge(
        term="별명", meaning="alpha 게임을 가리키는 말", refers=[TermRef(table="dw.sales")],
        source="t", added_by="a", added_at=datetime.now(UTC),
    )  # fmt: skip
    _, asked = family_choice(knowing(worded), asking("bravo"), "별명 NRU 알려줘")
    assert asked is not None and len([o for o in asked.options if len(o.refers) == 1]) == 3


def test_a_member_whose_label_is_a_sentence_is_named_by_its_table_name():
    """An analysis that wrote a table's description as its label: a note listing the
    family, and an option asking between them, name it by its table name, never splice
    the sentence in among the others' names."""
    described = (
        "BRAVO 게임의 공통 유저 마스터 테이블로, 유저 단위 가입/접속/결제 기준 정보를 "
        "날마다 적재한다."
    )
    tables = [
        master(g).model_copy(update={"label": described}) if g == "bravo" else master(g)
        for g in GAMES
    ]
    known = knowing(tables=tables)
    [said] = alike_tables(known, asking("alpha"), "어제 NRU")
    assert "bravo_user_mst" in said.params["others"] and "적재한다" not in said.params["others"]
    _, asked = family_choice(known, asking("alpha"), "어제 NRU")
    assert "bravo_user_mst" in [o.label for o in asked.options]
    assert all("적재한다" not in o.label for o in asked.options)


def test_a_member_picked_earlier_in_the_conversation_answers_the_next_question_and_says_so():
    """No silent default: a game-less question is asked back, and the
    game the person picks holds for the questions after it in the conversation (`chosen`),
    said; naming another wins; it never reaches a table the person's view lacks."""
    import sys
    from datetime import date
    from pathlib import Path

    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import FakeModel

    def asked(known, question, chosen=()):
        return answer(
            question, known, client=FakeModel(asking("bravo").model_dump(mode="json")),
            model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["7"]], 0),
            today=date(2026, 7, 30), chosen=chosen,
        )  # fmt: skip

    picked = asked(knowing(), "어제 NRU 알려줘", chosen=["dw.charlie_user_mst"])
    assert picked.status == "answered" and "charlie_user_mst" in picked.sql
    codes = [n.code for n in picked.notes]
    assert "table.chosen_before" in codes and "table.alike" not in codes
    # A member the question names wins over the one picked before.
    named = asked(knowing(), "alpha NRU 알려줘", chosen=["dw.charlie_user_mst"])
    assert "alpha_user_mst" in named.sql and "table.chosen_before" not in [
        n.code for n in named.notes
    ]
    # The latest pick of a family is the one held.
    later = asked(knowing(), "어제 NRU", chosen=["dw.charlie_user_mst", "dw.alpha_user_mst"])
    assert "alpha_user_mst" in later.sql
    # Nothing picked (another conversation): asked back.
    assert asked(knowing(), "어제 NRU").status == "needs_clarification"
    # A table the person's view lacks is never taken: their view is the snapshot given.
    view = knowing(tables=[master("alpha"), master("bravo")])
    view = view.model_copy(update={"metrics": [nru("alpha"), nru("bravo")]})
    kept_out = asked(view, "어제 NRU", chosen=["dw.charlie_user_mst"])
    assert kept_out.status == "needs_clarification" and "charlie" not in kept_out.sql


def test_a_later_path_s_answer_from_the_member_picked_before_passes_the_gate_said():
    asked, said = family_gate(
        knowing(), "어제 NRU", {"dw.bravo_user_mst"}, [], ["dw.bravo_user_mst"]
    )
    assert asked is None and said is not None and said.code == "table.chosen_before"
    # Another member than the one picked: asked back, as with nothing picked.
    asked, _ = family_gate(knowing(), "어제 NRU", {"dw.alpha_user_mst"}, [], ["dw.bravo_user_mst"])
    assert asked is not None


def test_every_member_apart_is_one_figure_each_labelled_and_never_a_total():
    """The extra option ("범위마다 따로 보기"), picked: the spec's figures once per member,
    each labelled with its member; no total across them (a person counted in two games is
    no sum), and the answer says the values are each member's."""
    import sys
    from datetime import date
    from pathlib import Path

    from core.analysis.athena import QueryResult
    from core.query.alike_tables import EACH
    from core.query.answer import answer

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query import FakeModel

    each = EACH + ",".join(f"dw.{g}_user_mst" for g in GAMES)
    spec, asked = family_choice(knowing(), asking("bravo"), "어제 NRU", [each])
    assert asked is None
    assert [m.metric for m in spec.measures] == [nru(g).id for g in GAMES]
    assert [m.label for m in spec.measures] == [f"NRU ({g.upper()} 유저 마스터)" for g in GAMES]
    found = answer(
        "어제 NRU", knowing(), client=FakeModel(asking("bravo").model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0", "m1", "m2"], [["1", "2", "3"]], 0),
        today=date(2026, 7, 30), chosen=[each],
    )  # fmt: skip
    assert found.status == "answered" and len(found.columns) == 3
    codes = [n.code for n in found.notes]
    assert "table.each" in codes and "table.alike" not in codes
    # Not offered where a figure is not of the member alone (a breakdown on it).
    by = asking("bravo").model_copy(
        update={"dimensions": [Dimension(table="dw.bravo_user_mst", column="c00", label="x")]}
    )
    _, asked = family_choice(knowing(), by, "어제 NRU")
    assert all(len(o.refers) == 1 for o in asked.options)


def test_families_read_again_are_the_caller_s_tables_and_an_edited_table_is_read_anew():
    # Read several times a compile (most of a pair's compile time on a few hundred tables),
    # the families of one list of tables are worked out once; a table edited is another.
    tables = [master(g) for g in GAMES]
    first = table_families(tables)
    relabelled = [t.model_copy(update={"label": "other"}) for t in tables]
    again = table_families(relabelled)
    assert [[id(t) for t in f] for f in again] == [[id(t) for t in relabelled]]
    assert [[t.id for t in f] for f in again] == [[t.id for t in f] for f in first]
    retyped = [tables[0].model_copy(update={"columns": columns(20, kind="bigint")}), *tables[1:]]
    assert [sorted(t.id for t in f) for f in table_families(retyped)] == [
        ["dw.bravo_user_mst", "dw.charlie_user_mst"]
    ]
    unrolled = [tables[0].model_copy(update={"role": "fact"}), *tables[1:]]
    assert len(table_families(unrolled)[0]) == 2
    # Edited in place (a model is mutable), still read anew.
    tables[1].columns = columns(20, kind="date")
    assert [sorted(t.id for t in f) for f in table_families(tables)] == [
        ["dw.alpha_user_mst", "dw.charlie_user_mst"]
    ]
