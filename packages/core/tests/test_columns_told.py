"""core/knowledge/columns_told.py: a document's line about a column, by the column's own name,
shown beside it to whoever reads a definition onto the catalog and held to as the document's
words. Made-up belts and what a manual says of the columns of their checks, in the three
languages; what is held is computed on rows and compared with numbers counted by hand."""

import json
from typing import Any

import pytest
from figure_sql import held_to_words
from test_query_semantics import column, run, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.columns_told import (
    MOST_SAID,
    SHOWN,
    ColumnSaid,
    as_told,
    columns_told,
    of_their_columns,
    told_in_view,
    with_columns_told,
)
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query import document_calculation as dc
from core.query.held import HeldDefinition
from core.query.intent import fitted_catalog

CHECKS, NOISE = "plant.checks", ("plant.checks", "nz_lv")


def plant(*more: Any, **noise: Any) -> KnowledgeSnapshot:
    """The checks of the belts, and what the source says of how loud one ran (`noise`)."""
    held = [
        column("check_id", "string", "identifier"),
        column("nz_lv", "bigint", "measure", label="nz_lv", **noise),
        column("rn_ct", "bigint", "measure", label="rn_ct"),
        column("kd_cd", "string", "dimension", values=["R", "S"]),
        column("noise", "bigint", "measure"),
    ]
    return snapshot([table(CHECKS, held, label="Checks", key_columns=["check_id"]), *more])


def line(name: str, *says: str, document: str = "manual", **more: Any) -> DocumentDefinition:
    given = {"word": name, "meaning": "What the analysis made of it.", "quotes": list(says)}
    of = {"document_id": document, "document_name": f"{document}.md"}
    return DocumentDefinition.model_validate(of | given | more)


SAYS = {
    "en": "`nz_lv`: how loud the belt ran, 1 to 5. 9 where nobody listened.",
    "ko": "`nz_lv`: 벨트 소리의 크기, 1~5. 아무도 듣지 않았으면 9.",
    "ja": "`nz_lv`：ベルトの音の大きさ、1〜5。誰も聞かなかったときは9。",  # noqa: RUF001
}
LOUDNESS = {
    "en": ("Loudness", "The average of how loud the belts ran where somebody listened."),
    "ko": ("소음도", "누군가 들은 점검에서 벨트 소리의 크기를 평균한 것."),
    "ja": ("騒音度", "誰かが聞いた点検の、ベルトの音の大きさの平均。"),
}
EACH_LANGUAGE = pytest.mark.parametrize("language", SAYS)
HEARD = "AVG(checks.nz_lv) FILTER (WHERE checks.nz_lv <> 9)"


def loudness(language: str = "en") -> DocumentDefinition:
    word, says = LOUDNESS[language]
    return DocumentDefinition(word=word, meaning=says, quotes=[says], document_id="guide")


def made(sql: str, **more: Any) -> dict[str, Any]:
    return {"kind": "measures", "measures": [{"label": "Loudness", "sql": sql}], **more}


def told(view: KnowledgeSnapshot, *lines: DocumentDefinition) -> KnowledgeSnapshot:
    return with_columns_told(view, columns_told(view, lines))


@EACH_LANGUAGE
def test_what_a_manual_says_of_a_column_is_said_of_it_by_whoever_reads_it(language):
    """What a check of nobody's listening holds is said on the column's own line alone."""
    view, word = plant(), loudness(language)
    [invented] = held_to_words(view, word, [], made(HEARD))
    assert invented.code == "number_invented" and "9" in invented.said
    known = told(view, line("nz_lv", SAYS[language]))
    found = held_to_words(known, word, [], made(HEARD))
    assert isinstance(found, ReadCalculation) and found.held is not None
    rows = [("a", 1, 0, "R", 0), ("b", 4, 0, "S", 0), ("c", 9, 0, "S", 0)]
    held = dc.alone(HeldDefinition.model_validate(found.held))
    assert run(known, held, {CHECKS: rows}) == [(2.5,)]
    # Whoever reviews it is shown by what the column was taken for that.
    assert found.grounds == [f"checks.nz_lv: {SAYS[language]}"]
    # A number of the line the calculation has no use for is not asked of it.
    every = held_to_words(known, word, [], made("AVG(checks.nz_lv)"))
    assert isinstance(every, ReadCalculation) and every.held is not None


def test_a_document_is_read_onto_the_codes_and_the_columns_as_the_documents_tell_them():
    """The names of the codes and the lines of the columns, both; the knowledge itself is as it
    was."""
    whole, code = plant(), {"table": CHECKS, "column": "kd_cd", "value": "S", "label": "A strap"}
    names = {"structure": {"mapped": True, "code_labels": [code]}}
    held = [line("nz_lv", SAYS["en"]), line("Kinds", "S is a strap.", **names)]
    for lines in (None, columns_told(whole, held)):
        view = as_told(whole, held, lines)
        kind = next(c for c in view.table(CHECKS).columns if c.name == "kd_cd")
        assert {v: x.meaning for v, x in kind.value_labels.items()} == {"S": "A strap"}
        assert view._document_columns == told(whole, *held)._document_columns
    assert as_told(whole, held, {})._document_columns == {}
    assert whole._document_columns == {} and whole._document_definitions == []
    assert not any(c.value_labels for c in whole.table(CHECKS).columns)


