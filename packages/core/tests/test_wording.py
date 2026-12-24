"""Whose words each thing the knowledge says is in, followed through the changes made to it
(core.knowledge.wording)."""

from datetime import UTC, datetime

import pytest

from core.knowledge.edit import (
    ColumnUpdate,
    ConceptAdd,
    ConceptMerge,
    ConceptRemove,
    ConceptUpdate,
    FormSet,
    MeaningLink,
    MetricAdd,
    MetricDefinition,
    MetricUpdate,
    TermAdd,
    TermRemove,
    TermUpdate,
    apply_changes,
    recorded,
)
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    Filter,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.knowledge.wording import (
    UNKNOWN,
    as_read,
    followed,
    heard,
    keeps,
    mark,
    names_alike,
    read_in,
    recounted,
    renamed,
    said,
    said_by_documents,
    sentences_of,
    standing,
    target_of,
    unread,
    unrecorded,
    without,
)

NOW = datetime(2026, 12, 24, tzinfo=UTC)
A, B = [["document:a"]], [["document:b"]]
SAID = "a lender who has paid every fee on time for a year"
ANEW = "one we would lend to again"
TERM = "term:good lender"
NAME = "Lender of the first rank"


def term(word: str = "Good lender", meaning: str = SAID, **more) -> TermKnowledge:
    given = {"source": "kim", "added_by": "kim", "added_at": NOW} | more
    return TermKnowledge(term=word, meaning=meaning, **given)


def metric(name: str, **more) -> MetricKnowledge:
    base = {"aggregation": "count", "target_column": None, "time_column": None}
    return MetricKnowledge(
        id=f"d.loan.{name}", name=name, table="d.loan", **({"label": name} | base | more)
    )


def knowledge(**items) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="d.loan",
                database="d",
                name="loan",
                source_id="s",
                columns=[
                    ColumnKnowledge(name="state", type="string", description="where it stands"),
                    ColumnKnowledge(name="fee", type="double"),
                ],
            )
        ],
        **({"joins": [], "code_domains": [], "concepts": [], "metrics": []} | items),
    )


def told(before: KnowledgeSnapshot, *changes, words=None):
    """The knowledge once each (change, whose) was made, and whose its words are."""
    after = apply_changes(before, [change for change, _ in changes])
    words = words or {}
    now = heard(words, standing(before), changes, lambda: said_by_documents(words, before))
    return after, followed(now, standing(before), after)


def whose(words, target: str, text: str):
    return words.get(target, {}).get(mark(text))


@pytest.mark.parametrize(
    "document, written, still",
    [
        # A word corrected, a clause added, a number or the spacing changed.
        (SAID, "a lender who has paid every fee on time for two years", True),
        (SAID, "A lender who has paid every fee on-time for a year.", True),
        (SAID, "a lender who has paid every fee on time for a year, or a branch of one", True),
        ("이자를 한 번도 밀리지 않은 차주", "이자를 두 번 이상 밀리지 않은 차주", True),
        (
            "手数料を遅れずに払った貸し手",
            "手数料を遅れずに払った貸し手と支店",
            True,
        ),
        # The same thing said anew, and another thing said.
        (SAID, "someone we would do business with again", False),
        ("이자를 한 번도 밀리지 않은 차주", "연체가 없는 고객", False),
        (SAID, "", False),
    ],
)
def test_a_sentence_is_a_documents_while_it_says_it_in_the_documents_words(
    document, written, still
):
    assert keeps(document, written) is still
    assert keeps(written, document) is still


@pytest.mark.parametrize(
    "document, written, still",
    [
        ("Good lender", "good lenders", True),
        ("Good lender", "Good  Lender", True),
        ("Good lender", "Good lendr", True),
        ("우량 차주", "우량 차주(법인)", True),
        # Names of like things share their nouns, and are not each other's.
        ("Good lender", "Our lenders", False),
        ("우량 차주", "단골 고객", False),
        ("Good lender", "", False),
    ],
)
def test_a_name_is_a_documents_while_it_is_that_name(document, written, still):
    assert names_alike(document, written) is still


def test_what_is_changed_beside_a_documents_sentence_leaves_it_the_documents():
    said_by, words = told(knowledge(), (TermAdd(term=term(synonyms=["prompt payer"])), A))
    assert whose(words, TERM, SAID) == A and whose(words, TERM, "prompt payer") == A
    for change in (
        TermUpdate(term="Good lender", refers=[TermRef(table="d.loan")]),
        TermUpdate(term="Good lender", synonyms=["prompt payer", "one of ours"]),
        # A form that gives the item back whole says of its sentence what it said.
        TermAdd(term=term(synonyms=["prompt payer"], refers=[TermRef(table="d.loan")])),
        TermUpdate(term="Good lender", meaning=f"{SAID}, as of today"),
    ):
        after, now = told(said_by, (change, []), words=words)
        [kept] = after.terms
        assert whose(now, TERM, kept.meaning) == A, change
        # A name a person put beside the document's is theirs.
        assert whose(now, TERM, "prompt payer") == A and not whose(now, TERM, "one of ours")


