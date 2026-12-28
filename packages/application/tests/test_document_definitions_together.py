"""A document's definitions held to one another as they are registered (application/knowledge/
document_definitions.register), and its rules: a value of a list is read on the list's column
(core/documents/listed_values.py), a definition built on another no column holds is not the
figure it was read to (core/knowledge/figures_named.py), a rule the document names defines that
name, and one that says what codes mean names them. Synthetic tables and wording; what the
model reads is given."""

from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import (
    Comparer,
    _taken,
    computed,
    definitions_of,
    pending,
    register,
)
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.analysis.interpret import Filter
from core.analysis.json_text import JsonField
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
    StatementShape,
)
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)

NOW = datetime(2026, 12, 24, tzinfo=UTC)
GUESTS = "stay.guests"
RHYTHM = ["Weekly", "Monthly", "Rarely"]


def column(name, label="", type_="string", **more):
    return ColumnKnowledge(name=name, type=type_, label=label, **more)


KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=NOW,
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id=GUESTS,
            database="stay",
            name="guests",
            label="Guests",
            description="Guests and their stays, visits, points and scores",
            source_id="s",
            key_columns=["guest_id"],
            columns=[
                column("guest_id"),
                column("visits", "Visit rhythm", values=RHYTHM),
                column("logins", "Login rhythm", values=[*RHYTHM, "Daily"]),
                column("nights", "Nights", "bigint"),
                column("points", "Points", "double"),
                column("country", "Country"),
                column(
                    "extras",
                    "Extras",
                    json_fields=[JsonField(path=["view"], kind="text", seen=2, values=["7", "8"])],
                ),
            ],
        )
    ],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def of(name, value, op="="):
    return {"table": GUESTS, "column": name, "op": op, "value": value}


def left(words, what, column=""):
    return {"words": words, "what": what, "of": column}


def counted(*conditions, **more):
    return {
        "mapped": True,
        "table": GUESTS,
        "aggregation": "count",
        "conditions": list(conditions),
        **more,
    }


def labels(name, **meant):
    codes = [{"table": GUESTS, "column": name, "value": v, "label": m} for v, m in meant.items()]
    return {"mapped": True, "code_labels": codes}


def unread(*parts):
    return {"mapped": False, "unmapped": [p["words"] for p in parts], "left_out": list(parts)}


def said(kind, term, text, segment=1, items=(), formula="", at=0):
    """A statement, its words beginning at the character `at` of its passage."""
    return (kind, term, text, segment, list(items), formula, at)


def registered(readings, *statements, known=KNOWN):
    """The definitions of a document stating `statements`, by word, each read as `readings`
    has it: by its word, a rule by its words as it is asked; one a function of the knowledge
    it is read on, as that finds it."""
    asked = []

    def structure(snapshot, _tables, word, meaning):
        asked.append((word, meaning))
        found = readings.get(word or meaning)
        found = found(snapshot) if callable(found) else found
        return StructuredDefinition.model_validate(found) if found is not None else None

    document = Document(
        id="guide",
        project_id="p",
        name="Guide.pdf",
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256="guide" * 8,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="guide",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind=kind,
                term=term,
                text=text,
                formula=formula,
                shape=StatementShape(negated=False, items=items, complement_of=""),
                evidence=Evidence(segment=segment, quote=text, start=at, end=at + len(text)),
            )
            for i, (kind, term, text, segment, items, formula, at) in enumerate(statements)
        ],
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    register(registry, document, analysis, known, Comparer(structure=structure))
    return {d.word: d for d in pending(registry.records, "p")}, asked


# What a list of the document names is read on the list's column.
LISTED = said("definition", "Visit rhythm", "Weekly, Monthly or Rarely.", items=RHYTHM)
LIST = labels("visits", Weekly="Weekly", Monthly="Monthly", Rarely="Rarely")


def test_a_value_of_a_list_is_read_on_the_column_the_list_is_of():
    found, _ = registered(
        {
            "Visit rhythm": LIST,
            "Weekly": counted(of("logins", "Weekly"), left_out=[left("comes often", "usual")]),
            "Monthly": counted(of("visits", "Monthly")),
            "Rarely": unread(left("less than once a year", "condition")),
        },
        LISTED,
        said("definition", "Weekly", "A weekly guest comes often."),
        said("definition", "Monthly", "A monthly guest comes each month."),
        said("definition", "Rarely", "Comes less than once a year."),
    )
    for word in RHYTHM:
        [condition] = found[word].structure["conditions"]
        assert (condition["column"], condition["value"]) == ("visits", word), word
        assert found[word].usable and found[word].partial is None
    # What else was said of the rows stays beside them.
    assert found["Weekly"].structure["left_out"][0]["words"] == "comes often"
    assert found["Rarely"].structure["left_out"][0] == left("less than once a year", "usual")


