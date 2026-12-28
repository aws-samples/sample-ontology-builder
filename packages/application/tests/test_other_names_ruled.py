"""What a document says of a word by another name of it (core.documents.other_names), where that
word's calculation is read: the name's own sentence and its rules are the word's. No model is
asked."""

import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import load_analysis, save_analysis
from core.documents.model import StatementShape
from core.knowledge.document_definitions import DocumentDefinition

sys.path.insert(0, str(Path(__file__).parent))
from test_calculation_readings import (
    FAR_ROWS,
    KNOWN,
    definition,
    published,
    reader,
    registered,
    ruled,
    said,
    summed,
)

__all__ = ["reader"]


class Names(NamedTuple):
    # A word, its short name, and the two written as one.
    word: str
    short: str
    both: str
    # What the guide says of the word, of its short name, and of the two as one.
    what: str
    how: str
    among: str
    # A rule it has of the short name: which moves are not counted.
    never: str
    # A memo's rule of it by the short name.
    memo: str


NAMES = {
    "en": Names(
        "Reach of a crew",
        "ROC",
        "Reach of a crew (ROC)",
        "How far the moves of a crew go.",
        "The ROC of a house is the plain average of its crews' own averages.",
        "One of the four figures of the monthly sheet.",
        "A crew in training is left out of it.",
        "From May the ROC is told in metres.",
    ),
    "ko": Names(
        "조별 도달거리",
        "조도",
        "조별 도달거리(조도)",
        "한 조의 이동이 간 거리이다.",
        "한 지점의 조도는 조마다 낸 평균을 다시 평균한 값이다.",
        "월간표에 적는 네 수 가운데 하나이다.",
        "교육 중인 조는 여기에서 뺀다.",
        "5월부터 조도는 미터로 적는다.",
    ),
    "ja": Names(
        "組別到達距離",
        "組到",
        "組別到達距離(組到)",
        "一つの組の移動が進んだ距離である。",
        "支店の組到は、組ごとに出した平均をさらに平均した値である。",
        "月次表に載せる四つの数の一つである。",
        "訓練中の組はここから除く。",
        "5月から組到はメートルで記す。",
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", NAMES)


def guide(reader: CalculationReader, n: Names, *, named: bool = True, one: bool = True) -> None:
    """A guide that says the word in one place, its short name in another with a rule of that, and
    the two as one in a third (`one`: or the second gives the word for its name); the first gives
    the word its short name (`named`)."""
    ruled(reader, "guide", {n.never: n.short})
    analysis = load_analysis(reader.files, "p", "guide", 1)
    [of_short, rule] = analysis.statements

    def says(at: str, term: str, text: str, *names: str) -> Any:
        quoted = of_short.evidence.model_copy(update={"quote": text, "end": len(text)})
        shape = StatementShape(synonyms=[*names])
        more = {"id": at, "term": term, "text": text, "evidence": quoted, "shape": shape}
        return of_short.model_copy(update=more)

    those = [
        says("w1", n.word, n.what, *([n.short] if named else [])),
        says("s0", n.short, n.how, *([] if one else [n.word])),
        *([says("w2", n.both, n.among)] if one else []),
        rule.model_copy(update={"shape": StatementShape(negated=True)}),
    ]
    save_analysis(reader.files, analysis.model_copy(update={"statements": those}))


def of(n: Names) -> list[DocumentDefinition]:
    each = ((n.word, n.what), (n.short, n.how), (n.both, n.among))
    return [
        definition(word, meaning=says).model_copy(update={"candidate_id": f"c{at}"})
        for at, (word, says) in enumerate(each)
    ]


def readings(monkeypatch) -> dict[str, dict[str, tuple[bool, bool]]]:
    """What each definition asked of a model was given, by its word: what each rule says, with
    whether it tells which rows the word counts and whether it is so whatever is asked."""
    given: dict[str, dict[str, tuple[bool, bool]]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given[d.word] = {r.says: (r.counts, r.always) for r in rules}
        return summed(d)

    monkeypatch.setattr(module.dc, "read", read)
    return given


@LANGUAGES
def test_what_is_said_of_a_word_by_its_other_name_is_said_of_it(reader, monkeypatch, lang):
    """A guide says what the reach of a crew is, and a chapter on that how the ROC of a house is
    made: read by its own sentence alone the word was another number (2026-12-28)."""
    n = NAMES[lang]
    guide(reader, n)
    given = readings(monkeypatch)
    each = of(n)
    records = registered(each)
    found = reader(KNOWN, each, records)
    of_it, never = (False, True), {n.never: (True, True)}
    assert given[n.word] == {n.how: of_it, n.among: of_it} | never
    # The two as one are among the definitions its short name is read beside, and no rule of it.
    assert given[n.short] == {n.what: of_it} | never
    assert given[n.both] == {n.what: of_it, n.how: of_it} | never
    # Its other names are kept with it: another document that says one of them is of it.
    kept = [sorted(d.calculation.of_words) for d in found]
    assert kept == [sorted((n.both, n.short)), [n.word], sorted((n.word, n.short))]
    # And the next registration asks no model.
    given.clear()
    assert reader(KNOWN, each, records) and given == {}


@LANGUAGES
def test_a_name_the_document_gives_it_once_is_none_of_it(reader, monkeypatch, lang):
    n = NAMES[lang]
    guide(reader, n, named=False)
    given = readings(monkeypatch)
    each = of(n)
    reader(KNOWN, each, registered(each))
    assert given[n.word] == {n.among: (False, False)}
    assert given[n.short] == {n.never: (True, True)}
    # A word that holds another is of that all the same, and is told what is ruled of that one.
    assert given[n.both] == dict.fromkeys((n.what, n.how, n.never), (False, False))


@LANGUAGES
def test_a_definition_of_the_name_that_someone_turned_down_says_nothing_of_the_word(
    reader, monkeypatch, lang
):
    n = NAMES[lang]
    guide(reader, n)
    given = readings(monkeypatch)
    each = of(n)
    [word, *_] = reader(KNOWN, each, registered(each, "c1"))
    assert given[n.word] == {n.among: (False, True)} and word.calculation.of_words == [n.both]
    # Another definition of that name, which nobody did, leaves it a name of the word.
    each.append(definition(n.short, meaning=n.memo).model_copy(update={"candidate_id": "c3"}))
    reader(KNOWN, each, registered(each, "c1"))
    assert given[n.word][n.never] == (True, True)


@LANGUAGES
def test_what_another_document_rules_of_it_by_that_name_is_ruled_of_it(reader, monkeypatch, lang):
    n = NAMES[lang]
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {n.memo: "Door"})
    given = readings(monkeypatch)
    [word, short, _] = of(n)
    records = registered([word, short])
    # The short name's own reading is given it either way.
    guide(reader, n, named=False, one=False)
    reader(KNOWN, [word, short], records)
    assert n.memo not in given[n.word] and n.memo in given[n.short]
    guide(reader, n, one=False)
    reader(KNOWN, [word, short], records)
    assert n.memo in given[n.word] and n.memo in given[n.short]


@LANGUAGES
@pytest.mark.parametrize("how", ["named", "named once", "turned down"])
def test_a_sentence_that_says_its_rows_whole_is_read_with_what_is_ruled_of_its_other_name(
    reader, monkeypatch, lang, how
):
    """One condition and no more, as "a long call: over 12 hours" is: what the document rules of
    it by the other name changes what is counted of it just as well."""
    n = NAMES[lang]
    guide(reader, n, named=how != "named once")
    given = readings(monkeypatch)
    _, short, _ = of(n)
    whole = said(n.word, n.what, structure=FAR_ROWS, usable=True)
    turned_down = ["c1"] if how == "turned down" else []
    reader(KNOWN, [whole, short], registered([whole, short], *turned_down))
    assert (n.word in given) is (how == "named")
    assert how != "named" or given[n.word][n.never] == (True, True)
