"""A document's definition read onto the catalog as a calculation, before any question asks
for it (core.query.document_calculation): the model writes it and code holds it to the
document's words. What the words do not say is sent back once; what they leave open is kept
as a question for its owner. Synthetic tables and definitions; the models are fakes."""

import json

import pytest
from figure_sql import answered, as_written, held_to_words
from test_query_semantics import column, join, run, snapshot, table
from test_same_rows import measured

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
)
from core.knowledge.model import TextForm
from core.query import document_calculation as dc
from core.query.definitions_read import definition_digest
from core.query.held import HeldDefinition
from core.query.intent import fitted_catalog
from core.query.tooluse import decoded

MACHINES = table(
    "plant.machines",
    [
        column("machine_id", "string", "identifier"),
        column("line", "string", "code", values=["L1", "L2"]),
        column("grade", "string", "code", values=["Low", "High"]),
        column("rated", "double", "measure"),
        column("spare", "boolean", "attribute"),
    ],
)
CHECKS = table(
    "plant.checks",
    [
        column("check_id", "string", "identifier"),
        column("machine_id", "string", "identifier"),
        column("heat", "double", "measure"),
        column("noise", "double", "measure"),
    ],
    key_columns=["check_id"],
)
MOVES = table(
    "plant.moves",
    [
        column("move_id", "string", "identifier"),
        column("left_machine", "string", "identifier"),
        column("met_machine", "string", "identifier"),
        column("metres", "double", "measure"),
    ],
)
ONE = join("plant.checks", "plant.machines", ("machine_id", "machine_id"))
LEFT = join("plant.moves", "plant.machines", ("left_machine", "machine_id"))
MET = join("plant.moves", "plant.machines", ("met_machine", "machine_id"))
PLANT = snapshot(
    [MACHINES, CHECKS, MOVES],
    [ONE, LEFT, MET.model_copy(update={"id": "plant.moves->plant.machines#met"})],
)


def definition(word: str, *quotes: str, formula: str = "", **extra) -> DocumentDefinition:
    said = "\n".join(quotes) or formula
    return DocumentDefinition(
        word=word, meaning=said, document_id="d1", quotes=list(quotes), formula=formula, **extra
    )


