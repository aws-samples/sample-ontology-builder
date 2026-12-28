"""A document's calculations read with what the documents say of the columns by their names
(application/documents/calculation_readings.py, core/knowledge/columns_told.py): whose words
they are is kept with what is read, and what another says of a column since is read again."""

import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    save_analysis,
)
from application.documents.statement_bearings import bearings_key
from application.knowledge.document_definitions import counted_with
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    held_in_view,
)

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import asking, published, registered, ruled, said, unplaced
from test_query_semantics import column, snapshot, table

KNOWN = snapshot(
    [
        table(
            "dw.checks",
            [
                column("nz_lv", "bigint", "measure"),
                column("rn_ct", "bigint", "measure"),
                column("kd_cd", "string", "code"),
                column("hd_at", "timestamp", "time"),
            ],
        )
    ]
)
# A figure of the guide's, and what a manual says of the column it is read of.
WORDS = {
    "en": ("Loudness", "How loud the belts ran.", "`nz_lv`: how loud it ran. 9: nobody listened."),
    "ko": ("소음도", "벨트 소리의 크기.", "`nz_lv`: 소리의 크기. 9는 아무도 듣지 않음."),
    "ja": ("騒音度", "ベルトの音の大きさ。", "`nz_lv`：音の大きさ。9は誰も聞いていない。"),  # noqa: RUF001
}
WORD, SAYS, NOISE = WORDS["en"]
HEARD = {"table": "dw.checks", "column": "nz_lv", "op": "!=", "value": "9"}


@pytest.fixture
def reader() -> CalculationReader:
    documents = InMemoryDocumentRepository()
    for document in ("guide", "manual"):
        documents.put_new(published(document))
    found = CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)
    for document in ("guide", "manual"):
        ruled(found, document, {})
    return found


def loudness(word: str = WORD, says: str = SAYS, **more: Any) -> DocumentDefinition:
    return said(word, says, candidate_id=f"f-{word}", **{"kind": "metric", **more})


def line(says: str = NOISE, document: str = "manual", name: str = "nz_lv") -> DocumentDefinition:
    read = {"mapped": True, "table": "dw.checks", "column": name}
    of = {"document_id": document, "document_name": f"{document}.md", "quotes": [says]}
    return said(name, says, structure=read, candidate_id=f"l-{document}-{name}", **of)


def of_column(d: DocumentDefinition, name: str = "nz_lv", value: str = "9") -> ReadCalculation:
    """What `d` was read as: the rows whose column does not say so."""
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    rows = HEARD | {"column": name, "value": value}
    whole = {"kind": "condition", "table": "dw.checks", "whole": True, "condition": rows}
    return ReadCalculation(held={**of, **whole}, written_with={}, checks=module.dc.CHECKS)


def reads(monkeypatch, *each: ReadCalculation | tuple[str, str]) -> list[str]:
    """The catalogs a model was shown, in turn: each time it reads the next, the last ever
    after."""
    shown: list[str] = []

    def read(_client, _model, _snapshot, d, _others, catalog, _rules):
        shown.append(catalog)
        now = each[min(len(shown), len(each)) - 1]
        return of_column(d, *now) if isinstance(now, tuple) else now

    monkeypatch.setattr(module.dc, "read", read)
    return shown


IT = ("nz_lv", "9")


@pytest.mark.parametrize("lang", WORDS)
def test_what_a_document_says_of_a_column_is_shown_and_kept_as_what_it_is_taken_from(
    reader, monkeypatch, lang
):
    """Who may not read the manual is not given a figure that is computed by its words."""
    word, says, noise = WORDS[lang]
    read = {"mapped": True, "table": "dw.checks", "conditions": [HEARD]}
    d, told = loudness(word, says, structure=read, usable=True), line(noise)
    shown = reads(monkeypatch, IT)
    [found] = reader(KNOWN, [d], registered([d, told]))
    assert len(shown) == 1 and f'"says": "{noise}"' in shown[0] and '"manual.md"' in shown[0]
    held = found.calculation
    assert held.held is not None and held.taken_from == ["manual"]
    assert held.rules_of == {"guide": 1, "manual": 1} and held.rules_in["manual"] == "a" * 64
    # Read once more, no model is asked, and it is what it was.
    [again] = reader(KNOWN, [d], registered([d, told]))
    assert len(shown) == 1 and again.calculation == held

    def given(*documents: str) -> DocumentDefinition:
        _, theirs = held_in_view(KNOWN, [found], whole=False, reads=documents.__contains__)
        return theirs[0]

    assert given("guide", "manual").calculation == held
    assert given("guide").calculation is None