def test_a_value_read_to_its_code_that_still_lacks_a_condition_is_its_words():
    """Its own reading had the list's code and said more is needed: the list says nothing of
    that, and the figure would count what the document leaves out."""
    weekly = said("definition", "Weekly", "Comes each week; those of the staff do not count.")
    rest = left("those of the staff do not count", "condition")
    for own in (
        of("visits", "Weekly"),
        of("visits", ["Weekly", "Monthly"], "in"),
        of("visits", "Monthly"),
    ):
        part = counted(own, mapped=False, unmapped=[rest["words"]], left_out=[rest])
        found, _ = registered({"Visit rhythm": LIST, "Weekly": part}, LISTED, weekly)
        assert not found["Weekly"].usable and found["Weekly"].partial["left_out"] == [rest]
    # What else it says of them is no condition of the figure.
    usual = left("comes with a friend", "usual")
    part = counted(of("visits", "Weekly"), mapped=False, unmapped=["?"], left_out=[usual])
    found, _ = registered({"Visit rhythm": LIST, "Weekly": part}, LISTED, weekly)
    assert found["Weekly"].usable
    # Read to another column's code, what it lacked is what the list says.
    part = counted(of("logins", "Weekly"), mapped=False, unmapped=["?"], left_out=[rest])
    found, _ = registered({"Visit rhythm": LIST, "Weekly": part}, LISTED, weekly)
    assert found["Weekly"].structure["conditions"] == [of("visits", "Weekly")]


def test_a_value_with_a_limit_of_its_own_or_out_of_the_lists_passage_is_read_as_it_was():
    limit = counted(of("nights", "7", ">="))
    logins = counted(of("logins", "Weekly"))
    weekly = said("definition", "Weekly", "Seven nights or more.")
    found, _ = registered({"Visit rhythm": LIST, "Weekly": limit}, LISTED, weekly)
    assert found["Weekly"].structure["conditions"][0]["column"] == "nights"
    elsewhere = said("definition", "Weekly", "Signs in each week.", segment=2)
    found, _ = registered({"Visit rhythm": LIST, "Weekly": logins}, LISTED, elsewhere)
    assert found["Weekly"].structure["conditions"][0]["column"] == "logins"
    # Said before the list, or by a list of another thing.
    found, _ = registered({"Visit rhythm": LIST, "Weekly": logins}, weekly, LISTED)
    assert found["Weekly"].structure["conditions"][0]["column"] == "logins"
    figures = said("definition", "Key figures", "Weekly and Monthly.", items=["Weekly", "Monthly"])
    found, _ = registered(
        {"Visit rhythm": LIST, "Weekly": logins, "Key figures": unread()}, LISTED, figures, weekly
    )
    assert found["Weekly"].structure["conditions"][0]["column"] == "logins"


SCORE = said(
    "metric",
    "Bond Score (BS)",
    "The bond score weighs points and nights.",
    formula="BS = 0.3 \\times points + 0.7 \\times nights",
)
LOYAL = said("definition", "Loyal guest", "A guest whose BS is over 0.7.")
READ_AS_POINTS = counted(of("points", "0.7", ">"))


def test_a_list_comes_before_a_value_where_the_text_has_it_so_however_they_are_recorded():
    """A model may record a passage's statements in another order than the text says them in."""
    logins = counted(of("logins", "Weekly"))
    again = labels("logins", Weekly="Weekly", Monthly="Monthly", Rarely="Rarely")
    visits = said("definition", "Visit rhythm", "Weekly, Monthly or Rarely.", items=RHYTHM, at=0)
    others = said("definition", "Login rhythm", "Weekly to Rarely.", items=RHYTHM, at=200)
    weekly = said("definition", "Weekly", "Comes each week.", at=90)
    readings = {"Visit rhythm": LIST, "Login rhythm": again, "Weekly": logins}
    for recorded in ((weekly, visits), (others, weekly, visits), (visits, others, weekly)):
        found, _ = registered(readings, *recorded)
        # The nearest before it in the text, and none that comes after it.
        assert found["Weekly"].structure["conditions"] == [of("visits", "Weekly")], recorded
    # Said before the list, it is no value the list introduces, wherever it was recorded.
    early = said("definition", "Weekly", "Comes each week.", at=0)
    late = said("definition", "Visit rhythm", "Weekly, Monthly or Rarely.", items=RHYTHM, at=90)
    found, _ = registered(readings, late, early)
    assert found["Weekly"].structure["conditions"] == [of("logins", "Weekly")]
    # A passage of its own is read by itself, whatever its places are.
    apart = said("definition", "Weekly", "Comes each week.", segment=2, at=300)
    found, _ = registered(readings, visits, apart)
    assert found["Weekly"].structure["conditions"] == [of("logins", "Weekly")]


