"""A class a document names and gives no limit, only a value it is about ("a neglected site is
usually around 2"), from its sentence to the answer: held open beside the classes with a
limit (core.query.document_calculation), asked back wherever its rows decide the answer and
told by the person's words from then on (core.query.open_classes), in the project's
languages. Synthetic tables and wording; the models are fakes."""

import json
from collections.abc import Sequence
from decimal import Decimal

import pytest
from figure_sql import held_to_words
from test_calculation_reading import PLANT, definition, rows
from test_calculation_reading import Writes as Records
from test_held_answer import NoModel, Writes
from test_held_classes import NUMBERS, SHOT, SITE, classes, compared, of
from test_held_mint import Scripted
from test_meant_definitions import Reader
from test_query_semantics import TODAY, on_duck

from core.documents.definition_rules import Rule
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    for_questions,
    formulas,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query import document_calculation as dc
from core.query import intent
from core.query.answer import answer
from core.query.assumed_words import known_words
from core.query.calculation_review import questions
from core.query.class_rows import told_by_one
from core.query.definition_choice import document_options, document_terms, with_document_held
from core.query.document_held import document_id
from core.query.held import (
    HeldDefinition,
    OpenClass,
    class_id,
    class_names,
    held_id,
    held_in,
    reference,
)
from core.query.open_classes import with_told
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.spec import Labels, QuerySpec
from core.query.terms import term_from_option, term_from_text

# The word, its document's sentence, the class with a limit, the one without and its clause,
# what its owner is asked, a question by the word and one of each class, and a person's limit.
SAID = {
    "en": (
        "Upkeep level",
        "The upkeep level of a site is read from its score: above 5 is Well kept, and a "
        "Neglected site is usually around 2.",
        "Well kept",
        ("Neglected", "a Neglected site is usually around 2", "Up to which score?"),
        "How many sites are there by upkeep level?",
        "How many sites are at the upkeep level Well kept?",
        "How many sites are at the upkeep level Neglected?",
        "3 or less",
    ),
    "ko": (
        "관리 수준",
        "지점의 관리 수준은 score로 정한다. 5를 넘으면 양호이고, 방치 지점은 보통 2 안팎이다.",
        "양호",
        ("방치", "방치 지점은 보통 2 안팎이다", "몇 점까지인가요?"),
        "관리 수준별 지점 수는?",
        "관리 수준이 양호인 지점은 몇 곳?",
        "관리 수준이 방치인 지점은 몇 곳?",
        "3 이하",
    ),
    "ja": (
        "管理水準",
        "拠点の管理水準はscoreで決まる。5を超えると良好とし、放置の拠点は普通2前後である。",
        "良好",
        ("放置", "放置の拠点は普通2前後である", "何点までですか?"),
        "管理水準別の拠点数は?",
        "管理水準が良好の拠点は何か所?",
        "管理水準が放置の拠点は何か所?",
        "3以下",
    ),
}
LANGUAGES = pytest.mark.parametrize("language", sorted(SAID))
# What the person is asked, in their language: the word, the class and the clause as written.
ASKED = {
    "en": "The document does not set a limit for '{name}' in '{word}'. It only says \"{said}\". "
    "From which value to which value should count as '{name}'?",
    "ko": "문서는 '{word}'에서 '{name}'의 기준을 정하지 않았습니다. 문서에는 \"{said}\"라고만 적혀 "
    "있습니다. 어떤 값부터 어떤 값까지를 '{name}'(으)로 볼까요?",
    "ja": "文書は「{word}」の中で「{name}」の基準を定めていません。文書には「{said}」とだけ書かれて"
    "います。どの値からどの値までを「{name}」としますか?",
}
SITES = {
    SITE: [
        (f"s{i}", score, i, "A", None)
        for i, score in enumerate((1.0, 3.0, 4.0, 5.9, 6.0, 8.5, None), 1)
    ]
}


# How an answer shows the rows of no class its definition names.
NONE = "(값 없음)"


class Reads(Records):
    """A model that writes the records given, SQL and all, one after another."""

    def __init__(self, *records: dict):
        self.records, self.asked = list(records), []


def limit(name: str, condition: str | None, **more) -> dict:
    return {"name": name, "condition": condition, **more}


def typical(name: str, clause: str, asks: str = "") -> dict:
    return {"name": name, "typical": clause, "asks": asks}


def record(*each: dict, **more) -> dict:
    return {"kind": "classes", "classes": list(each), **more}


def read_as(said: str | DocumentDefinition, wrote: dict):
    """What code makes of one reading of the words on the checks of a plant."""
    d = definition("Wear", said) if isinstance(said, str) else said
    return held_to_words(PLANT, d, [], wrote)


def held(said: str, wrote: dict) -> HeldDefinition:
    found = read_as(said, wrote)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def asked_of(said: str, wrote: dict) -> list[tuple[str, str, str]]:
    """What its owner is asked of a reading nothing is held of."""
    found = read_as(said, wrote)
    assert isinstance(found, ReadCalculation) and (found.held, found.why) == (None, "open"), found
    return [(lack.name, lack.why, lack.asks) for lack in found.lacks]


# ---- read ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "worn", "clause"),
    [
        (
            "Heat below 30 is light wear, and a check of heavy wear has around 90.",
            "heavy wear",
            "a check of heavy wear has around 90",
        ),
        (
            "heat 30 미만은 light wear, 마모가 심한 점검은 90 정도이다.",
            "마모가 심한 점검",
            "마모가 심한 점검은 90 정도",
        ),
        (
            "heat が30未満は light wear、摩耗の激しい点検は90前後である。",
            "摩耗の激しい点検",
            "摩耗の激しい点検は90前後",
        ),
    ],
)
def test_a_class_given_a_value_it_is_about_is_held_open_beside_those_with_a_limit(
    words, worn, clause
):
    """2026-12-25: "around 90" is no limit. Written as one, every check past 90, or none but
    those of 90 exactly, was called heavy wear; and with no limit for it nothing was held of
    the class that has one (2026-12-26: 7 of 403 definitions)."""
    light = limit("light wear", "checks.heat < 30")
    about = typical(worn, clause, "From what heat?")
    for more in ({}, {"condition": None}, {"condition": "checks.heat >= 90"}):
        for each in ([light, about | more], [about | more, light]):
            found = read_as(words, record(*each))
            assert isinstance(found, ReadCalculation) and (found.why, found.lacks) == ("", [])
            kept = HeldDefinition.model_validate(found.held)
            assert kept.whole and kept.labels == Labels.model_validate(
                {"branches": [{"label": "light wear", "when": rows("heat", "<", "30")}]}
            )
            assert kept.open_classes == [OpenClass(name=worn, says=clause, asks="From what heat?")]
            # What the document says of it, beside the definition wherever that is shown, and
            # once where its reader sets the clause aside as well.
            assert found.left_out == [clause]
            aside = record(*each, left_out=[{"quote": clause, "why": "example"}])
            assert read_as(words, aside).left_out == [clause]


