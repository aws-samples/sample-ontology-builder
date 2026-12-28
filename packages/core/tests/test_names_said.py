"""Where a text says any of many names (core.query.names_said): what looking for each alone finds,
at one pass of the text; a Latin name as a word of its own, a short code only as it is written."""

import random
import re

from core.query.linking import said
from core.query.names_said import Names, said_alone, said_at, spellings


def test_any_of_many_names_is_said_where_one_of_them_is():
    """One pass of a text finds what reading each name apart does, in every alphabet, however
    it is spaced and whatever stands beside it."""
    chance = random.Random(20261224)
    letters = ["ab", "abz0", "가나다", "店東ア", "éß", "a가", "b.+(|[-^$\\"]
    gaps = ["", "", " ", "  ", "\u3000", "\n", "\x1f", "\xa0", "\u200b", "-"]
    beside = ["", " ", "은", "의", "は", "s", "9", "(", ".", "z", "\0", "B"]

    def word() -> str:
        of = chance.choice(letters)
        return "".join(
            chance.choice(of) + (" " if chance.random() < 0.1 else "")
            for _ in range(chance.randint(1, 7))
        )

    def written(some: str) -> str:
        spaced = "".join(
            c + (chance.choice(gaps) if chance.random() < 0.2 else "")
            for c in some
            if not c.isspace() or chance.random() < 0.5
        )
        return chance.choice([some, some.upper(), spaced])

    def alone(name: str, text: str) -> bool:
        name = " ".join(name.lower().split())
        if re.search("[가-힣店東ア]", name):
            return said(name, text)  # as a question says a term's word
        apart = r"\s+".join(re.escape(part) for part in name.split(" "))
        return re.search(rf"(?<![a-z0-9éß]){apart}(?![a-z0-9éß])", text) is not None

    found = 0
    for _ in range(6000):
        words = [word() for _ in range(chance.randint(0, 6))]
        near = [*words, word(), word()]
        text = "".join(
            chance.choice(beside) + written(chance.choice(near)) + chance.choice(beside)
            for _ in range(chance.randint(0, 3))
        )
        # One line of text: `said` finds a name of two words as it is spaced.
        text = re.sub(r"[^\S ]+| {2,}", " ", text)
        names, each = Names(words), any(alone(w, text.lower()) for w in words)
        assert names.said(text) == each == bool(names.places(text)), (words, text)
        assert names.said_in([text, "?"]) == ({text} if each else set())
        found += each
    assert 1000 < found < 4500
    # Each beginning the next, however many: no pattern is too deep to be read.
    nested = Names("점" * n for n in range(5, 900))
    assert nested.said("본" + "점" * 5) and not nested.said("점" * 4 + "본")


def test_a_name_is_said_as_its_letters_are_written():
    names = Names({"west", "köln", "hr", "제주", "제주 본점", "sales"}, codes={"IN", "NO", "Busan"})
    for text in (
        "The lowest price of Westminster", "Kölner Dom", "chrome", "presales", "xbusan",
        "The amount of orders in the shop; no return is counted, INTL ones are", "제 주문",
    ):  # fmt: skip
        assert not names.said(text) and names.places(text) == [], text
    for text, said_there in {
        "Sales of the WEST coast": ["Sales", "WEST"],
        "HR은 KÖLN에": ["HR", "KÖLN"],
        "Orders of IN alone, not (NO)": ["IN", "NO"],
        "busan's 제주도 점포": ["busan", "제주"],
        "제주본점, 제주  본점": ["제주", "제주본점", "제주  본점"],
        "net\nsales": ["sales"],
    }.items():
        assert names.said(text)
        assert {text[a:b] for a, b in names.places(text)} == set(said_there), text
    assert names.named(" Sales ") and names.named("제주본점") and not names.named("제주점")
    assert not Names([]).said("anything") and not Names({" "}, {""}).said(" ")


def test_a_name_written_onto_more_letters_is_a_part_of_a_longer_word():
    names = Names({"영업", "제주점", "sales"})
    assert all(names.joined(w) for w in ("영업일", "영업이익률", "월 영업일", "신영업"))
    assert not any(
        names.joined(w) for w in ("영업", "영업 부서", "제주점 할인", "Sales day", "Sales팀")
    )
    assert not names.joined("영업일의 영업 부서")
    assert said_at("영업일", "영업일은 월 영업일 수, 영업 일정") == [(0, 3), (7, 10)]
    assert said_at("영업 이익", "총 영업이익과 영업  이익") == [(2, 6), (8, 14)]


def test_a_name_that_is_only_a_part_of_a_longer_one_is_not_what_a_text_says():
    """A written-off repair is not said to be "off", nor "손실처리한" to be "처리": each name is
    another, whether a text writes it in one word or in two, and of one or of many."""
    names = {"off", "written-off", "Refund", "Loss", "처리", "손실 처리", "취소", "기 취소"}
    names |= {"処理", "貸倒 処理", "\uff76\uff70\uff84\uff9e"}
    for text, said_there in {
        "the written-off repairs, one WRITTEN  OFF late": {"writtenoff"},
        "called off, then writtenoff": {"off", "writtenoff"},
        "Refunds of a month, prefunded, offered": {"refunds"},
        "LOSSES, and no Lossless one": {"losses"},
        "손실 처리한 수리와 손실처리된 수리": {"손실처리"},
        "처리한 뒤에 손실 처리한 수리": {"처리", "손실처리"},
        "기취소한 건": {"기취소"},
        "취소한 건": {"취소"},
        "貸倒処理した修理": {"貸倒処理"},
        "処理した後の貸倒 処理": {"処理", "貸倒処理"},
        "\u30ab\u30fc\u30c9の支払い": {"\u30ab\u30fc\u30c9"},
        "": set(),
    }.items():
        assert said_alone(names, text) == said_there, text
    assert said_alone([], "written-off") == set()
    for name in names:
        assert said_alone(names, name) <= spellings(name), name
    assert spellings("Write-off") & spellings("write offs")
    assert spellings("손실 처리") == {"손실처리"}
