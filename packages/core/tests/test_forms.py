"""Each item's words in the project's other languages (knowledge/forms.py): settled where a
version is published, carried over a re-analysis, written by generation only over words
unchanged and never over a person's, and read by a question in its own language."""

from datetime import UTC, datetime

import pytest

from core.knowledge import forms
from core.knowledge.edit import (
    ColumnUpdate,
    EditError,
    FormSet,
    MetricUpdate,
    ProposalAccept,
    apply_changes,
    recorded,
    replay,
)
from core.knowledge.forms import Generated, asked_in, basis, carried, missing, settled
from core.knowledge.labels import NAME_LENGTH
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TextForm,
)

AT = datetime(2026, 10, 1, tzinfo=UTC)


def knowledge(**update) -> KnowledgeSnapshot:
    sales = TableKnowledge(
        id="dw.sales",
        source_id="s1",
        database="dw",
        name="sales",
        label="매출 내역",
        description="결제 한 건마다 한 행",
        columns=[
            ColumnKnowledge(name="amt", type="double", label="결제 금액", synonyms=["금액"]),
            ColumnKnowledge(name="country_cd", type="string", label="국가", values=["KR"]),
            ColumnKnowledge(name="dt", type="string"),
        ],
    )
    revenue = MetricKnowledge(
        id="dw.sales.revenue",
        name="revenue",
        label="매출",
        synonyms=["총매출"],
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        time_column="dt",
    )
    base = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=AT,
        analysis_runs=[],
        tables=[sales],
        joins=[],
        code_domains=[],
        concepts=[Concept(name="user", label="유저", synonyms=["사용자"])],
        metrics=[revenue],
        terms=[
            TermKnowledge(
                term="주요 국가", meaning="한국과 일본", source="q", added_by="a", added_at=AT
            )
        ],
    )
    return base.model_copy(update=update)


def generated(snapshot: KnowledgeSnapshot, kind, id_, lang, **words) -> Generated:
    item = forms.find(snapshot, kind, id_)
    assert item is not None
    return Generated(
        kind=kind,
        id=id_,
        lang=lang,
        basis=item.basis,
        label=words.get("label", ""),
        description=words.get("description", ""),
        synonyms=tuple(words.get("synonyms", ())),
    )


def metric_form(snapshot: KnowledgeSnapshot, lang: str) -> TextForm | None:
    return snapshot.metrics[0].i18n.get(lang)


def test_every_item_with_words_is_missing_in_each_language_but_the_base():
    snapshot = knowledge()
    gaps = missing(snapshot, ["ko", "en", "ja"])
    kinds = {(i.kind, i.id) for i, _ in gaps}
    # The column of no words (dt) has nothing to say in another language.
    assert ("column", "dw.sales.dt") not in kinds
    assert {("table", "dw.sales"), ("metric", "dw.sales.revenue"), ("term", "주요 국가")} <= kinds
    assert {lang for _, lang in gaps} == {"en", "ja"}
    assert missing(snapshot, ["ko"]) == []


def test_a_generated_form_is_written_for_the_words_it_was_asked_of():
    snapshot = knowledge()
    asked = generated(
        snapshot, "metric", "dw.sales.revenue", "en", label="Revenue", synonyms=["sales"]
    )
    written, dropped = forms.with_generated(snapshot, [asked])
    form = metric_form(written, "en")
    assert dropped == 0 and form is not None
    assert (form.label, form.synonyms, form.origin) == ("Revenue", ["sales"], "generated")
    assert form.basis == basis("매출", "", ["총매출"])
    assert all(lang != "en" for _, lang in missing(written, ["en"]) if _.kind == "metric")


def test_a_late_form_for_words_changed_since_is_fenced_out():
    snapshot = knowledge()
    asked = generated(snapshot, "metric", "dw.sales.revenue", "en", label="Revenue")
    renamed = apply_changes(snapshot, [MetricUpdate(metric="dw.sales.revenue", label="총 매출")])
    written, dropped = forms.with_generated(renamed, [asked])
    assert dropped == 1 and metric_form(written, "en") is None


def test_generation_never_writes_over_a_persons_form():
    snapshot = recorded(
        knowledge(),
        [FormSet(target="metric", id="dw.sales.revenue", lang="en", label="Gross sales")],
    )
    asked = generated(snapshot, "metric", "dw.sales.revenue", "en", label="Revenue")
    written, dropped = forms.with_generated(snapshot, [asked])
    form = metric_form(written, "en")
    assert dropped == 1 and form is not None
    assert (form.label, form.origin) == ("Gross sales", "edited")
    # Edited, it is never missing.
    assert not [g for g in missing(written, ["en"]) if g[0].kind == "metric"]