BESIDE = "Heat below 30 is light wear, and a check of heavy wear has around 90."
HEAVY = typical("heavy wear", "a check of heavy wear has around 90", "From what heat?")
LIGHT = limit("light wear", "checks.heat < 30")
OF_HEAVY = ("heavy wear", "no_numbers_given", "From what heat?")


@pytest.mark.parametrize(
    ("words", "each"),
    [
        # No class has a limit.
        ("A check of light wear has around 20, one of heavy wear has around 90.",
         [typical("light wear", "A check of light wear has around 20"),
          typical("heavy wear", "one of heavy wear has around 90")]),
        # One is of all the other rows: some may be of the class without a limit.
        (f"{BESIDE} All the others are fair wear.",
         [LIGHT, HEAVY, limit("fair wear", None, rest="All the others are")]),
        # A row of the value is of a class with a limit too: which of the two, nobody says.
        ("Heat above 60 is worn, and a burnt check has around 90.",
         [limit("worn", "checks.heat > 60"),
          typical("burnt check", "a burnt check has around 90")]),
        ("Heat above 60 is worn, and a burnt check has around 40 and 90.",
         [limit("worn", "checks.heat > 60"),
          typical("burnt check", "a burnt check has around 40 and 90")]),
        # So of one of two that have no limit.
        ("Heat above 60 is worn, a cold check has around 5, and a burnt check around 90.",
         [limit("worn", "checks.heat > 60"),
          typical("cold check", "a cold check has around 5"),
          typical("burnt check", "a burnt check around 90")]),
        # The limits are of two numbers: which of them the value is of is not known.
        (f"{BESIDE} From 30, noise below 5 is quiet wear.",
         [LIGHT, limit("quiet wear", "checks.heat >= 30 AND checks.noise < 5"), HEAVY]),
        # The clause gives no number to hold against the limits.
        ("Heat below 30 is light wear, and a check of heavy wear smells burnt.",
         [LIGHT, typical("heavy wear", "a check of heavy wear smells burnt")]),
        # Told by more than limits.
        ("The line L1 is light wear, and a check of heavy wear has around 90.",
         [limit("light wear", "machines.line = 'L1'"), HEAVY]),
    ],
)  # fmt: skip
def test_nothing_is_held_where_the_rows_of_a_class_with_a_limit_are_in_doubt(words, each):
    told = [(c["name"], "no_numbers_given", c["asks"] or c["typical"]) for c in each
            if "typical" in c]  # fmt: skip
    assert told and asked_of(words, record(*each)) == told


def test_what_the_words_leave_open_besides_is_asked_with_the_limit():
    lack = {"name": "fair wear", "why": "no_column", "asks": "Where is it kept?"}
    found = asked_of(BESIDE, record(LIGHT, HEAVY, missing=[lack]))
    assert found == [("fair wear", "no_column", "Where is it kept?"), OF_HEAVY]
    # A rule of its document it says it does not write, and a relation the words do not tell.
    d, rule = definition("Wear", BESIDE), Rule(says="Wear is of the checks since the last repair.")
    unwritten = record(LIGHT, HEAVY, rules=[{"n": 1, "use": "unwritten"}])
    found = held_to_words(PLANT, d, [], unwritten, [rule])
    assert [(x.name, x.asks) for x in found.lacks] == [
        (rule.says, ""),
        (HEAVY["name"], HEAVY["asks"]),
    ]
    moved = "Rated below 30 is light wear, and a move of heavy wear has around 90."
    about = typical("heavy wear", "a move of heavy wear has around 90", "From what heat?")
    either = record(limit("light wear", "machines.rated < 30 AND moves.metres > 0"), about)
    found = read_as(moved, either)
    assert isinstance(found, ReadCalculation) and found.why == "open", found
    assert [x.why for x in found.lacks] == ["which_join", "no_numbers_given"]
    # A calculation the catalog does not write, and more classes than a question groups by:
    # those without a limit are counted among them, whatever is held of them.
    each = [limit(f"step {i}", f"checks.heat = {i}") for i in range(16)]
    said = ", ".join(f"heat {i} is step {i}" for i in range(16))
    assert held(f"{said}.", record(*each)).labels is not None
    many = f"{said}, and a check of heavy wear has around 90."
    [more, limit_] = asked_of(many, record(*each, HEAVY))
    assert (more[1], limit_) == ("operation", OF_HEAVY)


@pytest.mark.parametrize("above, about", [("95", "80"), ("0.95", "80")])
def test_a_share_is_held_as_the_column_holds_it_and_its_typical_value_read_so(above, about):
    words = "Heat above 95% is a full record, while one around {}% is a partial record."
    full = limit("full record", f"checks.heat > {above}")
    part = "one around {}% is a partial record"
    kept = held(words.format(about), record(full, typical("partial record", part.format(about))))
    [branch] = kept.labels.branches
    assert (branch.label, Decimal(branch.when.value)) == ("full record", Decimal(above))
    # One past the limit is of the class that has it, whichever way the column holds a share.
    inside = record(full, typical("partial record", part.format(97)))
    assert [name for name, *_ in asked_of(words.format(97), inside)] == ["partial record"]


@pytest.mark.parametrize("unit", ["dBm", " dBm", ""])
def test_a_value_below_zero_is_read_with_its_sign(unit):
    words = "A signal above -50{unit} is strong, and a weak one is around {at}{unit}."
    strong = limit("strong", "checks.heat > -50")

    def of_about(at: str):
        clause = f"a weak one is around {at}{unit}"
        return read_as(words.format(unit=unit, at=at), record(strong, typical("weak", clause)))

    assert HeldDefinition.model_validate(of_about("-80").held).open_classes[0].name == "weak"
    for at in ("-40", "80"):
        assert (of_about(at).held, of_about(at).why) == (None, "open")


@pytest.mark.parametrize(
    ("words", "names", "clause"),
    [
        ("Below 10 million is light wear, while heavy wear has around {} million.",
         ("light wear", "heavy wear"), "heavy wear has around {} million"),
        ("1천만 미만은 가벼운 마모, 심한 마모는 보통 {}백만 정도이다.",
         ("가벼운 마모", "심한 마모"), "심한 마모는 보통 {}백만 정도"),
        ("1千万未満は軽い摩耗、激しい摩耗は普通{}百万前後である。",
         ("軽い摩耗", "激しい摩耗"), "激しい摩耗は普通{}百万前後"),
    ],
)  # fmt: skip
def test_a_value_with_its_scale_is_the_number_it_comes_to(words, names, clause):
    light = limit(names[0], "checks.heat < 10000000")

    def of_about(millions: int):
        about = typical(names[1], clause.format(millions))
        return read_as(words.format(millions), record(light, about))

    assert HeldDefinition.model_validate(of_about(50).held).open_classes[0].name == names[1]
    # Five million is below ten: its digits alone, 5 and 10 million, say the same of any.
    assert (of_about(5).held, of_about(5).why) == (None, "open")