def col(name: str, of: str = "plant.checks") -> dict:
    return {"column": {"table": of, "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(sign: str, left: dict, right: dict) -> dict:
    return {"op": sign, "left": left, "right": right}


def past(figure: dict, sign: str, limit: float) -> dict:
    return {"compared": {"expression": figure, "op": sign, "value": limit}}


def capped(figure: dict, limit: float) -> dict:
    branch = {"when": past(figure, ">", limit), "then": num(limit)}
    return {"case": {"branches": [branch], "otherwise": figure}}


def figure(wrote: dict, of: str = "plant.checks", **extra) -> dict:
    return {"kind": "figure", "table": of, "figure": wrote, **extra}


def left_out(quote: str, why: str = "how_a_result_is_read") -> dict:
    return {"quote": quote, "why": why}


def read_as(d: DocumentDefinition, wrote: dict, *named: DocumentDefinition, view=PLANT):
    """What code makes of a reading, written as the model writes it: SQL."""
    return held_to_words(view, d, named, as_written(wrote))


def held(d: DocumentDefinition, wrote: dict, *named: DocumentDefinition) -> HeldDefinition:
    found = read_as(d, wrote, *named)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(d: DocumentDefinition, wrote: dict, *named: DocumentDefinition) -> list[str]:
    found = read_as(d, wrote, *named)
    assert isinstance(found, list), found
    return [f.code for f in found]


STRAIN = definition(
    "Strain", "Strain is heat plus half the noise (0.5), and never more than 90. Above 40 is worn."
)
READ_STRAIN = capped(op("+", col("heat"), op("*", num(0.5), col("noise"))), 90)


def test_what_the_words_compute_is_held_with_what_it_leaves_out_said():
    found = read_as(STRAIN, figure(READ_STRAIN, left_out=[left_out("Above 40 is worn.")]))
    assert isinstance(found, ReadCalculation)
    assert found.left_out == ["Above 40 is worn."] and not (found.why or found.lacks)
    kept = HeldDefinition.model_validate(found.held)
    assert (kept.kind, kept.table, kept.term, kept.whole) == (
        "figure",
        "plant.checks",
        "Strain",
        True,
    )
    rows = {
        "plant.machines": [("m1", "L1", "Low", 10.0, False)],
        "plant.checks": [("c1", "m1", 30.0, 20.0), ("c2", "m1", 80.0, 60.0)],
        "plant.moves": [],
    }
    assert run(PLANT, dc.alone(kept), rows) == [(65.0,)]  # 40 and, of 110, its limit


def test_a_number_no_words_write_and_one_the_words_write_left_unsaid_are_faults():
    both = figure(capped(op("+", col("heat"), op("*", num(0.6), col("noise"))), 90))
    assert faults(STRAIN, both) == ["number_invented", "number_unused"]
    [invented, unused] = read_as(STRAIN, both)
    assert "0.6" in invented.said and "0.5" in unused.said
    assert "Above 40 is worn." in unused.said
    # A clause that is not the document's says nothing of what was left out.
    made_up = figure(READ_STRAIN, left_out=[left_out("Above 40 is bad.")])
    assert faults(STRAIN, made_up) == ["misquoted", "number_unused"]


def test_a_number_below_zero_and_a_share_in_percent_are_the_words_own():
    cold = definition("Chill", "A check is chilled when heat < - 30.")
    rows = {"table": "plant.checks", "column": "heat", "op": "<"}
    wrote = {"kind": "condition", "table": "plant.checks"}
    assert held(cold, wrote | {"condition": rows | {"value": "-30"}}).condition.value == "-30"
    # A sign the words do not write is one no words write.
    warm = definition("Warmth", "A check is warm when heat > 30.")
    below = wrote | {"condition": rows | {"op": ">", "value": "-30"}}
    assert faults(warm, below) == ["number_invented"]
    part = definition("Load", "Load is 20% of the noise.")
    assert held(part, figure(op("*", num(0.2), col("noise")))).figure.left.number == 0.2


@pytest.mark.parametrize("sign", ["%", "\\%", "\uff05", " \uff05"])
def test_the_sign_of_a_share_is_one_in_either_width(sign):
    part = definition("負荷", f"負荷は騒音の20{sign}とする。")
    assert held(part, figure(op("*", num(0.2), col("noise")))).figure.left.number == 0.2


def test_a_power_is_the_number_it_is_and_a_root_or_an_index_is_said_by_structure():
    small = definition("Load", formula="Load = heat / 10^3")
    assert held(small, figure(op("/", col("heat"), num(1000)))).figure.right.number == 1000
    assert faults(small, figure(op("/", col("heat"), num(10)))) == [
        "formula",
        "number_invented",
        "number_unused",
    ]
    root = definition("Root", formula="Root = noise^{0.5}")
    assert held(root, figure({"sqrt": col("noise")})).figure.sqrt is not None


def put_through(name: str, of: dict, **by) -> dict:
    return {"applied": {"name": name, "of": of, **by}}


LN_NOISE = put_through("ln", col("noise"))
DECIBELS = op("*", num(10), put_through("log10", op("/", col("noise"), num(2))))


@pytest.mark.parametrize(
    ("formula", "made"),
    [
        ("\\ln(noise)", LN_NOISE),
        ("ln noise + heat", op("+", LN_NOISE, col("heat"))),
        ("10 \\log_{10}(noise / 2)", DECIBELS),
        ("log10(noise)", put_through("log10", col("noise"))),
        ("log₂(noise)", put_through("log2", col("noise"))),
        ("noise^{0.3}", put_through("power", col("noise"), by=num(0.3))),
        ("2^{noise} - 1", op("-", put_through("power", num(2), by=col("noise")), num(1))),
        ("exp(noise)", put_through("exp", col("noise"))),
        # Its exponent written below zero, which opens its brackets.
        ("exp(-0.5 * noise)", put_through("exp", op("*", num(-0.5), col("noise")))),
        ("e^{-0.5 noise}", put_through("exp", op("*", num(-0.5), col("noise")))),
        ("noise^{-0.3}", put_through("power", col("noise"), by=num(-0.3))),
        # One logarithm divided by another is the same to any base.
        ("\\log(noise) / \\log(heat)", op("/", LN_NOISE, put_through("ln", col("heat")))),
    ],
)
def test_a_function_the_words_write_is_the_calculation(formula, made):
    read = held(definition("Index", formula=f"Index = {formula}"), figure(made)).figure
    assert read is not None and read == type(read).model_validate(made)


def test_a_number_the_words_write_above_zero_is_not_said_below_it():
    root = definition("Index", formula="Index = noise^{0.3} (heat - 0.2)")
    below = put_through("power", col("noise"), by=num(-0.3))
    assert faults(root, figure(op("*", below, op("-", col("heat"), num(0.2))))) == [
        "number_invented"
    ]


def test_a_logarithm_is_to_the_base_the_words_write():
    """Written with its base, to that one and no other."""
    index = definition("Index", formula="Index = \\log_{10}(noise)")
    assert faults(index, figure(LN_NOISE)) == ["log_base"]
    assert faults(index, figure(put_through("log2", col("noise")))) == ["log_base"]
    natural = definition("Index", formula="Index = \\ln(noise)")
    assert faults(natural, figure(put_through("log10", col("noise")))) == ["log_base"]
    # Written so again it is no more theirs: only a base they leave open is anyone's to say.
    asked = frozenset({"log_base"})
    [fault] = held_to_words(PLANT, index, (), as_written(figure(LN_NOISE)), (), None, asked)
    assert fault.code == "log_base" and not fault.asks


def test_a_base_the_words_leave_open_is_asked_of_once():
    """Which it is, is no one's to choose but its owner's; other words may name it, which a
    reading told of it once has looked for (Fault.asks)."""
    index = definition("Index", formula="Index = \\log(noise)")
    wrote = as_written(figure(LN_NOISE))
    [fault] = held_to_words(PLANT, index, (), wrote)
    assert (fault.code, fault.asks) == ("log_base", frozenset({"log_base"}))
    assert "missing" in fault.said and "base e" in fault.said
    again = held_to_words(PLANT, index, (), wrote, (), None, fault.asks)
    assert isinstance(again, ReadCalculation) and again.held
    # What is asked back is kept as the owner's question.
    asks = {"name": "log", "why": "other", "asks": "Is the logarithm to base ten or natural?"}
    found = held_to_words(PLANT, index, (), {"kind": "none", "missing": [asks]})
    assert isinstance(found, ReadCalculation) and not found.held and found.lacks[0].asks


@pytest.mark.parametrize(
    ("said", "value"),
    [
        ("0.1mm", "0.1"),
        ("-50dBm", "-50"),
        ("1,200kg", "1200"),
        ("50 million", "50000000"),
        ("100+ million", "100000000"),
        ("1.2M", "1200000"),
        ("100만원", "1000000"),
        ("1억 5천만", "150000000"),
        ("10万円", "100000"),
    ],
)
def test_a_number_with_its_unit_or_its_scale_is_the_number_it_is(said, value):
    loud = definition("Loud", f"A check is loud when its noise is above {said}.")
    rows = {"table": "plant.checks", "column": "noise", "op": ">"}
    wrote = {"kind": "condition", "condition": rows | {"value": value}}
    assert held(loud, wrote).condition.value == value
    # Another size of it is one no words write, and theirs is said to be left unread.
    other = wrote | {"condition": rows | {"value": "7"}}
    assert faults(loud, other) == ["number_invented", "number_unused"]


def test_the_digits_of_a_scale_alone_are_not_its_number():
    for said, digits in (("100만", "100"), ("50 million", "50"), ("2+ million", "2"), ("3億", "3")):
        loud = definition("Loud", f"A check is loud when its noise is above {said}.")
        rows = {"table": "plant.checks", "column": "noise", "op": ">", "value": digits}
        assert faults(loud, {"kind": "condition", "condition": rows})[0] == "number_invented"


def test_a_place_in_an_order_and_the_number_of_a_columns_name_ask_for_nothing():
    third = definition("Late heat", "Late heat is the heat a 3rd party measured.", kind="metric")
    assert held(third, figure(col("heat"))).whole
    held_in = [column("phq9_score", "double", "measure"), column("kind", "string", "code")]
    known = snapshot([table("plant.scans", held_in)])
    mood = definition("Mood", "Mood is the PHQ-9 total of a scan of 20FT.", kind="metric")
    counted = {
        "aggregation": "sum",
        "table": "plant.scans",
        "column": "phq9_score",
        "label": "Mood",
        "filters": [{"table": "plant.scans", "column": "kind", "op": "=", "value": "20FT"}],
    }
    found = read_as(mood, {"kind": "measures", "measures": [counted]}, view=known)
    assert isinstance(found, ReadCalculation) and found.held, found
    # The number of a name no column read is of is asked for.
    every = {"kind": "measures", "measures": [counted | {"filters": []}]}
    assert [f.code for f in read_as(mood, every, view=known)] == ["number_unused"]


def named_motors(first: str, second: str, **more):
    """A press with the warmth of two motors: what the catalog calls each."""
    labels = {"t1": first, "t2": second}
    each = [
        column(name, "double", "measure", label=label, **more) for name, label in labels.items()
    ]
    return snapshot([table("plant.motors", [column("motor_id", "string", "identifier"), *each])])


@pytest.mark.parametrize(
    ("first", "second", "words"),
    [
        ("Motor 1 warmth", "Motor 2 warmth", "Motor 1 is hot when it is above 50."),
        ("Motor-1 warmth", "Motor-2 warmth", "The motor 1 above 50 is a hot one."),
        ("모터 1 온도", "모터 2 온도", "모터1이 50을 넘으면 뜨거운 모터다."),
        ("1번 모터 온도", "2번 모터 온도", "뜨거운 모터는 1번 모터가 50을 넘는 것이다."),
        ("モーター1の温度", "モーター2の温度", "平均のモーター1が50を超えると高温とする。"),
        ("1号機の温度", "2号機の温度", "高温は1号機が50を超えることである。"),
    ],
)
def test_the_number_in_what_the_catalog_calls_a_column_is_said_by_reading_it(first, second, words):
    hot = definition("Hot", words)

    def reads(name: str, view) -> ReadCalculation | list[dc.Fault]:
        above = {"kind": "condition", "condition": f"motors.{name} > 50"}
        return held_to_words(view, hot, [], above)

    found = reads("t1", named_motors(first, second))
    assert isinstance(found, ReadCalculation) and found.held, found
    # Another column's number is not the one the words write, nor is a longer number's part.
    for name, view in (
        ("t2", named_motors(first, second)),
        ("t1", named_motors(first.replace("1", "10"), second)),
        ("t1", named_motors(first.replace("1", "21"), second)),
    ):
        [fault] = reads(name, view)
        assert fault.code == "number_unused" and ": 1 (in" in fault.said
    # Nor is the number of another thing, whose word only ends as the catalog's does.
    told = definition("Hot", "Doctor 1 above 50 is hot.")
    above = {"kind": "condition", "condition": "motors.t1 > 50"}
    [fault] = held_to_words(named_motors("Motor 1 warmth", "Warmth"), told, [], above)
    assert fault.code == "number_unused"
    # In whichever language of the knowledge, or by another name of it.
    for more in (
        {"i18n": {"ja": TextForm(label=first, origin="generated", basis="b")}},
        {"synonyms": [first]},
    ):
        assert reads("t1", named_motors("Warmth", "Warmth", **more)).held


@pytest.mark.parametrize(
    ("words", "clause"),
    [
        ("A check is loud when its noise is above 40, whatever the heat.", "whatever the heat"),
        ("noise가 40을 넘으면 시끄러운 검사다. heat는 상관없다.", "heat는 상관없다"),
        ("noiseが40を超える検査は騒がしい。heatは問わない。", "heatは問わない"),
    ],
)
def test_a_column_the_words_name_and_set_nothing_on_is_answered_for_by_its_clause(words, clause):
    columns = [("plant.checks", "noise"), ("plant.checks", "heat")]
    loud = definition("Loud", words, named=columns, read_as_words=True)
    above = {"kind": "condition", "condition": "checks.noise > 40"}

    def reads(d: DocumentDefinition, *quotes: str) -> ReadCalculation | list[dc.Fault]:
        return held_to_words(
            PLANT, d, [], above | {"left_out": [left_out(q, "note") for q in quotes]}
        )

    [fault] = reads(loud)
    assert fault.code == "name_unread" and ": heat. " in fault.said
    found = reads(loud, clause)
    assert isinstance(found, ReadCalculation) and found.held and found.left_out == [clause]
    # A clause that names another column answers for none but that one, and one of two that
    # name it for itself alone.
    other = words.replace(clause, "").strip(" .,\u3002")
    assert [f.code for f in reads(loud, other)] == ["name_unread"]
    twice = definition("Loud", words, f"{words} (heat)", named=columns, read_as_words=True)
    assert [f.code for f in reads(twice, clause)] == ["name_unread"]
    assert reads(twice, clause, "(heat)").held
    # A class of a column, by its own word, is told by no other column alone.
    of_heat = definition("heat: Loud", words, named=columns, read_as_words=True)
    assert [f.code for f in reads(of_heat, clause)] == ["name_unread"]
    assert [f.code for f in reads(of_heat, clause, "heat: Loud")] == ["name_unread"]


def test_a_number_written_in_two_clauses_is_told_with_both():
    words = "A check is loud when its noise is above 40. It takes 3 looks to tell, 3 to be sure."
    loud = definition("Loud", words)
    above = {"kind": "condition", "condition": "checks.noise > 40"}
    [fault] = held_to_words(PLANT, loud, [], above)
    assert "It takes 3 looks" in fault.said and "tell, 3 to be sure" in fault.said
    [fault] = held_to_words(
        PLANT, loud, [], above | {"left_out": [left_out("It takes 3 looks to tell", "note")]}
    )
    assert fault.said.count("(in ") == 1 and "and in" not in fault.said


def test_the_numbers_of_a_sign_taken_off_and_of_a_mark_need_no_words():
    drift = definition("Drift", "Drift is the absolute difference of the heat and the noise.")
    apart = op("-", col("heat"), col("noise"))

    def signed(below: dict, sign: str = "<") -> dict:
        branch = {"when": past(apart, sign, 0), "then": below}
        return figure({"case": {"branches": [branch], "otherwise": apart}})

    assert held(drift, signed(op("-", num(0), apart))).figure.case is not None
    assert held(drift, signed(op("*", num(-1), apart))).figure.case is not None
    # A case that is no sign taken off writes a 0 the words do not.
    assert faults(drift, signed(op("*", num(-1), apart), ">")) == ["number_invented"]
    worn = definition("Worn", "Worn is whether the heat is above 40.")
    marks = {"branches": [{"when": past(col("heat"), ">", 40), "then": num(1)}]}
    assert held(worn, figure({"case": marks | {"otherwise": num(0)}})).figure.case is not None
    assert faults(worn, figure({"case": marks | {"otherwise": num(5)}})) == ["number_invented"]


def test_the_number_of_a_name_is_left_out_by_the_name_alone():
    said = "Panel 9 noise is the noise of a check. panel 9 noise is in dB."
    nine = definition("Panel 9 noise", said, kind="metric")
    by_name = left_out("Panel 9 noise", "part_of_a_name")
    assert held(nine, figure(col("noise"), left_out=[by_name])).figure.column.column == "noise"
    # Its own word needs no quoting.
    plain = definition("Panel 9 noise", "Panel 9 noise is the noise of a check.", kind="metric")
    assert held(plain, figure(col("noise"))).whole
    # The same number said of something else is still to be computed with, or quoted.
    said = "Panel 9 noise is the noise over the 9 loudest checks."
    top = definition("Panel 9 noise", said, kind="metric")
    assert faults(top, figure(col("noise"), left_out=[by_name])) == ["number_unused"]


def test_the_formula_code_reads_and_what_the_model_wrote_compute_one_number():
    wear = definition("Wear", formula="Wear = heat / (noise + 1)")
    right = figure(op("/", col("heat"), op("+", num(1), col("noise"))))
    assert held(wear, right).figure is not None
    # The same names and numbers, computed another way.
    assert faults(wear, figure(op("+", op("/", col("heat"), col("noise")), num(1)))) == ["formula"]
    # What it computes alike, it need not write alike: a weight of 1 is no number left out.
    even = definition("Even", formula="Even = 1 * heat + 2 * noise")
    assert held(even, figure(op("+", col("heat"), op("*", num(2), col("noise"))))).whole
    # A name of it that is another definition is that one's own formula.
    twice = definition("Twice Wear (TW)", formula="TW = 2 * Wear")
    wrote = figure(op("*", num(2), right["figure"]))
    assert held(twice, wrote, wear).figure is not None
    apart = op("+", op("/", col("heat"), col("noise")), num(1))
    assert faults(twice, figure(op("*", num(2), apart)), wear) == ["formula"]
    # Read as something else, what the other is computed of is read by nothing.
    assert faults(twice, figure(op("*", num(2), col("heat"))), wear) == ["name_unread"]


@pytest.mark.parametrize(
    ("load", "leak", "tells", "tells_none"),
    [
        (
            "Heat Load Score (HLS)",
            "Hidden Leak Score (HLS)",
            "What the heat load of a check adds.",
            "What the score of a check adds.",
        ),
        (
            "열 부하 점수(HLS)",
            "숨은 누설 점수(HLS)",
            "점검의 열 부하를 더한 값이다.",
            "점검의 점수를 더한 값이다.",
        ),
        (
            "熱負荷スコア(HLS)",
            "漏れスコア(HLS)",
            "点検の熱負荷スコアを加えた値である。",
            "点検のスコアを加えた値である。",
        ),
    ],
)
def test_of_two_definitions_with_one_short_form_the_words_tell_which_is_read(
    load: str, leak: str, tells: str, tells_none: str
):
    both = (definition(load, formula="HLS = 2 * heat"), definition(leak, formula="HLS = 3 * noise"))
    by_heat = figure(op("+", num(1), op("*", num(2), col("heat"))))
    by_noise = figure(op("+", num(1), op("*", num(3), col("noise"))))
    told = definition("Upkeep", tells, formula="Upkeep = 1 + HLS")
    assert held(told, by_heat, *both).whole
    # The other one is not what its words say, nor is this one weighed as the other is.
    assert faults(told, by_noise, *both) == ["name_unread"]
    weighed = figure(op("+", num(1), op("*", num(3), col("heat"))))
    assert faults(told, weighed, *both) == ["formula"]
    # Its words tell none of the two, or name both: which is meant is not chosen.
    untold = definition("Upkeep", tells_none, formula="Upkeep = 1 + HLS")
    assert faults(untold, by_heat, *both) == ["name_unread"]
    assert faults(untold, by_noise, *both) == ["name_unread"]
    each = definition("Upkeep", tells, f"{load} / {leak}", formula="Upkeep = 1 + HLS")
    assert faults(each, by_heat, *both) == ["name_unread"]


def test_every_name_of_the_written_formula_is_read_a_key_aside():
    per = definition("Heat share", formula="Heat share = heat / rated")
    assert faults(per, figure(col("heat"))) == ["name_unread"]
    assert "rated" in read_as(per, figure(col("heat")))[0].said
    assert held(per, figure(op("/", col("heat"), col("rated", "plant.machines")))).whole
    # The key is the group the words compute it for: the question's to say.
    most = definition("Top heat", formula="Top heat = max(heat for each machine_id)")
    top = {"aggregation": "max", "table": "plant.checks", "column": "heat", "label": "Top heat"}
    assert held(most, {"kind": "measures", "measures": [top]}).measures[0].aggregation == "max"


def test_a_table_the_formula_names_is_read():
    each = definition("Checks per machine", formula="Checks per machine = |checks| / |machines|")
    counts = [
        {"aggregation": "count", "table": f"plant.{t}", "label": t} for t in ("checks", "machines")
    ]
    rate = {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "Checks per machine"}
    assert len(held(each, {"kind": "measures", "measures": [*counts, rate]}).measures) == 3
    # The machines that had a check are not the machines.
    checked = {"aggregation": "count_distinct", "column": "machine_id", "label": "checked"}
    wrote = {"kind": "measures", "measures": [counts[0], counts[0] | checked, rate]}
    assert faults(each, wrote) == ["name_unread"]


def test_a_value_read_as_a_number_is_one_the_words_write():
    graded = definition("Grade points", "Grade points: Low = 1, High = 3.")

    def points(*values: tuple[str, float]) -> dict:
        numbers = [{"value": v, "number": n} for v, n in values]
        of = {"table": "plant.machines", "column": "grade", "numbers": numbers}
        return figure({"mapped": of}, "plant.machines")

    assert held(graded, points(("Low", 1), ("High", 3))).figure.mapped is not None
    assert faults(graded, points(("Low", 3), ("High", 1))) == ["value_swapped"]
    # Model summaries are not the original document evidence.
    summary = graded.model_copy(update={"quotes": []})
    assert held(summary, points(("Low", 3), ("High", 1))).figure.mapped is not None
    lowly = definition("Grade points", "Grade points: low grade counts 1, the top one 3.")
    assert faults(lowly, points(("Low", 1), ("High", 3))) == ["value_unsaid"]
    # What a yes or no column holds is said by its name.
    spares = definition("Spares", "The number of spare machines.")
    where = {"table": "plant.machines", "column": "spare", "op": "=", "value": "true"}
    counted = {
        "aggregation": "count",
        "table": "plant.machines",
        "filters": [where],
        "label": "Spares",
    }
    assert held(spares, {"kind": "measures", "measures": [counted]}).kind == "measures"


def test_of_several_relations_which_is_meant_is_its_owners_to_say():
    far = definition("Strain of a move", "The metres of a move over the machine's rated load.")
    wrote = figure(op("/", col("metres", "plant.moves"), col("rated", "plant.machines")))
    found = read_as(far, wrote | {"table": "plant.moves"})
    assert isinstance(found, ReadCalculation)
    assert (found.held, found.why) == (None, "open")
    assert [(x.name, x.why) for x in found.lacks] == [("moves → machines", "which_join")]


def test_a_figure_is_of_the_rows_each_of_its_columns_is_reached_from():
    # The machine's column written first, it is the checks': a machine has many, a check one.
    share = definition("Room left", formula="Room left = rated / heat")
    kept = held(share, figure(op("/", col("rated", "plant.machines"), col("heat"))))
    assert kept.table == "plant.checks"


def test_a_column_as_it_stands_is_no_figure_of_words_that_compute_none():
    """2026-12-25: of "0 to 90 degrees, above 40 is worn" a reading wrote the column alone."""
    told = [left_out("Heat runs from 0 to 90."), left_out("Above 40 is worn.")]
    words = "Heat runs from 0 to 90. Above 40 is worn."
    assert faults(definition("Heat", words), figure(col("heat"), left_out=told)) == ["column"]
    twice = op("*", num(2), col("heat"))
    said = "Heat, twice as measured (2)."
    assert held(definition("Heat", said), figure(twice)).kind == "figure"
    # Nor is all of it added up, where no words say so.
    total = {"aggregation": "sum", "table": "plant.checks", "column": "heat", "label": "Heat"}
    added = {"kind": "measures", "measures": [total], "left_out": told}
    assert faults(definition("Heat", words), added) == ["column"]
    summed = {"table": "plant.checks", "column": "heat", "aggregation": "sum"}
    assert held(definition("Heat", words, partial=summed), added).kind == "measures"
    for counted in (
        {"aggregation": "count", "table": "plant.checks", "label": "Heat"},
        total | {"aggregation": "count_distinct"},
    ):
        many = {"kind": "measures", "measures": [counted], "left_out": told}
        assert held(definition("Heat", words), many).kind == "measures"
    some = total | {"filters": [rows("noise", ">", "2")]}
    said = definition("Heat", "Heat of the loud (above 2).")
    assert held(said, {"kind": "measures", "measures": [some]}).kind == "measures"
    # An average the words name is one, whatever kind of statement it was kept as: nothing
    # they say is left out of it, but a number of its name or a clause of a rule beside it.
    mean = {"kind": "measures", "measures": [total | {"aggregation": "avg"}]}
    assert held(definition("Usual heat", "The average heat of a check."), mean).kind == "measures"
    named = mean | {"left_out": [left_out("Heat-2", "part_of_a_name")]}
    assert (
        held(definition("Usual heat", "The average Heat-2 of a check."), named).kind == "measures"
    )
    # Words that say a number is computed may say it is one column's.
    for d in (
        definition("Heat", words, kind="metric"),
        definition("Heat", words, formula="Heat = heat"),
    ):
        assert held(d, figure(col("heat"), left_out=told)).figure is not None


def rows(column: str, sign: str, value: str | list[str] | None = None, of: str = "plant.checks"):
    return {"table": of, "column": column, "op": sign, "value": value}


LINE_1 = rows("line", "=", "L1", "plant.machines")


def test_the_rows_a_word_means_are_held_by_another_definitions_figure_and_by_either_of_two():
    wear = definition("Wear", formula="Wear = heat / (noise + 1)")
    risky = definition("Risky", "A check is risky when its Wear is above 2 or its heat over 90.")
    worn = past(op("/", col("heat"), op("+", col("noise"), num(1))), ">", 2)
    either = {"any_of": [worn, rows("heat", ">", "90")]}
    kept = held(risky, {"kind": "condition", "condition": either}, wear)
    assert (kept.kind, kept.table) == ("condition", "plant.checks")
    made = {"plant.checks": [("a", "m", 9.0, 2.0), ("b", "m", 95.0, 99.0), ("c", "m", 5.0, 9.0)]}
    assert run(PLANT, dc.alone(kept), made) == [(2,)]
    # Of its rows by one part alone, the other's number is said by nothing.
    alone = {"kind": "condition", "condition": rows("heat", ">", "90")}
    assert faults(risky, alone, wear) == ["number_unused"]


@pytest.mark.parametrize(
    "words",
    [
        "A check is due when either (1) heat passes 90 or (2) noise passes 5, whichever is first.",
        "점검은 (1) 열이 90을 넘거나 (2) 소음이 5를 넘으면 필요하다.",
        "点検は\uff081\uff09熱が90を超えるか\uff082\uff09騒音が5を超えると必要である。",
        "A check is due when: 1) heat passes 90, 2) noise passes 5.",
        "A check is due when one of these holds.\n1. Heat passes 90.\n2. Noise passes 5.",
    ],
)
def test_the_marks_a_list_is_numbered_by_are_no_numbers_of_it(words):
    """Told that "(1)" and "(2)" were left unsaid, a reading quoted them as left out, and an
    answer said the definition was used without them (2026-12-25)."""
    due = definition("Due check", words)
    either = {"any_of": [rows("heat", ">", "90"), rows("noise", ">", "5")]}
    found = read_as(due, {"kind": "condition", "condition": either})
    assert isinstance(found, ReadCalculation) and found.held and found.left_out == []
    # What is listed is still to be written, each of it.
    alone = {"kind": "condition", "condition": rows("heat", ">", "90")}
    assert faults(due, alone) == ["number_unused"]
    # One item quoted with its mark, that of the other is none all the same.
    first = words[
        words.index("1") - (words[words.index("1") - 1] in "(\uff08") : words.index("90") + 2
    ]
    noise = {"kind": "condition", "condition": rows("noise", ">", "5")}
    assert held(due, noise | {"left_out": [left_out(first)]}).condition.column == "noise"


@pytest.mark.parametrize(
    "words",
    [
        # A score after what it is of, two numbers in no order, and one mark alone.
        "Wear is heat, at Low (1), High (2).",
        "Wear is heat, seen (2) at noon and (1) at night.",
        "Wear is heat, taken (1) at noon.",
    ],
)
def test_a_number_that_lists_nothing_is_still_one_of_the_words(words):
    assert faults(definition("Wear", words), figure(op("+", col("heat"), col("noise")))) == [
        "number_unused"
    ]


def test_a_text_that_has_only_to_contain_the_words_is_theirs():
    logged = definition("Storm line", "A machine of a storm line has a line that contains Storm.")
    of = "plant.machines"
    line = column("line", "string", "code", values=["Storm 1", "Storm 2", "Calm 1"])
    view = snapshot([table(of, [column("machine_id", "string", "identifier"), line])])
    wrote = {"kind": "condition", "condition": rows("line", "like", "%Storm%", of)}
    found = read_as(logged, wrote, view=view)
    assert isinstance(found, ReadCalculation) and found.held["condition"]["value"] == "%Storm%"
    said = {"kind": "condition", "condition": rows("line", "like", "%Calm%", of)}
    assert [f.code for f in read_as(logged, said, view=view)] == ["value_unsaid"]


GRADES = definition(
    "Wear grade",
    "Wear grade of a check: heat below 30 is light wear, 30 to 60 is fair wear, and all others "
    "are heavy wear.",
)
LIGHT = ("light wear", rows("heat", "<", "30"))
FAIR = ("fair wear", rows("heat", "between", ["30", "60"]))
HEAVY = ("heavy wear", None, "all others are heavy wear")


def classes(*each: tuple, **extra) -> dict:
    return {"kind": "classes", "classes": list(each), **extra}


def test_the_classes_the_words_name_are_held_each_by_its_rows():
    kept = held(GRADES, classes(LIGHT, FAIR, HEAVY))
    assert (kept.kind, kept.table) == ("classes", "plant.checks")
    assert kept.labels.otherwise == "heavy wear"
    heat = [(f"c{i}", "m", h, 1.0) for i, h in enumerate((10.0, 30.0, 60.0, 61.0, 99.0, 200.0))]
    assert sorted(run(PLANT, dc.alone(kept), {"plant.checks": heat})) == [
        ("fair wear", 2),
        ("heavy wear", 3),
        ("light wear", 1),
    ]


@pytest.mark.parametrize(
    ("words", "clause", "names"),
    [
        (
            "0-30: light wear. 30-60: fair wear (some dust). Above 60 a belt is rarely kept.",
            "30-60: fair wear (some dust)",
            ("light wear", "fair wear"),
        ),
        (
            "0~30은 가벼운 마모, 30~60은 보통 마모(먼지 조금)이다. 60을 넘는 벨트는 드물다.",
            "30~60은 보통 마모(먼지 조금)이다.",
            ("가벼운 마모", "보통 마모"),
        ),
        (
            "熱が0~30は軽い摩耗、30~60は普通の摩耗(少しの埃)である。60を超えるベルトは少ない。",
            "30~60は普通の摩耗(少しの埃)である。",
            ("軽い摩耗", "普通の摩耗"),
        ),
    ],
)
def test_a_clause_that_says_a_class_it_holds_is_not_said_to_be_left_out(words, clause, names):
    """Quoted for what it says beside the class, it told a question's reader that the class
    was not applied (2026-12-25)."""
    grade = definition("Wear grade", words)
    each = [(names[0], rows("heat", "between", ["0", "30"])), (names[1], FAIR[1])]
    last = words[words.rindex("60", 0, len(words)) - (6 if words.isascii() else 0) :]
    told = [left_out(clause), left_out(last)]
    found = read_as(grade, classes(*each, left_out=told))
    assert isinstance(found, ReadCalculation) and found.held
    assert found.left_out == [last]
    # Of another number than the class's rows, or of no number, it is what it says.
    other = definition("Wear grade", f"{words} {names[1]} 45.")
    more = [*told, left_out(f"{names[1]} 45.")]
    found = read_as(other, classes(*each, left_out=more))
    assert isinstance(found, ReadCalculation) and found.left_out == [last, f"{names[1]} 45."]


def test_a_class_is_called_what_the_words_call_it():
    assert faults(GRADES, classes(("small wear", LIGHT[1]), FAIR, HEAVY)) == ["miscalled"]
    [fault] = read_as(GRADES, classes(("small wear", LIGHT[1]), FAIR, HEAVY))
    assert "'small wear'" in fault.said and "fair" not in fault.said
    for name in ("", " ", "wear " * 50):
        [fault] = read_as(GRADES, classes(LIGHT, FAIR, (name, None)))
        assert fault.code == "sql" and "called by a few words" in fault.said


def test_the_limits_of_classes_are_the_words_own_all_of_them():
    past_it = ("fair wear", rows("heat", "between", ["30", "70"]))
    assert faults(GRADES, classes(LIGHT, past_it, HEAVY)) == ["number_invented", "number_unused"]
    assert faults(GRADES, classes(LIGHT, HEAVY)) == ["number_unused"]


def test_the_rest_of_the_rows_are_one_class_and_the_last():
    for each in ([HEAVY, LIGHT, FAIR], [LIGHT, ("fair wear", None), HEAVY], [HEAVY]):
        [fault] = read_as(GRADES, classes(*each))
        assert (fault.code == "sql" and "other rows" in fault.said) or "no row" in fault.said
    # Written as every row, it is the rest of them as well.
    record = as_written(classes(LIGHT, FAIR))
    record["classes"].append(
        {"name": "heavy wear", "condition": " TRUE ", "rest": "All  others are"}
    )
    found = held_to_words(PLANT, GRADES, [], record)
    assert isinstance(found, ReadCalculation) and found.held["labels"]["otherwise"] == "heavy wear"


@pytest.mark.parametrize(
    ("words", "last", "rest"),
    [
        ("Below 30 is light, above 30 is heavy wear.", "above 30 is heavy wear", "All the others."),
        ("30 미만은 light, 30 초과는 heavy wear이다.", "30 초과는 heavy wear", "나머지는 모두"),
        ("30未満は light、30超は heavy wear とする。", "30超は heavy wear", "それ以外はすべて"),
    ],
)
def test_a_last_class_the_words_give_a_limit_is_not_every_other_row(words, last, rest):
    """2026-12-25: of "above 1000 hours" three readings of eight wrote every row left over: a
    row of no hours was called so."""
    said = definition("Wear", words)
    light, above = ("light", rows("heat", "<", "30")), ("heavy wear", rows("heat", ">", "30"))
    assert held(said, classes(light, above)).labels.otherwise is None
    for quote in (None, "", " ", last, rest):  # none, words with its limit, words not there
        assert faults(said, classes(light, ("heavy wear", None, quote))) == ["rest"]
    [fault] = read_as(said, classes(light, ("heavy wear", None)))
    assert "'heavy wear'" in fault.said
    # The words that do make it so.
    whole = definition("Wear", f"{words} {rest}")
    assert held(whole, classes(light, ("heavy wear", None, rest))).labels.otherwise == "heavy wear"


def test_a_number_in_the_name_of_a_class_is_said_by_it():
    said = definition("Storage", "Heat of 10 stores 2 short films, 20 to 40 stores 5+ long films.")
    short = ("2 short films", rows("heat", "=", "10"))
    kept = held(said, classes(short, ("5+ long films", rows("heat", "between", ["20", "40"]))))
    assert [b.label for b in kept.labels.branches] == ["2 short films", "5+ long films"]
    # A limit of the words is no part of a name, and a number for a name says nothing.
    past_it = ("5+ long films", rows("heat", ">=", "20"))
    assert faults(said, classes(short, past_it)) == ["number_unused"]
    other = ("long films", rows("heat", "between", ["20", "40"]))
    assert faults(said, classes(short, other)) == ["number_unused"]
    graded = definition("Step", "Heat of 10 is 1, and heat of 20 is 2, checked 2 times.")
    steps = classes(("1", rows("heat", "=", "10")), ("2", rows("heat", "=", "20")))
    assert faults(graded, steps) == ["number_unused"]


def test_more_classes_than_a_question_groups_by_are_a_calculation_not_computed():
    many = definition("Step", "Steps: " + ", ".join(f"heat {i} is step {i}" for i in range(20)))
    each = [(f"step {i}", rows("heat", "=", str(i))) for i in range(20)]
    found = read_as(many, classes(*each))
    assert isinstance(found, ReadCalculation) and (found.held, found.why) == (None, "open")
    assert found.lacks[0].why == "operation"


def test_two_readings_of_classes_put_the_same_rows_in_each():
    above = ("heavy wear", rows("heat", ">", "60"))
    found = read(Writes(classes(LIGHT, FAIR, HEAVY), classes(LIGHT, FAIR, above)), GRADES)
    assert found.held is not None and found.held["labels"]["otherwise"] == "heavy wear"
    # The names the other way round are another reading, whatever rows each has.
    turned = classes(("fair wear", LIGHT[1]), ("light wear", FAIR[1]), HEAVY)
    right = classes(LIGHT, FAIR, HEAVY)
    found = read(Writes(turned, right, classes(LIGHT, FAIR, above)), GRADES)
    assert HeldDefinition.model_validate(found.held).labels.branches[0].label == "light wear"
    # As is a limit both bands hold, given to the other.
    given = classes(("light wear", rows("heat", "<=", "30")), FAIR, HEAVY)
    found = read(Writes(right, turned, given), GRADES)
    assert (found.held, found.why) == (None, "readings_apart")


def belts(*sizes: str, **more) -> tuple:
    """The plant with its belts, of the sizes given."""
    size = column("size", "string", "code", values=list(sizes)).model_copy(update=more)
    each = [column("belt_id", "string", "identifier"), size, column("bw", "double", "measure")]
    wide = "Belt width in mm (formerly 'BeltWidth')."
    each[-1] = each[-1].model_copy(update={"source_description": wide})
    return snapshot([table("plant.belts", each)])


def points(**each: float) -> dict:
    numbers = [{"value": v, "number": n} for v, n in each.items()]
    return {"mapped": {"table": "plant.belts", "column": "size", "numbers": numbers}}


def meant(**said: str) -> list[dict]:
    return [
        {"table": "plant.belts", "column": "size", "value": v, "words": w} for v, w in said.items()
    ]


@pytest.mark.parametrize(
    ("words", "sizes", "said"),
    [
        (
            "Belt points: Small is 1, medium is 2 and large is 4.",
            ("S", "M", "L", "Other"),
            {"S": "Small", "M": "medium", "L": "large"},
        ),
        (
            "벨트 점수: 소형은 1, 중형은 2, 대형은 4이다.",
            ("소", "중", "대", "기타 규격"),
            {"소": "소형", "중": "중형", "대": "대형"},
        ),
        (
            "ベルト点数: 小型は1、中型は2、大型は4とする。",
            ("小", "中", "大", "その他"),
            {"小": "小型", "中": "中型", "大": "大型"},
        ),
    ],
)
def test_the_codes_of_a_column_are_the_short_forms_of_the_words_where_every_one_of_them_is(
    words, sizes, said
):
    """2026-12-25: "1.0 for Male, Female" of a column of M, F and Other was asked back."""
    scored = definition("Belt points", words)
    each = dict(zip(said, (1, 2, 4), strict=True))
    wrote = figure(points(**each), "plant.belts", codes=meant(**said))
    found = read_as(scored, wrote, view=belts(*sizes))
    assert isinstance(found, ReadCalculation) and found.held, found
    # What was taken from the column's own codes is kept beside it.
    assert found.grounds == [f"belts.size = {v}: {w}" for v, w in said.items()]
    # Of a column with another code as short, the codes say nothing by themselves.
    found = read_as(scored, wrote, view=belts(*sizes, "X"))
    assert isinstance(found, list) or found.grounds == []


@pytest.mark.parametrize(
    ("words", "code", "said"),
    [
        # An article is no code, wherever a sentence writes it.
        ("An idle belt is a belt nobody started.", "A", False),
        ("A belt nobody started is idle.", "A", False),
        ("Idle belts are left as they are. A belt of that kind is not cleaned.", "A", False),
        ("A belt nobody started is idle, one of size A as well.", "A", True),
        ("Belts of size A are idle.", "A", True),
        ("A: idle; B: started", "A", True),
        ("크기가 A인 벨트는 쉬는 벨트이다.", "A", True),
        ("サイズがAのベルトは休止中とする。", "A", True),
        # Nor is any other small word.
        ("Belts in use have no idle day.", "IN", False),
        ("No belt in use is idle.", "NO", False),
        ("Belts marked IN are in use.", "IN", True),
        ("Belts marked in-house are left out.", "in", True),
        # A longer code is no small word, and a letter of no case is what it is.
        ("Belts on hold are idle.", "HOLD", True),
        ("Belts of kind p1 are idle.", "P1", True),
        ("소형 벨트는 쉬는 벨트이다.", "소형", True),
    ],
)
def test_a_code_as_short_as_a_small_word_is_written_in_its_own_case(words, code, said):
    view = belts("A", "IN", "in", "NO", "HOLD", "P1", "소형")
    idle = definition("Idle belt", words)
    said_so = {"kind": "condition", "condition": f"belts.size = '{code}'"}
    found = held_to_words(view, idle, (), {"says_how": words, **said_so})
    assert isinstance(found, ReadCalculation) is said, found
    if not said:
        assert [f.code for f in found] == ["value_unsaid"]
    assert dc.unsaid_values(view, [("plant.belts", "size", code)], words) == [code][said:]


def test_a_code_that_only_begins_as_a_word_does_is_no_short_form_of_it():
    size = "Belt points: Active is 1 and basic is 2."
    scored = definition("Belt points", size)
    wrote = figure(points(A=1, B=2), "plant.belts", codes=meant(A="Active", B="basic"))
    # A grade of A to D has two more, and a code alone says nothing of the others.
    for view in (belts("A", "B", "C", "D"), belts("A", "B", "Ba")):
        [fault] = read_as(scored, wrote, view=view)
        assert fault.code == "value_unsaid"
    # Nor is it where no words are quoted for it.
    [fault] = read_as(scored, figure(points(A=1, B=2), "plant.belts"), view=belts("A", "B"))
    assert fault.code == "value_unsaid"
    alone = definition("Belt points", "Belt points: Active is 1.")
    wrote = figure(points(A=1), "plant.belts", codes=meant(A="Active"))
    [fault] = read_as(alone, wrote, view=belts("A", "Blocked"))
    assert fault.code == "value_unsaid"
    # Words another code begins too, and a word none of them begins.
    both = definition("Belt points", "Belt points: Small is 1 and special is 2.")
    wrote = figure(points(S=1, SP=2), "plant.belts", codes=meant(S="Small", SP="special"))
    [fault] = read_as(both, wrote, view=belts("S", "SP"))
    assert fault.code == "value_unsaid"
    turned = definition("Belt points", "Belt points: Small is 1 and medium is 2.")
    wrote = figure(points(S=2, M=1), "plant.belts", codes=meant(S="medium", M="Small"))
    [fault] = read_as(turned, wrote, view=belts("S", "M"))
    assert fault.code == "value_unsaid"


@pytest.mark.parametrize(
    ("said", "value", "held"),
    [
        ("A wide belt is one whose size is 'Broad'.", "Broad", ("Narrow", "Plain")),
        ("넓은 벨트는 규격이 '광폭'인 벨트이다.", "광폭", ("협폭", "보통")),
        ("幅広ベルトとは規格が「広幅」のベルトである。", "広幅", ("狭幅", "普通")),
    ],
)
def test_rows_kept_by_a_value_the_column_never_holds_are_asked_of_a_person(said, value, held):
    """2026-12-25: "containing 'Detailed' or 'Critical'" of a column holding neither was held
    as written, and would have found no row for whoever asked."""
    wide = definition("Wide belt", said)

    def by(*of: tuple[str, str | list[str]]) -> dict:
        each = [rows("size", op, v, "plant.belts") for op, v in of]
        return {"kind": "condition", "condition": each[0] if len(each) == 1 else {"any_of": each}}

    for wrote in (by(("=", value)), by(("like", f"%{value}%")), by(("in", [value]))):
        [fault] = read_as(wide, wrote, view=belts(*held))
        assert fault.code == "value_unheld" and value in fault.said and held[0] in fault.said
    # One the column holds, or the source lists though no row holds it now, is the column's.
    assert read_as(wide, by(("=", value)), view=belts(*held, value)).held
    longer = belts(*held, f"{value} XL")
    assert read_as(wide, by(("like", f"%{value}%")), view=longer).held
    assert [f.code for f in read_as(wide, by(("=", value)), view=longer)] == ["value_unheld"]
    listed = belts(*held, source_description=f"{held[0]}, {held[1]}, {value}")
    assert read_as(wide, by(("=", value)), view=listed).held
    # So is a state no row is in now beside one that rows are in, and one nothing is known of.
    either = definition("Wide belt", said, f"{held[0]} / {value}")
    assert read_as(either, by(("=", value), ("=", held[0])), view=belts(*held)).held
    assert read_as(either, by(("in", [value, held[0]])), view=belts(*held)).held
    assert read_as(wide, by(("=", value)), view=belts()).held


def test_a_column_the_source_calls_by_a_name_of_the_formula_is_kept_with_that_name():
    """2026-12-25: a formula wrote the name a field had before, which its source alone says, and
    the reading asked which column holds it."""
    load = definition("Belt load", formula="Belt load = BeltWidth * 3", kind="metric")
    view = belts("S", "M")
    found = read_as(
        load, figure(op("*", col("bw", "plant.belts"), num(3)), "plant.belts"), view=view
    )
    assert isinstance(found, ReadCalculation) and found.held
    assert found.grounds == ["belts.bw: BeltWidth"]
    # A name a column has, one the source does not say, and a word of prose are nothing to keep.
    for formula in ("Belt load = bw * 3", "Belt load = Span * 3", ""):
        plain = definition("Belt load", "Belt load is the width times 3.", formula=formula)
        wrote = figure(op("*", col("bw", "plant.belts"), num(3)), "plant.belts")
        found = read_as(plain.model_copy(update={"kind": "metric"}), wrote, view=view)
        assert isinstance(found, ReadCalculation) and found.grounds == []
    # A number the source alone says is no number of the definition.
    told = figure(op("*", col("bw", "plant.belts"), num(25)), "plant.belts")
    assert "number_invented" in [f.code for f in read_as(load, told, view=view)]


def test_the_reader_is_shown_what_a_source_says_of_its_columns_and_a_question_is_not():
    view = belts("S", "M")
    shown = dc.catalog_text(view)
    assert "Belt width in mm (formerly 'BeltWidth')." in shown and "source_says" in shown
    assert "source_says" not in fitted_catalog(view).text


def test_what_the_catalog_does_not_compute_is_told_in_the_compilers_words():
    cold = definition("Cold", "Cold is the cold of a check.")
    [fault] = read_as(cold, figure(col("cold")))
    assert fault.code == "sql" and "no column plant.checks.cold" in fault.said
    graded = definition("Grade points", "Grade points: Low = 1, Top = 3.")
    numbers = [{"value": "Low", "number": 1}, {"value": "Top", "number": 3}]
    of = {"table": "plant.machines", "column": "grade", "numbers": numbers}
    [fault] = read_as(graded, figure({"mapped": of}, "plant.machines"))
    assert "Top" in fault.said  # no value the column holds


def test_a_table_by_its_physical_name_is_the_one_table_of_that_name():
    known = snapshot([CHECKS.model_copy(update={"id": "table_9f3a"})])
    heat = definition("Warmth", "Warmth is the heat of a check.", kind="metric")
    found = read_as(heat, figure(col("heat")), view=known)
    assert isinstance(found, ReadCalculation) and found.held["table"] == "table_9f3a"


def test_a_list_written_as_text_with_a_bracket_too_many_is_read_as_it_is():
    made = [{"label": "Checks made", "sql": "COUNT(checks.*)"}]
    text = json.dumps(made) + "]"
    assert decoded({"measures": text}) == {"measures": text}
    assert decoded({"measures": text}, overclosed=True) == {"measures": made}
    assert decoded({"measures": text + " and"}, overclosed=True) == {"measures": text + " and"}
    of = definition("Checks made", "The number of checks.")

    def as_text(measures: str) -> ReadCalculation | list:
        return held_to_words(PLANT, of, [], {"kind": "measures", "measures": measures})

    found = as_text(text)
    assert isinstance(found, ReadCalculation) and found.held is not None
    # Written as text that is no such list, it is told so.
    broken = as_text('[{"label": ')
    assert [f.code for f in broken] == ["form"] and "written as text" in broken[0].said


class Writes:
    """A model that writes one record after another, and keeps what it was asked."""

    def __init__(self, *records: dict):
        self.records = [as_written(r) for r in records]
        self.asked: list[list[dict]] = []

    def converse(self, **request):
        self.asked.append(json.loads(json.dumps(request["messages"])))
        call = {"toolUseId": "t", "name": dc.TOOL, "input": answered(request, self.records.pop(0))}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


GOOD = figure(READ_STRAIN, left_out=[left_out("Above 40 is worn.")])


def read(model: Writes, d: DocumentDefinition = STRAIN, *others: DocumentDefinition):
    return dc.read(model, "m", PLANT, d, [d, *others], "the catalog")


def test_two_readings_of_three_that_compute_one_thing_hold_it():
    # Written another way round, it is the same number.
    other = capped(op("+", op("*", col("noise"), num(0.5)), col("heat")), 90)
    model = Writes(GOOD, figure(other, left_out=GOOD["left_out"]))
    found = read(model)
    assert found.held is not None and len(model.asked) == 2
    # The second is asked as the first was: it is told nothing of what was written.
    assert model.asked[0] == model.asked[1]
    swapped = op("+", col("noise"), op("*", num(0.5), col("heat")))
    apart = figure(capped(swapped, 90), left_out=GOOD["left_out"])
    # Two apart, a third made as they were says which: it is one of them, or neither.
    for last, computed in ((GOOD, GOOD), (apart, apart)):
        model = Writes(GOOD, apart, last)
        kept = held(STRAIN, computed)
        found = HeldDefinition.model_validate(read(model).held)
        assert dc.alike(PLANT, found, kept) and model.asked[0] == model.asked[2]
    third = figure(capped(op("+", col("heat"), op("*", num(0.5), col("heat"))), 90))
    model = Writes(GOOD, apart, third | {"left_out": GOOD["left_out"]})
    found = read(model)
    assert (found.held, found.why, len(model.asked)) == (None, "readings_apart", 3)


ROAR = definition(
    "Roar", "The roar of a check is its heat plus half the noise (0.5), where its heat is over 10."
)
OVER_10 = {"table": "plant.checks", "column": "heat", "op": ">", "value": "10"}


def each_roar(of: dict, otherwise: dict | None = None) -> dict:
    """It as a number of each check: of one not so hot none, or `otherwise`."""
    return figure({"case": {"branches": [{"when": OVER_10, "then": of}], "otherwise": otherwise}})


def all_roar(of: dict, by: str = "sum") -> dict:
    """It as one number of all the checks."""
    one = {"label": "Roar", "table": "plant.checks", "aggregation": by, "expression": of}
    return {"kind": "measures", "measures": [one | {"filters": [OVER_10]}]}


def test_what_a_number_is_and_whose_it_is_are_each_told_by_two_readings_of_three():
    """2026-12-27: of three readings of "the words of a job by weight" two agreed on the number of
    a job, one of them its total, and two on its being the total: it was held as read by none."""
    heat, noise = col("heat"), col("noise")
    right, wrong, third = (
        op("+", a, op("*", num(0.5), b)) for a, b in ((heat, noise), (noise, heat), (heat, heat))
    )
    each, total = each_roar(right), all_roar(right)
    for readings, said in (
        ((each, total, all_roar(wrong)), total),
        ((all_roar(wrong), each, total), total),
        ((total, each_roar(wrong), each), each),
        ((each_roar(wrong), total, each), each),
    ):
        model = Writes(*readings)
        found = HeldDefinition.model_validate(read(model, ROAR).held)
        assert len(model.asked) == 3 and found.kind == said["kind"]
        assert dc.alike(PLANT, found, held(ROAR, said))
    for readings in (
        (each, all_roar(wrong), all_roar(third)),  # no two on the number
        (each, total, all_roar(right, by="avg")),  # nor on whose it is
        (each_roar(right, num(0)), total, all_roar(wrong)),  # its average is another, a 0 in it
        (each, all_roar(right, by="avg"), all_roar(wrong, by="avg")),  # an average is no total
    ):
        found = read(Writes(*readings), ROAR)
        assert (found.held, found.why) == (None, "readings_apart"), readings
    # One of the three that does not hold says nothing of whose number it is.
    lost = each_roar(op("*", num(0.6), heat))
    found = read(Writes(each, total, lost, lost), ROAR)
    assert (found.held, found.why) == (None, "readings_apart")


def test_a_total_is_of_the_rows_and_the_numbers_that_each_row_has():
    def read_(**what) -> ReadCalculation:
        said = {"id": "doc:1", "term": "Roar", "table": "plant.checks", "words": "w", "whole": True}
        return ReadCalculation(held=HeldDefinition.model_validate(said | what).model_dump())

    def total(of: dict, *kept: dict, table: str = "plant.checks", **more) -> ReadCalculation:
        one = {"label": "Roar", "table": table, "aggregation": "sum", "filters": list(kept)} | of
        return read_(kind="measures", table=table, measures=[one], **more)

    half, loud = num(0.5), OVER_10 | {"column": "noise"}
    each = read_(kind="figure", figure=each_roar(half)["figure"])
    by_heat, by_noise = (total({"expression": half}, kept) for kept in (OVER_10, loud))
    apart = total({"expression": col("noise")})
    assert dc._by_two_on_each(PLANT, [each, by_heat, apart]) == by_heat
    # A half of each is half on average of whichever: their number is another.
    assert dc._by_two_on_each(PLANT, [each, by_noise, apart]) is None
    # A number of each check's machine is added up once for each check, not for each machine.
    rated = {"column": "rated"}
    of_its = read_(kind="figure", figure=col("rated", "plant.machines"))
    assert dc._by_two_on_each(PLANT, [of_its, total(rated, table="plant.machines"), apart]) is None
    # One that takes the letters of a number for another number is another reading of the words.
    letters = [
        x.model_copy(update={"in_letters": {"half": n}}) for x, n in ((each, 0.5), (by_heat, 5))
    ]
    assert dc._by_two_on_each(PLANT, [*letters, apart]) is None
    # The numbers of each thing added up are no total of the rows.
    key = {"label": "machine", "table": "plant.checks", "column": "machine_id"}
    heat = {"label": "h", "table": "plant.checks", "aggregation": "avg", "column": "heat"}
    over = {"measures": [heat], "dimensions": [key]}
    of_things = total({"column": "m0", "table": "over"}, over=over)
    assert dc._by_two_on_each(PLANT, [each, by_heat, of_things]) is None


def test_what_does_not_hold_is_told_once_and_what_the_words_leave_open_is_not_told():
    wrong = figure(capped(op("+", col("heat"), op("*", num(0.6), col("noise"))), 90))
    model = Writes(wrong, GOOD, GOOD)
    assert read(model).held is not None
    [_, sent, again] = [m[-1]["content"][0] for m in model.asked]
    assert "0.6" in sent["toolResult"]["content"][0]["text"] and "text" in again
    # Wrong again, another reading is made, and one more where it holds.
    assert read(Writes(wrong, wrong, GOOD, GOOD)).held is not None
    # Two that do not hold are enough: it is held as not read, with what was said of it.
    model = Writes(wrong, wrong, GOOD, wrong, wrong)
    found = read(model)
    assert (found.held, found.why, len(model.asked)) == (None, "number_invented", 5)
    assert "0.6" in found.detail[0]
    lack = {"name": "a", "why": "no_column", "asks": "Which column holds a?"}
    model = Writes({"kind": "none", "missing": [lack]})
    found = read(model)
    assert (found.held, found.why, len(model.asked)) == (None, "open", 1)
    assert found.lacks == [CalculationLack(**lack)]


def test_the_word_of_another_definition_written_as_a_column_is_told_to_be_one():
    wear = definition("Wear Index (WI)", "Wear Index is the heat of a check less its noise.")
    worn = definition("Worn", "A check is worn when its WI is above 20.")

    def told(sql: str, *named: DocumentDefinition) -> str:
        [fault] = held_to_words(PLANT, worn, named, {"kind": "condition", "condition": sql})
        assert fault.code == "sql"
        return fault.said

    for name in ("WI", "wi", "checks.WI", '"Wear Index"', '"Wear Index (WI)"'):
        said = told(f"{name} > 20", wear)
        assert "the word of a definition in `others`" in said, name
        assert name.strip('"') in said and "is it" not in said, name
    # Of none that is given, the catalog's own names near it are told.
    assert "the catalog has no column heatt: is it" in told("heatt > 20", wear)
    assert "the catalog has no column WI" in told("WI > 20")


def test_each_kind_of_fault_of_a_reading_is_told_once_and_no_more_than_two():
    """What mending one fault brings to light is told too: a name no column has is mended by
    writing what it stands for, and only then is what else is wrong found."""
    unread = figure(op("+", col("heatt"), op("*", num(0.5), col("noise"))))
    weighed = figure(capped(op("+", col("heat"), op("*", num(0.6), col("noise"))), 90))
    model = Writes(unread, weighed, GOOD, GOOD)
    assert read(model).held is not None and len(model.asked) == 4
    [_, once, twice, again] = model.asked
    assert (len(once), len(twice), len(again)) == (3, 5, 1)
    said = [m["content"][0]["toolResult"] for m in twice if "toolResult" in m["content"][0]]
    assert "heatt" in said[0]["content"][0]["text"] and "0.6" in said[1]["content"][0]["text"]
    # Each answer is of its own call.
    calls = [m["content"][0]["toolUse"] for m in twice if "toolUse" in m["content"][0]]
    ids = [c["toolUseId"] for c in calls]
    assert ids == [r["toolUseId"] for r in said] and len(set(ids)) == 2
    # The same kind again is not told again; a third kind, after two, is not either.
    for wrote, told in (((unread, weighed, weighed), 3), ((unread, unread), 2)):
        model = Writes(*wrote, *wrote)
        found = read(model)
        assert found.held is None and len(model.asked) == 2 * told
    misquoted = figure(READ_STRAIN, left_out=[*GOOD["left_out"], left_out("Below 40 is new.")])
    model = Writes(*[unread, weighed, misquoted] * 2)
    found = read(model)
    assert (found.held, found.why, len(model.asked)) == (None, "misquoted", 6)


def asks(why: str, words: str) -> dict:
    return {"kind": "none", "missing": [{"name": "a", "why": why, "asks": words}]}


ASKED = {
    "en": ("Which column holds a?", "Is a check above 40 another figure?"),
    "ko": ("a는 어느 컬럼입니까?", "40을 넘는 검사는 다른 수입니까?"),
    "ja": ("aはどの列ですか。", "40を超える検査は別の数ですか。"),
}


@pytest.mark.parametrize("lang", ASKED)
def test_a_question_after_a_reading_that_held_is_settled_by_a_third(lang):
    """What one reading answered by the words and the next asks of (2026-12-26: three of 403
    were let go so): a third that answers it as the first did holds it, no other."""
    asked, of_unused = ASKED[lang]
    swapped = op("+", col("noise"), op("*", num(0.5), col("heat")))
    other = figure(capped(swapped, 90), left_out=GOOD["left_out"])
    wrong = figure(capped(op("+", col("heat"), op("*", num(0.6), col("noise"))), 90))
    question = asks("no_column", asked)
    for third, why in (
        ([GOOD], ""),
        ([asks("no_column", f"{asked} b")], "open"),
        ([other], "open"),
        ([wrong] * 2, "open"),
    ):
        model = Writes(GOOD, question, *third)
        found = read(model)
        assert (found.why, found.held is None) == (why, bool(why))
        assert len(model.asked) == 2 + len(third) and not model.records
        assert [x.asks for x in found.lacks] == ([asked] if why else [])
    # What the words do not say is no reading's to answer: which relation, which rows, and
    # what a number is that the first left unused ("Above 40 is worn").
    for question in (
        asks("which_join", asked),
        asks("which_rows", asked),
        asks("other", of_unused),
    ):
        model = Writes(GOOD, question, GOOD)
        found = read(model)
        assert (found.held, found.why, len(model.asked)) == (None, "open", 2)


def test_a_count_of_every_row_and_of_its_key_is_one_count():
    whole = {"aggregation": "count", "table": "plant.checks", "label": "n"}
    keyed = whole | {"aggregation": "count_distinct", "column": "check_id"}
    of = definition("Checks made", "The number of checks.")
    a, b = (held(of, {"kind": "measures", "measures": [m]}) for m in (whole, keyed))
    assert dc.alike(PLANT, a, b)
    machines = held(of, {"kind": "measures", "measures": [keyed | {"column": "machine_id"}]})
    assert not dc.alike(PLANT, a, machines)


@pytest.mark.parametrize(
    "words",
    [
        "Heat per check is the heat of the checks over how many there are, of machines or moves.",
        "검사당 열은 checks의 heat를 machines나 moves의 수로 나눈 값이다.",
        "検査ごとの熱は、checksのheatをmachinesまたはmovesの数で割った値とする。",
    ],
)
def test_the_rows_of_two_tables_are_two_counts(words):
    """2026-12-27: one number over the rows of one table, and over those of another that has some
    of them, were taken for one figure: rows made up tell two tables by the columns read of them,
    and nothing is read of one whose rows are counted alone."""
    of = definition("Heat per check", words)

    def reading(counted: str, label: str = "how many", **more) -> HeldDefinition:
        heat = {"aggregation": "sum", "table": "plant.checks", "column": "heat", "label": "heat"}
        rows = {"aggregation": "count", "table": counted, "label": label, **more}
        rate = {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "Heat per check"}
        return held(of, {"kind": "measures", "measures": [heat, rows, rate]})

    one, checks = reading("plant.checks"), reading("plant.checks", "checks")
    machines, moves = reading("plant.machines"), reading("plant.moves")
    assert dc.alike(PLANT, one, checks) and dc.alike(PLANT, moves, reading("plant.moves", "moves"))
    for a, b in ((one, moves), (one, machines), (machines, moves), (moves, machines)):
        assert not dc.alike(PLANT, a, b)
    # An average is of the rows it is the average of, and one of the same rows is that number.
    average = {"aggregation": "avg", "table": "plant.checks", "column": "heat", "label": "heat"}
    mean = held(of, {"kind": "measures", "measures": [average]})
    assert dc.alike(PLANT, one, mean) and not dc.alike(PLANT, moves, mean)


def test_the_definitions_a_word_names_are_given_with_it_and_held_to_what_they_said():
    wear = definition("Wear", formula="Wear = heat / (noise + 1)")
    twice = definition("Twice Wear", formula="Twice Wear = 2 * Wear")
    other = definition("Warmth", "Warmth is the heat of a check.")
    wrote = figure(op("*", num(2), op("/", col("heat"), op("+", col("noise"), num(1)))))
    model = Writes(wrote, wrote)
    found = read(model, twice, wear, other)
    given = json.loads(model.asked[0][0]["content"][0]["text"])
    assert [o["word"] for o in given["others"]] == ["Wear"]
    kept = twice.model_copy(update={"calculation": found})
    assert dc.as_read(PLANT, kept, [kept, wear, other]) is not None
    # The one it is built on says something else now: it is not what was read.
    now = wear.model_copy(update={"formula": "Wear = heat / (noise + 2)"})
    assert dc.as_read(PLANT, kept, [kept, now, other]) is None
    assert dc.as_read(PLANT, kept, [kept, other]) is None


def of_checks(aggregation: str, number: dict | str | None) -> dict:
    """A number of many checks, as one measure of a record."""
    of = {"column": number} if isinstance(number, str) else {"expression": number}
    counted = {"aggregation": aggregation, "table": "plant.checks", "label": "Wear"}
    return {"kind": "measures", "measures": [counted | (of if number is not None else {})]}


def above(sign: str = ">=") -> dict:
    return {"kind": "condition", "condition": rows("heat", sign, "5")}


BOTH = op("+", col("heat"), col("noise"))
WEAR = definition("Wear", "Wear is made of the heat of the checks, and of their noise.")
WORN = definition("Worn", "A machine is worn at a Wear of 5.")


@pytest.mark.parametrize(
    ("wear", "worn", "stands"),
    [
        # The average, or the total, of its checks is no check's.
        (of_checks("avg", "heat"), above(), False),
        (of_checks("sum", "heat"), above(), False),
        (of_checks("avg", BOTH), {"kind": "condition", "condition": past(BOTH, ">=", 5)}, False),
        (of_checks("avg", "heat"), figure(op("/", col("heat"), num(5))), False),
        (of_checks("avg", "heat"), classes(("Worn", above()["condition"])), False),
        # A check above is there where the most of them is above, and nowhere else.
        (of_checks("max", "heat"), above(), True),
        (of_checks("max", "heat"), above(">"), True),
        (of_checks("max", "heat"), above("<"), False),
        (of_checks("max", "heat"), above("="), False),
        (of_checks("min", "heat"), above("<="), True),
        (of_checks("min", "heat"), above(), False),
        (of_checks("max", BOTH), {"kind": "condition", "condition": past(BOTH, ">", 5)}, True),
        (of_checks("max", "heat"), figure(op("/", col("heat"), num(5))), False),
        (of_checks("max", "heat"), classes(("Worn", above()["condition"])), False),
        # Another condition beside takes nothing from it; not being above is no check's.
        (
            of_checks("max", "heat"),
            {"kind": "condition", "condition": {"all_of": [rows("heat", ">", "5"), LINE_1]}},
            True,
        ),
        (
            of_checks("max", "heat"),
            {"kind": "condition", "condition": {"none_of": [rows("heat", ">", "5")]}},
            False,
        ),
        # It reads one of the columns alone, or the other is a count: it is not that number.
        (of_checks("avg", BOTH), above(), True),
        (of_checks("count", None), above(), True),
        # The word was read to a number of one check, or to nothing.
        (figure(col("heat")), above(), True),
        (None, above(), True),
    ],
)
def test_a_number_a_word_makes_of_many_rows_is_not_read_of_one(wear, worn, stands):
    """ "A patient of a support score of 5 or more", the score an average of the patient's
    assessments, was read, and read again, as the assessments of 5 or more (2026-12-25)."""

    def made(d: DocumentDefinition, wrote: dict) -> ReadCalculation:
        """What a reading that holds keeps, whatever else the words of `d` would say of it."""
        reading = dc.structured(PLANT, dc.Record.model_validate(as_written(wrote)))
        assert reading is not None
        kept = dc._held(PLANT, d, [WEAR], reading).model_dump(mode="json")
        return ReadCalculation(held=kept, written_with={"Wear": dc.says(WEAR)})

    kept = WORN.model_copy(update={"calculation": made(WORN, worn)})
    of = WEAR.model_copy(update={"calculation": wear and made(WEAR, wear)})
    assert (dc.as_read(PLANT, kept, [kept, of]) is not None) is stands
    # A definition its words do not name says nothing of it.
    other = of.model_copy(update={"word": "Heat of a day"})
    assert dc.as_read(PLANT, kept, [kept, WEAR, other]) is not None


@pytest.mark.parametrize("why", [None, "open"])
def test_how_a_definition_is_computed_is_no_part_of_what_it_says(why):
    """An answer confirmed before it was read is not one of a changed definition."""
    kept = ReadCalculation(why=why) if why else read_as(STRAIN, GOOD)
    assert isinstance(kept, ReadCalculation)
    d = STRAIN.model_copy(update={"calculation": kept})
    assert definition_digest(d) == definition_digest(STRAIN)
    # A failed reading is kept separately. An older reader requires a held
    # calculation if the key is present, even for a definition it never uses.
    row = json.loads(d.model_dump_json())
    if why:
        assert "calculation" not in row
        assert DocumentDefinition.model_validate(row) == STRAIN
        assert ReadCalculation.model_validate_json(kept.model_dump_json()) == kept
    else:
        assert DocumentDefinition.model_validate(row) == d


def test_a_quote_that_is_a_piece_of_the_formula_is_said_by_it_once():
    whole = "Wear = heat / (noise + 1)"
    cut = definition("Wear", "Wear = heat / (noise +", "It is read per check.", formula=whole)
    assert dc.own_words(cut) == f"It is read per check.\n{whole}"


def test_a_definition_is_read_in_its_passage_and_told_by_its_quotes():
    whole = "Strain\nSays how worn a machine is.\nHeat plus half the noise (0.5). Above 40 is worn."
    d = definition("Strain", "Says how worn a machine is.")
    assert dc.own_words(d) == "Says how worn a machine is."
    d._passage = whole
    assert dc.own_words(d) == whole and dc.quoted_words(d) == "Says how worn a machine is."
    # A formula the passage writes is not said again; one it does not is.
    d.formula = "Heat plus half the noise (0.5)"
    assert dc.own_words(d) == whole
    d.formula = "Strain = heat + 0.5 noise"
    assert dc.own_words(d) == f"{whole}\n{d.formula}"
    d.formula = ""
    # What is computed is held to all of it; the answer tells it by the short quote.
    wrote = figure(
        op("+", col("heat"), op("*", num(0.5), col("noise"))),
        left_out=[left_out("Above 40 is worn.")],
    )
    kept = held(d, wrote)
    assert kept.kind == "figure" and kept.words == "Says how worn a machine is."
    assert faults(definition("Strain", "Says how worn a machine is."), wrote) != []
    # Two statements of one paragraph are the paragraph once.
    other = definition("Strain", "Above 40 is worn.")
    other._passage = whole
    assert dc.own_words(dc.together([d, other])) == whole
    # Another document's word is found by what is quoted of it, wherever it is read.
    memo = definition("Wear", "Worn is not counted.").model_copy(update={"document_id": "d2"})
    memo._passage = "Wear\nWorn is not counted.\nBy the Strain of the day."
    assert dc.told_by(PLANT, d, [], [memo]) == []
    memo.quotes = ["By the Strain of the day."]
    assert dc.told_by(PLANT, d, [], [memo]) == [memo]


def test_swapped_scores_retry_once_and_require_independent_agreement():
    graded = definition("Grade points", "Grade points: Low = 1, High = 3.")

    def points(low, high):
        return figure(
            {
                "mapped": {
                    "table": "plant.machines",
                    "column": "grade",
                    "numbers": [{"value": "Low", "number": low}, {"value": "High", "number": high}],
                }
            },
            "plant.machines",
        )

    right, wrong = points(1, 3), points(3, 1)
    unchanged = Writes(right, right)
    reference = read(unchanged, graded)
    assert reference.held and len(unchanged.asked) == 2
    retried = Writes(wrong, right, right)
    assert read(retried, graded).held == reference.held
    assert len(retried.asked) == 3
    assert "different categories" in json.dumps(retried.asked[1])
    assert retried.asked[0] == retried.asked[2]
    always = Writes(wrong, wrong, wrong, wrong)
    refused = read(always, graded)
    assert refused.why == "value_swapped" and not refused.held
    assert len(always.asked) == 4


def test_a_scale_is_held_to_the_definition_s_own_words_before_those_it_names():
    """Its own scale said in a sentence no list is read of, a right reading was sent back for
    the opposite one of a definition it names (2026-12-23)."""

    def points(low: float, high: float) -> dict:
        numbers = [{"value": "Low", "number": low}, {"value": "High", "number": high}]
        of = {"table": "plant.machines", "column": "grade", "numbers": numbers}
        return figure({"mapped": of}, "plant.machines")

    credit = definition("Upkeep credit", "Upkeep credit (grade: Low=3, High=1).")
    sentence = "Wear risk: a Low grade adds 1 and a High grade adds 3, unlike Upkeep credit."
    assert held(definition("Wear risk", sentence), points(1, 3), credit).figure is not None
    # A number before each says it as well, and a word nothing is written between it and what
    # attaches to it; both numbers somewhere, with neither category, do not.
    for scored in (
        "Wear risk: 1 for a Low grade and 3 for a High grade, unlike Upkeep credit.",
        "Wear risk: Low는 1점, High는 3점이다. Upkeep credit와 반대다.",
    ):
        assert held(definition("Wear risk", scored), points(1, 3), credit).figure is not None
    for chance in (
        "Wear risk: Upkeep credit of a Low or High grade machine with 1 repair in 3 months.",
        "Wear risk: Upkeep credit. Low and High grades alike. Over 3 months. At least 1 repair.",
        "Wear risk: Upkeep credit of a Low grade with 1 repair, of a High grade, a Low one too, 3.",
    ):
        assert held(definition("Wear risk", chance), points(3, 1), credit).figure is not None
        assert faults(definition("Wear risk", chance), points(1, 3), credit) == ["value_swapped"]
    # Written as a list, it is what the reading is held to, whatever the other's is.
    listed = definition("Wear risk", "Wear risk (grade: Low=1, High=3), unlike Upkeep credit.")
    assert held(listed, points(1, 3), credit).figure is not None
    assert faults(listed, points(3, 1), credit) == ["value_swapped"]
    # One that takes the other's scale is held to that, a code of it said or not.
    taken = definition("Grade credit", "Grade credit: the Upkeep credit, a Low grade included.")
    assert held(taken, points(3, 1), credit).figure is not None
    assert faults(taken, points(1, 3), credit) == ["value_swapped"]


# ---- relations that have reached one row so far (plan/same_rows.py) -----------------------

TO_LEFT, TO_MET = LEFT.id, "plant.moves->plant.machines#met"
LOAD = definition("Load", "Load is the metres moved times the rated power of the machine it met.")


def met_so_far():
    """Every machine moved so far met itself: the machine a move left and the one it met are
    one, of 60 moves. Then 60 moves of m0 meet m29."""
    known = PLANT.model_copy(
        update={
            "tables": [
                t.model_copy(update={"key_columns": [t.columns[0].name]}) for t in PLANT.tables
            ],
            "joins": [
                j.model_copy(update={"parent_unique": True, "coverage": 1.0}) for j in PLANT.joins
            ],
        }
    )
    rows = {
        "plant.machines": [(f"m{i}", "L1", "Low", float(i), False) for i in range(30)],
        "plant.checks": [],
        "plant.moves": [(f"v{i}", f"m{i % 30}", f"m{i % 30}", 1.0) for i in range(60)],
    }
    told = measured(known, rows)
    assert [f.paths for f in told.same_rows] == [[[TO_LEFT], [TO_MET]]]
    rows["plant.moves"] += [(f"w{i}", "m0", "m29", 1.0) for i in range(60)]
    parted = measured(told, rows)
    assert parted.same_rows == []
    return told, parted, rows


def through(sql: str, *named: tuple[str, str, str], **more) -> dict:
    """A figure whose tables of a name of their own are each read by a relation, and the words
    quoted for it."""
    each = [{"name": n, "table": "machines", "via": [via], "said": s} for n, via, s in named]
    return {"kind": "figure", "figure": sql, "through": each, **more}


def named_by(found) -> list[list[str]]:
    """The relation each column of another table is read by."""
    assert isinstance(found, ReadCalculation) and found.held is not None, found
    kept = HeldDefinition.model_validate(found.held)
    return [m.via for _, m in dc._walk(kept) if getattr(m, "table", "") == "plant.machines"]


@pytest.mark.parametrize(
    ("said", "by"),
    [
        ("the machine it met", [TO_MET]),
        ("The machine\n it MET", [TO_MET]),
        ("", []),
        (" ", []),
        ("the machine it was moved to", []),  # the document's words are others
    ],
)
def test_the_relation_the_words_tell_is_kept_though_another_has_reached_the_same_row(said, by):
    told, parted, rows = met_so_far()
    wrote = through("moves.metres * met.rated", ("met", TO_MET, said))
    found = held_to_words(told, LOAD, [], wrote)
    assert named_by(found) == [by]
    kept = HeldDefinition.model_validate(found.held)
    # Of the machine each move met, once some leave another; read by the one followed for both
    # where the words tell none, and by neither once it is known that they part.
    assert run(told, dc.alone(kept), rows) == [((14.5 * 60 + (29 if by else 0) * 60) / 120,)]
    assert (dc.unbound(parted, kept) or ("",))[0] == ("" if by else "path.ambiguous")


def test_words_of_a_rule_it_carries_out_tell_a_relation_too():
    told, *_ = met_so_far()
    load = definition("Load", "Load is the metres moved times the rated power of the machine.")
    rule = Rule("Of a move, the machine is the one it met.")
    wrote = through("moves.metres * met.rated", ("met", TO_MET, "the one it met"))
    for use, by in (("computed", [TO_MET]), ("unchanged", [])):
        used = wrote | {"rules": [{"n": 1, "use": use}]}
        assert named_by(held_to_words(told, load, [], used, [rule])) == [by]


def test_two_relations_of_one_table_are_each_told_by_the_words_or_asked_about():
    """Written by no relation, the machine it left would be the one it met: a gain of nothing."""
    told, *_ = met_so_far()
    gain = definition(
        "Gain",
        "Gain is the metres moved times what the rated power of the machine it met is above that "
        "of the machine it left.",
    )
    met, left = "the machine it met", "the machine it left"

    def of(*said: str):
        sql = "moves.metres * (met.rated - origin.rated)"
        roles = (("met", TO_MET, said[0]), ("origin", TO_LEFT, said[1]))
        return held_to_words(told, gain, [], through(sql, *roles))

    assert named_by(of(met, left)) == [[TO_MET], [TO_LEFT]]
    for said in (("", left), (met, ""), ("", "")):
        found = of(*said)
        assert isinstance(found, ReadCalculation)
        assert (found.held, found.why) == (None, "open")
        assert [(x.name, x.why) for x in found.lacks] == [("moves → machines", "which_join")]
    # One relation by two names is one, told by the words of either.
    sql = "moves.metres * (met.rated - again.rated)"
    twice = through(sql, ("met", TO_MET, met), ("again", TO_MET, ""))
    assert named_by(held_to_words(told, gain, [], twice)) == [[TO_MET], [TO_MET]]


def test_a_relation_is_written_with_the_words_that_tell_it_or_none():
    told, *_ = met_so_far()
    wrote = through("moves.metres * met.rated", ("met", TO_MET, "the machine it met"))
    del wrote["through"][0]["said"]
    [fault] = held_to_words(told, LOAD, [], wrote)
    assert fault.code == "form" and "through.0.said" in fault.said


# ---- how far apart many values lie ---------------------------------------------------


def spread_by(sql: str, said: str | None = None, **more) -> dict:
    """A measure over many rows, with what is quoted for the divisor of a variance in it."""
    measures = [{"label": "Heat spread", "sql": sql}]
    return {"kind": "measures", "measures": measures, "divisor_said": said, **more}


def writes_sql(*records: dict) -> Writes:
    """A model that writes these as they stand."""
    model = Writes()
    model.records = list(records)
    return model


@pytest.mark.parametrize(
    ("words", "said", "sql", "aggregation"),
    [
        (
            "Heat spread is the population standard deviation of the heat of the checks.",
            "population standard deviation",
            "STDDEV_POP(checks.heat)",
            "stddev_pop",
        ),
        (
            "열 편차는 점검에서 잰 열의 표본표준편차로 본다.",
            "표본표준편차",
            "STDDEV_SAMP(checks.heat)",
            "stddev_samp",
        ),
        ("熱のばらつきは点検の熱の母分散とする。", "母分散", "VAR_POP(checks.heat)", "var_pop"),
        # The SQL function its document writes says it.
        ("Heat spread is STDDEV(heat).", "STDDEV(heat)", "STDDEV(checks.heat)", "stddev_samp"),
        # As its formula does: the square's 2 and the 1 of "n - 1" are the variance's own.
        (
            "Heat spread is SUM((heat - mean)^2) / (n - 1), over the n checks of a machine.",
            "/ (n - 1)",
            "VAR_SAMP(checks.heat)",
            "var_samp",
        ),
        (
            "Heat spread is the mean of POWER(heat - mean, 2) over all checks.",
            "the mean of POWER(heat - mean, 2)",
            "VAR_POP(checks.heat)",
            "var_pop",
        ),
    ],
)
def test_a_variance_is_held_by_the_words_that_say_what_it_is_divided_by(
    words, said, sql, aggregation
):
    of = definition("Heat spread", words)
    found = held_to_words(PLANT, of, [], spread_by(sql, said))
    assert isinstance(found, ReadCalculation) and found.held, found
    [measure] = HeldDefinition.model_validate(found.held).measures
    assert (measure.aggregation, measure.column, found.left_out) == (aggregation, "heat", [])
    # What its sizes are called is left out of it, as of any number the words compute.
    of_sizes = definition("Heat spread", f"{words} Above 7 is uneven.")
    aside = spread_by(sql, said, left_out=[left_out("Above 7 is uneven.")])
    found = held_to_words(PLANT, of_sizes, [], aside)
    assert isinstance(found, ReadCalculation) and found.left_out == ["Above 7 is uneven."]
    # Quoted from no words, or from others than its own, which of the two it is was chosen.
    for unsaid in (None, "", "  ", "divided by the number of machines"):
        [fault] = held_to_words(PLANT, of, [], spread_by(sql, unsaid))
        assert fault.code == "divisor" and "`missing`" in fault.said


def test_a_variance_with_no_words_for_its_divisor_is_asked_about():
    """Told once that nothing says it, the model asks, and its owner answers in plain words."""
    of = definition("Heat spread", "Heat spread is the standard deviation of the heat.")
    asks = "Are these checks all there are (divide by how many), or some of them (by one less)?"
    lack = {"name": "standard deviation", "why": "other", "asks": asks}
    asked_back = {"kind": "none", "missing": [lack]}
    model = writes_sql(spread_by("STDDEV_POP(checks.heat)"), asked_back)
    found = read(model, of)
    assert (found.held, found.why, len(model.asked)) == (None, "open", 2)
    assert [x.asks for x in found.lacks] == [asks]
    # Of two readings that each take another for said, neither is held until a third is made.
    of = definition("Heat spread", "Heat spread is the standard deviation, by n or by n less 1.")
    by_all, by_less = (
        spread_by(f"STDDEV_{which}(checks.heat)", said, left_out=[left_out("by n or by n less 1")])
        for which, said in (("POP", "by n"), ("SAMP", "by n less 1"))
    )
    model = writes_sql(by_all, by_less, by_all)
    assert read(model, of).held is not None and len(model.asked) == 3


def test_the_words_of_a_rule_it_carries_out_say_a_divisor_too():
    of = definition("Heat spread", "Heat spread is the standard deviation of the heat.")
    rule = Rule("A standard deviation divides by one less than the number of checks.")
    wrote = spread_by("STDDEV_SAMP(checks.heat)", "one less than the number of checks")
    for use, held_ in (("computed", True), ("unchanged", False)):
        found = held_to_words(PLANT, of, [], wrote | {"rules": [{"n": 1, "use": use}]}, [rule])
        assert isinstance(found, ReadCalculation) is held_
        assert held_ or [f.code for f in found] == ["divisor"]


def test_a_variance_made_of_averages_is_told_to_be_written_by_its_own_function():
    of = definition("Heat spread", "Heat spread is the population variance of the heat.")
    by_sums = "AVG(checks.heat * checks.heat) - AVG(checks.heat) * AVG(checks.heat)"
    [fault] = held_to_words(PLANT, of, [], spread_by(by_sums))
    assert fault.code == "rounding" and "VAR_POP" in fault.said
    written_again = spread_by("VAR_POP(checks.heat)", "population variance")
    model = writes_sql(*[spread_by(by_sums), written_again] * 2)
    found = read(model, of)
    assert found.held is not None and len(model.asked) == 4