def test_settled_drops_a_stale_generated_form_and_marks_an_edited_one():
    snapshot = knowledge()
    written, _ = forms.with_generated(
        snapshot,
        [
            generated(snapshot, "metric", "dw.sales.revenue", "en", label="Revenue"),
            generated(snapshot, "concept", "user", "en", label="User"),
        ],
    )
    written = recorded(written, [FormSet(target="concept", id="user", lang="ja", label="ユーザー")])
    changed = apply_changes(
        written,
        [MetricUpdate(metric="dw.sales.revenue", label="순매출")],
    )
    changed = changed.model_copy(
        update={"concepts": [changed.concepts[0].model_copy(update={"synonyms": ["회원"]})]}
    )
    out = settled(changed)
    assert metric_form(out, "en") is None
    concept = out.concepts[0]
    # The generated form of words changed is gone; the person's is kept, to read again.
    assert "en" not in concept.i18n
    assert concept.i18n["ja"].label == "ユーザー" and concept.i18n["ja"].needs_review


def test_settled_keeps_no_form_in_the_base_language():
    snapshot = knowledge(base_language="en")
    column = snapshot.tables[0].columns[0]
    form = TextForm(label="x", origin="generated", basis=basis(column.label, "", column.synonyms))
    with_base = snapshot.model_copy(
        update={
            "tables": [
                snapshot.tables[0].model_copy(
                    update={"columns": [column.model_copy(update={"i18n": {"en": form}})]}
                )
            ]
        }
    )
    assert settled(with_base).tables[0].columns[0].i18n == {}


def test_a_re_analysis_carries_the_forms_of_the_same_items():
    before, _ = forms.with_generated(
        knowledge(),
        [generated(knowledge(), "column", "dw.sales.amt", "en", label="Amount")],
    )
    fresh = knowledge()
    kept = carried(fresh, before)
    assert kept.tables[0].columns[0].i18n["en"].label == "Amount"
    assert carried(fresh, None) is fresh


def test_a_person_edits_and_clears_a_form_through_the_change_set():
    snapshot = recorded(
        knowledge(),
        [
            FormSet(
                target="column",
                id="dw.sales.amt",
                lang="ja",
                label="決済金額",
                synonyms=["金額", "決済金額"],
            )
        ],
    )
    form = snapshot.tables[0].columns[0].i18n["ja"]
    assert (form.label, form.synonyms, form.origin) == ("決済金額", ["金額"], "edited")
    # Kept as history, never replayed: the form travels with its item.
    assert snapshot.edits[-1]["kind"] == "form.set"
    _, skipped = replay(snapshot)
    assert skipped == []
    cleared = apply_changes(
        snapshot,
        [FormSet(target="column", id="dw.sales.amt", lang="ja", label="", synonyms=[])],
    )
    assert "ja" not in cleared.tables[0].columns[0].i18n


def test_a_form_in_the_base_language_or_of_nothing_is_refused():
    with pytest.raises(EditError, match="기본 언어"):
        apply_changes(knowledge(), [FormSet(target="table", id="dw.sales", lang="ko", label="x")])
    with pytest.raises(EditError, match="없는 항목"):
        apply_changes(knowledge(), [FormSet(target="table", id="dw.nope", lang="en", label="x")])
    with pytest.raises(EditError, match=r"label\.not_a_name"):
        apply_changes(
            knowledge(),
            [FormSet(target="table", id="dw.sales", lang="en", label="x" * (NAME_LENGTH + 1))],
        )


def test_an_accepted_proposal_keeps_the_metrics_forms():
    snapshot, _ = forms.with_generated(
        knowledge(), [generated(knowledge(), "metric", "dw.sales.revenue", "en", label="Revenue")]
    )
    proposed = snapshot.metrics[0].model_copy(update={"filters": [], "time_column": None})
    waiting = snapshot.model_copy(
        update={"metrics": [snapshot.metrics[0].model_copy(update={"proposed": proposed})]}
    )
    accepted = apply_changes(waiting, [ProposalAccept(metric="dw.sales.revenue")])
    assert metric_form(accepted, "en") is not None


def test_a_question_reads_its_own_languages_forms_beside_the_base_words():
    snapshot, _ = forms.with_generated(
        knowledge(),
        [
            generated(
                knowledge(), "metric", "dw.sales.revenue", "en", label="Revenue", synonyms=["sales"]
            ),
            generated(knowledge(), "metric", "dw.sales.revenue", "ja", label="売上"),
            generated(knowledge(), "column", "dw.sales.country_cd", "en", label="Country"),
        ],
    )
    # In the base language: the knowledge as it is, the same object.
    assert asked_in(snapshot, "7월 매출") is snapshot
    english = asked_in(snapshot, "revenue by country in July")
    assert english.metrics[0].label == "매출"
    assert english.metrics[0].synonyms == ["총매출", "Revenue", "sales"]
    assert english.tables[0].columns[1].synonyms == ["Country"]
    japanese = asked_in(snapshot, "7月の売上")
    assert japanese.metrics[0].synonyms == ["총매출", "売上"]
    assert japanese.tables[0].columns[1].synonyms == []