@pytest.mark.parametrize(
    ("words", "names", "clause"),
    [
        ("A check above 95% is a full record, and usually one around 80% is a partial record.",
         ("full record", "partial record"), "usually one around 80% is a partial record"),
        ("95%를 넘는 점검은 완전 기록이고, 보통 80% 안팎인 점검은 불완전 기록이다.",
         ("완전 기록", "불완전 기록"), "보통 80% 안팎인 점검은 불완전 기록이다"),
        ("95%を超える点検は完全記録、普通80%前後の点検は不完全記録とする。",
         ("完全記録", "不完全記録"), "普通80%前後の点検は不完全記録とする"),
    ],
)  # fmt: skip
def test_a_value_one_reading_takes_for_a_limit_is_none(words, names, clause):
    """ "Usually around 80%": a reading that writes a limit by it and one that does not agree
    of the class whose limit the words do write, in whichever order they are made."""
    d = definition("Record", words)
    full = limit(names[0], "checks.heat > 95")
    open_ = record(full, typical(names[1], clause, "Which?"))

    def as_limit(sign: str) -> dict:
        return record(full, limit(names[1], f"checks.heat {sign} 80"))

    for wrote in ([open_, open_], [open_, as_limit("<=")], [as_limit("<="), open_],
                  [as_limit("<"), as_limit("<="), open_], [open_, as_limit("=")]):  # fmt: skip
        model = Reads(*wrote)
        found = dc.read(model, "m", PLANT, d, [d], "the catalog")
        kept = HeldDefinition.model_validate(found.held)
        assert [b.label for b in kept.labels.branches] == [names[0]] and not model.records
        assert kept.open_classes == [OpenClass(name=names[1], says=clause, asks="Which?")]
        assert found.left_out == [clause]
    # Called all the other rows by its own name, no words make it so: its number is left unsaid.
    [fault] = held_to_words(PLANT, d, [], record(full, limit(names[1], None, rest=names[1])))
    assert fault.code == "number_unused"


def test_what_is_asked_of_a_class_may_be_of_any_rule_the_reading_was_given():
    """In its own words: which rule it had in mind is not told."""
    beside = [Rule("Wear is read at noon."), Rule("Heat is in degrees.", of="Memo.pdf")]
    use = [{"n": n, "use": "unchanged"} for n in (1, 2)]
    whole = [LIGHT, limit("heavy wear", "checks.heat >= 90")]
    for classes_, words, kept in (
        ([LIGHT, HEAVY], BESIDE, [1, 2]),
        (whole, "Heat below 30 is light wear, and 90 or more is heavy wear.", []),
    ):
        d = definition("Wear", words)
        found = held_to_words(PLANT, d, [], {**record(*classes_), "rules": use}, beside)
        assert found.held and found.carried == kept


def test_two_readings_name_the_classes_without_a_limit_alike():
    words = "Above 95 is full, a partial record is around 80, and an empty one around 10."
    d = definition("Record", words)
    full = limit("full", "checks.heat > 95")
    clauses = {"a partial record is around 80": 0, "an empty one around 10": 1}

    def read(*names: tuple[str, str]) -> ReadCalculation:
        each = [
            record(full, *(typical(called[i], clause) for clause, i in clauses.items()))
            for called in names
        ]
        # The second of them the other way round: which is written first says nothing.
        each[1]["classes"].reverse()
        return dc.read(Reads(*each), "m", PLANT, d, [d], "the catalog")

    kept = read(("a partial record", "an empty one"), ("partial", "empty one")).held
    assert [c["name"] for c in kept["open_classes"]] == ["a partial record", "an empty one"]
    # One of them gives a value as a limit: the other's reading of both stands.
    limited = record(
        full, limit("partial", "checks.heat >= 80"), typical("empty", "an empty one around 10")
    )
    less = record(full, *(typical(clause.split()[1], clause) for clause in clauses))
    for wrote in ([limited, less], [less, limited]):
        model = Reads(*wrote)
        kept = dc.read(model, "m", PLANT, d, [d], "the catalog").held
        assert [c["name"] for c in kept["open_classes"]] == ["partial", "empty"]
        assert not model.records
    named = ("a partial record", "an empty one"), ("around 80", "an empty one"), ("partial", "10")
    found = read(*named)
    assert (found.held, found.why) == (None, "open")
    assert [lack.name for lack in found.lacks] == ["a partial record", "an empty one"]


@pytest.mark.parametrize(
    ("words", "whole", "part"),
    [
        ("Above 95 is complete, and incomplete is usually around 80.", "complete", "incomplete"),
        ("95를 넘으면 완전, 불완전은 보통 80 안팎이다.", "완전", "불완전"),
        ("95を超えると完全、不完全は普通80前後である。", "完全", "不完全"),
    ],
)
def test_a_class_whose_name_holds_anothers_is_not_that_one(words, whole, part):
    """ "Incomplete" holds "complete": which of the two a reading calls so is told by the very
    names, or two readings that name them the other way round would be one."""
    d = definition("Record", words)
    clause = words[words.index(part) :].rstrip(".。")
    above, below = "checks.heat > 95", "checks.heat <= 80"

    def read(*wrote: dict) -> ReadCalculation:
        return dc.read(Reads(*wrote), "m", PLANT, d, [d], "the catalog")

    right = record(limit(whole, above), typical(part, clause))
    turned = record(limit(part, above), typical(whole, clause))
    for third in (right, turned):
        found = HeldDefinition.model_validate(read(right, turned, third).held)
        assert [b.label for b in found.labels.branches] == [third["classes"][0]["name"]]
    # Where the other gives the one without a limit its value as one, it is that one's alone.
    for wrote in ([right, record(limit(whole, above), limit(part, below))],
                  [record(limit(part, below), limit(whole, above)), right]):  # fmt: skip
        found = HeldDefinition.model_validate(read(*wrote).held)
        assert [b.label for b in found.labels.branches] == [whole]
        assert [c.name for c in found.open_classes] == [part]
    # Of both with a limit too.
    each = record(limit(whole, above), limit(part, below))
    swapped = record(limit(part, above), limit(whole, below))
    neither = record(limit(whole, "checks.heat = 95"), limit(part, below))
    assert read(each, swapped, neither).why == "readings_apart"


def test_a_class_one_reading_does_not_name_is_not_one_it_leaves_open():
    """One reading finds "complete" and "incomplete", the other "incomplete" alone: the first
    class is lost to it, not without a limit, and which of them reads the words is a third's."""
    words = "Above 95 is complete, 85 to 95 is sound, and incomplete is usually around 70."
    d = definition("Record", words)
    sound = limit("sound", "checks.heat between 85 and 95")
    open_ = typical("incomplete", "incomplete is usually around 70")
    each = record(limit("complete", "checks.heat > 95"), sound, open_)
    less = record(sound, open_, left_out=[{"quote": "Above 95 is complete", "why": "example"}])
    for wrote in ([each, less, each], [less, each, each]):
        found = dc.read(Reads(*wrote), "m", PLANT, d, [d], "the catalog")
        kept = HeldDefinition.model_validate(found.held)
        assert [b.label for b in kept.labels.branches] == ["complete", "sound"]


