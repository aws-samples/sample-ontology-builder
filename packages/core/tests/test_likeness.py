"""Whether one text was written from another (core.knowledge.likeness): what is told, and that
the quick ways of telling it tell what the whole comparison does."""

import math
import random
from collections import Counter
from difflib import SequenceMatcher

import pytest

from core.knowledge.likeness import Names, Sentences, keeps, plain, says_name, taken_from

BOARD = "a vendor the purchasing board has approved at least one order of this year"
# Definitions of a project's own, written on one pattern.
PATTERN = [
    f"a data flow where the {of} is above the {limit} of its region"
    for of in ("volume", "error count", "latency", "retry rate", "queue", "fan-out", "backlog")
    for limit in ("median", "limit")
]


def documents(*said: str, others: list[str] | None = None) -> Sentences[str]:
    found: Sentences[str] = Sentences()
    for text in others or []:
        found.add(text)
    for text in said:
        found.add(text, text)
    return found


@pytest.mark.parametrize(
    "document, written, same",
    [
        # As it is, whatever its case, spacing and punctuation; and a word or two otherwise.
        (BOARD, f"{BOARD.upper()}.", True),
        (BOARD, "A vendor the purchasing board approved at least one order of in this year", True),
        (
            "이사회가 올해 한 번 이상 주문을 승인한 거래처",
            "이사회가 올해 한 번 이상 주문을 승인해 준 거래처를 말한다",
            True,
        ),
        (
            "購買委員会が今年一度でも注文を承認した取引先",
            "購買委員会が今年一度でも注文を承認したことのある取引先",
            True,
        ),
        # The same thing said in other words is another's sentence.
        (BOARD, "suppliers we have bought from since January", False),
        ("이사회가 올해 한 번 이상 주문을 승인한 거래처", "1월부터 우리가 물건을 산 곳", False),
        # Of too few letters to be told by them, unless it is said as it is.
        ("월 매출", "월 매출", True),
        ("월 매출", "연 매출", False),
    ],
)
def test_a_sentence_says_one_again_where_it_is_that_one_a_little_otherwise(document, written, same):
    assert documents(document).restated(written).whose == ([[document]] if same else [])


def test_what_many_sentences_share_says_none_of_them():
    """The pattern a project writes its definitions on; what one says on it is told still."""
    document = "a data flow where the backlog is above the quota of its tenant"
    known = documents(document, others=PATTERN)
    assert known.restated("a data flow where the size is above the target of its owner").whose == []
    again = "a data flow where its backlog is above the quota its tenant has"
    assert known.restated(again).whose == [[document]]


def test_a_sentence_written_from_one_beside_it_is_not_one_it_is_less_like():
    document, beside = BOARD, BOARD.replace("one order", "two orders")
    written = beside.replace("this year", "last year")
    known = documents(document)
    assert known.restated(written).whose == [[document]]
    assert known.restated(written, [beside]).whose == []
    # As it is in the document, it is the document's whatever is beside it.
    assert known.restated(document, [document]).whose == [[document]]


def test_a_name_is_said_where_a_sentence_is_that_name_and_nothing_else():
    known: Sentences[str] = Sentences()
    known.add("approved vendors of the board", "guide", name=True)
    assert known.restated("Approved vendors of the board.").whose == [["guide"]]
    assert known.restated("approved vendors of the board, and those we like").whose == []


def _words(r: random.Random, letters: str, few: int = 3, many: int = 9) -> str:
    return " ".join(
        "".join(r.choice(letters) for _ in range(r.randint(2, 6)))
        for _ in range(r.randint(few, many))
    )


def _changed(r: random.Random, text: str, letters: str) -> str:
    words = text.split()
    for _ in range(r.randint(0, 4)):
        at = r.randrange(len(words))
        how = r.random()
        if how < 0.4:
            words[at] = _words(r, letters, 1, 1)
        elif how < 0.7:
            words.insert(at, _words(r, letters, 1, 2))
        elif len(words) > 1:
            del words[at]
    return " ".join(words)