def test_a_definition_built_on_another_no_column_holds_is_not_what_it_was_read_to():
    score = unread(left("weighs points and nights", "computation"))
    star = said("definition", "Star guest", "A loyal guest from abroad.")
    found, _ = registered(
        {
            "Bond Score (BS)": score,
            "Loyal guest": READ_AS_POINTS,
            "Star guest": counted(of("country", "KR", "!="), of("points", "0.7", ">")),
        },
        SCORE,
        LOYAL,
        star,
    )
    loyal = found["Loyal guest"]
    assert not loyal.usable and loyal.structure is None
    assert loyal.partial["conditions"] == [of("points", "0.7", ">")]
    assert loyal.partial["unmapped"] == ["Bond Score (BS)"]
    assert loyal.partial["left_out"] == [left("Bond Score (BS)", "condition")]
    # What is built on that in turn is not either.
    assert found["Star guest"].partial["unmapped"] == ["Loyal guest"]


@pytest.mark.parametrize(
    ("score", "loyal", "known"),
    [
        # The score is a column's.
        ({"mapped": True, "table": GUESTS, "column": "points"}, READ_AS_POINTS, KNOWN),
        # The name is said beside the definition, not in it.
        (None, READ_AS_POINTS | {"left_out": [left("whose BS is over 0.7", "remark")]}, KNOWN),
        # Nothing was read of it: whether a column holds it is not known.
        (None, READ_AS_POINTS, KNOWN),
    ],
)
def test_a_name_a_column_holds_or_that_nothing_is_known_of_keeps_what_was_read(score, loyal, known):
    plain = said("metric", "Bond Score (BS)", "The bond score weighs points and nights.")
    found, _ = registered(
        {"Bond Score (BS)": score, "Loyal guest": loyal}, plain, LOYAL, known=known
    )
    assert found["Loyal guest"].usable


def test_a_column_called_by_the_name_holds_it_unless_the_document_computes_it_of_that_column():
    called = KNOWN.model_copy(deep=True)
    called.tables[0].columns[4].label = "Bond score"
    apart = unread(left("weighs points and nights", "computation"))
    readings = {"Bond Score (BS)": apart, "Loyal guest": READ_AS_POINTS}
    plain = said("metric", "Bond Score (BS)", "The bond score weighs points and nights.")
    found, _ = registered(readings, plain, LOYAL, known=called)
    assert found["Loyal guest"].usable
    # Its formula takes the column as a part: the column is not the score.
    found, _ = registered(readings, SCORE, LOYAL, known=called)
    assert not found["Loyal guest"].usable


def test_a_count_is_not_the_share_the_documents_formula_makes():
    share = said(
        "metric",
        "Long stay share",
        "The share of guests staying over 14 nights.",
        formula="Long stay share = \\frac{long stays}{all stays}",
    )
    long = counted(of("nights", "14", ">"))
    found, _ = registered({"Long stay share": long}, share)
    held = found["Long stay share"]
    assert not held.usable and held.partial["conditions"] == [of("nights", "14", ">")]
    assert held.partial["left_out"][0]["what"] == "computation"
    # An average may be written as a sum over a count: it is the column's.
    mean = said("metric", "Mean nights", "The mean.", formula="Mean = \\frac{nights}{guests}")
    average = {"mapped": True, "table": GUESTS, "aggregation": "avg", "column": "nights"}
    assert registered({"Mean nights": average}, mean)[0]["Mean nights"].usable
    # A count written as a count is itself.
    total = said("metric", "Long stays", "How many.", formula="Long stays = stays over 14 nights")
    assert registered({"Long stays": long}, total)[0]["Long stays"].usable


