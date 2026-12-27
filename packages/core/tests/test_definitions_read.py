"""The documents' definitions an answer was read with (core.query.definitions_read): those
of the words its question says, by its word or a metric it is held against, those labelling
or routing the tables its SQL reads, those their own words say, and every one the
composition of a formula of them reads, to any depth; each by its key and the digest of
what it says, where and how it is said apart. A change to what the code computes is never
missed, and a reading past what code reads in full is no reading of a case."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import (
    OF_ANOTHER,
    DocumentDefinition,
    ReadCalculation,
    concept_names,
    held_in_view,
    said_at,
)
from core.knowledge.model import Concept, ConceptBinding, MetricKnowledge
from core.query.answer import answer
from core.query.definitions_read import (
    UNVERIFIABLE,
    changes,
    definition_digest,
    definition_key,
    held_digest,
    read_with,
)
from core.query.document_held import MOST_PARTS, document_id, minted
from core.query.engines import ReplayEngine
from core.query.spec import Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

ORDERS = table(
    "dw.orders",
    [
        column("order_id", "string", "identifier"),
        column("store_id", "string", "identifier"),
        column("status", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
STAFF = table(
    "dw.staff",
    [column("staff_id", "string", "identifier"), column("store_id", "string", "identifier")],
    role="dimension",
)
STORES = table("dw.stores", [column("store_id", "string", "identifier")], role="dimension")
STORE = Concept(
    name="store",
    label="매장",
    synonyms=["지점"],
    bindings=[ConceptBinding(table=t, columns=["store_id"]) for t in ("dw.orders", "dw.stores")],
)
ACTIVE = MetricKnowledge(
    id="m.active",
    name="active_buyers",
    label="활성 구매자 수",
    table="dw.orders",
    aggregation="count_distinct",
    target_column="order_id",
    time_column=None,
)
KNOWN = snapshot(
    [ORDERS, STAFF, STORES],
    joins=[join("dw.orders", "dw.stores", ("store_id", "store_id"))],
    metrics=[ACTIVE],
).model_copy(update={"concepts": [STORE]})
ON_ORDERS = 'SELECT sum(amt) FROM "dw"."orders"'
ON_STAFF = 'SELECT count(*) FROM "dw"."staff"'


def defined(word: str, meaning: str = "", candidate: str = "", **extra) -> DocumentDefinition:
    return DocumentDefinition(
        word=word,
        meaning=meaning or f"{word}의 뜻",
        document_id="doc-1",
        candidate_id=candidate or f"c-{word}",
        **extra,
    )


def read(definitions: list[DocumentDefinition], question: str, sql: str = ON_ORDERS) -> set[str]:
    return set(read_with(KNOWN, definitions, question, sql))


def test_a_word_its_question_says_is_read_and_one_it_does_not_is_not():
    vip = defined("우수 매장")
    other = defined("휴면 고객")
    assert read([vip, other], "우수 매장의 매출") == {definition_key(vip)}
    # Its concept's other name, spacing either way, a particle after it.
    assert read([vip, other], "우수지점은 어디") == {definition_key(vip)}
    # Inside another word it is not said.
    assert read([vip], "비우수 매장들") == set()
    # Every form a text says it by: "Confirmation Confidence Score (CCS)" by "CCS".
    ccs = defined("Confirmation Confidence Score (CCS)")
    assert read([ccs], "average CCS by store") == {definition_key(ccs)}


def test_a_metric_it_is_held_against_said_by_name_reads_it():
    """The word itself unsaid, the metric its comparison is pending of, named: what
    definition_choice holds beside that metric's answer."""
    held = defined("활성 고객", pending=["m.active"])
    assert read([held], "활성 구매자 수 알려줘") == {definition_key(held)}
    assert read([held.model_copy(update={"pending": []})], "활성 구매자 수 알려줘") == set()


def test_code_labels_on_a_table_its_sql_reads_or_holding_their_concept_alike_read_it():
    label = {"table": "dw.stores", "column": "store_id", "value": "1", "label": "본점"}
    labels = {"mapped": True, "code_labels": [label]}
    named = defined("매장 코드", structure=labels)
    # Its SQL reads the orders, whose store_id holds the stores' concept alike: labelled.
    assert read([named], "합계", ON_ORDERS) == {definition_key(named)}
    # The staff's store_id is bound to no concept: nothing of it is labelled.
    assert read([named], "합계", ON_STAFF) == set()


