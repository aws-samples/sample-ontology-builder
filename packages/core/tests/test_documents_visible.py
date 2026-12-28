"""What a document says is shown to those who may read it, whatever tables it is about
(core.query.firewall.DataScope.documents, visible)."""

from datetime import UTC, datetime

import pytest

from core.knowledge.document_definitions import as_shown, written_with
from core.knowledge.model import (
    Assumption,
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    Individual,
    KnowledgeSnapshot,
    Meaning,
    MeaningDecision,
    MetricKnowledge,
    RelationType,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.knowledge.wording import said
from core.query.firewall import DOCUMENT_LINKS, EVERYTHING, DataScope, visible
from core.query.spec import AssumedTerm
from core.query.terms import term_from_assumption
from core.sources.value_semantics import ValueDecision

NOW = datetime(2026, 12, 24, tzinfo=UTC)
GUIDE = "document:guide#analysis-2/segment-3"
TABLES = frozenset({"d.sale"})
KEPT = DataScope(tables=TABLES)
READER = DataScope(tables=TABLES, documents=frozenset({"document:guide"}))


def term(word: str, source: str, **more) -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning=f"what {word} is", source=source, added_by="kim", added_at=NOW, **more
    )


def metric(name: str, **more) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"d.sale.{name}",
        name=name,
        label=name,
        table="d.sale",
        aggregation="count",
        target_column=None,
        time_column=None,
        **more,
    )


def knowledge(**items) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="d.sale",
                database="d",
                name="sale",
                source_id="s",
                columns=[ColumnKnowledge(name="shop_id", type="string")],
            )
        ],
        **({"joins": [], "code_domains": [], "concepts": [], "metrics": []} | items),
    )


def test_a_document_is_read_by_its_own_grant_or_its_collections_and_by_no_table():
    scope = DataScope(
        documents=frozenset({"document:guide", "collection:manuals"}),
        collected={"safety": "collection:manuals", "payroll": "collection:others"},
    )
    assert [scope.reads_document(d) for d in ("guide", "safety", "payroll", "")] == [
        True,
        True,
        False,
        False,
    ]
    assert not DataScope(tables=TABLES).reads_document("guide")
    assert EVERYTHING.reads_document("payroll")


@pytest.mark.parametrize(
    "source, reads, granted",
    [
        (GUIDE, False, True),
        ("document:guide", False, True),
        ("document:other#analysis-1/segment-0", False, False),
        ("collection:manuals:import-7", False, True),
        ("collection:others:import-1", False, False),
        # What several documents say together names none of them to be granted.
        (DOCUMENT_LINKS, False, False),
        # A person's, a conversation's, the data's own: no document's.
        ("kim", True, True),
        ("conversation:c1", True, True),
        ("", True, True),
    ],
)
def test_what_an_item_was_taken_from_says_whether_it_is_a_document_s(source, reads, granted):
    given = DataScope(documents=frozenset({"document:guide", "collection:manuals"}))
    assert DataScope(tables=TABLES).reads_source(source) is reads
    assert given.reads_source(source) is granted
    assert EVERYTHING.reads_source(source)


def test_two_people_of_one_grant_and_other_documents_share_nothing_kept():
    """The key of what is made for a person and kept (DataScope.documents_read)."""
    before = DataScope(tables=TABLES, documents=frozenset({"collection:manuals"}))
    after = DataScope(
        tables=TABLES,
        documents=frozenset({"collection:manuals"}),
        collected={"safety": "collection:manuals"},
    )
    assert EVERYTHING.documents_read() == []
    assert before == after  # what was granted is the same
    assert len({str(s.documents_read()) for s in (KEPT, READER, before, after)}) == 4


def test_each_kind_of_item_a_document_introduced_is_its_readers():
    known = knowledge(
        terms=[
            term("tier", GUIDE, refers=[TermRef(table="d.sale", column="shop_id", values=["1"])]),
            term("several", DOCUMENT_LINKS),
            # Its record of the document it was adopted from, whoever is said to have added it.
            term("adopted", "kim", document_definition={"document_id": "guide", "word": "x"}),
            term("ours", "kim"),
        ],
        relation_types=[
            RelationType(name="supplies", label="supplies", domain="", range="", source=GUIDE),
            RelationType(name="near", label="near", domain="", range=""),
        ],
        individuals=[Individual(name="Harbour", source=GUIDE), Individual(name="Hill")],
    )

    def shown(scope: DataScope):
        seen = visible(known, scope)
        return (
            [t.term for t in seen.terms],
            [r.name for r in seen.relation_types],
            [i.name for i in seen.individuals],
        )

    assert shown(KEPT) == (["ours"], ["near"], ["Hill"])
    assert shown(READER) == (["tier", "adopted", "ours"], ["supplies", "near"], ["Harbour", "Hill"])
    assert shown(EVERYTHING) == (
        ["tier", "several", "adopted", "ours"],
        ["supplies", "near"],
        ["Harbour", "Hill"],
    )


