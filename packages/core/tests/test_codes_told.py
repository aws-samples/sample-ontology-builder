"""core/knowledge/codes_told.py: the codes a reading tells its rows apart by, and the definitions
that say what they are."""

import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from core.knowledge.codes_told import named_by_others, names_told, places_read, places_told
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import Concept, ConceptBinding
from core.query.names_said import said_alone

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

KIND = {"table": "dw.lines", "column": "kind"}
PAID = {**KIND, "op": "=", "value": "P"}
LINES = ("dw.lines",)


def definition(**read: Any) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="d", document_name="D", word="Line", meaning="-", kind="definition", **read
    )


@pytest.mark.parametrize(
    ("part", "places"),
    [
        (PAID, {LINES, ("dw.lines", "kind", "P")}),
        (
            {**KIND, "op": "not in", "value": ["P", "R"]},
            {LINES, ("dw.lines", "kind", "P"), ("dw.lines", "kind", "R")},
        ),
        # A number a structure writes as one, and what holds no value.
        ({**KIND, "op": "=", "value": 3}, {LINES, ("dw.lines", "kind", "3")}),
        ({**KIND, "op": "is null", "value": ""}, {LINES}),
        ({"table": "dw.lines", "aggregation": "count", "column": None}, {LINES}),
        # As deep as a calculation holds them, the table of what holds a part where it names none.
        (
            {
                "table": "dw.lines",
                "measures": [
                    {"conditions": [{"any": [PAID, {**PAID, "table": "dw.tills"}]}]},
                    {"filter": {"column": "kind", "value": "R"}},
                ],
            },
            {
                LINES,
                ("dw.tills",),
                ("dw.lines", "kind", "P"),
                ("dw.tills", "kind", "P"),
                ("dw.lines", "kind", "R"),
            },
        ),
        ([None, "dw.lines", {"column": "kind", "value": "P"}], set()),
        (None, set()),
    ],
)
def test_the_codes_and_tables_a_reading_as_stored_reads(part, places):
    assert {*places_read(part)} == places


@pytest.mark.parametrize("held", ["structure", "partial"])
def test_a_definition_tells_the_codes_it_labels_whole_or_in_part(held):
    labels = [{**KIND, "value": value, "label": "-"} for value in ("P", "R")]
    read = {"mapped": held == "structure", "table": "dw.lines", "code_labels": labels}
    told = {("dw.lines", "kind", "P"), ("dw.lines", "kind", "R")}
    assert places_told(definition(**{held: read})) == told


@pytest.mark.parametrize(
    ("read", "told"),
    [
        ({}, True),
        ({"aggregation": "count"}, True),
        # Of some of its rows, or of one column of them.
        ({"conditions": [PAID]}, False),
        ({"comparisons": [{**KIND, "op": ">", "other": "b"}]}, False),
        ({"related_rows": [{"table": "dw.tills"}]}, False),
        ({"column": "kind"}, False),
        ({"reads": [{"rows": "dw.lines", "table": "dw.tills", "column": "kind"}]}, False),
        # In part: what it leaves out may say which rows.
        ({"mapped": False}, False),
    ],
)
def test_a_definition_of_every_row_of_a_table_tells_the_table(read, told):
    structure = {"mapped": True, "table": "dw.lines", **read}
    assert places_told(definition(structure=structure)) == ({LINES} if told else set())


def test_one_in_words_alone_tells_nothing():
    assert places_told(definition()) == set()


# ---- whose what a code means is ---------------------------------------------------------


class Names(NamedTuple):
    # What a guide calls a code, and what a manual does; a name within that one; the code itself,
    # where it is a word, and a name that holds it.
    guide: str
    manual: str
    short: str
    code: str
    of_code: str
    # What a figure leaves out: by the manual's name of it as written there, in one word or two,
    # by the guide's, by the short one, by the code, and by no name of any.
    long_said: tuple[str, ...]
    guide_said: str
    short_said: str
    code_said: str
    unnamed: str


NAMES = {
    "en": Names(
        "closed at the desk", "written-off", "off", "cancelled", "cancelled by phone",
        ("the written-off repairs", "each repair written off"),
        "a repair closed at the desk", "a repair called off", "Cancelled repairs",
        "A repair given up as lost",
    ),
    "ko": Names(
        "창구에서 닫음", "손실 처리", "처리", "취소", "전화로 취소",
        ("손실 처리한 수리", "손실처리된 수리"),
        "창구에서 닫음으로 적은 수리", "처리한 수리", "취소한 수리", "떼인 수리",
    ),
    "ja": Names(
        "窓口で終了", "貸倒 処理", "処理", "取消", "電話で取消",
        ("貸倒処理した修理", "貸倒 処理の修理"),
        "窓口で終了した修理", "処理した修理", "取消の修理", "回収できない修理",
    ),
}  # fmt: skip
LANGUAGES = pytest.mark.parametrize("lang", NAMES)


def others(words: str, value: str = "C", **names: str) -> set[str]:
    """Whose what a code means is, of a figure of the guide's made of these words."""
    called = {by: {name} for by, name in names.items()}
    said = said_alone({*names.values()}, words)
    return named_by_others(called, "guide", value, words, said)