def test_a_route_rule_of_rows_its_sql_reads_reads_it():
    rule = {
        "mapped": True,
        "reads": [
            {"rows": "dw.orders", "table": "dw.staff", "column": "store_id", "concept": "store"}
        ],
    }
    route = defined("주문의 지점", usable=True, structure=rule)
    assert read([route], "합계", ON_ORDERS) == {definition_key(route)}
    assert read([route], "합계", 'SELECT 1 FROM "dw"."stores"') == set()


def test_what_a_definition_read_says_is_followed_as_deep_as_its_reader_is_given_it():
    """A meaning built of another word the document defines, that one of another: each is
    read, three deep, as definition_choice gives a formula's reader its words (FORMULA_DEPTH;
    a formula's composition by code is read to any depth: the tests below)."""
    chain = [
        defined("위험 점수", "이탈 지수에 0.5를 곱한 값"),
        defined("이탈 지수", "방문 간격 지표를 정규화한 값"),
        defined("방문 간격 지표", "두 방문 사이 일수의 평균, 결제 주기와 비교"),
        defined("결제 주기", "결제 사이 일수, 정산 기준일 기준"),
        defined("정산 기준일", "매월 말일"),
    ]
    found = read(chain, "위험 점수가 높은 매장")
    assert found == {definition_key(d) for d in chain[:4]}
    # A list's figures and the word it is the rest of are its words too.
    listing = defined("핵심 지표", members=[{"word": "환불률", "definition": "환불 비율"}])
    rest = defined("일반 고객", complement_of="우수 고객")
    parts = [defined("환불 비율"), defined("우수 고객")]
    assert read([listing, rest, *parts], "핵심 지표와 일반 고객") == {
        definition_key(d) for d in [listing, rest, *parts]
    }


def test_where_and_how_a_definition_is_said_is_no_change_of_what_it_says():
    held = defined("우수 매장", "매출 상위 10%", citations=["document:doc-1#analysis-1/segment-2"])
    again = held.model_copy(
        update={
            "citations": ["document:doc-1#analysis-4/segment-9"],
            "quotes": ["우수 매장은 매출 상위 10%"],
            "also_called": ["으뜸 매장"],
            "document_name": "매장 정의서 v2",
            "reasons": {"m.active": "다른 기준"},
            "case_id": "case-2",
        }
    )
    assert definition_digest(again) == definition_digest(held)
    # Which reading is a document's newest is told by its citation: every one held reads anew.
    assert held_digest([again]) != held_digest([held])
    assert held_digest([held, again]) == held_digest([again, held])
    for changed in (
        {"meaning": "매출 상위 20%"},
        {"structure": {"mapped": True, "table": "dw.orders"}},
        {"usable": True},
        {"formula": "rank <= 0.1"},
    ):
        assert definition_digest(held.model_copy(update=changed)) != definition_digest(held)
    # Before it is registered its key is its word's digest, never the word: what it says
    # rewritten, the same key changed.
    unregistered = held.model_copy(update={"candidate_id": ""})
    assert "우수" not in definition_key(unregistered)
    rewritten = unregistered.model_copy(update={"meaning": "매출 상위 20%"})
    assert definition_key(rewritten) == definition_key(unregistered)


def test_two_readings_differ_by_what_changed_went_or_came():
    then = {"a": "1", "b": "2", "c": "3"}
    assert changes(then, dict(then)) == ("", [])
    assert changes(then, {"a": "1", "b": "9", "d": "4"}) == ("definition_changed", ["b", "c", "d"])
    assert changes(then, {"a": "1", "b": "2"}) == ("definition_deleted", ["c"])
    assert changes(then, {**then, "d": "4"}) == ("definition_added", ["d"])


TAKINGS = {
    "en": ("Takings", "What the orders brought in.", "How much are the takings?"),
    "ko": ("매출", "주문으로 받은 돈.", "매출은 얼마야?"),
    "ja": ("売上", "注文で受け取ったお金。", "売上はいくらですか?"),
}
BOTH = {"rules_of": {"doc-1": 1, "memo": 1}}