def test_a_definition_whose_words_a_document_gave_is_its_readers_whoever_is_its_source():
    """A person's term given a document's words, and a metric counted as one says, name no
    document themselves: the version's evidence does (`words`)."""
    known = knowledge(
        terms=[term("Regular", "kim")],
        metrics=[metric("sales"), metric("share", divide_by="d.sale.sales"), metric("returns")],
    )
    [meant] = said("term", known.terms[0])["meaning"]
    [counted] = said("metric", known.metrics[0])["aggregation"]
    words = {
        "term:regular": {meant: [["document:guide"], ["document:other"]]},
        "metric:d.sale.sales": {counted: [["document:guide"]]},
    }

    def shown(scope: DataScope):
        seen = visible(known, scope, words=words)
        return [t.term for t in seen.terms], [m.name for m in seen.metrics]

    # What is divided by a figure they are not told is not told them either.
    assert shown(KEPT) == ([], ["returns"])
    # One of the documents that say it is enough.
    assert shown(READER) == (["Regular"], ["sales", "share", "returns"])
    assert visible(known, EVERYTHING, words=words) is known


def test_a_concept_a_document_introduced_keeps_the_columns_that_hold_it_and_none_of_its_words():
    words = {"en": TextForm(label="shop (en)", description="d", origin="edited", basis="b")}
    known = knowledge(
        concepts=[
            Concept(
                name="shop",
                label="Our stores",
                description="Where we sell",
                synonyms=["outlet"],
                source=GUIDE,
                i18n=words,
                unknown_forms={"x": words},
                broader=["party", "place"],
                bindings=[ConceptBinding(table="d.sale", columns=["shop_id"])],
            ),
            # Of no column: it is the document's alone.
            Concept(name="party", label="Party", source=GUIDE),
            Concept(name="place", label="Place"),
        ],
    )
    [shop, place] = visible(known, KEPT).concepts
    assert place == known.concepts[2]
    assert shop.name == shop.label == "shop" and shop.bindings == known.concepts[0].bindings
    assert (shop.description, shop.synonyms, shop.source) == ("", [], "")
    assert (shop.i18n, shop.unknown_forms) == ({}, {})
    # What it is a kind of is the document's to say.
    assert shop.broader == []
    read = visible(known, READER).concepts
    assert [c.model_dump() for c in read] == [c.model_dump() for c in known.concepts]


@pytest.mark.parametrize(
    "evidence, words",
    [
        ([GUIDE], False),
        (["document:other", "collection:manuals:import-1"], False),
        ([GUIDE, "agreed in the March review"], False),
        (["agreed in the March review"], True),
    ],
)
def test_a_meaning_decided_on_an_unread_document_links_its_items_in_no_words(evidence, words):
    known = knowledge(
        metrics=[metric("sales", meaning_id="m1")],
        meanings=[
            Meaning(
                id="m1",
                labels={"en": "Revenue"},
                alt_labels={"en": ["takings"]},
                definition="all we are paid",
                scope_note="of the year",
                services=["shops"],
                decision=MeaningDecision(decided_by="kim", decided_at=NOW, evidence=evidence),
            )
        ],
    )
    seen = visible(known, KEPT)
    assert seen.metrics[0].meaning_id == "m1"
    [said] = seen.meanings
    assert said.id == "m1" and not any(e.startswith("document:") for e in said.decision.evidence)
    kept = (said.labels, said.alt_labels, said.definition, said.scope_note, said.services)
    whole = known.meanings[0]
    assert kept == (
        (whole.labels, whole.alt_labels, whole.definition, whole.scope_note, whole.services)
        if words
        else ({}, {}, "", "", [])
    )


def test_a_word_learned_from_an_answer_is_in_the_words_of_the_documents_it_was_read_with():
    """The person's own word, of their conversation, and what it was assumed to mean may be
    what a document says: its readers' alone, whoever keeps it."""
    assumed = AssumedTerm(term="regulars", meaning="those who came twice", refers=[])
    known = knowledge()
    for documents, theirs in ((["guide"], False), (["other"], False), ([], True)):
        said = term_from_assumption(assumed, known, source="conversation:c1", added_by="kim")
        kept = written_with(said, [f"document:{id}" for id in documents])
        assert kept.documents == documents
        seen = visible(known.model_copy(update={"terms": [kept]}), KEPT).terms
        assert [t.term for t in seen] == (["regulars"] if theirs else [])
        read = visible(known.model_copy(update={"terms": [kept]}), READER).terms
        assert [t.term for t in read] == (["regulars"] if documents != ["other"] else [])


