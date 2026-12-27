"""A relationship chosen in words, of those a question asked back, is the one all it was asked of is
read by when the question is written again: whose, the person has said."""

import json
from datetime import UTC, datetime

import pytest
from test_join_choices import (
    CLIENTS,
    COUNTED,
    PARCELS,
    SAID,
    answered,
    by_country,
    classed,
    client,
    figure,
    follows,
    good,
    graded,
    in_country,
    of_gold,
    offered_at,
    ours,
    post,
    since,
)
from test_left_empty_told import Reviews, Writes
from test_query_semantics import column, join, table

from core.knowledge.model import MetricKnowledge, TermKnowledge
from core.query.chosen_relationship import (
    Chosen,
    as_chosen,
    chosen_by_asker,
    named,
    offered,
    taken,
    without_place,
)
from core.query.computed_terms import answered_word
from core.query.join_choice import offer, references
from core.query.spec import Clarification, JoinPathChoice, Option, QuerySpec
from core.query.terms import relationship_taken, term_from_text

LANGUAGES = ["ko", "en", "ja"]
WAYS = ("receiver", "sender")  # as they are offered
RECEIVER, SENDER = 0, 1


def took(asked, option, said=""):
    """What a reply to `asked` chose: its option at that place."""
    chosen = taken(asked.clarification, asked.spec, option, said)
    assert chosen is not None
    assert chosen.choice.via == [WAYS[option]]
    return chosen


def again(chosen, *specs, language="en", known=None, **options):
    """The question written again, `specs` in turn, with what its asker chose."""
    writer = Writes(*specs)
    with chosen_by_asker(chosen):
        return answered(None, language, known, writer, **options), writer


def read(spec, table=CLIENTS):
    """How each column of a table is read, in order."""
    return [(ref.column, *ref.via) for _, ref in references(spec) if ref.table == table]


@pytest.mark.parametrize("option", [SENDER, RECEIVER])
@pytest.mark.parametrize("language", LANGUAGES)
def test_what_was_asked_of_is_read_by_the_one_taken_in_words(language, option):
    country = SAID[language][1]
    asked = answered(of_gold(country=country), language)
    way = WAYS[option]
    found, writer = again([took(asked, option)], of_gold(country=country), language=language)
    # As if its writer had named it, which it was told once for no more than that.
    by_hand, hand = again([], of_gold(way, country=country), language=language)
    assert found.status == by_hand.status == "answered"
    assert (found.rows, found.sql) == (by_hand.rows, by_hand.sql)
    assert len(writer.asked) == len(hand.asked)
    said = [(n.code, n.params) for n in found.notes]
    assert said == [(n.code, n.params) for n in by_hand.notes]
    assert "join.selected" in dict(said)


@pytest.mark.parametrize(
    "fields",
    [
        # What the reply says beside it: another column of it in a condition, a figure, a class.
        lambda way: {"filters": [graded(way), since(way, "2025-01-01")]},
        lambda way: {"measures": [COUNTED, figure("Gold", way, "gold")]},
        lambda way: by_country(way, by=[classed(way)]),
        # The column asked of read no more, and another of the table in its place.
        lambda way: {"dimensions": [client("grade", way, label="Grade")], "filters": []},
        lambda way: {"dimensions": [], "filters": [since(way, "2025-01-01")]},
    ],
)
def test_so_is_what_the_reply_adds_of_the_same_table(fields):
    asked = answered(of_gold())
    found, writer = again([took(asked, RECEIVER)], of_gold(**fields(None)))
    by_hand, hand = again([], of_gold("receiver", **fields("receiver")))
    assert found.status == by_hand.status == "answered"
    assert (found.spec, found.rows) == (by_hand.spec, by_hand.rows)
    assert len(writer.asked) == len(hand.asked)