@pytest.mark.parametrize("lang", TAKINGS)
@pytest.mark.parametrize(
    ("kept", "taken"),
    [
        (BOTH | {"taken_from": ["memo"]}, ["memo"]),
        (BOTH | {"taken_from": []}, []),
        # What stands beside it may be said by any it was read with.
        (BOTH | {"taken_from": [], "left_out": ["a page on"]}, ["doc-1", "memo"]),
        # What a word of it means, its own definition says, read as every word is.
        (BOTH | {"taken_from": ["memo"], "words_from": ["memo"]}, []),
        # Read before that was kept, and since written again without it.
        (BOTH, ["doc-1", "memo"]),
        ({"written_with": {OF_ANOTHER: ""}}, [""]),
        ({}, []),
    ],
)
def test_an_answer_keeps_the_documents_what_it_computed_was_taken_from(kept, taken, lang):
    """2026-12-27: an answer that left out what the memo says to was shown with its SQL to its
    asker after the memo was taken back from them, where the memo defines no word itself."""
    word, says, question = TAKINGS[lang]
    amount = {"table": "dw.orders", "aggregation": "sum", "column": "amt"}
    held = {
        "id": document_id("doc-1", word), "term": word, "words": says, "whole": True,
        "kind": "measures", "table": "dw.orders", "measures": [amount | {"label": word}],
    }  # fmt: skip
    plain = defined(word, says, usable=True, structure={"mapped": True, **amount})
    d = plain.model_copy(update={"calculation": ReadCalculation(held=held, **kept)})

    def documents(*reads: str) -> tuple[dict[str, str], set[str]]:
        view, theirs = held_in_view(KNOWN, [d], whole=not reads, reads=lambda at: at in reads)
        found = read_with(view, theirs, question, ON_ORDERS)
        return found, {key.partition("#")[0] for key in found if key != definition_key(d)}

    now, others = documents()
    assert others == {*taken}
    # A confirmed case is held to what its words say, and no document's leave takes it away.
    then = read_with(KNOWN, [plain], question, ON_ORDERS)
    assert changes(then, now) == changes(now, then) == ("", [])
    # Who asks is never told by a document they may not read, so their answer stays theirs.
    for reads in (["doc-1"], ["doc-1", "memo"]):
        found, others = documents(*reads)
        assert definition_key(d) in found and others <= {*reads}


def test_said_at_with_the_concept_names_read_once_says_what_it_says_alone():
    names = concept_names(KNOWN)
    for word, text in [
        ("우수 매장", "우수지점은"),
        ("우수 매장", "비우수 매장"),
        ("매장 수", "매장별 매출"),
        ("CCS", "the ccs of"),
    ]:
        assert said_at(KNOWN, word, text, names=names) == said_at(KNOWN, word, text)


def test_an_answer_keeps_the_definitions_its_question_and_sql_were_read_with():
    """answer(), whichever path answered: what a confirmed case of it is held to. One that
    did not answer keeps none."""
    said = defined("상태")
    unsaid = defined("환불 사유")
    known = KNOWN.model_copy()
    known._document_definitions = [said, unsaid]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")],
        dimensions=[Dimension(table="dw.orders", column="status", label="상태")],
    )
    result = QueryResult(columns=["상태", "금액"], rows=[["PAID", "10"]], scanned_bytes=0)
    found = answer(
        "상태별 금액",
        known,
        client=None,
        model_id="m",
        run_sql=lambda *_, **__: result,
        today=date(2026, 9, 27),
        engine=ReplayEngine(spec),
        later=[],
    )
    assert found.status == "answered" and found.sql
    assert found.document_definitions == {definition_key(said): definition_digest(said)}
    # Never served.
    assert "document_definitions" not in found.model_dump()
    refused = answer(
        "상태별 금액",
        known,
        client=None,
        model_id="m",
        run_sql=lambda *_, **__: result,
        today=date(2026, 9, 27),
        engine=ReplayEngine(QuerySpec(answerable=False, reason="없는 수치")),
        later=[],
    )
    assert refused.status != "answered" and refused.document_definitions is None


# ---- what the code computes a formula with (document_held.composed_of)

FIGURES = snapshot(
    [table("dw.orders", [column("amt", "double", "measure"), column("qty", "double", "measure")])]
)
ON_FIGURES = 'SELECT sum(amt) FROM "dw"."orders"'
NAMES = (
    "AlphaScore",
    "BetaScore",
    "GammaScore",
    "DeltaScore",
    "EpsilonScore",
    "ZetaScore",
    "EtaScore",
    "ThetaScore",
    "IotaScore",
)


def formula(word: str, written: str, candidate: str) -> DocumentDefinition:
    """A document's formula, its meaning the formula as written."""
    return DocumentDefinition(
        word=word,
        meaning=written,
        formula=written,
        document_id="doc",
        candidate_id=candidate,
        read_as_words=True,
    )


def chain(
    n: int, last: str = "amt * 2", names: tuple[str, ...] = NAMES
) -> list[DocumentDefinition]:
    """n formulas, each twice the next one's word, the last `last`."""
    return [
        formula(w, f"{w} = {names[i + 1]} * 2" if i + 1 < n else f"{w} = {last}", f"c{i}")
        for i, w in enumerate(names[:n])
    ]