def test_what_a_person_writes_in_its_place_is_theirs_and_the_documents_again_put_back():
    first, words = told(knowledge(), (TermAdd(term=term()), A))
    after, words = told(
        first,
        (TermUpdate(term="Good lender", meaning=ANEW), []),
        words=words,
    )
    assert not whose(words, TERM, ANEW)
    _, words = told(after, (TermUpdate(term="Good lender", meaning=SAID), []), words=words)
    assert whose(words, TERM, SAID) == A


def test_a_document_that_repeats_what_the_item_said_is_not_its_author():
    """What an analysis or a person said first is theirs, whichever document agrees."""
    ours = knowledge(terms=[term()], metrics=[metric("loans", description="loans made")])
    _, words = told(
        ours,
        (TermUpdate(term="Good lender", meaning=SAID, synonyms=["prompt payer"]), A),
        (MetricUpdate(metric="d.loan.loans", description="loans made", label="Loans"), A),
    )
    assert whose(words, TERM, SAID) is None and whose(words, TERM, "prompt payer") == A
    assert whose(words, "metric:d.loan.loans", "loans made") is None
    # Its name was "loans", whatever its case: nothing new is said of it.
    assert "metric:d.loan.loans" not in words


def test_a_sentence_two_documents_say_is_read_by_who_reads_either_of_them():
    first, words = told(knowledge(), (TermAdd(term=term()), A))
    _, both_say = told(first, (TermUpdate(term="Good lender", meaning=SAID), B), words=words)
    assert whose(both_say, TERM, SAID) == [["document:a"], ["document:b"]]
    # What one change took from two documents is a sentence of either (`Ways`) ...
    _, stated = told(knowledge(), (TermAdd(term=term(synonyms=["prompt payer"])), [*A, *B]))
    assert whose(stated, TERM, SAID) == [["document:a"], ["document:b"]]
    # ... and a list of names does not say which of them each is from.
    assert whose(stated, TERM, "prompt payer") == [["document:a", "document:b"]]
    reads_b = {"document:b"}.__contains__
    assert mark(SAID) not in unread(stated, TERM, reads_b)
    assert mark("prompt payer") in unread(stated, TERM, reads_b)
    # A document's name corrected into another document's name is both's.
    named, words = told(knowledge(metrics=[metric("loans")]), (_label("Prompt payers"), A))
    _, words = told(named, (_label("Prompt payer"), B), words=words)
    assert whose(words, "metric:d.loan.loans", "Prompt payer") == B


def _label(text: str) -> MetricUpdate:
    return MetricUpdate(metric="d.loan.loans", label=text)


def test_each_part_of_a_figure_a_document_defined_is_its():
    late = {"column": "state", "op": "=", "value": "late"}
    paid = {"column": "state", "op": "=", "value": "paid"}
    figure = MetricDefinition(
        label="Late loans", description="loans past their day", aggregation="count", filters=[late]
    )
    target = "metric:d.loan.late_loans"
    first, words = told(
        knowledge(), (MetricAdd(table="d.loan", name="late_loans", definition=figure), A)
    )
    held = {m for texts in said("metric", first.metrics[0]).values() for m in texts}
    assert held == set(words[target]) and all(w == A for w in words[target].values())
    # A person's condition beside the document's: the figure computes the document's still.
    after, now = told(
        first, (MetricUpdate(metric="d.loan.late_loans", filters=[late, paid]), []), words=words
    )
    nobody = {"document:other"}.__contains__
    assert without("metric", after.metrics[0], unread(now, target, nobody)) is None
    # In the place of the document's condition: that part is the person's, the rest its.
    after, now = told(
        first,
        (
            MetricUpdate(
                metric="d.loan.late_loans",
                filters=[paid],
                aggregation="sum",
                target_column="fee",
                label="Fees",
                description="what was paid",
            ),
            [],
        ),
        words=words,
    )
    kept = without("metric", after.metrics[0], unread(now, target, nobody))
    assert kept == after.metrics[0]