def test_one_named_that_is_no_relationship_is_as_none_named():
    asked = answered(of_gold())
    wrong = of_gold("the receiver")
    assert answered(wrong).status == "needs_clarification"
    found, _ = again([took(asked, RECEIVER)], wrong)
    assert found.rows == answered(of_gold("receiver")).rows
    # So where it was asked of one so named, and of another column so named.
    found, _ = again([took(answered(wrong), RECEIVER)], of_gold())
    assert found.rows == answered(of_gold("receiver")).rows
    grades = client("grade", "the receiver", label="Grade")
    found, _ = again([took(asked, RECEIVER)], of_gold(dimensions=[grades], filters=[]))
    assert (found.status, read(found.spec)) == ("answered", [("grade", "receiver")])


def test_what_only_two_can_be_is_still_asked_of_the_other():
    """The country of the one and the country of the other: chosen of the first alone."""
    unsaid = by_country(None, None)
    first = answered(unsaid)
    assert first.clarification.term == "Country"
    chosen = [took(first, SENDER)]
    second, _ = again(chosen, unsaid)
    assert (second.status, second.clarification.term) == ("needs_clarification", "Other country")
    chosen.append(took(second, RECEIVER))
    both, writer = again(chosen, unsaid)
    assert (both.status, len(writer.asked)) == ("answered", 1)
    assert both.rows == answered(by_country("sender", "receiver")).rows
    # Whichever is written first, each country is of the one it was chosen for.
    turned = unsaid | {"dimensions": unsaid["dimensions"][::-1]}
    found, _ = again(chosen, turned)
    assert read(found.spec) == [("country", "receiver"), ("country", "sender")]
    # Written so that neither can be told for the one asked of, it is asked again.
    renamed = {
        "dimensions": [client("country", label="Theirs"), client("country", label="Ours")],
    }
    lost, _ = again(chosen[:1], unsaid | renamed)
    assert lost.clarification.term == "Theirs"


def test_a_condition_is_told_from_another_by_what_it_says():
    """Two conditions of one column bear no name: the one asked of is the one that says the same."""
    both = by_country(filters=[in_country(None, "=", "US"), in_country(None, "!=", "US")])
    asked = answered(both)
    assert asked.clarification.options[SENDER].join_path.field == "filters.0"
    turned = both | {"filters": both["filters"][::-1]}
    second, _ = again([took(asked, SENDER)], turned)
    assert second.status == "needs_clarification"
    assert read(second.spec) == [("country",), ("country", "sender")]


def test_a_relationship_its_writer_names_is_not_the_one_chosen_for_another_column():
    asked = answered(of_gold())
    chosen = [took(asked, SENDER)]
    # Named for one column: the same for the other, which it leaves unsaid.
    found, _ = again(chosen, of_gold(filters=[graded("sender")]))
    assert read(found.spec) == [("country", "sender"), ("grade", "sender")]
    # Taken up by its writer for the one country, it is none for the other.
    named_it = by_country("sender", None)
    other, _ = again([took(answered(by_country(None, None)), SENDER)], named_it)
    assert (other.status, other.clarification.term) == ("needs_clarification", "Other country")
    # A new column its writer reads of the other client is theirs; the one asked of is as chosen.
    beside = of_gold(dimensions=[client("country", label="Country")], filters=[graded("receiver")])
    found, _ = again(chosen, beside)
    assert read(found.spec) == [("country", "sender"), ("grade", "receiver")]
    # And where the one asked of is read no more, another left unsaid beside it is to be asked.
    apart = of_gold(
        dimensions=[client("joined", time_grain="year", label="Year")], filters=[graded("receiver")]
    )
    lost, _ = again(chosen, apart)
    assert (lost.status, lost.clarification.term) == ("needs_clarification", "Year")


def test_the_very_column_it_was_asked_of_is_read_as_chosen_whatever_its_writer_names():
    asked = answered(of_gold())
    found, writer = again([took(asked, SENDER)], of_gold("receiver"))
    assert (found.status, len(writer.asked)) == ("answered", 1)
    assert found.rows == answered(of_gold("sender")).rows
    # But where its writer reads another of the table by the one chosen, it told the two apart.
    swapped = by_country("receiver", "sender")
    kept, _ = again([took(answered(by_country(None, None)), SENDER)], swapped)
    assert read(kept.spec) == [("country", "receiver"), ("country", "sender")]
    # Another column by that name is another.
    grades = of_gold(dimensions=[client("grade", "receiver", label="Country")], filters=[])
    kept, _ = again([took(asked, SENDER)], grades)
    assert read(kept.spec) == [("grade", "receiver")]