def test_a_line_says_nothing_of_another_column_nor_how_a_number_is_made():
    known = told(plant(), line("rn_ct", "`rn_ct`: rounds run, 9 at most."))
    [invented] = held_to_words(known, loudness(), [], made(HEARD))
    assert invented.code == "number_invented"
    # Which rows are meant, or how they are counted, is the word's own to say.
    known = told(plant(), line("nz_lv", SAYS["en"]))
    quoted = made(HEARD, says_how="9 where nobody listened")
    [misquoted] = dc.held_to_words(known, loudness(), [], quoted)
    assert misquoted.code == "how_misquoted"


def test_a_code_a_line_tells_is_one_the_words_mean():
    word = DocumentDefinition(
        word="Strap changes", meaning="How often a strap was changed.", document_id="guide"
    )
    wrote = made("COUNT(checks.*) FILTER (WHERE checks.kd_cd = 'S')")
    [unsaid] = held_to_words(plant(), word, [], wrote)
    assert unsaid.code == "value_unsaid"
    known = told(plant(), line("kd_cd", "`kd_cd`: what was changed. R: a roller. S: a strap."))
    found = held_to_words(known, word, [], wrote)
    assert isinstance(found, ReadCalculation) and found.held is not None


JSON = column("read_js", "string", "attribute").model_copy(
    update={"json_fields": [JsonField(path=["nz_lv"], kind="number", seen=1)]}
)


@pytest.mark.parametrize(
    ("said", "beside", "is_told"),
    [
        # A name, and one written as one.
        (line("nz_lv", "How loud it ran."), [], True),
        (line("noise", "The `noise` is how loud it ran."), [], True),
        (line("noise", meaning="The `noise` of a check."), [], True),
        # A word of a sentence, which may say another thing by the same letters.
        (line("noise", "Noise is what the neighbours hear."), [], False),
        # Another name, another case of it, or a word that has it within.
        (line("nz", "How loud it ran."), [], False),
        (line("NZ_LV", "How loud it ran."), [], False),
        (line("nz_lv of a check", "`nz_lv` is how loud it ran."), [], False),
        # Another place has the name too, in any case, or as a field of a JSON column.
        (line("nz_lv", "How loud it ran."), [column("nz_lv", "bigint", "measure")], False),
        (line("nz_lv", "How loud it ran."), [column("NZ_LV", "bigint", "measure")], False),
        (line("nz_lv", "How loud it ran."), [JSON], False),
        # What a rule says of the rows it puts in a class is no word of the column.
        (line("nz_lv", "Not counted.", structure={"assigns": {"class": "-"}}), [], False),
    ],
)
def test_a_line_is_a_columns_where_nothing_else_can_be_meant(said, beside, is_told):
    others = [table("plant.runs", beside)] if beside else []
    found = columns_told(plant(*others), [said])
    assert [at for at, _ in found.items()] == ([(CHECKS, said.word)] if is_told else [])


def test_each_document_says_it_in_its_own_words_and_in_the_order_they_are_held():
    first, again = line("nz_lv", "How  loud\nit ran."), line("nz_lv", "9: nobody listened.")
    other = line("nz_lv", "The loudness, by ear.", document="notes")
    bare = line("rn_ct", meaning="Rounds run.")
    found = columns_told(plant(), [first, other, bare, again, first])
    assert found[NOISE] == [
        ColumnSaid("manual", "manual.md", "How loud it ran. 9: nobody listened."),
        ColumnSaid("notes", "notes.md", "The loudness, by ear."),
    ]
    assert found[CHECKS, "rn_ct"] == [ColumnSaid("manual", "manual.md", "Rounds run.")]
    assert columns_told(plant(), [other, first])[NOISE][0].document == "notes.md"


def shown(view: KnowledgeSnapshot, name: str = "nz_lv") -> dict[str, Any]:
    catalog = json.loads(dc.catalog_text(view).removeprefix("CATALOG "))
    return next(c for c in catalog["tables"][0]["columns"] if c["name"] == name)


def test_a_name_every_page_explains_does_not_fill_the_catalog():
    """The first sayings of it, one that several documents write alike once with all of them."""
    pages = [line("nz_lv", f"As heard on floor {n}.", document=f"page-{n}") for n in range(6)]
    copy = line("nz_lv", "As heard on floor 0.", document="copy")
    found = columns_told(plant(), [*pages, copy])[NOISE]
    first = [f"page-{n}" for n in range(MOST_SAID)]
    assert [said.document_id for said in found] == [*first, "copy"]
    listed = shown(told(plant(), *pages, copy))["document_says"]
    assert len(listed) == MOST_SAID
    assert listed[0] == {"document": "page-0.md, copy.md", "says": "As heard on floor 0."}