def test_all_the_others_are_a_limit_two_of_three_readings_find():
    """The words that make a class every other row are quoted: one reading that sees only the
    value beside them does not take them back."""
    words = "Above 95 is full; all the others, usually around 80, are partial."
    d, clause = definition("Record", words), "all the others, usually around 80, are partial"
    full = limit("full", "checks.heat > 95")
    rest = record(full, limit("partial", None, rest="all the others"), left_out=[
        {"quote": "usually around 80", "why": "example"}])  # fmt: skip
    less = record(full, typical("partial", clause))

    def read(*wrote: dict) -> HeldDefinition:
        found = dc.read(Reads(*wrote), "m", PLANT, d, [d], "the catalog")
        return HeldDefinition.model_validate(found.held)

    assert read(rest, less, rest).labels.otherwise == "partial"
    assert read(less, rest, rest).labels.otherwise == "partial"
    assert [c.name for c in read(less, rest, less).open_classes] == ["partial"]


def test_its_owner_is_asked_the_limit_when_no_two_readings_hold_one_thing():
    d = definition("Wear", BESIDE)

    def read(*wrote: dict) -> ReadCalculation:
        return dc.read(Reads(*wrote), "m", PLANT, d, [d], "the catalog")

    # The limits of the others apart, and a number of nobody's told of twice in both.
    apart = [record(limit("light wear", f"checks.heat {sign} 30"), HEAVY) for sign in
             ("<", "<=", "=")]  # fmt: skip
    invented = record(limit("light wear", "checks.heat < 40"), HEAVY)
    for wrote in (apart, [invented] * 4, [apart[0], invented, invented, apart[1]]):
        found = read(*wrote)
        assert (found.held, found.why, found.detail) == (None, "open", [])
        assert [(x.name, x.why, x.asks) for x in found.lacks] == [OF_HEAVY]
        assert found.written_with == {}
    # Of classes with a limit each, what was wrong is said as before.
    other = record(LIGHT, limit("heavy wear", "checks.heat > 80"))
    assert read(*[other] * 4).why == "number_invented"
    assert read(*[{"kind": "classes", "classes": "none"}] * 4).why == "form"


def test_a_value_beside_a_calculation_of_another_kind_opens_no_class():
    """What a figure is about is no class of it, whatever the model writes beside it."""
    wrote = {"kind": "figure", "figure": "checks.heat + 0.5 * checks.noise", "classes": [HEAVY]}
    said = "Strain is heat plus half (0.5) the noise."
    kept = held(said, wrote)
    assert kept.kind == "figure" and kept.open_classes == []
    # Nor is one of nothing: a clause left blank leaves the class every other row, told by none.
    blank = record(LIGHT, {**HEAVY, "typical": " "})
    assert {f.code for f in read_as(BESIDE, blank)} == {"rest", "number_unused"}


def test_a_class_without_a_limit_is_held_to_the_words_as_any():
    def faults(*each: dict, said: str = BESIDE) -> list[str]:
        found = read_as(said, record(*each))
        assert isinstance(found, list), found
        return [f.said for f in found]

    [told, unused] = faults(LIGHT, typical("heavy wear", "heavy wear is 90"))
    assert told == "typical quotes what the words do not say: 'heavy wear is 90'"
    assert "90" in unused
    [told] = faults(LIGHT, typical("burnt", HEAVY["typical"]))
    assert "'burnt'" in told
    [told] = faults(LIGHT, HEAVY, said=f"{BESIDE} It is checked every 7 days.")
    assert "7" in told and "90" not in told


# ---- held ------------------------------------------------------------------------------


OPEN = OpenClass(name="Low", says="a low site is around 7", asks="Down to what?")
HIGH = classes("Risk level", ("High", of("score", "<", "3")), id_="doc:risk0000")


def with_open(d: HeldDefinition = HIGH, *each: OpenClass) -> HeldDefinition:
    return HeldDefinition.model_validate(
        {**d.model_dump(mode="json"), "open_classes": [c.model_dump() for c in each or (OPEN,)]}
    )


def test_only_classes_that_name_no_rest_of_the_rows_leave_one_open():
    assert with_open().open_classes == [OPEN]
    rest = classes("Risk level", ("High", of("score", "<", "3")), rest="Middle")
    figure = HeldDefinition(
        id="doc:n0000000", term="n", kind="condition", table=SITE,
        condition=of("score", "<", "3"), words="n", whole=True,
    )  # fmt: skip
    for d in (rest, figure):
        with pytest.raises(ValueError, match="a held definition is the kind it holds"):
            with_open(d)
    # What is kept of one without any, and how it is told from another, is as it was.
    assert "open_classes" not in HIGH.model_dump(mode="json")
    assert with_open().digest() == HIGH.digest()


def test_a_class_without_a_limit_is_named_and_given_an_id_as_any():
    d = with_open()
    every = {d.id: d, class_id(d.id, "High"): d}
    assert class_names(every) == {"High", "Low"}
    assert reference(d, every)["classes"] == [
        {"class": name, "definition": class_id(d.id, name)} for name in ("High", "Low")
    ]
    assert "classes" not in reference(d)


def person(word: str, condition: dict | None, source: str = "conversation:c1", **more):
    """A person's word, held as the condition they gave it."""
    kept = {
        "id": held_id("conversation:c1", word), "term": word, "kind": "condition", "table": SITE,
        "condition": condition, "words": f"{word}!", "whole": True, **more,
    }  # fmt: skip
    return TermKnowledge(
        term=word, meaning=f"{word}!", source=source, added_by="u", added_at=TODAY,
        held=kept if condition is not None else None,
    )  # fmt: skip


def test_a_class_is_told_by_the_condition_a_person_gave_its_name():
    limit_ = of("score", ">=", "6")
    told = with_told(with_open(), [person(" LOW ", limit_)])
    # By the class's name as the document writes it, after those the document gives a limit.
    assert [b.label for b in told.labels.branches] == ["High", "Low"]
    assert told.open_classes == [] and [d.words for d in told._told] == [" LOW !"]
    assert told.digest() != HIGH.digest()
    # Nothing else is one: words alone, a part of them, another table's rows, another name,
    # what the project's knowledge calls by it, or another definition of a document's.
    documents = {
        "id": document_id("guide", "Low"), "term": "Low", "kind": "condition", "table": SITE,
        "condition": limit_, "words": "Low!", "whole": True,
    }  # fmt: skip
    for term in (
        person("Low", None),
        person("Low", limit_, whole=False),
        person("Low", {**limit_, "table": "care.visit", "column": "minutes"}, table="care.visit"),
        person("Lower", limit_),
        # Decided by the rows of another table: no condition of one row, as a class is.
        person("Low", limit_, rows_in=[{"table": "care.visit", "filters": []}]),
        person("Low", {"any_of": [limit_, {"thing_rows": {"table": "care.visit"}}]}),
        person("Low", limit_, source="glossary"),
        person("Low", None, source="document:guide").model_copy(update={"held": documents}),
    ):
        assert with_told(with_open(), [term]) == with_open()
    # Of two, the one told; a definition that leaves none open is as it was.
    both = with_open(HIGH, OPEN, OpenClass(name="Mid", says="a mid site is around 4"))
    assert [c.name for c in with_told(both, [person("Low", limit_)]).open_classes] == ["Mid"]
    assert with_told(HIGH, [person("High", limit_)]) is HIGH