def test_what_other_rows_read_by_a_relationship_of_theirs_stays():
    """Beside the parcels, the bills, each of the one client who pays it; and a client's branch,
    reached from the parcels by either client."""
    bills = table(
        "post.bills",
        [column("id", "string", "identifier"), column("payer", "string", "identifier")],
        key_columns=["id"], key_verified=True, label="Bills",
    )  # fmt: skip
    branches = table(
        "post.branches",
        [column("id", "string", "identifier"), column("city", "string", "attribute")],
        role="dimension", key_columns=["id"], key_verified=True, label="Branches",
    )  # fmt: skip
    known = post()
    pays = join(bills.id, CLIENTS, ("payer", "id")).model_copy(update={"id": "pays"})
    branch = join(CLIENTS, branches.id, ("branch", "id")).model_copy(update={"id": "branch"})
    known = known.model_copy(
        update={
            "tables": [*known.tables, bills, branches],
            "joins": [*known.joins, pays, branch],
            "table_aliases": {"old.clients": CLIENTS},
        }
    )
    billed = COUNTED | {"table": bills.id, "label": "Bills"}
    both = by_country(None, measures=[COUNTED, billed])
    chosen = took(answered(both, known=known), SENDER)

    def kept(chosen, spec):
        with chosen_by_asker([chosen]):
            return as_chosen(known, QuerySpec.model_validate(spec))

    spec = both | {"filters": [graded("pays")]}
    assert read(kept(chosen, spec)) == [("country", "sender"), ("grade", "pays")]
    renamed = spec | {"dimensions": [client("country", label="Where from")]}
    assert read(kept(chosen, renamed)) == [("country", "sender"), ("grade", "pays")]
    # Asked of, and written of, under another name the knowledge has the table by.
    alias = {"table": "old.clients"}
    of = QuerySpec.model_validate(by_country(None, filters=[in_country(None, "=", "US") | alias]))
    filtered = by_country(filters=[in_country("receiver", "=", "US")])
    at = {"start": PARCELS, "goal": CLIENTS, "field": "filters.0"}
    theirs = taken(offer(known, QuerySpec.model_validate(filtered | {"filters": [
        in_country(None, "=", "US")]}), at), of, SENDER)  # fmt: skip
    assert read(kept(theirs, filtered)) == [("country", "sender")]

    # The way on from the client is the question's own; whose, the one chosen.
    def city(*via, label="City"):
        by = {"table": branches.id, "column": "city", "via": [*via], "label": label}
        return by_country(by=[by])

    asked = QuerySpec.model_validate(city("branch"))
    at = {"start": PARCELS, "goal": branches.id, "field": "dimensions.0"}
    chosen = taken(offer(known, asked, at), asked, SENDER)
    assert chosen.choice.via == ["sender", "branch"]
    for written in (city("branch"), city("branch", label="Town"), city(), city(label="Town")):
        assert read(kept(chosen, written), branches.id) == [("city", "sender", "branch")]
    assert read(kept(chosen, city("receiver", "branch", label="Town")), branches.id) == [
        ("city", "receiver", "branch")
    ]