@LANGUAGES
def test_a_code_is_of_the_document_that_alone_gives_it_the_name_the_words_say(lang):
    """A guide calls it one thing and leaves out another, which only the manual says it is
    (2026-12-28)."""
    names = NAMES[lang]
    for words in names.long_said:
        assert others(words, guide=names.guide, manual=names.manual) == {"manual"}
        # What the guide calls it is only a part of the name that is written, or the other way.
        assert others(words, guide=names.short, manual=names.manual) == {"manual"}
        assert others(words, guide=names.manual, manual=names.short) == set()
        # The guide says it too, however either spells it, and in more words.
        assert others(words, guide=names.manual.replace(" ", ""), manual=names.manual) == set()
        assert others(words, guide=words, manual=names.manual) == set()
        # Of several, those whose name it is; and whatever else the guide says there.
        three = {"guide": names.guide, "manual": names.manual, "memo": names.short}
        assert others(words, **three) == {"manual"}
        assert others(f"{words}. {names.guide_said}.", **three) == {"manual"}
    assert others(names.short_said, guide=names.manual, manual=names.short) == {"manual"}


@LANGUAGES
def test_a_code_is_its_own_document_s_where_the_words_say_what_that_calls_it(lang):
    names = NAMES[lang]
    for words in (names.guide_said, f"{names.guide_said}. {names.unnamed}."):
        assert others(words, guide=names.guide, manual=names.manual) == set()
    # Where they say no name of it, nobody knows: it may be any document's that says another thing.
    both = {"manual": names.manual, "memo": names.short}
    assert others(names.unnamed, guide=names.guide, **both) == {"manual", "memo"}
    assert others(names.unnamed, guide=names.guide, manual=names.guide) == set()
    # The code again is no name of it.
    assert others(names.unnamed, guide=names.guide, manual="c") == set()
    # One that the guide does not name is of each that does, whatever the words say.
    for words in (names.unnamed, names.code_said, names.long_said[0]):
        assert others(words, names.code, **both) == {"manual", "memo"}


@LANGUAGES
def test_a_code_that_is_a_word_is_said_by_writing_it(lang):
    names = NAMES[lang]
    both = {"guide": names.guide, "manual": names.manual}
    assert others(names.code_said, names.code, **both) == set()
    assert others(names.unnamed, names.code, **both) == {"manual"}
    # A name that holds the code says no more than the code does.
    for words in (names.code_said, names.of_code, names.unnamed):
        assert others(words, names.code, guide=names.guide, manual=names.of_code) == set()
    # A letter, or a number, stands in a sentence by chance, and a name that holds it is one.
    for value, words in (("A", names.unnamed), ("3", f"3 {names.unnamed}"), ("-1.5", "-1.5")):
        assert others(words, value, **both) == {"manual"}
        of_kind = f"{names.short} {value}"
        assert others(names.unnamed, value, guide=names.guide, manual=of_kind) == {"manual"}
    assert others("NO. No.", "NO", **both) == {"manual"}


@LANGUAGES
def test_a_name_too_short_to_tell_is_no_document_s_own(lang):
    """A sentence holds it by chance; another document's says all the same that it is not the
    guide's."""
    names = NAMES[lang]
    for short in ("in", "7", "수", "済"):
        words = f"{names.unnamed} in 7 수 済"
        assert others(words, guide=short, manual=names.manual) == {"manual"}
        assert others(names.unnamed, guide=names.guide, manual=short) == {"manual"}


KEYS = Concept(
    name="Shop",
    label="Shop",
    bindings=[
        ConceptBinding(table="dw.shops", columns=["shop"], identity=True),
        ConceptBinding(table="dw.lines", columns=["shop"]),
        ConceptBinding(table="dw.lines", columns=["other"], aligned=False),
        ConceptBinding(table="dw.lines", columns=["kind", "shop"]),
        ConceptBinding(table="dw.tills", columns=["shop"], identity_scope="another"),
    ],
)


@pytest.mark.parametrize("held", ["structure", "partial"])
def test_each_document_is_told_with_what_it_calls_a_code_wherever_its_key_is_held(held):
    tables = [table(t, [column("shop", "string", "identifier")]) for t in ("dw.shops", "dw.lines")]
    known = snapshot(tables).model_copy(update={"concepts": [KEYS]})

    def naming(document: str, at: tuple[str, str], *labels: dict[str, Any]) -> DocumentDefinition:
        place = {"table": at[0], "column": at[1]}
        read = {"mapped": held == "structure", "code_labels": [{**place, **x} for x in labels]}
        return definition(**{held: read}).model_copy(update={"document_id": document})

    lines = ("dw.lines", "kind")
    told = names_told(
        known,
        [
            naming(
                "guide",
                lines,
                {"value": "P", "label": "Paid (settled)"},
                {"value": "R", "label": ""},
            ),
            naming("guide", lines, {"value": "P", "label": "Taken", "aliases": ["Kept", " "]}),
            naming("manual", lines, {"value": "P", "label": "A"}),
            naming("manual", ("dw.shops", "shop"), {"value": "1", "label": "Harbour"}),
            naming("memo", ("dw.lines", "other"), {"value": "1", "label": "Hillside"}),
            definition(),
        ],
    )
    guide = {"Paid (settled)", "Paid", "settled", "Taken", "Kept"}
    shop = {"manual": {"Harbour"}}
    assert told == {
        ("dw.lines", "kind", "P"): {"guide": guide, "manual": {"A"}},
        ("dw.lines", "kind", "R"): {"guide": set()},
        ("dw.shops", "shop", "1"): shop,
        ("dw.lines", "shop", "1"): shop,
        ("dw.lines", "other", "1"): {"memo": {"Hillside"}},
    }
