"""Schema linking finds a question's tables by their words, sends what they need beside
them, and the knowledge sent holds those tables alone."""

import random
import sys
from pathlib import Path

import pytest

from core.knowledge.model import CodeDomain, MetricKnowledge, TermKnowledge, TermRef
from core.query.linking import Bm25, any_said, documents, expanded, restricted, said, tokens

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

SALES = table(
    "dw.sales",
    [
        column("paid_on", "date", "time"),
        column("amt", "double", "measure", label="결제금액"),
        column("platform", "string", "dimension", label="플랫폼", values=["MOBILE", "PC"]),
        column("country_cd", "string", "code", code_domain="C1"),
    ],
    label="결제 내역",
)
USERS = table("dw.users", [column("uid", "string", "identifier")], role="dimension", label="유저")
EVENTS = table("dw.events", [column("kind", "string", "dimension")], label="접속 로그")
CODES = table("meta.codes", [column("cd", "string", "code")], role="dictionary", label="코드")
DAILY = table("dw.daily", [column("uid", "string", "identifier")], label="일별 유저")


def metric(id_, table_, label, **extra):
    return MetricKnowledge(
        id=id_,
        name=id_.rsplit(".", 1)[1],
        label=label,
        table=table_,
        aggregation="sum",
        target_column=None,
        time_column=None,
        **extra,
    )


KNOWLEDGE = snapshot(
    [SALES, USERS, EVENTS, CODES, DAILY],
    joins=[
        join("dw.sales", "dw.users", ("uid", "uid")),
        join("dw.events", "dw.users", ("uid", "uid")),
    ],
    metrics=[
        metric("dw.sales.revenue", "dw.sales", "매출", synonyms=["결제액"]),
        metric("dw.daily.payers", "dw.daily", "결제 유저 수"),
        metric("dw.sales.arppu", "dw.sales", "ARPPU", divide_by="dw.daily.payers"),
        metric("dw.events.logins", "dw.events", "접속 수"),
    ],
).model_copy(
    update={
        "code_domains": [
            CodeDomain(
                id="C1",
                table="meta.codes",
                code_column="cd",
                label_column=None,
                values={"KR": "한국"},
            )
        ],
        "terms": [
            TermKnowledge(
                term="모바일 매출",
                meaning="모바일 플랫폼의 결제",
                source="",
                added_by="",
                added_at="2026-09-29T00:00:00Z",
                refers=[TermRef(table="dw.sales", column="platform", values=["MOBILE"])],
            )
        ],
    }
)


def test_hangul_is_cut_into_pairs_and_snake_case_into_its_parts():
    assert tokens("결제금액") == ["결제", "제금", "금액"]
    assert tokens("payment_amount 매") == ["매", "payment_amount", "payment", "amount"]


def test_a_question_ranks_first_the_table_its_words_are_about():
    index = Bm25(documents(KNOWLEDGE))

    assert index.rank("지난달 결제금액은?")[0][0] == "dw.sales"
    assert index.rank("접속 수 추이")[0][0] == "dw.events"
    # A category value and a code's name are the table's words too.
    assert index.rank("PC에서 한국 매출")[0][0] == "dw.sales"


def test_what_a_chosen_table_needs_beside_it_is_sent_with_it():
    sent = expanded(KNOWLEDGE, ["dw.sales"], "모바일 매출")

    # Its dimension, the table its code list is on, its ratio's denominator's table.
    assert sent == {"dw.sales", "dw.users", "meta.codes", "dw.daily"}
    # A table only an event of another joins to is not.
    assert "dw.events" not in sent


def test_the_knowledge_sent_holds_the_tables_chosen_alone():
    sent = restricted(KNOWLEDGE, {"dw.sales", "dw.users", "meta.codes"})

    assert [t.id for t in sent.tables] == ["dw.sales", "dw.users", "meta.codes"]
    assert [(j.child_table, j.parent_table) for j in sent.joins] == [("dw.sales", "dw.users")]
    assert {m.id for m in sent.metrics} == {"dw.sales.revenue", "dw.sales.arppu"}
    assert [d.id for d in sent.code_domains] == ["C1"]
    assert [t.term for t in sent.terms] == ["모바일 매출"]
    # The whole knowledge is as it was.
    assert len(KNOWLEDGE.tables) == 5