def test_counts_say_what_each_language_has_misses_and_holds_to_read_again():
    snapshot = recorded(
        knowledge(), [FormSet(target="concept", id="user", lang="en", label="User")]
    )
    snapshot = settled(
        apply_changes(snapshot, [ColumnUpdate(table="dw.sales", column="amt", label="금액")])
    )
    found = forms.counts(snapshot, ["ko", "en"])
    assert set(found) == {"en"}
    assert found["en"]["done"] == 1 and found["en"]["review"] == 0
    assert found["en"]["missing"] == len(missing(snapshot, ["en"]))


def test_a_generated_form_missing_a_field_its_item_has_is_still_missing():
    """The table has a description: a form with its label alone is not done, and is asked
    again; one with both is. Synonyms are the model's to give or not."""
    snapshot = knowledge()
    label_only = generated(snapshot, "table", "dw.sales", "en", label="Sales")
    written, dropped = forms.with_generated(snapshot, [label_only])
    assert dropped == 1 and written == snapshot
    assert ("table", "dw.sales") in {(i.kind, i.id) for i, lang in missing(written, ["en"])}
    assert forms.counts(written, ["en"])["en"]["done"] < len(
        [i for i in forms.items(written) if i.label or i.description or i.synonyms]
    )
    both = generated(
        snapshot, "table", "dw.sales", "en", label="Sales", description="One row per payment"
    )
    written, _ = forms.with_generated(snapshot, [both])
    assert ("table", "dw.sales") not in {(i.kind, i.id) for i, lang in missing(written, ["en"])}


def test_an_overlong_generated_name_does_not_replace_a_valid_form():
    snapshot = knowledge()
    good = generated(snapshot, "table", "dw.sales", "en", label="Sales", description="Payments")
    snapshot, _ = forms.with_generated(snapshot, [good])
    too_long = generated(
        snapshot,
        "table",
        "dw.sales",
        "en",
        label="x" * (NAME_LENGTH + 1),
        description="New description",
    )
    written, dropped = forms.with_generated(snapshot, [too_long])
    assert dropped == 1
    assert written == snapshot
    assert written.tables[0].i18n["en"].label == "Sales"


@pytest.mark.parametrize(
    ("question", "base", "language"),
    [
        ("月別売上", "ko", "ja"),
        ("月別売上", "en", "ja"),
        ("2026", "ko", "ko"),
        ("매출", "en", "ko"),
    ],
)
def test_ideographs_alone_are_japanese_where_the_base_is_not(question, base, language):
    assert forms.question_language(question, base) == language


def test_a_metrics_unknowns_are_said_in_each_language_and_fall_away_with_their_words():
    """What a metric's analysis could not tell of it is shown beside its answers and on its
    table: each unknown is an item of its own (a description), written for its words,
    kept on the metric by them, and gone once they change."""
    said = "active=1이 활성을 뜻한다고 보았으나 출처 설명으로 확인되지 않았다."
    other = "환불 여부를 나타내는 컬럼이 없다."
    snapshot = knowledge()
    metric = snapshot.metrics[0].model_copy(update={"unknowns": [said, other]})
    snapshot = snapshot.model_copy(update={"metrics": [metric]})
    asked = [i for i, lang in missing(snapshot, ["ko", "en"]) if i.kind == "unknown"]
    assert [(i.description, i.about, i.label) for i in asked] == [
        (said, "매출", ""),
        (other, "매출", ""),
    ]
    english = "Assumed active=1 means active; no source description confirms it."
    written, dropped = forms.with_generated(
        snapshot,
        [generated(snapshot, "unknown", forms.unknown_id(metric, said), "en", description=english)],
    )
    assert dropped == 0
    kept = written.metrics[0]
    assert forms.unknown_words(kept, "en") == [english, other]
    assert forms.unknown_words(kept, "ko") == [said, other]
    assert [i.id for i, _ in missing(written, ["en"]) if i.kind == "unknown"] == [
        forms.unknown_id(metric, other)
    ]
    # Settled again, unchanged; its words changed, its form goes with them.
    assert settled(written).metrics[0].unknown_forms == kept.unknown_forms
    reworded = written.model_copy(
        update={"metrics": [kept.model_copy(update={"unknowns": ["다른 문장", other]})]}
    )
    assert settled(reworded).metrics[0].unknown_forms == {}
    # A re-analysis keeping the same words keeps their forms.
    again = carried(snapshot, written)
    assert forms.unknown_words(again.metrics[0], "en") == [english, other]