def test_a_translation_of_what_was_a_documents_is_the_documents_after_it():
    """Written from the document's sentence, and left where a person's takes its place."""
    first, words = told(knowledge(), (TermAdd(term=term()), A))
    first, words = told(
        first,
        (
            FormSet(target="term", id="Good lender", lang="ja", description="期日に払った人"),
            [],
        ),
        words=words,
    )
    assert whose(words, TERM, "期日に払った人") is None
    after, now = told(
        first,
        (TermUpdate(term="Good lender", meaning=ANEW), []),
        words=words,
    )
    [kept] = after.terms
    assert kept.i18n["ja"].description == "期日に払った人"
    assert whose(now, TERM, "期日に払った人") == A
    seen = without("term", kept, unread(now, TERM, {"document:b"}.__contains__))
    assert seen.meaning == ANEW and seen.i18n == {}


# The document's sentence as an editor put it in another language, that with a word or two
# corrected, and the same thing said there in other words.
JA, JA_AGAIN = (
    "一年間、手数料を期日どおりに払った貸し手",
    "この一年間、手数料を期日どおりに払った貸し手",
)
JA_ANEW = "また貸したい相手"


def _form(text: str, lang: str = "ja", **more) -> FormSet:
    return FormSet(target="term", id="Good lender", lang=lang, description=text, **more)


@pytest.mark.parametrize("drafts", ["one", "one each"])
@pytest.mark.parametrize(
    "changes, text",
    [
        # Corrected once a person's sentence stands in the document's place, or before it does.
        ([TermUpdate(term="Good lender", meaning=ANEW), _form(JA_AGAIN)], JA_AGAIN),
        ([_form(JA_AGAIN), TermUpdate(term="Good lender", meaning=ANEW)], JA_AGAIN),
        # Written as the item's own sentence, or as a form of a third language.
        ([TermUpdate(term="Good lender", meaning=JA)], JA),
        ([TermUpdate(term="Good lender", meaning=JA_AGAIN)], JA_AGAIN),
        ([_form(JA_AGAIN, "en"), TermUpdate(term="Good lender", meaning=ANEW)], JA_AGAIN),
        # Cleared there, and written there again.
        ([TermUpdate(term="Good lender", meaning=ANEW), _form(f"{JA}。")], JA),
    ],
)
def test_what_is_written_from_a_translation_of_a_documents_sentence_is_the_documents(
    changes, text, drafts
):
    after, words = told(knowledge(), (TermAdd(term=term()), A), (_form(JA), []))
    for made in [changes] if drafts == "one" else [[c] for c in changes]:
        after, words = told(after, *((c, []) for c in made), words=words)
    assert whose(words, TERM, text) == A
    # Said there in a person's own words, it is theirs.
    after, words = told(
        after,
        (TermUpdate(term="Good lender", meaning=ANEW), []),
        (_form(JA_ANEW), []),
        words=words,
    )
    [kept] = after.terms
    assert whose(words, TERM, JA_ANEW) is None
    if not kept.i18n.keys() - {"ja"}:
        assert without("term", kept, unread(words, TERM, {"document:b"}.__contains__)) == kept


def test_a_translation_is_followed_to_the_item_it_is_written_on():
    first, words = told(
        knowledge(terms=[term("Late payer", "owes us")]), (TermAdd(term=term()), A), (_form(JA), [])
    )
    for change in (
        TermUpdate(term="Late payer", meaning=JA),
        FormSet(target="term", id="Late payer", lang="ja", description=JA),
    ):
        _, now = told(first, (change, []), words=words)
        assert whose(now, "term:late payer", JA) == A, change
    # One the model wrote says what its own item does, though another's says the same.
    [ours, theirs] = first.terms
    wrote = TextForm(description=JA, origin="generated", basis="b")
    after = first.model_copy(
        update={"terms": [ours.model_copy(update={"i18n": {"ja": wrote}}), theirs]}
    )
    assert whose(followed(words, standing(first), after), "term:late payer", JA) is None
    # Taken out, and made again with the translation for its sentence, or for its form.
    for again in (
        term("Reliable lender", JA_AGAIN),
        term(
            "Reliable lender",
            ANEW,
            i18n={"ja": TextForm(description=JA_AGAIN, origin="edited", basis="b")},
        ),
    ):
        _, now = told(
            first, (TermRemove(term="Good lender"), []), (TermAdd(term=again), []), words=words
        )
        assert whose(now, "term:reliable lender", JA_AGAIN) == A