def written(*formulas: str) -> list[DocumentDefinition]:
    """A formula for each line as written, its word the line's before "=", in order."""
    return [formula(f.split(" = ")[0], f, f"c{i}") for i, f in enumerate(formulas)]


def figure(definitions: list[DocumentDefinition], word: str = "AlphaScore") -> object:
    """What the code computes for `word` among `definitions`: the figure it mints, or why
    it mints none."""
    root = next(d for d in definitions if d.word == word)
    found = minted(FIGURES, root, definitions)
    return found.held.figure if found.held is not None else found.why


def reading(
    before: list[DocumentDefinition],
    after: list[DocumentDefinition],
    question: str = "AlphaScore by orders",
) -> tuple[str, list[str]]:
    return changes(
        read_with(FIGURES, before, question, ON_FIGURES),
        read_with(FIGURES, after, question, ON_FIGURES),
    )


def test_the_review_s_five_formula_composition_changed_at_its_last_multiplier_reads_changed():
    """2026-12-10 review of 887337b44, its reproduction as written: AlphaScore of BetaScore
    of GammaScore of DeltaScore of EpsilonScore of amt, the last multiplier 2, then 3. Read
    three deep, the fifth was never recorded: ('', []) while the figure moved."""
    known = snapshot([table("dw.orders", [column("amt", "double", "measure")])])
    words = ["AlphaScore", "BetaScore", "GammaScore", "DeltaScore", "EpsilonScore"]

    def definitions(last: int) -> list[DocumentDefinition]:
        result = []
        for i, word in enumerate(words):
            formula = (
                f"{word} = {words[i + 1]} * 2" if i + 1 < len(words) else f"{word} = amt * {last}"
            )
            result.append(
                DocumentDefinition(
                    word=word,
                    meaning=formula,
                    formula=formula,
                    document_id="doc",
                    candidate_id=f"c{i}",
                    read_as_words=True,
                )
            )
        return result

    before, after = definitions(2), definitions(3)
    question, sql = "AlphaScore by orders", "SELECT sum(amt) FROM dw.orders"
    a = read_with(known, before, question, sql)
    b = read_with(known, after, question, sql)
    x = minted(known, before[0], before).held
    y = minted(known, after[0], after).held
    assert x is not None and y is not None
    assert x.figure != y.figure
    assert sorted(a) == ["doc#c0", "doc#c1", "doc#c2", "doc#c3", "doc#c4"]
    assert changes(a, b) == ("definition_changed", ["doc#c4"])


BRANCHES = [
    "AlphaScore = BetaScore + GammaScore",
    "BetaScore = DeltaScore * 2",
    "DeltaScore = EpsilonScore * 2",
    "EpsilonScore = ZetaScore * 2",
    "ZetaScore = amt * 2",
    "GammaScore = EtaScore * 3",
    "EtaScore = ThetaScore * 3",
    "ThetaScore = IotaScore * 3",
    "IotaScore = qty * 3",
]
# Two parts of one part, one five deep.
DIAMOND = [
    "AlphaScore = BetaScore + GammaScore",
    "BetaScore = DeltaScore * 2",
    "GammaScore = DeltaScore * 3",
    "DeltaScore = EpsilonScore + 1",
    "EpsilonScore = ZetaScore * 2",
    "ZetaScore = amt * 2",
]
OTHER = formula("OtherScore", "OtherScore = qty * 2", "c-other")
SIX = chain(6)
SCENARIOS = {
    "direct": (chain(1), chain(1, "amt * 3"), ("definition_changed", ["doc#c0"])),
    "eight deep": (chain(8), chain(8, "qty * 2"), ("definition_changed", ["doc#c7"])),
    "a branch four deep": (
        written(*BRANCHES),
        written(*BRANCHES[:-1], "IotaScore = qty * 4"),
        ("definition_changed", ["doc#c8"]),
    ),
    "the other branch four deep": (
        written(*BRANCHES),
        written(*BRANCHES[:4], "ZetaScore = qty * 2", *BRANCHES[5:]),
        ("definition_changed", ["doc#c4"]),
    ),
    "a part of two parts": (
        written(*DIAMOND),
        written(*DIAMOND[:-1], "ZetaScore = amt * 5"),
        ("definition_changed", ["doc#c5"]),
    ),
    "the sixth deleted": (SIX, SIX[:5], ("definition_deleted", ["doc#c5"])),
    "the sixth replaced by another": (
        SIX,
        [*SIX[:5], formula("ZetaScore", "ZetaScore = amt * 7", "c9")],
        ("definition_deleted", ["doc#c5", "doc#c9"]),
    ),
    "a second definition of the sixth's word": (
        SIX,
        [*SIX, formula("Zeta Total (ZetaScore)", "ZetaScore = qty", "c9")],
        ("definition_added", ["doc#c9"]),
    ),
    "a cycle made six deep": (
        SIX,
        chain(6, "AlphaScore * 2"),
        ("definition_changed", ["doc#c5"]),
    ),
    "a cycle broken": (
        chain(3, "AlphaScore * 2"),
        chain(3, "amt * 2"),
        ("definition_changed", ["doc#c2"]),
    ),
    # No needless confirming again: what the figure is not computed with, or where and how
    # a part of it is said.
    "an unrelated formula rewritten": (
        [*SIX, OTHER],
        [*SIX, OTHER.model_copy(update={"formula": "OtherScore = qty * 3"})],
        ("", []),
    ),
    "the sixth said elsewhere": (
        SIX,
        [*SIX[:5], SIX[5].model_copy(update={"citations": ["document:doc#a2/s9"]})],
        ("", []),
    ),
}