@pytest.mark.parametrize("letters", ["abcde", "가나다라마바", "あいうえお数量"])
def test_the_quick_ways_tell_what_the_whole_comparison_does(letters):
    r = random.Random(letters)

    def kept(document: str, written: str) -> bool:
        one, other = plain(document), plain(written)
        shorter = min(len(one), len(other))
        blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
        return 2 * sum(b.size for b in blocks if b.size >= min(3, shorter)) >= shorter

    def runs(letters: str) -> set[str]:
        return {letters[i : i + 3] for i in range(len(letters) - 2)}

    for _ in range(60):
        said = [_words(r, letters) for _ in range(r.randint(2, 14))]
        others = [_words(r, letters) for _ in range(r.randint(0, 8))]
        # Said many times, by whoever, a sentence is one.
        known = documents(*said, *said[:2], others=others * 2)
        held = {plain(text): text for text in said if len(plain(text)) >= 10}
        there = {*held, *(plain(text) for text in others if len(plain(text)) >= 10)}
        for _ in range(12):
            written = _changed(r, r.choice([*said, *others]), letters)
            assert keeps(said[0], written) == kept(said[0], written)
            its = plain(written)
            if its in {plain(text) for text in said} or len(its) < 10 or not held:
                continue
            rest = there - {its}
            within, count = Counter(run for text in rest for run in runs(text)), len(rest)

            def weighed(those: set[str], within=within, count=count) -> float:
                return sum(math.log(1 + count / max(1, within[run])) for run in those)

            of = runs(its)
            alike = {
                text: 2 * weighed(of & runs(text)) / (weighed(of) + weighed(runs(text)))
                for text in held
            }
            most = max(alike.values())
            nearest = {t for t, how in alike.items() if most >= 0.6 and how >= most - 1e-9}
            quoted = {
                text
                for text in held
                if len(text.encode()) >= 24
                and len(of & runs(text)) >= 0.9 * len(runs(text))
                and _said_in_order(text, its) >= 0.9 * len(text)
            }
            found = {
                held[plain(whose)] for alike in known.restated(written).whose for whose in alike
            }
            assert found == {held[text] for text in nearest | quoted}, written


def _said_in_order(one: str, other: str) -> int:
    blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 3)


QUOTES = {
    "en": (
        BOARD,
        "Used by the monthly report of the west region, which finance reads on Mondays. {}. "
        "Ask the data team before changing it.",
        "Our own list: {}, and those the regional office adds by hand once it has reviewed "
        "them with the auditors",
    ),
    "ko": (
        "이사회가 올해 한 번 이상 주문을 승인한 거래처",
        "서부 지역 월간 보고서에 쓰는 기준이며 재무팀이 매달 확인한다. {}. "
        "바꾸기 전에 데이터팀에 물어본다.",
        "우리 목록은 {}와 지역 사무소가 분기마다 감사인과 함께 검토한 뒤 "
        "손으로 더한 곳을 모두 포함한다",
    ),
    "ja": (
        "購買委員会が今年一度でも注文を承認した取引先",
        "西部地域の月次報告で使う基準で、財務チームが毎月確認する。{}。"
        "変更する前にデータチームに確認する。",
        "当社の一覧には{}と、地域事務所が四半期ごとに監査人と確認して"
        "手で追加した会社がすべて含まれる",
    ),
}


@pytest.mark.parametrize("lang", QUOTES)
def test_a_sentence_quoted_in_a_longer_text_is_said_there(lang):
    document, *forms = QUOTES[lang]
    known = documents(document, others=PATTERN)
    for form in forms:
        again = known.restated(form.format(document))
        assert again == ([[document]], True, {plain(document): [document]})
        assert known.restated(form.format("...")).whose == []
        # What stood there with the quote in it already was nobody's then, and is now.
        stood = form.format(document)
        assert known.restated(f"{stood} (checked)", [stood]).whose == []