@pytest.mark.parametrize(
    ("words", "kept"),
    [
        ("음" * SHOWN, "음" * SHOWN),
        # A number and a code the end falls in are said by neither half.
        ("a " * (SHOWN // 2 - 1) + "9.25 is loud.", "a " * (SHOWN // 2 - 1) + "…"),
        ("a " * (SHOWN // 2 - 1) + "RX-7", "a " * (SHOWN // 2 - 1) + "…"),
        ("음" * (SHOWN + 1), "음" * SHOWN + "…"),
    ],
)
def test_a_line_that_goes_on_is_cut_and_says_so(words, kept):
    [said] = columns_told(plant(), [line("nz_lv", words)])[NOISE]
    assert said.says == kept


def test_it_stands_beside_what_the_catalog_and_the_source_say_and_in_the_place_of_neither():
    view = plant(source_description="Noise in decibels.")
    known = told(view, line("nz_lv", SAYS["en"]), line("nz_lv", "By ear.", document="notes"))
    assert shown(known) == shown(view) | {
        "document_says": [
            {"document": "manual.md", "says": SAYS["en"]},
            {"document": "notes.md", "says": "By ear."},
        ]
    }
    assert shown(known)["source_says"] == "Noise in decibels."
    assert shown(known, "rn_ct") == shown(view, "rn_ct")
    # The two differ here: the reading is told to choose neither.
    [rule] = [p for p in text("knowledge/calculation/system").split("\n\n") if "document_says" in p]
    assert "you do not choose between them: ask in `missing`" in rule


def test_nothing_of_it_is_stored_or_sent_nor_left_in_a_view_made_of_another():
    view = plant()
    known = told(view, line("nz_lv", SAYS["en"]))
    assert known is not view and view._document_columns == {}
    assert known.model_dump_json() == view.model_dump_json()
    assert KnowledgeSnapshot.model_validate_json(known.model_dump_json())._document_columns == {}
    # A view made again holds what its own documents say, and none of the one before.
    assert with_columns_told(known, {})._document_columns == {}
    assert told(known, line("rn_ct", "Rounds.")).__dict__ == view.__dict__
    assert [*told(known, line("rn_ct", "Rounds."))._document_columns] == [f"{CHECKS}.rn_ct"]
    assert fitted_catalog(with_columns_told(known, {})).text == fitted_catalog(view).text


def test_a_view_is_told_of_the_columns_it_holds_and_of_no_other():
    """Whichever definitions it was given: a line of a column that is not there is not kept."""
    whole = plant()
    view = whole.model_copy()
    view._document_definitions = of_their_columns(whole, [line("nz_lv", "By ear."), loudness()])
    assert [d._of_column for d in view._document_definitions] == [NOISE, None]
    assert [*told_in_view(view)._document_columns] == [f"{CHECKS}.nz_lv"]
    [checks] = view.tables
    left = [c for c in checks.columns if c.name != "nz_lv"]
    without = view.model_copy(update={"tables": [checks.model_copy(update={"columns": left})]})
    assert told_in_view(without)._document_columns == {}


# What came about on each day, or stood at its end, as the manual says of the column.
DAY_BY_DAY = {
    "en": ("Runs", "How often the belts ran.", "`rn_ct`: how often it ran on that day alone."),
    "ko": ("가동 횟수", "벨트가 돌아간 횟수.", "`rn_ct`: 그날 하루에 돌아간 횟수."),
    "ja": ("稼働回数", "ベルトが動いた回数。", "`rn_ct`：その日一日に動いた回数。"),  # noqa: RUF001
}


@pytest.mark.parametrize("language", DAY_BY_DAY)
def test_a_line_that_says_a_number_is_each_days_own_has_its_days_added_up(language):
    word, says, of_column = DAY_BY_DAY[language]
    days = table(
        "plant.days",
        [
            column("belt_id", "string", "identifier"),
            column("ran_on", "date", "time", label="Day"),
            column("rn_ct", "bigint", "measure", label="rn_ct"),
            column("st_ct", "bigint", "measure", label="st_ct"),
        ],
        role="snapshot",
        grain_columns=["ran_on", "belt_id"],
        time_character="periodic",
        key_columns=["belt_id", "ran_on"],
        key_verified=True,
    )
    view, d = snapshot([days]), DocumentDefinition(word=word, meaning=says, document_id="guide")
    quote = of_column.partition("`" + "rn_ct`")[2].lstrip(":： ")  # noqa: RUF001
    total = made("SUM(days.rn_ct)", days_added=quote)
    assert {f.code for f in held_to_words(view, d, [], total)} == {"days_added"}
    known = told(view, line("rn_ct", of_column))
    found = held_to_words(known, d, [], total)
    assert isinstance(found, ReadCalculation) and found.held is not None
    assert f"days.rn_ct: {quote}" in found.grounds
    # Said of another column it is no word of this one.
    other = told(view, line("st_ct", of_column.replace("rn_ct", "st_ct")))
    assert {f.code for f in held_to_words(other, d, [], total)} == {"days_added"}
