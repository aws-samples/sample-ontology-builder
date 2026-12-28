"""What a document says of a word that is so whatever is asked, where the readings of its
calculation leave it to whoever asks (application/documents/calculation_readings.py): which kept
readings are read again for it, and what is told beside the number."""

import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import load_analysis, save_analysis
from core.documents.model import DocumentStatement, StatementShape
from core.knowledge.document_definitions import ReadCalculation
from core.knowledge.model import STORED

sys.path.insert(0, str(Path(__file__).parent))
from test_calculation_readings import KNOWN, definition, reader, registered, ruled, summed

__all__ = ["reader"]

# A word, a rule of which rows it does not count, one of which it does, and another sentence of
# its page that says what the word is.
OF_THE_WORD = {
    "en": (
        "Reach",
        "A move of a crew in training has no reach.",
        "Every move of a full crew has one.",
        "The reach of a week is the reaches of its days added up.",
    ),
    "ko": (
        "도달거리",
        "교육 중인 조의 이동에는 도달거리가 없다.",
        "정원이 찬 조의 이동에는 모두 있다.",
        "한 주의 도달거리는 날마다의 도달거리를 더한 값이다.",
    ),
    "ja": (
        "到達距離",
        "訓練中の組の移動には到達距離がない。",
        "定員がそろった組の移動にはすべてある。",
        "一週間の到達距離は、毎日の到達距離を足した値である。",
    ),
}


def of_the_word(reader: CalculationReader, lang: str, *, negated: bool = True) -> str:
    """A guide that says those of the word, the first as something that is not so (`negated`)."""
    word, never, counted, of_a_week = OF_THE_WORD[lang]
    ruled(reader, "guide", {never: word, counted: word})
    analysis = load_analysis(reader.files, "p", "guide", 1)
    [defining, *rules] = analysis.statements
    another = DocumentStatement.model_validate(
        defining.model_dump() | {"id": "s9", "text": of_a_week}, context=STORED
    )
    shaped = rules[0].model_copy(update={"shape": StatementShape(negated=negated)})
    those = [defining, another, shaped, *rules[1:]]
    save_analysis(reader.files, analysis.model_copy(update={"statements": those}))
    return word


@pytest.mark.parametrize("lang", OF_THE_WORD)
def test_a_reading_kept_with_one_left_unasked_is_read_again_and_no_other(reader, monkeypatch, lang):
    """What is kept is found by what it was read with, as before: those that left none are not
    read again, and those that did are, once."""
    word, never, counted, of_a_week = OF_THE_WORD[lang]
    mine = definition(word).model_copy(update={"candidate_id": "c0"})
    records = registered([mine])
    says: dict[str, Any] = {}
    given: list[list[tuple[str, bool]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given.append([(r.says, r.always) for r in rules])
        return summed(d, **says)

    monkeypatch.setattr(module.dc, "read", read)

    def left() -> tuple[int, list[str]]:
        """How many readings were made for it, and what is told beside the number."""
        given.clear()
        [found] = reader(KNOWN, [mine], records)
        kept = found.calculation
        assert kept.held is not None and kept.asked == kept.left_again == []
        return len(given), [r.says for r in kept.not_in_it]

    # As it was read before any reading was asked: the first two of the page's are such rules.
    of_the_word(reader, lang)
    says["asked"] = [2, 3]
    assert left() == (1, [never, counted])
    assert given == [[(of_a_week, True), (never, True), (counted, False)]]
    # Kept so, it is read again; one that was asked, and left it all the same, is not.
    says["left_again"] = [2]
    assert left() == (1, [never, counted])
    assert left() == (0, [never, counted])
    # A sentence that says what the word is has no other place it is told in.
    [at] = [k for k in reader.files.items if "/calculations/" in k]
    kept = ReadCalculation.model_validate_json(reader.files.get_json(at), context=STORED)
    for asked, again, expected in (
        ([3], [], (0, [counted])),
        ([1], [], (1, [never, counted])),
        ([1, 3], [1], (0, [of_a_week, counted])),
        ([1, 2], [2], (1, [never, counted])),
    ):
        now = kept.model_copy(update={"asked": asked, "left_again": again})
        reader.files.put_json(at, now.model_dump_json())
        assert left() == expected, (asked, again)
    # Of a rule that says of nothing that it is not so, no reading is asked, whatever was kept:
    # it is found where it was, for what the mark says is no part of what a reading is kept by.
    reader.files.put_json(at, kept.model_copy(update={"left_again": []}).model_dump_json())
    of_the_word(reader, lang, negated=False)
    assert left() == (0, [never, counted])
    assert [k for k in reader.files.items if "/calculations/" in k] == [at]


@pytest.mark.parametrize("lang", OF_THE_WORD)
def test_what_is_so_of_a_word_is_not_said_to_be_so_of_one_that_holds_it(reader, monkeypatch, lang):
    """The rules of Reach are read with "Reach of a crew" too, which may be made another way: what
    is always so is so of the word it is said of."""
    word, never, counted, of_a_week = OF_THE_WORD[lang]
    longer = f"{word} 2"
    given: dict[str, dict[str, bool]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given[d.word] = {r.says: r.always for r in rules}
        return summed(d)

    monkeypatch.setattr(module.dc, "read", read)
    of_the_word(reader, lang)
    both = [
        definition(w).model_copy(update={"candidate_id": f"c{n}"})
        for n, w in enumerate((word, longer))
    ]
    reader(KNOWN, both, registered(both))
    assert given[word] == {of_a_week: True, never: True, counted: False}
    assert given[longer][never] is False and True not in given[longer].values()