def test_a_name_in_another_language_is_the_documents_while_it_is_the_name_it_gave():
    target = "metric:d.loan.loans"

    def names(lang: str, **said) -> FormSet:
        return FormSet(target="metric", id="d.loan.loans", lang=lang, **said)

    first, words = told(
        knowledge(metrics=[metric("loans", synonyms=["DAU"])]), (_label("우량 대출"), A)
    )
    # Its name in English is what the document calls it, put in English.
    first, words = told(
        first, (names("en", label="Prime loans", synonyms=["DAU"]), []), words=words
    )
    for change, text, still in (
        (_label("Prime loan"), "Prime loan", A),
        (_label("우량 대출금"), "우량 대출금", A),
        (_label("Loans we like"), "Loans we like", None),
    ):
        _, now = told(first, (change, []), words=words)
        assert whose(now, target, text) == still, change
        # The person's own name, in the item's language and in the other, is nobody else's.
        assert whose(now, target, "DAU") is None
        assert whose(now, target, "Prime loans") == A
    mine, now = told(first, (_label("Loans we like"), []), words=words)
    for said_, text, still in (
        ({"label": "Prime loan"}, "Prime loan", A),
        ({"label": "Our loans"}, "Our loans", None),
        # Beside the document's, a name of a person's own.
        ({"synonyms": ["loans"]}, "loans", None),
    ):
        _, then = told(mine, (names("en", **said_), []), words=now)
        assert whose(then, target, text) == still, said_


def test_what_is_taken_out_and_made_again_in_a_documents_words_is_its_still():
    first, words = told(
        knowledge(),
        (TermAdd(term=term(synonyms=["prompt payer"])), A),
        (ConceptAdd(name="lender", label="Lender of record", description="who lends"), A),
    )
    after, now = told(
        first,
        (TermRemove(term="Good lender"), []),
        (ConceptRemove(concept="lender"), []),
        (TermAdd(term=term("Reliable lender", f"{SAID}.", synonyms=["prompt payers", "ours"])), []),
        (ConceptAdd(name="payer", label="Lender of record", description="those who pay"), []),
        words=words,
    )
    assert [t.term for t in after.terms] == ["Reliable lender"]
    again = "term:reliable lender"
    assert whose(now, again, SAID) == A and whose(now, again, "prompt payers") == A
    assert whose(now, again, "ours") is None
    assert whose(now, "concept:payer", "Lender of record") == A
    assert whose(now, "concept:payer", "those who pay") is None


def test_a_name_that_moves_to_another_item_takes_whose_it_is_with_it():
    """Two names for one thing made one: the item left says the names of the other."""
    ours = knowledge(
        concepts=[
            Concept(
                name="payer",
                label="Payer",
                bindings=[ConceptBinding(table="d.loan", columns=["fee"])],
            )
        ]
    )
    first, words = told(
        ours, (ConceptAdd(name="lender", label="Lender of record", synonyms=["prompt payer"]), A)
    )
    after, now = told(first, (ConceptMerge(concept="lender", into="payer"), []), words=words)
    [left] = after.concepts
    assert {"Lender of record", "prompt payer"} <= {left.label, *left.synonyms}
    assert whose(now, "concept:payer", "Lender of record") == A
    assert whose(now, "concept:payer", "prompt payer") == A
    seen = without("concept", left, unread(now, "concept:payer", {"document:b"}.__contains__))
    assert seen.label == "Payer" and not {"Lender of record", "prompt payer"} & {*seen.synonyms}


def test_a_sentence_written_again_on_another_item_is_its_documents_there_and_a_like_name_is_not():
    first, words = told(knowledge(), (TermAdd(term=term(synonyms=["prompt payer"])), A))
    after = first.model_copy(
        update={
            "tables": [
                first.tables[0].model_copy(
                    update={
                        "columns": [
                            first.tables[0]
                            .columns[0]
                            .model_copy(update={"description": SAID, "synonyms": ["prompt payer"]})
                        ]
                    }
                )
            ]
        }
    )
    now = followed(words, standing(first), after)
    assert whose(now, "column:d.loan.state", SAID) == A
    # The term has the name still: the column's is one of its own.
    assert whose(now, "column:d.loan.state", "prompt payer") is None