@pytest.mark.parametrize(
    "formula",
    [
        "Stay revenue = price * nights * (1 - discount)",
        "Stay revenue = \\text{price} \\times \\text{nights}",
        "Stay revenue = card/cash payments of the stay",
        "Stay revenue = the total of **paid**",
    ],
)
def test_an_amount_a_column_keeps_is_the_figure_the_documents_formula_multiplies_out(formula):
    kept = KNOWN.model_copy(deep=True)
    kept.tables[0].columns.append(column("paid", "Amount paid", "double"))
    revenue = said("metric", "Stay revenue", "What a stay brings in.", formula=formula)
    total = {"mapped": True, "table": GUESTS, "aggregation": "sum", "column": "paid"}
    held, _ = registered({"Stay revenue": total}, revenue, known=kept)
    assert held["Stay revenue"].usable
    # Where a metric of its name adds the same column, it says that metric again: nothing is
    # left for a person to decide, nor to be said beside an answer.
    metric = MetricKnowledge(
        id=f"{GUESTS}.revenue",
        name="revenue",
        label="Stay revenue",
        table=GUESTS,
        aggregation="sum",
        target_column="paid",
        time_column=None,
    )
    known = kept.model_copy(update={"metrics": [metric]})
    assert registered({"Stay revenue": total}, revenue, known=known)[0] == {}
    # The nights a stay is paid by are one of what is multiplied.
    if "nights" in formula:
        nights = total | {"column": "nights"}
        held, _ = registered({"Stay revenue": nights}, revenue, known=kept)
        assert not held["Stay revenue"].usable


# Rules.
LONG = "From the 14th night on, a stay is a long one."


def test_a_rule_the_document_names_defines_the_name():
    rule = said("rule", "Long stay", LONG)
    asked_as = f"Long stay: {LONG}"
    held, asked = registered(
        {asked_as: counted(of("nights", "14", ">="), assigns="long stays")}, rule
    )
    assert asked == [("", asked_as)]
    assert held["Long stay"].usable and held["Long stay"].meaning == LONG
    # Not read whole, its words are the name's, with what was read of them.
    parted = counted(assigns="long stays") | unread(left(LONG, "condition"))
    held, _ = registered({asked_as: parted}, rule)
    assert not held["Long stay"].usable and held["Long stay"].partial["unmapped"] == [LONG]
    # A procedure puts no rows in a class: no definition, whatever it is called.
    held, _ = registered({asked_as: unread(left(LONG, "condition"))}, rule)
    assert held == {}


LEVELS = {
    "en": (
        "Cleaning priority",
        "A stay of 14 nights or more is High, one of 7 or more Medium, any other Low.",
        ["High", "Medium", "Low"],
    ),
    "ko": (
        "청소 우선순위",
        "14박 이상이면 높음, 7박 이상이면 보통, 나머지는 낮음이다.",
        ["높음", "보통", "낮음"],
    ),
    "ja": (
        "清掃の優先度",
        "14泊以上は高、7泊以上は中、それ以外は低とする。",
        ["高", "中", "低"],
    ),
}


@pytest.mark.parametrize("language", LEVELS)
def test_what_a_rule_says_its_word_is_by_a_list_is_its_definition(language):
    """The levels of one word, read as a rule in one analysis and as a definition in another: a
    rule puts its rows in one class, and of several nothing was kept, nor said to be missing."""
    word, text, items = LEVELS[language]
    for kind in ("definition", "rule"):
        held, asked = registered({}, said(kind, word, text, items=items))
        assert asked == [(word, text)] and set(held) == {word}
        of_word = held[word]
        assert (of_word.kind, of_word.meaning, of_word.items) == ("definition", text, items)
    # Of one thing listed, of no word, or of what it leaves out, it is a rule as before.
    for rule in (
        said("rule", word, text, items=items[:1]),
        said("rule", "", text, items=items),
        said("rule", word, text),
    ):
        held, asked = registered({}, rule)
        assert held == {} and [w for w, _ in asked] == [""]


def test_a_rule_that_leaves_out_what_it_lists_or_was_read_with_no_shape_defines_nothing():
    word, text, items = LEVELS["en"]
    evidence = Evidence(segment=1, quote=text, start=0, end=len(text))
    guide = Document.model_construct(id="guide", name="Guide.pdf")
    for shape in (StatementShape(negated=True, items=items), None):
        rule = DocumentStatement(
            id="s", kind="rule", term=word, text=text, evidence=evidence, shape=shape
        )
        analysis = DocumentAnalysis.model_construct(statements=[rule], entities=[], version=1)
        [found] = definitions_of(guide, analysis)
        assert (found.word, found._ruled) == ("", word)


def test_a_rules_name_is_no_word_where_it_heads_several_or_is_defined_already():
    by_one = "Over 100 nights, the manager signs."
    by_two = "Over 200 nights, the owner signs."
    held, _ = registered(
        {
            f"Approval: {by_one}": counted(of("nights", "100", ">"), assigns="Manager approval"),
            f"Approval: {by_two}": counted(of("nights", "200", ">"), assigns="Owner approval"),
        },
        said("rule", "Approval", by_one),
        said("rule", "Approval", by_two),
    )
    assert set(held) == {"Manager approval", "Owner approval"}
    # The document's own definition, read whole, is what the word means.
    defined = said("definition", "Long stay", "A stay of 14 nights or more.")
    held, _ = registered(
        {
            "Long stay": counted(of("nights", "14", ">=")),
            f"Long stay: {LONG}": counted(of("nights", "13", ">"), assigns="Long night"),
        },
        defined,
        said("rule", "Long stay", LONG),
    )
    assert held["Long stay"].structure["conditions"][0]["value"] == "14"
    assert "Long night" in held
    # One statement read as a rule and as a definition is the definition.
    held, asked = registered(
        {"Long stay": counted(of("nights", "14", ">="))},
        said("rule", "Long stay", LONG),
        said("definition", "Long stay", LONG),
    )
    assert asked == [("Long stay", LONG)] and held["Long stay"].usable


