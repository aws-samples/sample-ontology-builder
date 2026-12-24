"""A document's words stay its readers' where they are written again.

By a model that read them in the knowledge, by a program that names one thing after another,
in a rule, in a merge, or copied and then shortened: whose each text is follows it
(core.knowledge.wording), and what a person writes of their own is everyone's. Each change is
made as it is in use, and vera, who may read the tables and no document, is shown the
knowledge and asks of it (test_document_words)."""

import json

import pytest

from application.knowledge import evidence
from application.knowledge.knowledge_store import load_snapshot, next_version, publish_version
from application.projects.access import Role
from application.questions.question_store import AnsweredScope
from core.knowledge.edit import ConceptUpdate, MetricUpdate, TermAdd, TermUpdate
from core.knowledge.model import TermKnowledge, TermRef
from core.query.firewall import EVERYTHING

from .test_document_leaks import ACTIVE, AMOUNT, GUIDE, NOW, OWN, SPENT, TABLES, World, says
from .test_document_words import (
    _chat,
    active,
    approve,
    document_says,
    edit,
    page,
    shown,
    term,
    terms,
    told,
)

# What the document says a listed vendor is, and a model's sentence once it has read that.
SAID = "zqx a vendor the purchasing board lists first and pays within ten days of the invoice"
AGAIN = "A zqx vendor: the purchasing board lists it first, and pays it within ten days"
FLAG = {"table": "shop.vendor", "column": "active_flag", "values": ["Y"]}
NAME_COLUMN = {"table": "shop.vendor", "column": "active_flag"}


@pytest.fixture
def world(app, client, as_user, model):
    built = World(app, client, as_user, model)
    model.spec = SPENT
    return built


def _listed(world) -> None:
    defined = TermKnowledge(
        term="Listed vendor",
        meaning=SAID,
        source=f"document:{GUIDE}",
        added_by="alice",
        added_at=NOW,
    )
    document_says(world, TermAdd(term=defined))


def _add(word: str, meaning: str) -> dict:
    return {"kind": "term.add", "term": json.loads(term(word, meaning).model_dump_json())}


def _publish(world, **update) -> None:
    """What a re-analysis publishes over the active version."""
    state = world.app.state
    before = state.knowledge.active(world.project)
    known = load_snapshot(state.artifacts, before)
    number = next_version(state.knowledge, world.project)
    publish_version(
        state.artifacts,
        state.knowledge,
        known.model_copy(update={"version": number, "created_at": NOW, **update}),
        origin="analysis",
        applied="approved",
        replaces=before.version,
    )


def _scoped_again(world) -> None:
    """The owner keeps another member to part of the data: whose the words of the version are
    is read again from its changes where it is not kept (EvidenceReview.keep)."""
    world.app.state.projects.add_member(world.project, "nora", Role.VIEWER)
    limited = world.client.put(
        f"{world.root}/members/nora/scope",
        json={"tables": sorted(TABLES), "denied_columns": []},
        headers=world.as_user("alice"),
    )
    assert limited.status_code == 200, limited.text


def _forget(world) -> None:
    """The version's evidence as an earlier release leaves it: of no text whose it is."""
    artifacts, at = world.app.state.artifacts, evidence.key(world.project, active(world))
    kept = json.loads(artifacts.get_json(at))
    artifacts.delete(at)
    artifacts.put_json(at, json.dumps({k: v for k, v in kept.items() if k != "words"}))


def test_the_values_a_document_points_a_term_at_are_its_whoever_says_what_the_term_means(world):
    graded = [TermRef(table="shop.vendor", column="active_flag", values=["ZQX-GOLD"])]
    document_says(world, TermAdd(term=term("Prime vendor", SAID, refers=graded)))
    document_says(world, TermUpdate(term="Liked vendor", refers=graded))
    ours = "those we would rather buy from"
    edit(world, {"kind": "term.update", "term": "Prime vendor", "meaning": ours})
    seen = terms(world, "vera")
    assert [(seen[t]["meaning"], seen[t]["refers"]) for t in ("Prime vendor", "Liked vendor")] == [
        (ours, []),
        (OWN, []),
    ]
    assert not told(world, "vera")
    assert says(json.dumps(terms(world, "ivan")["Liked vendor"]["refers"]))