def test_the_limits_of_classes_told_by_one_number_say_whether_a_number_is_of_one():
    def of_one(*each: dict):
        return told_by_one(
            Labels.model_validate({"branches": [{"label": f"c{i}", "when": w} for i, w in
                                                enumerate(each)]}),
            NUMBERS,
        )  # fmt: skip

    middle = {"all_of": [of("score", ">=", "5"), of("score", "<", "7")]}
    bands = of_one(of("score", "<", "3"), middle)
    assert bands is not None
    values = (2, "2.99", 3, 4, 5, "6.9", 7, 90)
    assert [x for x in values if bands(Decimal(x))] == [2, "2.99", 5, "6.9"]
    shares = of_one(compared(">", 0.5))
    assert shares is not None
    assert [x for x in ("0.4", "0.5", "0.6") if shares(Decimal(x))] == ["0.6"]
    for each in (
        (of("score", "<", "3"), of("late", ">", "3")),  # two numbers
        (of("grade", "=", "A"),),  # a code
        (of("score", "<", "3"), of("grade", "=", "A")),
        ({"any_of": [of("score", "<", "3"), of("score", ">", "9")]},),  # no one range
        ({"all_of": [of("score", "<", "3"), of("grade", "=", "A")]},),
    ):
        assert of_one(*each) is None, each


# ---- asked -----------------------------------------------------------------------------


def defined(language: str) -> DocumentDefinition:
    """The document's definition as its analysis stores it, its sentence read by a model."""
    word, sentence, kept, (name, clause, asks), *_ = SAID[language]
    d = formulas(
        SHOT,
        DocumentDefinition(
            word=word,
            meaning=sentence,
            document_id="guide",
            document_name="guide",
            quotes=[sentence],
        ),
    )
    wrote = record(limit(kept, "site.score > 5"), typical(name, clause, asks))
    d.calculation = dc.read(Reads(wrote, wrote), "m", SHOT, d, [d], "the catalog")
    assert d.calculation.held is not None, d.calculation
    return DocumentDefinition.model_validate_json(d.model_dump_json())


def given(
    d: DocumentDefinition,
    question: str,
    *terms: TermKnowledge,
    more: Sequence[DocumentDefinition] = (),
) -> KnowledgeSnapshot:
    """The knowledge a question is answered on: the document's word (and `more`'s) where it
    says it, with what the code computes for it, and the words of this conversation."""
    shot = SHOT.model_copy()
    shot._document_definitions = for_questions(shot, [d, *more])
    found = [*document_terms(shot, question), *terms]
    kept = apply_changes(shot, [TermAdd(term=t) for t in found])
    kept._document_definitions = shot._document_definitions
    return with_document_held(kept, question)


def answered(
    view: KnowledgeSnapshot, question: str, *specs: dict, later=(), told=(), before: str = ""
):
    """`before`: the question the person asked before this one, in the same conversation."""
    engine = Writes(list(specs))
    result = answer(
        question,
        view,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(view, SITES),
        today=TODAY,
        answered=[{"term": t.term, "meaning": t.meaning} for t in told],
        history=[{"question": before, "summary": ""}] if before else None,
        later=later,
        check=False,
    )
    return result, engine


def spec(*filters: dict, **extra) -> dict:
    count = {"aggregation": "count", "table": SITE, "label": "n"}
    found = {"answerable": True, "measures": [count], "filters": list(filters), **extra}
    return QuerySpec.model_validate(found).model_dump()


def by(id_: str) -> dict:
    return {"table": SITE, "label": "level", "definition": id_}


def shown(result) -> list[tuple]:
    """The rows of an answer, its count, last, as a number."""
    return [(*row[:-1], int(row[-1])) for row in result.rows]


@LANGUAGES
def test_a_question_of_a_class_with_a_limit_is_answered_by_it(language):
    word, _, kept, (name, clause, _), _, of_kept, *_ = SAID[language]
    d = defined(language)
    view, whole = given(d, of_kept), document_id("guide", word)
    assert set(held_in(view)) == {whole, class_id(whole, kept)}
    # The writer is shown both, each by its id, and the clause among the document's words.
    [told] = [t for t in intent.catalog(view)["terms"] if t["term"] == word]
    assert told["classes"] == [{"class": n, "definition": class_id(whole, n)} for n in (kept, name)]
    assert clause in told["meaning"] and {kept.casefold(), name.casefold()} <= known_words(view)
    result, engine = answered(view, of_kept, spec({"definition": class_id(whole, kept)}))
    assert (result.status, len(engine.asked)) == ("answered", 1), result.message
    assert shown(result) == [(3,)]
    assert [n.code for n in result.notes] == ["figure.document_definition_used"]


def deciding(whole: str, kept: str, name: str) -> dict[str, dict]:
    """The specs the class without a limit decides, by what they are of."""
    of_kept, of_open = ({"definition": class_id(whole, n)} for n in (kept, name))
    counted = {"aggregation": "count", "table": SITE, "label": "n"}
    asks = {"kind": "term", "term": name, "question": "?", "options": [], "reads_as": "stored"}
    label = {"table": SITE, "label": "level"}
    limited = {"label": kept, "when": of("score", ">", "5")}
    return {
        "every class": spec(dimensions=[by(whole)]),
        "every class, in order": spec(
            dimensions=[by(whole)], dimension_order={"dimension": 0, "descending": True}
        ),
        "its rows": spec(of_open),
        "its rows or another's": spec({"any_of": [of_open, of_kept]}),
        "the rows of no other": spec({"none_of": [of_kept]}),
        "the rows of no other, within": spec({"none_of": [{"all_of": [of_kept]}]}),
        "a figure of its rows": spec(measures=[{**counted, "filters": [of_open]}]),
        "its value as a limit": spec(of("score", "<=", "2")),
        "a limit of the writer's": spec(
            of("score", "<", "4.5"), restricting=[{"words": name, "by": [f"{SITE}.score"]}]
        ),
        "a guess of the writer's": spec(
            of("score", "<", "4.5"), assumed_terms=[{"term": name, "meaning": "low score"}]
        ),
        "a label of the writer's": spec(
            dimensions=[{**label, "labels": {"branches": [
                {"label": name, "when": of("score", "<", "4.5")}, limited]}}]
        ),
        "a label of the rest": spec(
            dimensions=[{**label, "labels": {"branches": [limited], "otherwise": name}}]
        ),
        "a question of the writer's": {"answerable": False, "clarify": asks},
        "a question of the writer's, in more words": {
            "answerable": False, "clarify": {**asks, "term": f"{name} (score)"}
        },
    }  # fmt: skip