@pytest.mark.parametrize(
    ("heading", "text", "assigned", "word"),
    [
        ("Long stay", "From the 14th night on, a stay is a long one.", "long stays", "Long stay"),
        ("장기 투숙", "열나흘째 밤부터는 장기 투숙으로 본다.", "장기투숙", "장기 투숙"),
        ("長期滞在", "十四泊目からは長期滞在とする。", "長期滞在", "長期滞在"),
        # Narrower than the class, by a word the rule says itself.
        (
            "Quiet room standard",
            "A quiet room meets the room standards from 14 nights.",
            "Room standards",
            "Quiet room standard",
        ),
        # What the rule is about: a charge, or all of what it takes some of.
        ("Long stay fee", "From the 14th night a stay is long and pays a fee.", "long stay", ""),
        ("Stays", "Stays of 14 nights or more are cleaned twice a week.", "long stays", ""),
        ("투숙 요금", "열나흘째 밤부터는 장기 투숙 요금을 받는다.", "장기 투숙", ""),
        ("滞在料金", "十四泊目からは長期滞在の料金とする。", "長期滞在", ""),
        # A word the heading adds and the rule does not say may turn it around.
        ("Not paid", "A stay of 14 nights with a receipt is paid.", "paid", ""),
    ],
)
def test_a_heading_is_the_word_of_a_rule_only_where_it_is_the_class_assigned(
    heading, text, assigned, word
):
    """2026-12-24: a policy under "Cancellations" was what every question of cancellations was
    given, and its right answer was sent back for the policy's own columns."""
    rule, asked_as = said("rule", heading, text), f"{heading}: {text}"
    whole = counted(of("nights", "14", ">="), assigns=assigned)
    held, _ = registered({asked_as: whole}, rule)
    assert set(held) == {word or assigned} and held[word or assigned].usable
    # Not read whole, a rule of any other heading is no definition: its document says it.
    parted = counted(assigns=assigned) | unread(left(text, "condition"))
    held, _ = registered({asked_as: parted}, rule)
    assert set(held) == ({word} if word else set())


def test_a_heading_the_data_has_a_metric_or_a_term_of_is_no_rules_word():
    """The project's question of its own metric was asked back, or given a policy's words."""
    text = "From the 14th night a stay is long and pays the long stay fee."
    rule, asked_as = said("rule", "Long stay fee", text), f"Long stay fee: {text}"
    fee = MetricKnowledge(
        id=f"{GUESTS}.fee",
        name="long_stay_fee",
        label="Long stay fee",
        table=GUESTS,
        aggregation="sum",
        target_column="points",
        time_column=None,
    )
    term = TermKnowledge(
        term="Long stay fee",
        meaning="What the owner charges.",
        source="person",
        added_by="alice",
        added_at=NOW,
    )
    parted = counted(assigns="Long stay fee") | unread(left(text, "condition"))
    assert set(registered({asked_as: parted}, rule)[0]) == {"Long stay fee"}
    for known in ({"metrics": [fee]}, {"terms": [term]}):
        held, _ = registered({asked_as: parted}, rule, known=KNOWN.model_copy(update=known))
        assert held == {}
    # A term people adopted of this very rule is this rule still.
    own = term.model_copy(update={"meaning": f"채택, 문서 'Guide.pdf'의 정의: {text}"})
    kept = KNOWN.model_copy(update={"terms": [own]})
    assert _taken(kept, [ruled("Long stay fee", text)], []) == set()
    assert _taken(kept, [ruled("Long stay fee", "Another rule.")], []) == {"Long stay fee"}


def ruled(heading, text):
    """A rule as its document states it under a heading, before it is read."""
    rule = DocumentDefinition(word="", meaning=text, document_id="guide")
    rule._ruled = heading
    return rule