def test_whose_the_words_are_is_read_again_from_the_changes_a_version_records():
    """One published before it was kept: every change is recorded, in order."""
    known = recorded(
        knowledge(metrics=[metric("loans", description="loans made")]),
        [
            TermAdd(term=term(source="document:a#analysis-1/segment-0")),
            TermUpdate(term="Good lender", synonyms=["prompt payer"]),
            MetricUpdate(metric="d.loan.loans", label="Loans of the year"),
            ColumnUpdate(table="d.loan", column="state", label="Standing"),
        ],
    )
    assert len(known.edits) == 4

    def of(change: dict) -> list[list[str]]:
        source = change.get("term", {}).get("source", "") if change["kind"] == "term.add" else ""
        return [[source.partition("#")[0]]] if source.startswith("document:") else []

    words = recounted(known, of)
    assert whose(words, TERM, SAID) == A and whose(words, TERM, "prompt payer") is None
    assert set(words) == {TERM}
    # Of one nothing tells whose its changes were: all they wrote is a document's nobody can
    # name, and what an analysis found of the data is not.
    unsaid = unrecorded(known)
    for target, text in (
        (TERM, SAID),
        (TERM, "prompt payer"),
        ("metric:d.loan.loans", "Loans of the year"),
        ("column:d.loan.state", "Standing"),
    ):
        assert whose(unsaid, target, text) == UNKNOWN
    assert whose(unsaid, "metric:d.loan.loans", "loans made") is None
    assert whose(unsaid, "column:d.loan.state", "where it stands") is None


def test_items_given_other_ids_say_what_they_said():
    late = {"column": "state", "op": "=", "value": "late"}
    figure = MetricDefinition(label="Late loans", aggregation="count", filters=[late])
    share = figure.model_copy(update={"label": "Late share", "divide_by": "d.loan.late_loans"})
    before, words = told(
        knowledge(),
        (MetricAdd(table="d.loan", name="late_loans", definition=figure), A),
        (MetricAdd(table="d.loan", name="late_share", definition=share), B),
    )
    after = KnowledgeSnapshot.model_validate_json(before.model_dump_json().replace("d.loan", "t_1"))
    now = renamed(words, before, after)
    assert set(now) == {"metric:t_1.late_loans", "metric:t_1.late_share"}
    for id_, ways in (("t_1.late_loans", A), ("t_1.late_share", B)):
        [figure_now] = [m for m in after.metrics if m.id == id_]
        marks = {m for texts in said("metric", figure_now).values() for m in texts}
        assert marks == set(now[f"metric:{id_}"])
        assert all(w == ways for w in now[f"metric:{id_}"].values())
    with pytest.raises(ValueError, match="beside its identifiers"):
        renamed(words, before, after.model_copy(update={"metrics": after.metrics[:1]}))


def test_an_item_without_the_words_left_out_is_called_as_the_knowledge_calls_it():
    column = ColumnKnowledge(
        name="state",
        type="string",
        label="Standing",
        description="where it stands",
        synonyms=["status", "place in line"],
        i18n={"ko": TextForm(label="상태", origin="edited", basis="b")},
    )
    assert without("column", column, frozenset()) is column
    assert without("column", column, frozenset({mark("something else")})) is column
    seen = without("column", column, frozenset({mark("Standing"), mark("status")}))
    assert (seen.label, seen.description, seen.synonyms) == (
        "",
        "where it stands",
        ["place in line"],
    )
    # Its words in another language were written from the words left out.
    assert seen.i18n == {}
    concept = Concept(name="lender", label="Lender of record", description="who lends")
    seen = without("concept", concept, frozenset({mark("Lender of record")}))
    assert (seen.label, seen.description) == ("lender", "who lends")
    assert without("term", term(), frozenset({mark(SAID)})) is None


def test_a_term_is_one_item_however_it_is_written():
    assert target_of("term", " Good Lender ") == TERM
    assert target_of("concept", "Lender") == "concept:Lender"
    again = term("GOOD LENDER", synonyms=["prompt payer"])
    _, words = told(knowledge(), (TermAdd(term=term()), A), (TermAdd(term=again), []))
    assert whose(words, TERM, SAID) == A and whose(words, TERM, "prompt payer") is None


def test_a_concepts_other_fields_changed_leave_its_words_theirs():
    first, words = told(
        knowledge(), (ConceptAdd(name="lender", label="Lender of record", synonyms=["payer"]), A)
    )
    after, now = told(
        first, (ConceptUpdate(concept="lender", label="Our lenders"), []), words=words
    )
    seen = without(
        "concept", after.concepts[0], unread(now, "concept:lender", {"document:b"}.__contains__)
    )
    assert (seen.label, seen.synonyms) == ("Our lenders", [])


def _held(first: KnowledgeSnapshot, words, target: str) -> TermKnowledge:
    """The term as one who reads no document is shown it."""
    [held] = [t for t in first.terms if target_of("term", t.term) == target]
    return without("term", held, unread(words, target, lambda _: False))