class Picking:
    """A model that names `picked` for every question, and keeps what it was sent."""

    def __init__(self, *picked):
        self.picked, self.calls = list(picked), []

    def converse(self, **request):
        self.calls.append(request)
        tables = {"tables": self.picked}
        return {"output": {"message": {"content": [{"toolUse": {"input": tables}}]}}, "usage": {}}


def test_the_model_picks_among_the_tables_offered_and_nothing_else():
    from core.query.linking import pick_tables

    model = Picking("dw.events", "dw.nowhere", "dw.sales", "dw.events")

    picked, _ = pick_tables("접속 수", KNOWLEDGE, model, "m", most=5)
    assert picked == ["dw.events", "dw.sales"]  # an id not offered is left out, once each
    # Offered one line a table, cached for every question.
    sent = model.calls[0]["system"]
    assert sent[1]["text"].startswith("TABLES ") and sent[-1] == {"cachePoint": {"type": "default"}}

    picked, _ = pick_tables("접속 수", KNOWLEDGE, model, "m", among=["dw.sales"])
    assert picked == ["dw.sales"]
    assert "dw.events" not in model.calls[1]["system"][1]["text"]


@pytest.mark.parametrize(
    ("word", "question", "said"),
    [
        ("KE", "ke 라이선스 잔여 수량", True),
        ("KE", "KE 라이선스", True),
        ("KE", "make a list of licenses", False),  # inside another word
        ("JC", "jc에 속한 단말", True),  # Hangul right after: a word of its own
        ("우리 회사", "우리 회사 단말 수", True),
        ("Zeno E-SYNC", "zeno e-sync 캠페인", True),
    ],
)
def test_a_short_term_word_links_only_as_a_word_of_its_own(word, question, said):
    from core.query.linking import said as says

    assert says(word, question.lower()) is said


def test_a_long_korean_word_is_said_however_it_is_spaced_a_short_one_as_written():
    from core.query.linking import said
    from core.query.prompt_knowledge import named

    # A code set named "주요국가" is the one a question saying "주요 국가" means.
    assert said("주요국가", "이 게임의 주요 국가에서 기타에 해당되는 유저")
    assert said("주요 국가", "주요국가 유저 수")
    assert named(["code_set_x", "주요국가"], "이 게임의 주요 국가에서 기타에 해당되는 유저")
    # A short word is not found across a space: "가입" is in no "추가 입력".
    assert not said("가입", "추가 입력 건수")
    # Latin words stay as written.
    assert not said("main country", "maincountry")


def test_any_of_many_words_is_said_where_one_of_them_is():
    """One pass of a text finds what reading each word apart does, in every alphabet, however
    it is spaced and whatever stands beside it."""
    chance = random.Random(20261224)
    letters = ["ab", "abz0", "가나다", "店東ア", "éß", "a가", "b.+(|[-^$\\"]
    gaps = ["", "", " ", "  ", "\u3000", "\n", "\x1f", "\xa0", "\u200b", "-"]
    beside = ["", " ", "은", "의", "は", "s", "9", "(", ".", "z", "\0", "B"]

    def word() -> str:
        of = chance.choice(letters)
        return "".join(
            chance.choice(of) + (chance.choice(gaps) if chance.random() < 0.2 else "")
            for _ in range(chance.randint(1, 7))
        )

    def written(some: str) -> str:
        spaced = "".join(
            c + (chance.choice(gaps) if chance.random() < 0.2 else "")
            for c in some
            if not c.isspace() or chance.random() < 0.5
        )
        return chance.choice([some, some.upper(), spaced])

    found = 0
    for _ in range(6000):
        words = [word() for _ in range(chance.randint(0, 6))]
        near = [*words, word(), word()]
        text = "".join(
            chance.choice(beside) + written(chance.choice(near)) + chance.choice(beside)
            for _ in range(chance.randint(0, 3))
        )
        each = any(said(w, text.lower()) for w in words)
        assert any_said(frozenset(words))(text) == each, (words, text)
        found += each
    assert 1500 < found < 4500
    # Each beginning the next, however many: no pattern is too deep to be read.
    nested = frozenset("점" * n for n in range(5, 900))
    assert any_said(nested)("본" + "점" * 5) and not any_said(nested)("점" * 4 + "본")