def test_a_word_its_document_defines_in_words_is_no_rules_name():
    """Wherever its document says it: two definitions of the word were held, of two passages,
    and a question saying it was given neither."""
    defined = said("definition", "Long stay", "A stay the desk has agreed to extend.")
    words = unread(left("the desk has agreed to extend", "condition"))
    rule = said("rule", "Long stays", LONG, segment=7)
    asked_as = f"Long stays: {LONG}"
    parted = counted(assigns="long stay") | unread(left(LONG, "condition"))
    held, _ = registered({"Long stay": words, asked_as: parted}, defined, rule)
    assert set(held) == {"Long stay"} and held["Long stay"].meaning == defined[2]
    # Read whole, it is what it assigns.
    whole = counted(of("nights", "14", ">="), assigns="Extended stay")
    held, _ = registered({"Long stay": words, asked_as: whole}, defined, rule)
    assert set(held) == {"Long stay", "Extended stay"} and held["Extended stay"].usable


def test_a_class_several_rules_put_guests_in_is_no_one_rules_where_one_says_more():
    """A page says in two sentences which stays are long: one read whole was all of it."""
    by_season = "In winter a stay is long from 14 nights."
    by_points = "A stay of over 100 points is a long stay too."
    readings = {
        by_season: counted(assigns="Long stay") | unread(left("In winter", "condition")),
        by_points: counted(of("points", "100", ">"), assigns="long stay"),
    }
    rules = [said("rule", "", by_season), said("rule", "", by_points)]
    for stated in (rules, rules[::-1]):
        held, _ = registered(readings, *stated)
        assert set(held) == {"long stay"} and held["long stay"].meaning == by_points
        assert not held["long stay"].usable and held["long stay"].read_as_words
        # What it was read to is its reviewer's to see.
        assert held["long stay"].partial["conditions"][0]["column"] == "points"
    # Each read whole, or alone, it is what it says.
    assert registered(readings, rules[1])[0]["long stay"].usable
    whole = readings | {by_season: counted(of("nights", "14", ">="), assigns="Long stay")}
    assert all(d.usable for d in registered(whole, *rules)[0].values())
    # A rule of the page that puts none in the class says nothing of it.
    readings[by_season] = unread(left(by_season, "condition"))
    assert registered(readings, *rules)[0]["long stay"].usable


@pytest.mark.parametrize(
    ("text", "assigned"),
    [
        ("Stays under 2 nights or over 30 need the owner's approval.", "owner's approval"),
        ("2박 미만이거나 30박 초과인 투숙은 점주 승인을 받는다.", "점주 승인"),
        ("2泊未満または30泊超の滞在はオーナー承認とする。", "オーナー承認"),
    ],
)
def test_a_rule_one_of_whose_conditions_is_enough_defines_the_class_by_its_calculation(
    text, assigned
):
    """2026-12-25: "outside 10 to 30 is a failure" was read as two limits, either enough, and
    kept nowhere: no structure holds it, and a rule's calculation was never read."""
    limits = (of("nights", "2", "<"), of("nights", "30", ">"))
    either = {"joined": "any", "mapped": False, "unmapped": ["either is enough"]}
    read = counted(*limits, assigns=assigned) | either
    held, _ = registered({text: read}, said("rule", "", text))
    assert set(held) == {assigned} and held[assigned].meaning == text
    # Not used as it stands: its two limits are never both held.
    assert held[assigned].structure is None and not held[assigned].usable
    assert computed(held[assigned])
    # Under a heading that is what the rule is about, it is still the class it puts them in.
    headed = f"Rates: {text}"
    assert set(registered({headed: read}, said("rule", "Rates", text))[0]) == {assigned}
    # What it leaves out besides may be what tells its rows apart: no definition, as before.
    parted = read | {
        "unmapped": ["either is enough", "in winter"],
        "left_out": [left("in winter", "condition")],
    }
    assert registered({text: parted}, said("rule", "", text))[0] == {}


def test_a_rule_saying_what_codes_mean_names_them():
    sea = "Rooms of view 7 face the sea."
    reading = labels("extras.view", **{"7": "faces the sea"})
    held, _ = registered({sea: reading}, said("rule", "", sea))
    [(word, codes)] = held.items()
    assert word == "Extras: view: 7" and codes.usable
    assert codes.structure["code_labels"][0]["label"] == "faces the sea"
    assert codes.structure["table"] is None and codes.structure["conditions"] == []
    # What the rule is called is its subject, no name of the codes.
    held, _ = registered({f"Sea side: {sea}": reading}, said("rule", "Sea side", sea))
    assert set(held) == {"Extras: view: 7"}
    # One that only counts the codes' weights says no meaning of them.
    weights = "View 7 counts 2 points, view 8 one."
    weighed = labels("extras.view", **{"7": "7", "8": "8"})
    assert registered({weights: weighed}, said("rule", "", weights))[0] == {}
    # What the rooms of a view must be is no meaning of the view, where a reader says so.
    must = "Rooms of view 7 must be cleaned twice a day."
    asked_of = labels("extras.view", **{"7": "must be cleaned twice a day"})
    doubted = asked_of | {"mapped": False, "unmapped": ["cleaned twice a day"]}
    assert registered({must: doubted}, said("rule", "", must))[0] == {}