def test_each_value_a_document_points_a_term_at_is_its_however_it_is_put():
    def at(*values: str) -> list[TermRef]:
        return [TermRef(table="d.loan", column="state", values=list(values))]

    ours = knowledge(terms=[term(meaning=ANEW, refers=at("open"))])
    first, words = told(ours, (TermUpdate(term="Good lender", refers=at("open", "gold")), A))
    assert _held(first, words, TERM).refers == []
    # What is left of a rule counts other rows than the rule does: none of it is shown until
    # the document's value is out of it.
    for refers, seen in ((at("gold"), []), (at("open"), at("open")), (at("late"), at("late"))):
        after, now = told(first, (TermUpdate(term="Good lender", refers=refers), []), words=words)
        held = _held(after, now, TERM)
        assert (held.meaning, held.refers) == (ANEW, seen), refers
    # On another item it is what that item's own people hold to.
    other = TermAdd(term=term("Late payer", "owes us", refers=at("gold")))
    after, now = told(first, (other, []), words=words)
    assert _held(after, now, "term:late payer").refers == at("gold")


def test_a_condition_of_a_documents_figure_is_its_compared_another_way():
    target = "metric:d.loan.late_loans"
    late = {"column": "state", "op": "=", "value": "late"}
    figure = MetricDefinition(label="Late loans", aggregation="count", filters=[late])
    first, words = told(
        knowledge(), (MetricAdd(table="d.loan", name="late_loans", definition=figure), A)
    )

    def shown(**changed) -> bool:
        change = MetricUpdate(metric="d.loan.late_loans", aggregation="sum", target_column="fee")
        after, now = told(first, (change.model_copy(update=changed), []), words=words)
        return without("metric", after.metrics[0], unread(now, target, lambda _: False)) is not None

    assert not shown(filters=[Filter(column="state", op="!=", value="late")])
    assert not shown(filters=[Filter(column="state", op="in", value=["late", "default"])])
    assert shown(filters=[Filter(column="state", op="=", value="open")])


def _analysed(first: KnowledgeSnapshot, **made) -> KnowledgeSnapshot:
    return first.model_copy(update=made)


@pytest.mark.parametrize("made", [True, False], ids=["by a program", "by a person"])
def test_a_name_a_program_makes_of_a_documents_is_the_documents(made):
    """Of a figure told apart by what it counts, read at another threshold, or of the role a
    column has; a person who calls a figure by a word of the document's calls it so."""
    first, words = told(
        knowledge(metrics=[metric("late"), metric("fees")]),
        (MetricUpdate(metric="d.loan.late", label="Tardy loans", synonyms=["laggards"]), A),
        (ColumnUpdate(table="d.loan", column="state", label="Standing of record"), A),
    )
    late, fees = first.metrics
    after = _analysed(
        first,
        metrics=[
            late.model_copy(update={"proposed": metric("late", label="Tardy loans (to date)")}),
            fees,
            metric("late_at_15", label="Tardy loans (late > 15)", synonyms=["laggards"]),
            metric("state_success_rate", label="Standing of record success rate"),
            metric("loans", label="All loans"),
        ],
    )
    now = followed(words, standing(first), after, made=made)
    named = {
        ("metric:d.loan.late", "Tardy loans (to date)"),
        ("metric:d.loan.late_at_15", "Tardy loans (late > 15)"),
        ("metric:d.loan.late_at_15", "laggards"),
        ("metric:d.loan.state_success_rate", "Standing of record success rate"),
    }
    assert {(t, text) for t, text in named if whose(now, t, text) == A} == (
        named if made else set()
    )
    assert whose(now, "metric:d.loan.loans", "All loans") is None


def test_what_a_program_makes_of_a_documents_rule_is_the_documents():
    """The other reading of a figure computes what it does; a figure's divisor folded into
    another of the same thing is that figure's still."""
    late = {"column": "state", "op": "=", "value": "late"}
    figure = MetricDefinition(label="Late loans", aggregation="count", filters=[late])
    first, words = told(
        knowledge(metrics=[metric("loans"), metric("all_loans")]),
        (MetricAdd(table="d.loan", name="late", definition=figure), A),
        (MetricUpdate(metric="d.loan.loans", divide_by="d.loan.all_loans"), A),
    )
    [loans, every, made_late] = first.metrics
    again = made_late.model_copy(update={"id": "d.loan.late_at_15", "name": "late_at_15"})
    after = _analysed(
        first,
        metrics=[loans.model_copy(update={"divide_by": "d.loan.fees"}), every, made_late, again],
    )
    now = followed(words, standing(first), after, made=True)
    for target, item in (("metric:d.loan.late_at_15", again), ("metric:d.loan.loans", None)):
        held = item or after.metrics[0]
        assert without("metric", held, unread(now, target, lambda _: False)) is None, target