def test_a_code_is_said_as_a_word_of_its_own_a_short_one_as_it_is_written():
    codes = any_said(frozenset({"IN", "NO", "busan", "North", "SEOUL-1", "제주 본점"}), codes=True)
    for text in (
        "The amount of orders in the shop; no return is counted, INTL ones are",
        "Sales of the northern coast, of Northampton and of xbusan",
        "seoul-12",
    ):
        assert not codes(text), text
    for text in (
        "Orders of IN alone", "IN의 주문", "(NO)", "Busan closes in March", "BUSAN's", "the north",
        "at Seoul-1.", "제주본점은 3월에 폐점",
    ):  # fmt: skip
        assert codes(text), text
    # A name of two letters is one in any: people say it so.
    assert any_said(frozenset({"in"}))("Sold IN full")
    assert not any_said(frozenset())("anything") and not any_said(frozenset({" "}))(" ")


def test_not_picking_asks_the_model_nothing_and_links_by_names_and_bm25():
    from core.query.linking import link

    class Refuses:
        def converse(self, **request):
            raise AssertionError("the model was asked which tables")

    linked = link("매출 합계", KNOWLEDGE, Refuses(), "m", pick=False)
    assert "dw.sales" in linked.tables and linked.tokens == {}


def test_a_term_the_person_taught_is_in_the_prompt_whatever_the_question_says():
    """A word asked back may be one of a rule the question reads, not of the question
    ("DSI" of "high-risk flows"): the definition the person replied with is kept in the
    prompt's terms, with its tables, though the question never says it (seeds.taught;
    2026-12-04, BIRD-Interact lite: cut, the question was refused for want of it)."""
    from core.query.linking import link
    from core.query.prompt_knowledge import detail

    class Refuses:
        def converse(self, **request):
            raise AssertionError("the model was asked which tables")

    question = "접속 로그 상위 5개"
    plain = link(question, KNOWLEDGE, Refuses(), "m", pick=False)
    assert "모바일 매출" not in {t.term for t in detail(KNOWLEDGE, plain.tables, question).terms}
    linked = link(question, KNOWLEDGE, Refuses(), "m", pick=False, taught=["모바일 매출", "x"])
    assert linked.seeds.terms == {"모바일 매출"}
    assert "dw.sales" in linked.tables
    shown = detail(KNOWLEDGE, linked.tables, question, seeds=linked.seeds)
    assert [t.term for t in shown.terms] == ["모바일 매출"]


def test_the_catalog_says_what_thing_a_key_column_is_and_each_join_s_cardinality():
    """The model reads the knowledge's concepts: a column that is the identity of its
    table's rows `is` the thing, one naming a thing the rows refer to is `of` it; the
    concepts shown are those columns', and each join says it is N:1."""
    from core.knowledge.model import Concept, ConceptBinding
    from core.query.intent import catalog

    users = Concept(
        name="user", label="유저", synonyms=["회원"],
        bindings=[
            ConceptBinding(table="dw.users", columns=["uid"], identity=True),
            ConceptBinding(table="dw.daily", columns=["uid"]),
        ],
    )  # fmt: skip
    shown = catalog(KNOWLEDGE.model_copy(update={"concepts": [users]}))
    columns = {(t["id"], c["name"]): c for t in shown["tables"] for c in t["columns"]}
    assert columns["dw.users", "uid"]["is"] == "user"
    assert columns["dw.daily", "uid"]["of"] == "user"
    assert shown["concepts"] == [{"name": "user", "label": "유저", "synonyms": ["회원"]}]
    assert {j["cardinality"] for j in shown["joins"]} == {"N:1"}
    assert "concepts" not in catalog(KNOWLEDGE)
    # The rule of reading them is sent with them only.
    from core.query.intent import system_for

    rule = "`concepts` are the kinds of things"
    assert rule in system_for(KNOWLEDGE.model_copy(update={"concepts": [users]}))
    assert rule not in system_for(KNOWLEDGE)