@pytest.mark.parametrize(
    "lang, own",
    [("en", "Ask the buyers first."), ("ko", "먼저 물어보세요."), ("ja", "先に聞くこと。")],
)
def test_a_sentence_of_ones_own_beside_a_quote_is_ones_own_however_little_it_says(lang, own):
    document = QUOTES[lang][0]
    known = documents(document)
    quoting = f"{own} {document}{'。' if lang == 'ja' else '.'}"
    assert known.restated(quoting) == ([[document]], True, {plain(document): [document]})
    assert known.restated(own).whose == []
    # One of the document's, which it says beside the other, is not.
    whole = documents(quoting)
    assert whole.restated(quoting.replace(document, f"{document} (2)")).among is False


def test_each_sentence_of_a_document_is_told_by_itself_and_each_one_a_text_says():
    first = "Vendors are reviewed each spring by two members of the board."
    last = "The list is kept by the office of the secretary and sent to every branch."
    guide, fee = f"{first} {BOARD}. {last}", "a fee is what a branch pays for its counter"
    known = documents(guide, fee)
    assert known.restated(f"{BOARD}.").whose == [[guide]]
    said = known.restated(f"{fee} each month. {last}")
    assert (sorted(said.whose), said.among) == ([[guide], [fee]], False)
    said = known.restated(f"Ours alone, whoever may ask for it. {fee} each month. {last}")
    assert (sorted(said.whose), said.among) == ([[guide], [fee]], True)


def test_what_is_said_of_a_document_among_other_words_is_kept_as_it_was_and_as_it_is():
    """Each by its letters, to be told again from either; and one whose words are all over the
    text is what the whole of it was written from."""
    ours = "Finance reads this list on the first Monday of each month."
    mended = "At least one order of this year has been approved by the purchasing board"
    known = documents(BOARD)
    again = known.restated(f"{ours} {mended}.")
    assert (again.whose, again.among) == ([[BOARD]], True)
    assert again.said == {plain(BOARD): [BOARD], plain(mended): [BOARD]}
    halves = "at least one order of this year. A vendor the purchasing board has approved"
    assert known.restated(halves) == ([[BOARD]], False, {})


def test_a_few_words_in_a_longer_text_are_no_quote():
    known = documents("the west region", "월 매출")
    assert (
        known.restated("The report of the west region, as finance reads it on Mondays").whose == []
    )
    assert known.restated("월 매출에서 취소한 주문을 빼고 다시 더한 금액이다").whose == []


@pytest.mark.parametrize(
    "name, text, said",
    [
        ("Zone sales", "zone  sales (to date)", True),
        ("rate", "separate counts", False),
        ("rate", "rates by region", False),
        ("Rate", "Rate: by region", True),
        # A language that writes its particles on goes on after the name, not before it.
        ("순매출", "순매출의 성공률", True),
        ("매출", "순매출의 성공률", False),
        ("売上", "純売上の合計", True),
        ("", "anything", False),
    ],
)
def test_a_name_is_said_in_a_text_as_a_word_of_it(name, text, said):
    assert says_name(name, text) is said
    names: Names[str] = Names()
    names.add(name, "guide")
    assert bool(list(names.said_in(text))) is said


@pytest.mark.parametrize(
    "written, taken",
    [
        ("approved orders", True),
        ("Approved: ORDERS!", True),
        ("approved by us", True),  # "approved" of twelve letters
        ("approved, but wrongly so", False),  # "approved" of twenty
        ("orders wanted", True),  # six letters of twelve, and no more
        ("orders wanted!!!", True),
        ("orders wanted now", False),
        ("the", True),
        ("no", False),
        ("sale", False),
        # Each letter of it is in the text, in its order, and no three of them together.
        ("a n o s a a d o e o h e", False),
        ("", False),
        ("...", False),
    ],
)
def test_what_is_written_in_a_text_s_own_words(written, taken):
    text = "a vendor whose orders the board has approved at least once this year"
    assert taken_from(text, written) == taken


def test_a_long_reading_is_compared_letter_by_letter_too():
    """Python's own comparison leaves out of a long text the letters it holds often."""
    told = " ".join(f"{n} orders of the region were approved" for n in range(100, 110))
    assert len(plain(told)) > 200
    assert taken_from(told, told) and taken_from(f"{told} and paid", told)