def test_an_item_a_person_has_worded_since_is_shown_and_its_document_is_not_named():
    """Whose its words are is said text by text (`words`): where it was first defined, the
    documents it was kept from and the definition it was adopted from are the document's."""
    adopted = {"document_id": "guide", "word": "tier", "meaning": "a tier of the guide"}
    word = term("tier", GUIDE, documents=["guide"], document_definition=adopted)
    kind = Concept(
        name="shop",
        label="Our stores",
        source=GUIDE,
        broader=["place"],
        bindings=[ConceptBinding(table="d.sale", columns=["shop_id"])],
    )
    known = knowledge(terms=[word], concepts=[kind, Concept(name="place", label="Place")])
    seen = visible(known, KEPT, words={})
    [shown] = seen.terms
    assert (shown.meaning, shown.source, shown.documents) == (word.meaning, "", [])
    assert shown.document_definition is None
    assert (seen.concepts[0].label, seen.concepts[0].source) == ("Our stores", "")
    assert "guide" not in seen.model_dump_json()
    # Nothing tells whose they are: the document's.
    seen = visible(known, KEPT)
    assert (seen.terms, seen.concepts[0].label) == ([], "shop")
    assert visible(known, READER).terms == visible(known, READER, words={}).terms == [word]


# A figure of the guide's, the one word of it that the memo alone defines, and what that one says.
ADOPTED = {
    "en": ("Takings", "What the settled visits paid.", "Settled is every visit but the 8462."),
    "ko": ("수납액", "정산한 방문이 낸 돈.", "정산한 방문은 8462를 뺀 모두이다."),
    "ja": ("入金額", "精算済みの来店が払った金額。", "精算済みは8462を除くすべてである。"),
}


def adopted(lang: str, **more) -> dict:
    """The guide's definition as it is stored with the term a person adopted it as."""
    word, says, other = ADOPTED[lang]
    kept = {"table": "d.sale", "column": "shop_id", "op": "!=", "value": "8462"}
    held = {"id": "x", "words": says, "measures": [{"table": "d.sale", "filters": [kept]}]}
    calculation = {
        "held": held,
        "left_out": [other],
        "grounds": [other],
        "written_with": {"Settled": other},
        "rules_of": {"guide": 1, "memo": 1},
        "taken_from": ["memo"],
    }
    of = {"document_id": "guide", "document_name": "Guide", "citations": [GUIDE], "quotes": [says]}
    read = {"structure": {"mapped": True, "table": "d.sale", "column": "shop_id"}}
    said = {"word": word, "meaning": says, "kind": "metric", "formula": "a = b", **of}
    beside = {"calculation": calculation, "read_anew": [{"figure": other}], "reasons": {"m": other}}
    i18n = {"en": {"label": word, "origin": "edited", "basis": "b"}}
    return {**said, **read, **beside, "i18n": i18n, **more}


@pytest.mark.parametrize("lang", ADOPTED)
@pytest.mark.parametrize("of", ["whole", "before taken_from was kept", "not held"])
def test_a_person_is_shown_of_an_adopted_definition_what_its_document_says_alone(lang, of):
    """How it is computed may be another document's words, and it does not always say whose: a
    question is held to what the person may read of it, what is shown them has none of it."""
    *_, other = ADOPTED[lang]
    stored = adopted(lang)
    if of == "before taken_from was kept":
        for key in ("taken_from", "rules_of"):
            del stored["calculation"][key]
    elif of == "not held":
        lacks = [{"name": other, "why": "other", "asks": other}]
        stored["calculation"] = {"why": "open", "lacks": lacks, "detail": [other]}
    known = knowledge(terms=[term("Takings", GUIDE, document_definition=stored)])
    seen = visible(known, READER)
    assert "8462" in seen.model_dump_json()
    shown = as_shown(seen)
    [kept] = shown.terms
    assert "8462" not in shown.model_dump_json() and "memo" not in shown.model_dump_json()
    of_the_guide = {k: v for k, v in stored.items() if k in {
        "word", "meaning", "kind", "document_id", "document_name", "citations", "quotes",
        "formula", "i18n", "structure",
    }}  # fmt: skip
    assert kept.document_definition == of_the_guide and kept.meaning == seen.terms[0].meaning
    # The version is as it was.
    assert known.terms[0].document_definition == stored