@pytest.mark.parametrize(
    ("lines", "read_of", "taken"),
    [
        ([line(document="notes"), line()], "nz_lv", ["manual", "notes"]),
        # Its own document says the same, or the calculation reads another column.
        ([line(), line(document="guide")], "nz_lv", []),
        # Its own says what the column is, and not that a value of it is no measure.
        ([line(), line("`nz_lv`: how loud it ran.", "guide")], "nz_lv", ["manual"]),
        (
            [line(document="notes"), line("`nz_lv`: how loud.", "guide"), line()],
            "nz_lv",
            ["manual", "notes"],
        ),
        ([line()], "rn_ct", []),
        ([line(name="rn_ct"), line()], "rn_ct", ["manual"]),
        ([], "nz_lv", []),
    ],
)
def test_it_is_taken_from_the_documents_that_say_of_a_column_what_its_own_does_not(
    reader, monkeypatch, lines, read_of, taken
):
    reader.documents.put_new(published("notes"))
    ruled(reader, "notes", {})
    d = loudness()
    reads(monkeypatch, (read_of, "9"))
    stated = [d, *(own for own in lines if own.document_id == "guide")]
    [found, *_] = reader(KNOWN, stated, registered([d, *lines]))
    assert found.calculation.taken_from == taken
    assert found.calculation.rules_of == dict.fromkeys(["guide", *taken], 1)


def test_one_read_before_its_own_document_s_rules_keeps_whose_words_it_is_taken_from(
    reader, monkeypatch
):
    ruled(reader, "guide", {"It is read aloud.": WORD}, SAYS)
    reader.files.items.pop(bearings_key("p", "guide", 1))
    d = loudness()
    reads(monkeypatch, IT)
    [found] = reader(KNOWN, [d], registered([d, line()]))
    assert found.calculation.rules_of == {} and found.calculation.taken_from == ["manual"]
    [found] = reader(KNOWN, [d], registered([d]))
    assert found.calculation.taken_from == []


@pytest.mark.parametrize("part", ["hour_of_day", "day_of_week", "date"])
def test_what_a_document_says_of_a_date_is_said_of_every_part_of_it(reader, monkeypatch, part):
    """An hour is read of the date the manual says the clock of: it is taken from the manual, and
    is read again where that says something else of the date."""
    d, told = loudness(), line("`hd_at`: when it was heard, by the belt's own clock.", name="hd_at")
    reads(monkeypatch, (f"hd_at.{part}", "9"))
    [found] = reader(KNOWN, [d], registered([d, told]))
    assert found.calculation.taken_from == ["manual"]
    [alone] = reader(KNOWN, [d], registered([d, line()]))
    assert alone.calculation.taken_from == []
    manual = published("manual")
    for said_of, starts in ((told, True), (line(), False)):
        records = registered([found, said_of])
        assert ("guide" in counted_with(records, manual, KNOWN, unplaced)) is starts


@pytest.mark.parametrize("why", ["turned down", "unread", "no document"])
def test_a_line_nobody_may_use_is_shown_to_no_reading(reader, monkeypatch, why):
    """Someone decided against it, or its document is not read, or is there no longer."""
    d, told = loudness(), line(document="notes" if why == "no document" else "manual")
    if why == "unread":
        now = published("manual").model_copy(update={"status": "analyzing"})
        reader.documents.put(now)
    shown = reads(monkeypatch, IT)
    records = registered([d, told], *([told.candidate_id] if why == "turned down" else []))
    [found] = reader(KNOWN, [d], records)
    assert "document_says" not in shown[0] and found.calculation.taken_from == []


# A figure that names a column, and what two dictionaries each say of that one.
TWICE = {
    "en": ("Loudness = AVG(nz_lv)", "`nz_lv`: how loud it ran.", "`nz_lv`: noise heard, 1 to 5."),
    "ko": ("소음도 = AVG(nz_lv)", "`nz_lv`: 소리의 크기.", "`nz_lv`: 들린 소음(1~5)."),
    "ja": ("騒音度 = AVG(nz_lv)", "`nz_lv`: 音の大きさ。", "`nz_lv`: 聞こえた騒音(1~5)。"),
}