def test_a_class_held_against_a_metric_of_its_name_is_pending_where_it_is_not_whole():
    guests = MetricKnowledge(
        id=f"{GUESTS}.loyal",
        name="loyal",
        label="Loyal guest",
        table=GUESTS,
        aggregation="count",
        target_column=None,
        filters=[Filter(column="points", op=">", value="0.7")],
        time_column=None,
    )
    known = KNOWN.model_copy(update={"metrics": [guests]})
    score = unread(left("weighs points and nights", "computation"))
    readings = {"Bond Score (BS)": score, "Loyal guest": READ_AS_POINTS}
    alone, _ = registered({"Loyal guest": READ_AS_POINTS}, LOYAL, known=known)
    assert "Loyal guest" not in alone or alone["Loyal guest"].equivalent == [guests.id]
    held, _ = registered(readings, SCORE, LOYAL, known=known)
    assert held["Loyal guest"].pending == [guests.id] and not held["Loyal guest"].equivalent


STATES = ["N", "P", "C"]
CODED = KNOWN.model_copy(
    update={
        "tables": [
            KNOWN.tables[0].model_copy(
                update={
                    "columns": [
                        *KNOWN.tables[0].columns,
                        column("state", "Guest state", values=STATES),
                    ]
                }
            )
        ]
    }
)
NAMES = said("definition", "Guest state", "N new, P paused, C closed.", items=STATES)
NAMED = labels("state", N="New", P="Paused", C="Closed")
PAUSED = said("definition", "Paused guest", "A guest who asked us to stop writing.")
UNSAID = counted(mapped=False, left_out=[left("asked us to stop writing", "condition")])


def by_the_names(then, shown):
    """A reading that finds no column until the codes of `state` are named, then `then`."""

    def read(snapshot):
        [guests] = snapshot.tables
        named = next(c for c in guests.columns if c.name == "state").value_labels
        shown.append({code: label.meaning for code, label in named.items()})
        return then if named else UNSAID

    return read


def test_a_condition_of_no_column_is_read_again_by_the_names_the_document_gives_the_codes():
    """A column of N, P and C says nothing of what each is: the document's own list does."""
    shown = []
    whole = counted(of("state", "P"), left_out=[left("asked us to stop writing", "usual")])
    readings = {"Guest state": NAMED, "Paused guest": by_the_names(whole, shown)}
    found, asked = registered(readings, NAMES, PAUSED, known=CODED)
    assert shown == [{}, {"N": "New", "P": "Paused", "C": "Closed"}]
    paused = found["Paused guest"]
    assert paused.usable and paused.partial is None
    assert [(c["column"], c["value"]) for c in paused.structure["conditions"]] == [("state", "P")]
    # The list itself is read once.
    assert [w for w, _ in asked].count("Guest state") == 1


@pytest.mark.parametrize(
    "then",
    [
        counted(left_out=[left("asked us to stop writing", "remark")]),
        counted(of("country", "P")),
        counted(of("state", "X")),
        counted(of("state", "P"), mapped=False),
    ],
)
def test_a_reading_by_the_names_that_says_no_code_of_them_leaves_the_first(then):
    shown = []
    readings = {"Guest state": NAMED, "Paused guest": by_the_names(then, shown)}
    found, _ = registered(readings, NAMES, PAUSED, known=CODED)
    assert len(shown) == 2 and not found["Paused guest"].usable
    assert found["Paused guest"].partial["left_out"] == UNSAID["left_out"]


def test_a_code_is_a_definitions_only_where_its_words_call_it_so():
    """A code read by its nearness is a guess: "writes to nobody" is not said to be Paused."""
    whole = counted(of("state", "P"))
    for word, meaning, usable in (
        ("Quiet guest", "A guest who writes to nobody.", False),
        ("Quiet guest", "A guest who is paused.", True),
        ("Paused guests", "Those who write to nobody.", True),
        ("Repaused guest", "One who writes to nobody.", False),
    ):
        readings = {"Guest state": NAMED, word: by_the_names(whole, [])}
        statements = NAMES, said("definition", word, meaning)
        found, _ = registered(readings, *statements, known=CODED)
        assert found[word].usable is usable
    # What the document calls a code at length holds the word it defines.
    longer = labels("state", N="New", P="Paused (asked us to stop)", C="Closed")
    readings = {"Guest state": longer, "Paused": by_the_names(whole, [])}
    paused = said("definition", "Paused", "Those we do not write to.")
    found, _ = registered(readings, NAMES, paused, known=CODED)
    assert found["Paused"].usable