def test_what_the_same_rows_read_of_another_table_is_nothing_of_it():
    stamps = table(
        "post.stamps",
        [column("id", "string", "identifier"), column("kind", "string", "attribute")],
        role="dimension", key_columns=["id"], key_verified=True, label="Stamps",
    )  # fmt: skip
    known = post()
    bears = join(PARCELS, stamps.id, ("id", "id")).model_copy(update={"id": "bears"})
    known = known.model_copy(
        update={"tables": [*known.tables, stamps], "joins": [*known.joins, bears]}
    )
    kind = {"table": stamps.id, "column": "kind", "label": "Kind"}
    spec = of_gold(dimensions=[kind], filters=[since(None, "2025-01-01")])
    with chosen_by_asker([took(answered(of_gold()), SENDER)]):
        kept = as_chosen(known, QuerySpec.model_validate(spec))
    assert read(kept) == [("joined", "sender")] and read(kept, stamps.id) == [("kind",)]


def test_a_follow_up_whose_writer_named_none_when_told_is_not_told_again():
    """Told how the answer before read the table, it named none still, and the person was asked."""
    before = answered(by_country("receiver"))
    unsaid = by_country("receiver", filters=[graded()])
    asked, writer = follows(before, unsaid)
    assert (asked.status, len(writer.asked)) == ("needs_clarification", 2)
    with chosen_by_asker([took(asked, SENDER)]):
        found, writer = follows(before, unsaid)
    assert (found.status, len(writer.asked)) == ("answered", 1)
    assert found.rows == answered(by_country("receiver", filters=[graded("sender")])).rows
    # It is kept as if its writer had named it, for whoever reads what was written.
    assert read(found.written) == [("country", "receiver"), ("grade", "sender")]


def counted_with(*ways, table_=None):
    """The post office with another table of its own counted beside the parcels, its `ways`: their
    column, the table each leads to, and their name."""
    other = table_ or table(
        "post.scans",
        [column(name, "string", "identifier") for name in ("id", "parcel", "keeper")],
        key_columns=["id"], key_verified=True, label="Scans",
    )  # fmt: skip
    known = post()
    joins = [
        join(start, goal, (by, "id")).model_copy(update={"id": name})
        for start, by, goal, name in ways
    ]
    metrics = [
        MetricKnowledge(
            id=f"every-{of}", name=of, label=of, table=of, aggregation="count",
            target_column=None, time_column=None,
        )
        for of in (PARCELS, other.id)
    ]  # fmt: skip
    return known.model_copy(
        update={
            "tables": [*known.tables, other],
            "joins": [*known.joins, *joins],
            "metrics": metrics,
        }
    )


SCANS = "post.scans"
OF_A_PARCEL = (SCANS, "parcel", PARCELS, "scanned")
SCANNED = COUNTED | {"table": SCANS, "label": "Scans"}
A_PARCEL_S = {"metric": f"every-{SCANS}", "divide_by": f"every-{PARCELS}", "label": "Scans each"}
A_SCAN_S = {"metric": f"every-{PARCELS}", "divide_by": f"every-{SCANS}", "label": "Parcels each"}


@pytest.mark.parametrize(
    "ways",
    [
        [OF_A_PARCEL, (SCANS, "keeper", CLIENTS, "keeper")],  # its keeper is nearer
        [OF_A_PARCEL],  # by the sender of its parcel, or by the receiver
    ],
)
@pytest.mark.parametrize(
    "figures", [[COUNTED, SCANNED], [SCANNED, COUNTED], [A_PARCEL_S], [A_SCAN_S]]
)
def test_it_is_not_taken_where_a_figure_of_the_same_rows_would_not_be_read_by_it(ways, figures):
    """A parcel's scans beside the parcels, by country: the one chosen says nothing of a scan to the
    plan (definition table across.via), which would read its own keeper's, or know of none."""
    known = counted_with(*ways)
    spec = by_country(None, measures=figures)
    of = QuerySpec.model_validate(spec)
    chosen = taken(offered_at(known, spec), of, SENDER)
    found, _ = again([chosen], spec, known=known)
    assert found.status == "needs_clarification" and read(found.spec) == [("country",)]
    # What one figure alone reads is of its own rows.
    alone = {"dimensions": [], "measures": [figure("Gold", None, "gold"), SCANNED]}
    found, _ = again([chosen], of_gold(filters=[], **alone), known=known)
    assert (found.status, read(found.spec)) == ("answered", [("grade", "sender")])
    # So where its writer names whose country it is itself.
    named = of_gold("receiver", filters=[], measures=alone["measures"])
    of = QuerySpec.model_validate(named)
    asked = offer(known, of, {"start": PARCELS, "goal": CLIENTS, "field": "measures.0.filters.0"})
    with chosen_by_asker([taken(asked, of, SENDER)]):
        assert read(as_chosen(known, of)) == [("grade", "sender"), ("country", "receiver")]
    # A definition placed there is of its own things for every figure.
    held = counted_with(*ways).model_copy(update={"terms": good().terms})
    placed = of_gold(dimensions=[], measures=[COUNTED, SCANNED], filters=[{"definition": "dgood"}])
    asked = answered(placed, known=held)
    found, _ = again([took(asked, SENDER)], placed, known=held)
    assert (found.status, read(found.spec)) == ("answered", [("grade", "sender")])