@LANGUAGES
@pytest.mark.parametrize("way", sorted(deciding("doc:x", "a", "b")))
def test_what_the_class_without_a_limit_decides_is_asked_back(language, way):
    """A row of neither class is never shown nameless, nor counted out of the other: its
    limit would change the answer, so it is asked, by the document's words and once."""
    word, _, kept, (name, clause, _), by_level, _, of_open, _ = SAID[language]
    question = by_level if way.startswith("every") else of_open
    view = given(defined(language), question)
    wrote = deciding(document_id("guide", word), kept, name)[way]
    result, engine = answered(view, question, wrote)
    assert (result.status, len(engine.asked)) == ("needs_clarification", 1), result.message
    asking = result.clarification
    assert asking.question == ASKED[language].format(word=word, name=name, said=clause)
    assert result.message == asking.question and result.rows == [] and not result.sql
    assert (asking.kind, asking.term, asking.reads_as) == ("term", name, "condition")
    # A person's own words answer it: nothing is offered to pick, not the document again.
    assert (asking.options, asking.also, asking.documents) == ([], [], ["guide"])


@LANGUAGES
def test_a_question_back_of_another_word_is_the_writers_own(language):
    """Of the class with a limit, or of a word the document does not say. One of the document's
    word is of what it leaves open, but where the question is of the class with a limit."""
    word, _, kept, (name, *_), by_level, of_kept, *_ = SAID[language]
    d = defined(language)

    def asked(question: str, term: str):
        asks = {"kind": "term", "term": term, "question": f"{term}??", "options": []}
        return answered(given(d, question), question, {"answerable": False, "clarify": asks})[0]

    for term in (kept, "score"):
        result = asked(by_level, term)
        assert result.status == "needs_clarification"
        assert result.clarification.question == f"{term}??"
    for term in (word, name, f"{kept} {name}"):
        assert asked(by_level, term).clarification.term == name
    assert asked(of_kept, word).clarification is None
    # Asked with another word, a limit is asked by itself: told, it is held as a condition.
    also = {
        "kind": "term",
        "term": "busy",
        "question": "?",
        "options": [],
        "also": [{"term": name}],
    }
    result, _ = answered(given(d, by_level), by_level, {"answerable": False, "clarify": also})
    assert (result.clarification.term, result.clarification.also) == (name, [])


def test_a_value_with_its_scale_is_no_limit_of_the_writers_either():
    """ "Around 2 million" written as 2000000 is that value; one the question writes so is not."""
    sentence = (
        "The traffic level of a site is read from its score: above 5 million is Busy, and a "
        "Quiet site is around 2 million."
    )
    d = formulas(
        SHOT,
        DocumentDefinition(
            word="Traffic level", meaning=sentence, document_id="guide", quotes=[sentence]
        ),
    )
    wrote = record(
        limit("Busy", "site.score > 5000000"),
        typical("Quiet", "a Quiet site is around 2 million"),
    )
    d.calculation = dc.read(Reads(wrote, wrote), "m", SHOT, d, [d], "the catalog")
    below = spec(of("score", "<", "2000000"))
    question = "How many sites are Quiet by traffic level?"
    result, _ = answered(given(d, question), question, below)
    assert result.clarification.term == "Quiet"
    question = "By traffic level, how many sites score below 2 million?"
    result, _ = answered(given(d, question), question, below)
    assert result.status == "answered", result.message


def test_a_class_called_by_another_name_of_a_term_is_told_by_it():
    """What the project's knowledge says of the class, by its name or another of its own, is
    given to the path that writes its own query: not asked of the person."""
    word, _, _, (name, *_), by_level, *_ = SAID["en"]
    every = spec(dimensions=[by(document_id("guide", word))])
    for term, more in ((name.upper(), []), ("Run down", [f" {name.lower()} "])):
        known = person(term, None, source="glossary").model_copy(update={"synonyms": more})
        result, _ = answered(given(defined("en"), by_level, known), by_level, every)
        assert result.clarification is None and result.refusal.code == "plan.unplanned"
    other = person("Run down", None, source="glossary")
    result, _ = answered(given(defined("en"), by_level, other), by_level, every)
    assert result.clarification.term == name


def test_a_limit_the_question_writes_itself_is_its_own():
    _, _, _, (name, *_), *_ = SAID["en"]
    question = "Of the upkeep level, how many sites are Neglected, at a score of 4 or less?"
    view = given(defined("en"), question)
    label = {"table": SITE, "label": "level"}
    mine = {"label": name, "when": of("score", "<=", "4")}
    for wrote, found in (
        (spec(of("score", "<=", "4"), restricting=[{"words": name, "by": ["score"]}]), [(3,)]),
        (spec(of("score", "<=", "4"), assumed_terms=[{"term": name, "meaning": "low"}]), [(3,)]),
        (
            spec(dimensions=[{**label, "labels": {"branches": [mine], "otherwise": "other"}}]),
            [(name, 3), ("other", 4)],
        ),
    ):
        result, _ = answered(view, question, wrote)
        assert result.status == "answered", result.message
        assert shown(result) == found


# A question of a class with a limit beside a number of its own (the clause's), and one after
# it; a question of a number alone, and one that gives the class without a limit its own,
# from below and from above; a word told in reply, and a question of it.
BEFORE = {
    "en": (
        "How many sites are at the upkeep level Well kept, and how many score 2 or more?",
        "The same upkeep level, by grade?",
        "How many sites score 4 or less?",
        "Taking a Neglected site as one that scores 4 or less, how many are there?",
        "By upkeep level, taking a Neglected site as a score of 2 or more, how many are there?",
        ("open", "a score of 2 or more"),
        "How many sites are open, and how many are at the upkeep level Well kept?",
    ),
    "ko": (
        "관리 수준이 양호인 지점과 점수 2 이상인 지점은 각각 몇 곳?",
        "같은 관리 수준을 등급별로 보여줘",
        "점수 4 이하인 지점은 몇 곳?",
        "방치 지점을 점수 4 이하로 보면 몇 곳?",
        "방치 지점을 점수 2 이상으로 보면 관리 수준별로 몇 곳?",
        ("운영 중", "점수 2 이상"),
        "운영 중인 지점과 관리 수준이 양호인 지점은 각각 몇 곳?",
    ),
    "ja": (
        "管理水準が良好の拠点と、点数が2以上の拠点はそれぞれ何か所?",
        "同じ管理水準を等級別に見せて",
        "点数が4以下の拠点は何か所?",
        "放置の拠点を点数4以下とすると何か所?",
        "放置の拠点を点数2以上とすると、管理水準別に何か所?",
        ("運営中", "点数2以上"),
        "運営中の拠点と、管理水準が良好の拠点はそれぞれ何か所?",
    ),
}