@pytest.mark.parametrize(("before", "after", "read"), SCENARIOS.values(), ids=list(SCENARIOS))
def test_a_change_to_what_the_code_computes_is_never_missed_however_deep_it_composes(
    before, after, read
):
    """Each part of a formula, of a part of it, to any depth, on each of its branches: one
    changed, taken away, replaced, said by a second, read again inside itself or no longer,
    reads otherwise, as the figure the code computes moves (document_held.minted, the same
    walk: composed_of). One the figure is not computed with does not."""
    moved = figure(before) != figure(after)
    assert reading(before, after) == read
    assert moved == bool(read[0])


def test_a_composition_past_its_limit_is_no_figure_and_no_reading_of_a_case():
    """More parts than code composes (MOST_PARTS, each part each time it is read): the
    formula is none (part_limit), and what its answer is read with is kept as unverifiable,
    never as the parts it got to: no case of it holds, then or now. Within it, whole: a
    figure too large to compute (EXPRESSION_NODES) is none, every part it read kept."""
    names = tuple(f"Score{chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(MOST_PARTS + 2))
    question = f"{names[0]} by orders"

    def renamed(n: int) -> list[DocumentDefinition]:
        """n formulas, each the next one's word alone, the last twice amt: 3 nodes."""
        return [
            formula(w, f"{w} = {names[i + 1]}" if i + 1 < n else f"{w} = amt * 2", f"c{i}")
            for i, w in enumerate(names[:n])
        ]

    whole, past = renamed(MOST_PARTS + 1), renamed(MOST_PARTS + 2)
    assert not isinstance(figure(whole, names[0]), str)
    assert figure(past, names[0]) == "part_limit"
    kept = read_with(FIGURES, whole, question, ON_FIGURES)
    assert len(kept) == MOST_PARTS + 1
    unverifiable = read_with(FIGURES, past, question, ON_FIGURES)
    assert unverifiable == {UNVERIFIABLE: "part_limit"}
    for then, now in [(unverifiable, unverifiable), (kept, unverifiable), (unverifiable, {})]:
        assert changes(then, now) == ("definitions_unverifiable", [])
    # Sixty-four, each twice the next: 129 nodes, no figure, and its reading whole.
    large = chain(64, names=names)
    assert figure(large, names[0]) == "figure_too_large"
    assert reading(large, chain(64, "qty * 2", names=names), question) == (
        "definition_changed",
        ["doc#c63"],
    )
    # A part two names say is read twice: two words of each level naming both of the next,
    # eight levels down, are 2 + 4 + ... + 256 parts read.
    levels = "ABCDEFGHI"
    lattice = [
        line
        for k, level in enumerate(levels[:-1])
        for line in (
            f"Node{level}x = Node{levels[k + 1]}x + Node{levels[k + 1]}y",
            f"Node{level}y = Node{levels[k + 1]}x * Node{levels[k + 1]}y",
        )
    ]
    lattice += ["NodeIx = amt * 2", "NodeIy = qty * 2"]
    assert figure(written(*lattice), "NodeAx") == "part_limit"
    assert read_with(FIGURES, written(*lattice), "NodeAx by orders", ON_FIGURES) == {
        UNVERIFIABLE: "part_limit"
    }