def test_one_chosen_for_the_scans_is_not_taken_where_their_parcels_would_not_be_read_by_it():
    known = counted_with(OF_A_PARCEL)
    of = QuerySpec.model_validate(by_country(None, measures=[SCANNED, COUNTED]))
    asked = offer(known, of, {"start": SCANS, "goal": CLIENTS, "field": "dimensions.0"})
    place = next(i for i, o in enumerate(asked.options) if o.join_path.via == ["scanned", "sender"])
    with chosen_by_asker([taken(asked, of, place)]):
        assert as_chosen(known, of) is of
        alone = QuerySpec.model_validate(by_country(None, measures=[SCANNED]))
        assert read(as_chosen(known, alone)) == [("country", "scanned", "sender")]


@pytest.mark.parametrize(
    ("ways", "is_taken"),
    [
        # A client's branch, of the clients counted beside the parcels: by the same way on.
        ([(CLIENTS, "branch", "post.branches", "branch")], True),
        # Or by one of two of theirs, which the parcels' sender does not say.
        ([(CLIENTS, name, "post.branches", name) for name in ("branch", "home")], False),
    ],
)
def test_it_is_taken_where_the_other_rows_read_what_is_left_of_it(ways, is_taken):
    branches = table(
        "post.branches",
        [column("id", "string", "identifier"), column("city", "string", "attribute")],
        role="dimension", key_columns=["id"], key_verified=True, label="Branches",
    )  # fmt: skip
    known = counted_with(*ways, table_=branches)
    of_clients = COUNTED | {"table": CLIENTS, "label": "Clients"}
    city = {"table": branches.id, "column": "city", "label": "City"}
    spec = of_gold(measures=[COUNTED, of_clients], dimensions=[city], filters=[])
    of = QuerySpec.model_validate(spec)
    asked = offer(known, of, {"start": PARCELS, "goal": branches.id, "field": "dimensions.0"})
    place = next(i for i, o in enumerate(asked.options) if o.join_path.via == ["sender", "branch"])
    with chosen_by_asker([taken(asked, of, place)]):
        kept = as_chosen(known, of)
    assert read(kept, branches.id) == [("city", *(["sender", "branch"] if is_taken else []))]