@LANGUAGES
def test_a_number_the_person_wrote_before_or_in_reply_is_no_guess_of_the_writers(language):
    """The follow-up keeps what the question before it asked: its "2 or more" is the person's
    still, though the document says a site of the class without a limit is around 2."""
    word, _, kept, *_ = SAID[language]
    asked, after, *_, (busy, meaning), of_busy = BEFORE[language]
    d, whole = defined(language), document_id("guide", word)
    counted = {"aggregation": "count", "table": SITE}
    of_kept = {**counted, "label": kept, "filters": [{"definition": class_id(whole, kept)}]}
    from_two = {**counted, "label": "2", "filters": [of("score", ">=", "2")]}
    wrote = spec(measures=[of_kept, from_two])
    by_grade = spec(
        measures=[of_kept, from_two],
        dimensions=[{"table": SITE, "column": "grade", "label": "grade"}],
    )
    assert shown(answered(given(d, asked), asked, wrote)[0]) == [("3", 5)]
    result, engine = answered(given(d, after), after, by_grade, before=asked)
    assert (result.status, len(engine.asked)) == ("answered", 1), result.message
    assert shown(result) == [("A", "3", 5)]
    # Nobody wrote it: the writer's own, of the value the document says such a site has.
    assert answered(given(d, after), after, by_grade)[0].status == "needs_clarification"
    told = person(busy, None).model_copy(update={"meaning": meaning})
    view = given(d, of_busy, told)
    result, engine = answered(view, of_busy, wrote, told=[told])
    assert (result.status, len(engine.asked)) == ("answered", 1), result.message
    assert shown(result) == [("3", 5)]


@LANGUAGES
def test_a_number_written_before_limits_the_class_it_was_written_of_alone(language):
    _, _, kept, (name, *_), _, _, of_open, _ = SAID[language]
    _, _, alone, of_it, own, *_ = BEFORE[language]
    view = given(defined(language), of_open)
    limit_ = of("score", "<=", "4")
    for wrote in (
        spec(limit_, restricting=[{"words": name, "by": [f"{SITE}.score"]}]),
        spec(limit_, assumed_terms=[{"term": name, "meaning": "low"}]),
    ):
        result, _ = answered(view, of_open, wrote, before=alone)
        assert result.clarification is not None and result.clarification.term == name
        result, _ = answered(view, of_open, wrote, before=of_it)
        assert result.status == "answered", result.message
        assert shown(result) == [(3,)]
    # The end the document gives another class is no guess beside a limit of the person's.
    up_to = {"all_of": [of("score", ">=", "2"), of("score", "<=", "5")]}
    every = {"branches": [
        {"label": name, "when": up_to}, {"label": kept, "when": of("score", ">", "5")}
    ]}  # fmt: skip
    by_level = spec(dimensions=[{"table": SITE, "label": "level", "labels": every}])
    result, _ = answered(given(defined(language), own), own, by_level)
    assert result.status == "answered", result.message
    assert shown(result) == [(name, 2), (kept, 3), (NONE, 2)]
    result, _ = answered(view, of_open, by_level)
    assert result.clarification is not None and result.clarification.term == name


def test_a_limit_is_the_persons_where_every_number_of_it_is():
    """Beside a number of theirs, one nobody wrote is the writer's still; and the end of a class
    the document limits is no limit of theirs for the rows a word keeps: the question's own
    number may be of something else."""
    _, _, kept, (name, *_), *_ = SAID["en"]
    own = BEFORE["en"][4]
    up_to = {"all_of": [of("score", ">=", "2"), of("score", "<=", "4.5")]}
    every = {"branches": [
        {"label": name, "when": up_to}, {"label": kept, "when": of("score", ">", "5")}
    ]}  # fmt: skip
    by_level = spec(dimensions=[{"table": SITE, "label": "level", "labels": every}])
    question = "Of the sites at the upkeep level Neglected, how many score 3 or less?"
    not_kept = spec(
        of("score", "<=", "5"),
        of("score", "<=", "3"),
        restricting=[{"words": name, "by": [f"{SITE}.score"]}],
    )
    for asked, wrote in ((own, by_level), (question, not_kept)):
        result, _ = answered(given(defined("en"), asked), asked, wrote)
        assert result.clarification is not None and result.clarification.term == name


REPLY = {"meaning": "score of 3 or less", "table": SITE, "condition": of("score", "<=", "3")}


def told_by(asking, reply: str, view: KnowledgeSnapshot, draft: dict) -> TermKnowledge:
    """The person's reply to the question back, read into a term of this conversation."""
    return term_from_text(
        asking, reply, view, Scripted(draft), "m", source="conversation:c1", added_by="u"
    )


@LANGUAGES
def test_the_limit_a_person_gives_answers_the_question_and_every_later_one(language):
    word, _, kept, (name, *_), by_level, of_kept, of_open, reply = SAID[language]
    d, whole = defined(language), document_id("guide", word)
    every = deciding(whole, kept, name)
    result, _ = answered(given(d, by_level), by_level, every["every class"])
    term = told_by(result.clarification, reply, given(d, by_level), REPLY)
    assert term.term == name and term.held["whole"]
    # Asked again, the rows are divided by both; one of 4 and one of no score are of neither.
    view = given(d, by_level, term)
    [said] = [t for t in intent.catalog(view)["terms"] if t["term"] == word]
    assert [c["class"] for c in said["classes"]] == [kept, name]
    result, engine = answered(view, by_level, every["every class"], told=[term])
    assert (result.status, len(engine.asked)) == ("answered", 1), result.message
    assert shown(result) == [(kept, 3), (name, 2), (NONE, 2)]
    # Whose each limit is: the person's own words of this one, and the document's classes; and
    # that the rows of neither are shown apart.
    applied, *shown_by, used = result.notes
    assert (applied.code, applied.params) == ("held.applied", {"term": name, "words": reply})
    assert [n.code for n in shown_by] == ["groups.labels", "group.no_value"]
    assert (used.code, used.params["word"]) == ("figure.document_definition_used", word)
    for way, question, found in (
        ("its rows", of_open, 2),
        ("its rows or another's", of_open, 5),
        ("the rows of no other", of_open, 4),
        ("a figure of its rows", of_open, 2),
    ):
        result, engine = answered(given(d, question, term), question, every[way])
        assert (result.status, len(engine.asked)) == ("answered", 1), result.message
        assert shown(result) == [(found,)], way
        if way == "its rows":
            assert applied in result.notes
    # Of the other class alone, the limit is the document's: nothing is said of theirs.
    one = spec({"definition": class_id(whole, kept)})
    result, _ = answered(given(d, of_kept, term), of_kept, one)
    assert shown(result) == [(3,)]
    assert [n.code for n in result.notes] == ["figure.document_definition_used"]