@pytest.mark.parametrize("lang", TWICE)
def test_a_column_two_documents_say_in_their_own_words_is_one(reader, monkeypatch, lang):
    """The figure that names it is read with what both say, and is none of a divided word."""
    says, one, other = TWICE[lang]
    d, own, theirs = loudness(WORDS[lang][0], says), line(one, "guide"), line(other)
    given: list[Any] = []

    def read(_client, _model, _snapshot, d, others, catalog, _rules):
        stated = [p.meaning for o in others for p in o.parts]
        given.append((stated, [says in catalog for says in (one, other)]))
        return of_column(d, *IT)

    monkeypatch.setattr(module.dc, "read", read)

    def read_with(theirs: DocumentDefinition) -> ReadCalculation:
        found = reader(KNOWN, [d, own], registered([d, own, theirs]))[0].calculation
        assert found is not None
        return found

    assert read_with(theirs).held is not None
    assert given == [([one, other], [True, True])]
    # Not where one says how it is computed, or was read to another figure than the other.
    otherwise = ReadCalculation(why="open", otherwise=["guide"])
    for more in ({"formula": "nz_lv = rn_ct / 2"}, {"calculation": otherwise}):
        apart = read_with(theirs.model_copy(update=more))
        assert (apart.held, apart.why, apart.detail) == (None, "ambiguous_dependency", ["nz_lv"])
    assert len(given) == 1


def again(reader: CalculationReader, document: str, sha256: str = "a" * 64) -> None:
    """The document analysed once more, of the same file or another."""
    now = {"analysis_version": 2, "sha256": sha256}
    reader.documents.put(published(document).model_copy(update=now))
    save_analysis(
        reader.files,
        load_analysis(reader.files, "p", document, 1).model_copy(update={"version": 2}),
    )
    bearings = reader.files.get_json(bearings_key("p", document, 1))
    reader.files.put_json(
        bearings_key("p", document, 2),
        bearings.replace('"analysis_version":1', '"analysis_version":2'),
    )


OTHER = "`nz_lv`: the number of the next belt."


@pytest.mark.parametrize(
    ("changed", "stands"), [(None, True), ("again", True), ("file", False), ("new", False)]
)
def test_what_was_held_by_a_line_stands_while_its_document_is_what_it_was(
    reader, monkeypatch, changed, stands
):
    """Read again it holds nothing: by a slip where nothing has changed, and because the column
    is another thing where the manual is."""
    d, told = loudness(), line()
    reads(monkeypatch, IT)
    [first] = reader(KNOWN, [d], registered([d, told]))
    if changed in ("again", "file"):
        again(reader, "manual", "a" * 64 if changed == "again" else "b" * 64)
        told = line(OTHER if changed == "file" else NOISE)
    lines = [told]
    if changed == "new":  # one the first reading had not seen says it now
        reader.documents.put_new(published("notes"))
        ruled(reader, "notes", {})
        lines.append(line(OTHER, "notes"))
    reads(monkeypatch, asking("other"))
    reader.model = "another"  # nothing kept of it is found
    [found] = reader(KNOWN, [first], registered([first, *lines]))
    assert (found.calculation.held is not None) is stands


@pytest.mark.parametrize("lines", [[], [line()], [line(), line("`rn_ct`: rounds.", name="rn_ct")]])
def test_another_figure_is_news_where_a_line_is_new_and_none_where_nothing_is(
    reader, monkeypatch, lines
):
    d = loudness()
    reads(monkeypatch, ("rn_ct", "9"))
    [first] = reader(KNOWN, [d], registered([d, *lines[:1]]))
    reads(monkeypatch, IT)
    reader.model = "another"
    [found] = reader(KNOWN, [first], registered([first, *lines]))
    is_new = len(lines) == 2
    assert found.calculation.held["condition"]["column"] == ("nz_lv" if is_new else "rn_ct")
    assert (found.calculation.read_anew is None) is is_new


def test_a_document_that_says_what_a_column_is_starts_the_figures_it_may_change():
    """Those that read the column, and those nothing is held of: what it is may be all they ask."""
    manual, d = published("manual"), loudness()

    def starts(d: DocumentDefinition, *lines: DocumentDefinition) -> bool:
        return "guide" in counted_with(registered([d, *lines]), manual, KNOWN, unplaced)

    of_noise, of_rounds = (
        d.model_copy(update={"calculation": of_column(d, name)}) for name in ("nz_lv", "rn_ct")
    )
    assert starts(d, line()) and starts(of_noise, line()) and not starts(of_rounds, line())
    # What it says of a word, or another document of the column, changes neither.
    crate = said("Crate", "What belts are kept in.", document_id="manual", candidate_id="c")
    assert not starts(d, crate) and not starts(of_noise, crate, line(document="notes"))