def test_a_translation_a_model_writes_again_says_what_its_item_does_now():
    """Whoever wrote the words it was written from before: a name the same in both languages
    is no less the person's for that."""

    def form(label: str, text: str, origin: str = "generated") -> dict[str, TextForm]:
        return {"en": TextForm(label=label, description=text, origin=origin, basis="b")}

    first, words = told(
        knowledge(terms=[term(i18n=form("Good lender", "pays in time"), meaning=ANEW)]),
        (TermUpdate(term="Good lender", meaning=SAID), A),
    )
    first, words = told(first, (TermUpdate(term="Good lender", meaning=ANEW), []), words=words)
    assert whose(words, TERM, "Good lender") == A  # written from the document's sentence
    now = {}
    for said_, origin in (("one to lend to", "generated"), ("pays them in time", "edited")):
        [held] = first.terms
        after = _analysed(
            first,
            terms=[held.model_copy(update={"i18n": form("Good lender", said_, origin)})],
        )
        now[origin] = _held(after, followed(words, standing(first), after, made=True), TERM)
    assert now["generated"].i18n == form("Good lender", "one to lend to")
    assert now["edited"].i18n == {}


def test_a_sentence_written_on_another_item_is_the_documents_as_it_was_read():
    """Written again a little otherwise, copied and then shortened in one draft, or its name
    written where a sentence goes; and not one of a person's own."""
    first, words = told(knowledge(), (TermAdd(term=term(synonyms=[NAME])), A))
    short = SAID.removesuffix(" for a year")
    for changes, text, still in (
        ([TermAdd(term=term("Ours", f"{SAID} or more"))], f"{SAID} or more", True),
        (
            [TermAdd(term=term("Ours", SAID)), TermUpdate(term="Ours", meaning=short)],
            short,
            True,
        ),
        ([ColumnUpdate(table="d.loan", column="fee", description=NAME)], NAME, True),
        ([TermAdd(term=term("Ours", ANEW))], ANEW, False),
    ):
        _, now = told(first, *((c, []) for c in changes), words=words)
        said_of = target_of("column", "d.loan.fee") if text == NAME else "term:ours"
        assert (whose(now, said_of, text) == A) is still, changes


@pytest.mark.parametrize("removed", ["with it", "in a version of its own"])
def test_a_sentence_that_stands_in_a_persons_text_alone_is_the_documents_still(removed):
    """The word the document defined is taken out, and what a person wrote around its sentence
    is all that says it: it is the document's there, and where it is quoted from there."""
    ours = "Finance reads this on the first Monday of a month."
    quoting = f"{ours} {SAID[0].upper()}{SAID[1:]}. Ask before changing it."
    first, words = told(knowledge(), (TermAdd(term=term()), A))
    quoted, gone = (TermAdd(term=term("Ours", quoting)), []), (TermRemove(term="Good lender"), [])
    if removed == "with it":
        stands, words = told(first, quoted, gone, words=words)
    else:
        stands, words = told(first, quoted, words=words)
        stands, words = told(stands, gone, words=words)
    assert [t.term for t in stands.terms] == ["Ours"]
    assert whose(words, "term:ours", quoting) == A
    again = f"those of the north whom the branch calls {SAID}, whatever they borrowed before that"
    shorter = quoting.replace(" of a month", "")
    for change, target, text, still in (
        (TermAdd(term=term("North", again)), "term:north", again, A),
        (ColumnUpdate(table="d.loan", column="fee", description=quoting), None, quoting, A),
        # Changed beside the quote, it says the document's sentence still; without it, not.
        (TermUpdate(term="Ours", meaning=shorter), "term:ours", shorter, A),
        (TermUpdate(term="Ours", meaning=ours), "term:ours", ours, None),
    ):
        after, now = told(stands, (change, []), words=words)
        assert whose(now, target or "column:d.loan.fee", text) == still, text
        # Nor is it any other text's for having been taken out of this one.
        _, later = told(after, (TermAdd(term=term("South", SAID)), []), words=now)
        assert whose(later, "term:south", SAID) == A