@LANGUAGES
def test_one_told_in_words_alone_is_not_asked_again_and_left_to_a_later_path(language):
    word, _, kept, (name, *_), by_level, _, of_open, _ = SAID[language]
    d, whole = defined(language), document_id("guide", word)
    every = deciding(whole, kept, name)
    result, _ = answered(given(d, by_level), by_level, every["every class"])
    asking = result.clarification
    term = told_by(asking, "?", given(d, by_level), {"meaning": "as the manager says"})
    assert term.held is None
    for way, question in (("every class", by_level), ("its rows", of_open)):
        seen: list[KnowledgeSnapshot] = []

        def direct(asked: str, view: KnowledgeSnapshot, periods, into=seen) -> PathAnswer:
            into.append(view)
            return PathAnswer(status="answered", sql="SELECT 1", columns=["v0"], rows=[["7"]])

        result, engine = answered(
            given(d, question, term), question, every[way], later=[LaterPath("direct", direct)]
        )
        assert (result.status, result.engine, len(engine.asked)) == ("answered", "direct", 1)
        assert [f.code for f in result.fallthrough] == ["plan.unplanned"] and len(seen) == 1
        # The path that writes its own query reads what the person said of it.
        assert any(t.term == name and "as the manager says" in t.meaning for t in seen[0].terms)
    # What needs no limit of it is answered as before.
    one = spec({"definition": class_id(whole, kept)})
    assert answered(given(d, of_open, term), of_open, one)[0].status == "answered"


def test_no_other_definition_is_offered_for_the_limit():
    """What is asked is what this document leaves open: another definition whose words are like
    the class's name is no answer to it."""
    sentence = ("The upkeep level of a site is read from its score: above 5 is Well kept, and a "
                "Badly kept site is usually around 2.")  # fmt: skip
    d = formulas(
        SHOT,
        DocumentDefinition(
            word="Upkeep level", meaning=sentence, document_id="guide", quotes=[sentence]
        ),
    )
    wrote = record(
        limit("Well kept", "site.score > 5"),
        typical("Badly kept", "a Badly kept site is usually around 2"),
    )
    d.calculation = dc.read(Reads(wrote, wrote), "m", SHOT, d, [d], "the catalog")
    rooms = DocumentDefinition(
        word="Badly kept rooms",
        meaning="Badly kept rooms are those of a site with a late count above 4.",
        document_id="rooms",
        usable=True,
        structure=StructuredDefinition(
            mapped=True, table=SITE, aggregation="count", conditions=[of("late", ">", "4")]
        ).model_dump(mode="json"),
    )
    question = "How many sites by upkeep level?"
    view = given(d, question, more=[rooms])
    assert [o.documents for o in document_options(view, "Badly kept")] == [["rooms"]]
    whole = document_id("guide", "Upkeep level")
    result, _ = answered(view, question, spec(dimensions=[by(whole)]))
    assert result.clarification.term == "Badly kept"
    assert (result.clarification.options, result.clarification.documents) == ([], ["guide"])


def test_of_two_classes_without_a_limit_each_is_asked_in_turn():
    sentence = ("The upkeep level of a site is read from its score: above 8 is Well kept, a Fair "
                "site is usually around 6, and a Neglected one around 2.")  # fmt: skip
    d = formulas(
        SHOT,
        DocumentDefinition(
            word="Upkeep level", meaning=sentence, document_id="guide", quotes=[sentence]
        ),
    )
    wrote = record(
        limit("Well kept", "site.score > 8"),
        typical("Fair", "a Fair site is usually around 6"),
        typical("Neglected", "a Neglected one around 2"),
    )
    d.calculation = dc.read(Reads(wrote, wrote), "m", SHOT, d, [d], "the catalog")
    question, whole = "How many sites by upkeep level?", document_id("guide", "Upkeep level")
    drafts = {"Fair": of("score", ">=", "4"), "Neglected": of("score", "<", "4")}
    terms: list[TermKnowledge] = []
    for name, condition in drafts.items():
        view = given(d, question, *terms)
        result, _ = answered(view, question, spec(dimensions=[by(whole)]))
        assert result.clarification.term == name
        both = {"kind": "term", "term": "Fair or Neglected", "question": "?", "options": []}
        asked, _ = answered(view, question, {"answerable": False, "clarify": both})
        assert asked.clarification.term == name
        # The one not asked of yet is asked by its own question alone.
        other = next(n for n in drafts if n != name)
        alone, _ = answered(view, question, spec({"definition": class_id(whole, other)}))
        assert terms or alone.clarification.term == other
        draft = {"meaning": "m", "table": SITE, "condition": condition}
        terms.append(told_by(result.clarification, "4", view, draft))
    view = given(d, question, *terms)
    result, _ = answered(view, question, spec(dimensions=[by(whole)]))
    # "From 4 up" is said beside the document's "above 8": those are Well kept still, whatever
    # is told of another class, and no Fair site is one of them.
    assert dict(shown(result)) == {"Well kept": 1, "Fair": 3, "Neglected": 2, NONE: 1}
    for name, found in (("Well kept", 1), ("Fair", 3), ("Neglected", 2)):
        one = spec({"definition": class_id(whole, name)})
        result, _ = answered(view, question, one)
        assert shown(result) == [(found,)], name
        said = [n.params["term"] for n in result.notes if n.code == "held.applied"]
        assert said == ([name] if name in drafts else [])


@LANGUAGES
def test_a_class_without_a_limit_named_without_its_word_is_asked_its_limit_in_the_end(language):
    """A question that names the class alone is given no definition: asked back, its document's
    is offered whole, and once picked its limit is asked, never taken for told by the word."""
    word, _, _, (name, *_), *_ = SAID[language]
    d, question = defined(language), f"{name}?"
    view = given(d, question)
    assert held_in(view) == {}
    asks = {"kind": "term", "term": name, "question": "?", "reads_as": "condition", "options": []}
    model = Reader({"answerable": False, "clarify": asks}, meant="D0")
    result = answer(
        question, view, client=model, model_id="m", run_sql=on_duck(view, SITES), today=TODAY
    )
    [offer] = result.clarification.options
    assert word in offer.label
    term = term_from_option(result.clarification, offer, source="conversation:c1", added_by="u")
    view = given(d, question, term)
    [id_] = [i for i, x in held_in(view).items() if x.kind == "classes"]
    wrote = spec({"definition": class_id(id_, name)})
    result, _ = answered(view, question, wrote)
    assert result.status == "needs_clarification" and result.clarification.term == name
    # The definition picked is not offered once more: its limit is asked in words.
    assert (result.clarification.options, result.clarification.documents) == ([], ["guide"])
    told = told_by(result.clarification, "3", view, REPLY)
    view = given(d, question, told)
    [mine] = [i for i, x in held_in(view).items() if x.term == name]
    result, _ = answered(view, question, spec({"definition": mine}))
    assert shown(result) == [(2,)]


# ---- its owner ---------------------------------------------------------------------------


@LANGUAGES
def test_its_owner_is_asked_the_limit_the_document_does_not_give(language):
    _, _, _, (_, clause, asks), *_ = SAID[language]
    d = defined(language)
    assert questions(SHOT, d) == [{"kind": "missing", "ask": asks}]
    # Of no question of the reader's own, the clause itself is shown.
    d.calculation.held["open_classes"][0]["asks"] = ""
    assert questions(SHOT, d) == [{"kind": "missing", "ask": clause}]
    del d.calculation.held["open_classes"]
    assert questions(SHOT, d) == []


def test_a_definition_read_before_is_stored_and_read_back_without_a_word_of_it():
    kept = json.loads(HIGH.model_dump_json())
    assert "open_classes" not in kept and HeldDefinition.model_validate(kept) == HIGH