@pytest.mark.parametrize(
    ("word", "meaning", "code", "usable"),
    [
        ("비회원 고객", "가입하지 않은 비회원이다.", "N", True),
        ("비회원 고객", "가입하지 않은 비회원이다.", "P", False),
        ("회원", "가입한 고객이다.", "P", True),
        ("회원", "가입한 고객이다.", "N", False),
        ("우수 고객", "자주 오는 회원이다.", "P", True),
        ("우수 고객", "자주 오는 회원이다.", "N", False),
    ],
)
def test_a_code_is_called_by_its_own_name_and_not_by_one_that_holds_it(word, meaning, code, usable):
    """Of a member and a non-member ("회원", "비회원") the one name is written inside the
    other: a word saying the longer is not of the shorter's code."""
    member = labels("state", N="비회원", P="회원", C="휴면")
    readings = {"Guest state": member, word: by_the_names(counted(of("state", code)), [])}
    found, _ = registered(readings, NAMES, said("definition", word, meaning), known=CODED)
    assert found[word].usable is usable


@pytest.mark.parametrize(
    "code", ["A", "3", "IN", "GD"], ids=["a_letter", "a_number", "a_word", "letters"]
)
def test_a_code_written_as_a_word_of_the_definition_is_not_called_so(code):
    """Codes C, B and A, or 3, 2 and 1: "a late payer" says no A, "3 months" no 3."""
    states = {"N": "New", "P": "Paused", code: "Closed"}
    told = CODED.tables[0].model_copy(
        update={
            "columns": [
                *CODED.tables[0].columns[:-1],
                column("state", "Guest state", values=list(states)),
            ]
        }
    )
    known = CODED.model_copy(update={"tables": [told]})
    names = said("definition", "Guest state", "What a guest is.", items=list(states))
    late = said("definition", "Late payer", "A guest who paid 3 months late, in GD or not.")
    then = by_the_names(counted(of("state", code)), [])
    readings = {"Guest state": labels("state", **states), "Late payer": then}
    found, _ = registered(readings, names, late, known=known)
    assert not found["Late payer"].usable
    # Nor by a list that calls its codes by themselves: it names none.
    itself = labels("state", **{value: value for value in states})
    found, _ = registered(readings | {"Guest state": itself}, names, late, known=known)
    assert not found["Late payer"].usable
    # By the name the document gives it, it is.
    closed = said("definition", "Late payer", "A guest whose account is closed.")
    found, _ = registered(readings, names, closed, known=known)
    assert found["Late payer"].usable


def test_a_list_read_by_the_names_puts_each_of_its_values_on_its_column():
    """Two columns call a code Paused: the one defined after a list is the list's."""
    told = CODED.tables[0].model_copy(
        update={
            "columns": [
                *CODED.tables[0].columns,
                column("mail", "Mail state", values=["X", "Y"]),
            ]
        }
    )
    known = CODED.model_copy(update={"tables": [told]})
    mail = said("definition", "Mail state", "X paused, Y sent.", items=["X", "Y"], segment=2)
    states = said(
        "definition", "States", "New, Paused or Closed.", items=["New", "Paused", "Closed"]
    )
    paused = said("definition", "Paused", "We do not write to them.")
    readings = {
        "Guest state": NAMED,
        "Mail state": labels("mail", X="Paused", Y="Sent"),
        "States": by_the_names(NAMED, []),
        "Paused": by_the_names(counted(of("mail", "X")), []),
    }
    codes = said("definition", "Guest state", "N new, P paused, C closed.", items=STATES, segment=2)
    found, _ = registered(readings, codes, mail, states, paused, known=known)
    assert found["States"].usable
    [held] = found["Paused"].structure["conditions"]
    assert (held["column"], held["value"]) == ("state", "P")


def test_what_no_name_of_a_code_could_say_is_read_once():
    """Of a table whose codes the document does not name, of a number no column holds, or whole
    as it was."""
    computed = counted(mapped=False, left_out=[left("half of the points", "computation")])
    for reading, statements in (
        (UNSAID, [PAUSED]),
        (computed, [NAMES, PAUSED]),
        (counted(of("country", "KR")), [NAMES, PAUSED]),
        ({"mapped": False, "left_out": UNSAID["left_out"]}, [NAMES, PAUSED]),
    ):
        _, asked = registered(
            {"Guest state": NAMED, "Paused guest": reading}, *statements, known=CODED
        )
        assert [w for w, _ in asked].count("Paused guest") == 1