@pytest.mark.parametrize("first", ["the names", "the merge"])
def test_names_a_document_gives_a_concept_as_it_is_merged_are_its_still(world, first):
    """The two approved together, in either order."""
    edit(
        world,
        {"kind": "concept.add", "name": "payee", "label": "Payee", "description": "whom we pay"},
    )
    named = ConceptUpdate(concept="payee", synonyms=["Zqx payee of record"])
    waiting = document_says(world, named, wait=True)
    merge = world.client.post(
        f"{world.root}/knowledge/changes",
        json={"changes": [{"kind": "concept.merge", "concept": "payee", "into": "seller"}]},
        headers=world.as_user("alice"),
    )
    assert merge.status_code == 201, merge.text
    ids = [waiting, merge.json()["id"]]
    approve(world, *(ids if first == "the names" else ids[::-1]))

    def names(who: str) -> list[str]:
        [seller] = [c for c in shown(world, who)["concepts"] if c["name"] == "seller"]
        return seller["synonyms"]

    assert "Zqx payee of record" in names("alice") and "Payee" in names("vera")
    assert not says(json.dumps(names("vera"))) and not told(world, "vera")


def test_what_an_analysis_makes_of_a_figure_is_in_whose_words_the_figure_is(world):
    """Its proposal, called by the figure's name and more (semantics.propose_labels); and the
    figure's words in another language, once the proposal takes the place of its own."""
    document_says(
        world, MetricUpdate(metric=AMOUNT.id, label="Zqx outlay", description="zqx: all paid")
    )
    put = {"kind": "form.set", "target": "metric", "id": AMOUNT.id, "lang": "en"}
    edit(world, {**put, "description": "zqx: all that was paid"})
    known = load_snapshot(
        world.app.state.artifacts, world.app.state.knowledge.active(world.project)
    )

    def waiting(m, **words):
        proposal = m.model_copy(update=words)
        return m.model_copy(update={"proposed": proposal, "proposed_by": "run-2"})

    _publish(
        world,
        metrics=[
            waiting(m, label=f"{m.label} (to date)", description="paid, of the orders", i18n={})
            if m.id == AMOUNT.id
            else m
            for m in known.metrics
        ],
    )

    def figure(who: str) -> dict:
        return next(m for m in shown(world, who)["metrics"] if m["id"] == AMOUNT.id)

    assert figure("alice")["proposed"]["label"] == "Zqx outlay (to date)"
    assert not told(world, "vera")
    edit(world, {"kind": "proposal.accept", "metric": AMOUNT.id})
    assert figure("alice")["label"] == "Zqx outlay (to date)"
    assert figure("vera")["description"] == "paid, of the orders"
    assert not told(world, "vera")


@pytest.mark.parametrize("who", ["alice", "ivan"])
@pytest.mark.parametrize("kept_by", ["an option picked", "an assumption kept"])
def test_what_a_model_that_read_the_documents_word_writes_of_another_is_the_documents(
    world, who, kept_by
):
    _listed(world)
    read = {"meaning": AGAIN, "refers": [FLAG]}
    every = {"meaning": "Every vendor", "refers": [{"table": "shop.vendor"}]}
    options = [
        {"label": "First listed", "description": "on the list", **read},
        {"label": "All vendors", "description": "every vendor", **every},
    ]
    question = {"kind": "term", "term": "board vendors", "question": "Which are they?"}
    world.model.spec = (
        {"answerable": False, "clarify": {**question, "options": options}}
        if kept_by == "an option picked"
        else {**SPENT, "assumed_terms": [{"term": "board vendors", **read}]}
    )
    asked, sent = world.ask(who, "How much did the board vendors sell to us?")
    assert SAID in sent
    world.model.spec = SPENT
    step, body = (
        ("reply", {"option": 0, "remember": True})
        if kept_by == "an option picked"
        else ("remember", {"assumption": 0})
    )
    kept = world.client.post(
        f"{world.root}/questions/{asked['id']}/{step}", json=body, headers=world.as_user(who)
    )
    assert kept.status_code in (200, 202), kept.text
    approve(world, kept.json()["knowledge_added"]["change_id"])
    assert terms(world, "alice")["board vendors"]["meaning"] == AGAIN
    assert "board vendors" not in terms(world, "vera") and not told(world, "vera")


@pytest.mark.parametrize("how", ["one draft", "read again from the changes"])
def test_a_documents_sentence_copied_and_then_shortened_is_the_documents(world, how):
    _listed(world)
    short = SAID.partition(" within")[0]
    drafts = [
        _add("Fast lane", SAID),
        {"kind": "term.update", "term": "Fast lane", "meaning": short},
    ]
    if how == "one draft":
        edit(world, *drafts)
    else:
        for change in drafts:
            edit(world, change)
        _forget(world)
        _scoped_again(world)
    assert terms(world, "alice")["Fast lane"]["meaning"] == short
    assert "Fast lane" not in terms(world, "vera") and not told(world, "vera")