def test_a_documents_text_taken_out_of_the_knowledge_is_the_documents_written_again():
    """Letter by letter, wherever; worded otherwise, it is who writes it's, as is a name."""
    before = knowledge(terms=[term(source="document:a")])
    words = {TERM: {mark(SAID): A, mark("Prime"): A}}
    gone, words = told(before, (TermRemove(term="Good lender"), []), words=words)
    changes = [
        TermAdd(term=term("South", f"{SAID.upper()}.", synonyms=["Prime"])),
        ColumnUpdate(table="d.loan", column="fee", description=SAID),
    ]
    _, now = told(gone, *((change, []) for change in changes), words=words)
    assert whose(now, "term:south", SAID) == whose(now, "column:d.loan.fee", SAID) == A
    assert whose(now, "term:south", "Prime") is None
    mended = SAID.replace("a year", "two years")
    _, now = told(gone, (TermAdd(term=term("North", mended)), []), words=words)
    assert whose(now, "term:north", mended) is None


@pytest.mark.parametrize("read_again", [False, True])
def test_a_sentence_of_a_change_that_waits_is_the_documents_written_by_hand_instead(read_again):
    waits = TermAdd(term=term("Slow lender", "a lender whose papers the office reads twice"))
    named = MetricUpdate(metric="d.loan.loans", label="Papers read twice", description="")
    waiting = [(text, A) for change in (waits, named) for text in sentences_of(change)]
    assert [text for text, _ in waiting] == [waits.term.meaning]
    mine = "a lender whose papers our office reads twice"
    changes = [TermAdd(term=term("Read twice", mine)), TermAdd(term=term("Ours", "one we like"))]
    known = knowledge()
    if read_again:
        words = recounted(recorded(known, changes), lambda _: [], lambda: waiting)
    else:
        words = heard(
            {},
            standing(known),
            [(change, []) for change in changes],
            lambda: said_by_documents({}, known, waiting),
        )
    assert whose(words, "term:read twice", mine) == A
    assert "term:ours" not in words


def test_a_persons_sentence_is_theirs_where_it_was_written_from_what_stood_there():
    """Read again from the changes: a sentence like the document's, corrected from another that
    the item had, is no document's for being copied to an item where nothing tells it is not."""
    stood = SAID.replace("a year", "two years")
    mended = stood.replace("every fee", "each fee")
    column = {"kind": "column.update", "table": "d.loan"}
    known = knowledge()
    known.tables[0].columns[0].description = stood
    known = recorded(
        known,
        [
            TermAdd(term=term(source="document:a")),
            ColumnUpdate(**column, column="state", description=mended),
            ColumnUpdate(**column, column="fee", description=mended),
        ],
    )
    words = heard(
        {},
        lambda target: {"description": {mark(stood): stood}} if target.endswith("state") else {},
        [(e, A if e["kind"] == "term.add" else []) for e in known.edits],
        lambda: said_by_documents({}, known),
    )
    assert whose(words, "column:d.loan.state", mended) is None
    assert whose(words, "column:d.loan.fee", mended) == A
    for by_people, still in (({("column:d.loan.state", mark(mended))}, None), (set(), A)):
        now = followed(
            words, None, known, made=True, apart=lambda t, m, these=by_people: (t, m) in these
        )
        assert whose(now, "column:d.loan.state", mended) == still


def test_what_a_meaning_is_decided_on_is_whose_words_it_is_in():
    linked = knowledge(metrics=[metric("loans"), metric("fees")])
    link = MeaningLink(
        meaning="meaning_0123456789abcdef",
        labels={"en": "Lending"},
        metrics=["d.loan.loans", "d.loan.fees"],
        evidence=["agreed in March", "the guide calls both of them lending"],
        decided_by="kim",
        decided_at=NOW,
    )
    after, words = told(linked, (link, A))
    [held] = after.meanings
    target = f"meaning:{held.id}"
    seen = without("meaning", held, unread(words, target, lambda _: False))
    assert (seen.labels, seen.decision.evidence) == ({}, [])
    assert without("meaning", held, unread(words, target, lambda _: True)) == held


def test_the_documents_read_with_some_items_are_one_way_to_each_text_of_theirs():
    words = {
        TERM: {"m1": [["document:a"], ["document:b"]], "m2": [["document:b", "document:c"]]},
        "metric:d.loan.fees": {"m3": [["document:a"], ["document:b"]], "m4": []},
    }
    # Read with its other text, which only `b` and `c` together say, the first is `b`'s.
    assert read_in(words, [TERM]) == {"document:b", "document:c"}
    assert read_in(words, ["metric:d.loan.fees"], ["document:b"]) == {"document:b"}
    assert read_in(words, ["metric:d.loan.fees"]) == {"document:a"}
    assert read_in(words, ["term:another"]) == set()


def test_more_documents_than_are_named_beside_a_text_are_one_nobody_can_name():
    named = [f"document:{number:03}" for number in range(65)]
    assert as_read([*named[:64], named[0]]) == named[:64]
    assert as_read(named) == ["document:"]
    assert as_read([]) == []