def test_what_an_inner_question_counts_of_two_is_held_to_one_too():
    known = counted_with(OF_A_PARCEL, (SCANS, "keeper", CLIENTS, "keeper"))
    inner = by_country(None, measures=[COUNTED, SCANNED]) | {"filters": []}
    del inner["answerable"]
    mean = {"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}
    spec = {"answerable": True, "measures": [mean], "over": inner}
    of = QuerySpec.model_validate(spec)
    at = {"start": PARCELS, "goal": CLIENTS, "field": "over.dimensions.0"}
    chosen = taken(offer(known, of, at), of, SENDER)
    with chosen_by_asker([chosen]):
        assert as_chosen(known, of) is of
        alone = QuerySpec.model_validate(spec | {"over": inner | {"measures": [COUNTED]}})
        assert read(as_chosen(known, alone)) == [("country", "sender")]


def test_what_an_inner_question_reads_is_read_by_it_too():
    mean = {"table": "over", "aggregation": "avg", "column": "m0", "label": "Mean"}
    inner = {"measures": [COUNTED], "dimensions": [client("country", label="Country")]}
    spec = {"answerable": True, "measures": [mean], "over": inner}
    of = QuerySpec.model_validate(spec)
    at = {"start": PARCELS, "goal": CLIENTS, "field": "over.dimensions.0"}
    chosen = taken(offer(post(), of, at), of, RECEIVER)
    found, _ = again([chosen], spec)
    assert (found.status, read(found.spec)) == ("answered", [("country", "receiver")])
    # Asked of the question itself, and written of an inner one since; and the other way.
    [outer] = [took(answered(by_country(None)), RECEIVER)]
    found, _ = again([outer], spec)
    assert (found.status, read(found.spec)) == ("answered", [("country", "receiver")])
    found, _ = again([chosen], by_country(None))
    assert (found.status, read(found.spec)) == ("answered", [("country", "receiver")])
    # Of the two that read it, the one it was asked of.
    outer_too = {"measures": [COUNTED], "dimensions": [client("country", label="Country")]}
    with chosen_by_asker([chosen]):
        kept = as_chosen(post(), QuerySpec.model_validate(spec | outer_too))
    assert (kept.dimensions[0].via, kept.over.dimensions[0].via) == ([], ["receiver"])
    with chosen_by_asker([outer]):
        kept = as_chosen(post(), QuerySpec.model_validate(spec | outer_too))
    assert (kept.dimensions[0].via, kept.over.dimensions[0].via) == (["receiver"], [])


@pytest.mark.parametrize("option", [SENDER, RECEIVER])
def test_what_the_code_places_is_read_by_the_one_chosen_for_it(option):
    """A definition of this conversation, and the asker's own scope: written by no one, each is
    placed again whenever a spec is read."""
    way = WAYS[option]
    by_hand = answered(of_gold(way)).rows
    known = good()
    spec = of_gold(filters=[{"definition": "dgood"}])
    asked = answered(spec, known=known)
    found, writer = again([took(asked, option)], spec, known=known)
    assert (found.status, found.rows, len(writer.asked)) == ("answered", by_hand, 1)

    # It is one to keep there too, doubted: no other relationship is read in its place.
    alone = {"answerable": True, "measures": [COUNTED], "filters": [{"definition": "dgood"}]}
    chosen = [took(answered(alone, known=known), option)]
    doubted, _ = again(chosen, alone, known=known, client=Reviews(False, False), check=True)
    assert (doubted.status, doubted.refusal.code) == (
        "not_answerable",
        "review.relationship_unconfirmed",
    )

    known = ours()
    spec = by_country(way)
    asked = answered(spec, known=known)
    assert asked.clarification.term == SAID["en"][0]
    found, writer = again([took(asked, option)], spec, known=known)
    assert (found.status, found.rows, len(writer.asked)) == ("answered", by_hand, 1)


def test_one_that_is_another_since_is_asked_again():
    asked = answered(of_gold())
    known = post()
    sender = known.joins[0].model_copy(update={"parent_conditions": [("grade", "gold")]})
    since_then = known.model_copy(update={"joins": [sender, *known.joins[1:]]})
    found, _ = again([took(asked, SENDER)], of_gold(), known=since_then)
    assert found.status == "needs_clarification"
    # And where the table is no more, the question is read as it is written.
    gone = known.model_copy(update={"tables": known.tables[1:], "joins": []})
    spec = QuerySpec.model_validate({"answerable": True, "measures": [COUNTED]})
    with chosen_by_asker([took(asked, SENDER)]):
        assert as_chosen(gone, spec) is spec
    with chosen_by_asker([]):
        assert as_chosen(known, spec) is spec


REPLIES = {
    "ko": "2번으로 하고, {}킬로그램 넘는 것만",
    "en": "Number 2 please, only those over {} kilos",
    "ja": "2番で、{}キロより重いものだけ",
}


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_number_an_option_is_taken_by_is_no_value_its_answer_is_held_to(language):
    """Told "number 2, only those over 5 kilos", the answer is held to the 5 alone."""
    whole = by_country(None)
    asked = answered(whole, language)

    def replied(reply, *specs):
        name = asked.clarification.options[SENDER].meaning
        term = TermKnowledge(
            term=asked.clarification.term, meaning=f"{name}\n«{reply}»", source="conversation:c",
            added_by="u", added_at=datetime(2026, 11, 5, tzinfo=UTC),
        )  # fmt: skip
        told = [answered_word(term, set(), {})]
        chosen = [took(asked, SENDER, reply)]
        return again(chosen, *specs, language=language, answered=told)

    heavy = {"table": PARCELS, "column": "kilos", "op": ">", "value": "5"}
    kept = by_country(None, filters=[heavy])
    found, writer = replied(REPLIES[language].format(5), kept)
    assert (found.status, len(writer.asked)) == ("answered", 1)
    assert "told.number_unheld" not in [n.code for n in found.notes]
    # The 5 left out is asked for, and said when it is left out again; not the 2.
    found, writer = replied(REPLIES[language].format(5), whole, kept)
    assert (found.status, len(writer.asked)) == ("answered", 2)
    assert "5" in writer.told[0] and "2" not in writer.told[0].split("5")[0].split("\n")[0]
    # The same number said twice is a value once, in the words that say it so.
    twice = REPLIES[language].format(2).replace(", ", ". ").replace("、", "。\n")
    found, writer = replied(twice, whole, whole)
    assert len(writer.asked) == 2
    [left_out] = [n.params for n in found.notes if n.code == "told.number_unheld"]
    assert left_out["number"] == "2" and left_out["words"] in twice[4:]


def choice(name="route"):
    return JoinPathChoice(start="a", table="b", field="dimensions.0", via=[name], signature=name)


def asking(*names, kind="choice", **more):
    """A question back with an option of each name, each a relationship."""
    options = [Option(label=n, meaning=n, join_path=choice(n)) for n in names]
    return Clarification(kind=kind, term="city", question="Which?", options=options, **more)


def test_a_number_in_the_name_of_the_option_taken_says_which_too():
    of = QuerySpec(answerable=True)
    said = "Address 2, over 10 orders"
    chosen = taken(asking("Address 1 → City", "Address 2 → City"), of, 1, said)
    assert (chosen.name, chosen.place) == ("Address 2 → City", 2)
    assert without_place(said) == said
    with chosen_by_asker([chosen]):
        assert without_place(said) == "Address  , over 10 orders"
        assert without_place("over 2 orders") == "over 2 orders"  # another reply's
    third = Chosen(choice(), of, said="2", name="Address 2 → City", place=3)
    with chosen_by_asker([third]):
        assert without_place("2").strip() == ""


def test_an_option_is_named_by_its_whole_name_alone():
    """A word of it may be another thing said ("no", beside a customer's No.)."""
    ways = asking("Order · Customer No. → Customer", "Order · Receiver → Customer")
    assert offered(ways) == [option.label for option in ways.options]
    assert named(ways, "order · customer no → customer") == 0
    assert named(ways, "Order・Receiver→Customer") == 1
    assert [named(ways, said) for said in ("no", "Receiver", "→", "", "neither")] == [None] * 5
    alike = asking("Order · Receiver → Customer", "order receiver customer")
    assert named(alike, "Order · Receiver → Customer") is None
    # What offers no relationship offers nothing to take so.
    words = Clarification(
        kind="choice", term="figure", question="Which?", options=[Option(label="Sales")]
    )
    assert offered(words) == [] and named(words, "Sales") is None
    of = QuerySpec(answerable=True)
    assert taken(words, of, 0) is None
    assert [taken(ways, of, option) for option in (None, -1, 2)] == [None] * 3
    assert taken(ways, None, 0) is None
    assert taken(ways, of, 1).choice == ways.options[1].join_path


class Reads:
    """The model a reply in words is read by, writing `drafts` in turn."""

    def __init__(self, *drafts):
        self.drafts, self.requests = [*drafts], []

    def converse(self, **request):
        self.requests.append(request)
        call = {"toolUseId": "r", "name": "record_term", "input": self.drafts.pop(0)}
        return {
            "stopReason": "tool_use",
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }

    @property
    def last(self):
        """What it was given last: the reply, and what it may agree to."""
        given = self.requests[-1]
        [tool] = given["toolConfig"]["tools"]
        agreed = tool["toolSpec"]["inputSchema"]["json"]["properties"]["agreed"]
        return json.loads(given["messages"][0]["content"][0]["text"]), agreed


def heard(asking_, said, model):
    return term_from_text(asking_, said, post(), model, "m", source="conversation:c", added_by="u")


WORDED = {
    "ko": ("두 번째로, 많은 순서로", "아무거나 괜찮아"),
    "en": ("The second one, biggest first", "I have no preference"),
    "ja": ("2つ目で、多い順に", "どちらでもいいです"),
}


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_reply_is_read_with_the_relationships_it_was_offered(language):
    asked = answered(of_gold(), language).clarification
    receiver, sender = offered(asked)
    said, none = WORDED[language]
    model = Reads(
        {"meaning": "The clients who sent it.", "agreed": sender},
        {"meaning": "Any of them.", "agreed": ""},
        {"meaning": "Another way.", "agreed": "The way of both"},
    )
    term = heard(asked, said, model)
    payload, agreed = model.last
    assert payload["offered"] == [receiver, sender] and agreed["enum"] == ["", receiver, sender]
    # In the relationship's own name, their words beside it; no proposal, nor a definition.
    assert term.meaning == f"{sender}\n«{said}»"
    assert (term.assumption, term.held) == (None, None)
    assert relationship_taken(asked, said, term.meaning) == SENDER
    # Taken none, it is read as any words are.
    for meaning in ("Any of them.", "Another way."):
        term = heard(asked, none, model)
        assert term.meaning == f"{meaning}\n«{none}»" and term.assumption is None
        assert relationship_taken(asked, none, term.meaning) is None
    assert relationship_taken(asked, receiver, "whatever it was read as") == RECEIVER


def test_a_reply_to_any_other_question_is_read_as_it_was():
    proposals = Clarification(
        kind="term", term="score", question="How many points is each?", reads_as="mapping",
        options=[Option(label="gold = 3, silver = 1"), Option(label="gold = 2, silver = 1")],
    )  # fmt: skip
    plain = Clarification(term="score", question="What is it?", options=[Option(label="Points")])
    model = Reads(*({"meaning": "Points.", "agreed": "gold = 3, silver = 1"} for _ in range(2)))
    taken_up = heard(proposals, "the first one", model)
    payload, agreed = model.last
    assert payload["offered"] == ["gold = 3, silver = 1", "gold = 2, silver = 1"]
    assert "enum" not in agreed
    assert taken_up.assumption.agreed == "gold = 3, silver = 1"
    assert relationship_taken(proposals, "the first one", taken_up.meaning) is None
    heard(plain, "points", model)
    payload, agreed = model.last
    assert "offered" not in payload and "enum" not in agreed


def test_a_number_said_with_a_relationship_defines_no_word():
    """Read for its definition's structure too, as any reply with a number is: none is held."""
    asked = answered(of_gold()).clarification
    _receiver, sender = offered(asked)
    structure = {
        "table": PARCELS,
        "condition": {"table": PARCELS, "column": "kilos", "op": ">", "value": "5"},
    }
    model = Reads(
        {"meaning": "Those over 5 kilos.", "agreed": sender} | structure,
        {"meaning": "Those over 5 kilos.", "agreed": ""} | structure,
    )
    said = "Number 2, only those over 5 kilos"
    assert heard(asked, said, model).held is None
    assert heard(asked, "Neither. Those over 5 kilos", model).held is not None