@pytest.mark.parametrize("opened", [["document:doc-guide"], [], None], ids=["it", "none", "unsaid"])
def test_a_word_an_assistant_wrote_is_closed_where_nothing_says_what_it_had_read(world, opened):
    """One of a chat an earlier release kept says nothing of it; one that read none says so."""
    proposal = {"summary": "a word", "changes": [_add("Fast lane", "paid the day we ask")]}
    said = {} if opened is None else {"read_with": opened}
    _chat(world, "alice", AnsweredScope.of(EVERYTHING), proposal=proposal, **said)
    sent = world.client.post(
        f"{world.root}/knowledge/chats/chat-1/messages/1/accept", headers=world.as_user("alice")
    )
    assert sent.status_code == 200, sent.text
    approve(world, sent.json()["messages"][1]["proposal"]["change_id"])
    for _ in range(2):
        assert "Fast lane" in terms(world, "alice")
        assert ("Fast lane" in terms(world, "vera")) is (opened == [])
        # And as its changes are read again, by a release that kept less.
        _forget(world)
        _scoped_again(world)


def test_what_a_person_writes_anew_is_everyones_whatever_is_changed_beside_it_after(world):
    """Of a word a document defined, and of a kind of thing it introduced."""
    _listed(world)
    ours = "a supplier we picked ourselves this year"
    for change in (
        {"kind": "term.update", "term": "Listed vendor", "meaning": ours},
        {"kind": "term.update", "term": "Listed vendor", "refers": [FLAG]},
        {"kind": "term.update", "term": "Listed vendor", "synonyms": ["our pick"]},
    ):
        edit(world, change)
        assert terms(world, "vera")["Listed vendor"]["meaning"] == ours
    assert terms(world, "vera")["Listed vendor"]["refers"] == [FLAG]
    assert "source" not in terms(world, "vera") and GUIDE not in page(world, "vera")
    edit(
        world,
        {"kind": "concept.update", "concept": "vendor", "label": "Our suppliers"},
        {"kind": "concept.update", "concept": "vendor", "synonyms": ["those we pay"]},
    )
    [vendor] = [c for c in shown(world, "vera")["concepts"] if c["name"] == "vendor"]
    assert (vendor["label"], vendor["synonyms"]) == ("Our suppliers", ["those we pay"])
    assert vendor["description"] == "" and not told(world, "vera")


QUOTE = f"{SAID[0].upper()}{SAID[1:]}"
QUOTING = {
    "a sentence of it": f"Finance reads this on the first Monday. {QUOTE}. Ask before changing it.",
    "within one": f"our own list, that is {SAID}, and those a region adds by hand each quarter",
}


@pytest.mark.parametrize("quoted", QUOTING)
@pytest.mark.parametrize("how", ["as it is published", "read again from the changes"])
def test_a_documents_sentence_quoted_in_a_persons_own_text_is_the_documents(world, quoted, how):
    """Of a word, a column, a figure and a kind of thing; what else is written is everyone's."""
    _listed(world)
    text, ours = QUOTING[quoted], "a supplier we picked ourselves this year"
    edit(
        world,
        _add("Fast lane", text),
        _add("Our pick", ours),
        {"kind": "column.update", **NAME_COLUMN, "description": text},
        {"kind": "metric.update", "metric": ACTIVE.id, "description": text},
        {"kind": "concept.add", "name": "payee", "label": "Payee", "description": text},
    )
    if how == "read again from the changes":
        _forget(world)
        _scoped_again(world)
    assert page(world, "alice").count(json.dumps(text)) >= 4
    assert "Fast lane" not in terms(world, "vera") and not told(world, "vera")
    assert terms(world, "vera")["Our pick"]["meaning"] == ours
    assert terms(world, "ivan")["Fast lane"]["meaning"] == text
    # Taken out of it, the rest of the text is their own.
    edit(world, {"kind": "term.update", "term": "Fast lane", "meaning": "read on a Monday"})
    assert terms(world, "vera")["Fast lane"]["meaning"] == "read on a Monday"


@pytest.mark.parametrize("how", ["one draft", "one after another", "read again from the changes"])
def test_a_documents_sentence_put_in_another_language_is_the_documents_on_any_item(world, how):
    """Put so by a person, on the word the document defined, and then written on another."""
    _listed(world)
    ja = "zqx 購買委員会が最初に載せ、請求書の日付から十日以内に支払う仕入先"
    drafts = [
        {
            "kind": "form.set",
            "target": "term",
            "id": "Listed vendor",
            "lang": "ja",
            "label": "掲載仕入先",
            "description": ja,
        },
        _add("Fast lane", ja),
    ]
    if how == "one draft":
        edit(world, *drafts)
    else:
        for change in drafts:
            edit(world, change)
    if how == "read again from the changes":
        _forget(world)
        _scoped_again(world)
    assert terms(world, "ivan")["Fast lane"]["meaning"] == ja
    assert "Fast lane" not in terms(world, "vera") and not told(world, "vera")