def test_what_an_adopted_definition_was_read_as_is_shown_where_all_it_reads_is_theirs():
    """The tables and columns of it kept from the person are named by no part of what is shown:
    the term stays, by its document's words."""
    known = knowledge()
    known.tables[0].columns.append(ColumnKnowledge(name="fee", type="double"))
    known.tables.append(known.tables[0].model_copy(update={"id": "d.staff", "name": "staff"}))
    fee = {"table": "d.sale", "column": "fee", "op": ">", "value": "7"}
    staff = {"table": "d.staff", "column": "shop_id", "op": "=", "value": "7"}
    kept = DataScope(
        tables=TABLES,
        denied_columns=frozenset({"d.sale.fee"}),
        documents=frozenset({"document:guide"}),
    )

    def shown(scope: DataScope, **read) -> dict:
        stored = adopted("en", **read)
        view = known.model_copy(
            update={"terms": [term("Takings", GUIDE, document_definition=stored)]}
        )
        [found] = as_shown(visible(view, scope)).terms
        assert found.document_definition["meaning"] == ADOPTED["en"][1]
        return {k: found.document_definition.get(k) for k in ("structure", "named")}

    whole = {"mapped": True, "table": "d.sale"}
    for scope, is_theirs in ((READER, True), (kept, False)):
        read = {**whole, "conditions": [fee]}
        assert shown(scope, structure=read)["structure"] == (read if is_theirs else None)
        named = [["d.sale", "fee"]]
        assert shown(scope, structure=None, named=named)["named"] == (named if is_theirs else None)
        assert shown(scope, structure=whole)["structure"] == whole
        # Of a table kept from them, whatever its columns.
        assert shown(scope, structure={**whole, "conditions": [staff]})["structure"] is None
    # One that is not read any more says its words.
    assert shown(READER, structure="?")["structure"] is None


@pytest.mark.parametrize("lang", ADOPTED)
def test_a_name_in_an_adopted_definition_that_is_a_kept_column_s_is_not_shown(lang):
    """What "for each site" tells apart was shown as the column it is, and so was another name the
    guide gives its figure: neither is a word of the sentence that a view is held to."""
    word, *_ = ADOPTED[lang]
    known = knowledge()
    known.tables[0].columns.append(ColumnKnowledge(name="site_cd", type="string"))

    def of(*columns: str) -> dict:
        """The definition, each part it leaves out of one of `columns`, and called by them."""
        left = [{"words": "for each", "what": "each_of", "of": name} for name in columns]
        form = {"label": word, "synonyms": [word, *columns], "origin": "edited", "basis": "b"}
        return adopted(
            lang,
            structure={"mapped": True, "table": "d.sale", "column": "shop_id", "left_out": left},
            also_called=[*columns, word],
            i18n={"en": form, "ja": {"label": word, "origin": "edited", "basis": "b"}},
        )

    def shown(scope: DataScope, stored: dict) -> dict:
        view = known.model_copy(
            update={"terms": [term("Takings", GUIDE, document_definition=stored)]}
        )
        [found] = as_shown(visible(view, scope)).terms
        return found.document_definition

    said = {"also_called", "i18n", "structure"}
    stored = of("shop_id", "site_cd", "d.sale.site_cd")
    for whole in (shown(EVERYTHING, stored), shown(READER, stored)):
        assert {k: whole[k] for k in said} == {k: stored[k] for k in said}
    kept = DataScope(
        tables=TABLES,
        denied_columns=frozenset({"d.sale.site_cd"}),
        documents=frozenset({"document:guide"}),
    )
    told = shown(kept, stored)
    assert "site_cd" not in str(told)
    # All the rest is told as it was: the definition is theirs, and every part it leaves out.
    assert told["also_called"] == ["shop_id", word]
    assert told["i18n"] == of("shop_id")["i18n"]
    assert told["structure"] == of("shop_id", "", "")["structure"]
    assert {k: v for k, v in told.items() if k not in said} == {
        k: v for k, v in whole.items() if k not in said
    }


def test_a_view_with_no_adopted_definition_is_shown_as_it_is():
    seen = visible(knowledge(terms=[term("tier", "kim")]), KEPT)
    assert as_shown(seen) is seen


def test_what_a_decision_of_a_value_rests_on_is_shown_where_the_datas_source_says_it():
    def column(evidence: str) -> ColumnKnowledge:
        decided = ValueDecision(
            project_id="p", value="9", meaning="missing", basis="b", evidence=evidence
        )
        return ColumnKnowledge(
            name="shop_id",
            type="string",
            source_description="9: not known",
            value_decisions=[decided],
        )

    for evidence, seen in (("9: not known", "9: not known"), ("the guide says none", "")):
        known = knowledge()
        known.tables[0].columns = [column(evidence)]
        [shown] = visible(known, KEPT, words={}).tables[0].columns[0].value_decisions
        assert (shown.value, shown.meaning, shown.evidence) == ("9", "missing", seen)


def test_what_a_conversation_keeps_beside_a_word_is_not_the_knowledges_to_show():
    word = term(
        "tier", "kim", assumption=Assumption(offered=["A: 3"], agreed="A: 3"), held={"a": 1}
    )
    [shown] = visible(knowledge(terms=[word]), KEPT, words={}).terms
    assert (shown.assumption, shown.held) == (None, None)
    assert shown.meaning == word.meaning
