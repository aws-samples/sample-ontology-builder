"""Of the code sets one name calls on a column of every service's codes, the one the
question names a value of the key of; naming none, asked back (code_set_choice)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_code_set import CODES, SET
from test_query_semantics import column, snapshot, table

from core.query.code_set_choice import code_set_choice
from core.query.spec import Condition, Measure, QuerySpec

PAY = table(
    "dw.pay",
    [
        column("game", "string", "code"),
        column("country_cd", "string", "code"),
        column("amt", "double", "measure"),
    ],
)
GAME_A = SET.model_copy(update={"columns": ["dw.pay.country_cd"]})
GAME_B = GAME_A.model_copy(
    update={
        "id": "meta.code_bas#set_id=G1,scope=GAME_B",
        "key": [("set_id", "G1"), ("scope", "GAME_B")],
    }
)
KNOWN = snapshot([PAY, CODES], code_sets=[GAME_A, GAME_B])


def _paid(*more: Condition) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.pay", column="amt", aggregation="sum", label="매출")],
        filters=[
            Condition(table="dw.pay", column="country_cd", op="in", code_set=GAME_A.id),
            *more,
        ],
    )


def test_the_set_keyed_by_the_service_the_question_names_is_the_one_read():
    spec, asked = code_set_choice(
        KNOWN, _paid(Condition(table="dw.pay", column="game", op="=", value="GAME_B"))
    )
    assert asked is None
    assert spec.filters[0].code_set == GAME_B.id


def test_naming_no_service_asks_back_between_the_sets_of_the_name():
    spec, asked = code_set_choice(KNOWN, _paid())
    assert spec == _paid()
    assert asked is not None and asked.kind == "choice" and asked.term == "상위 지역"
    assert [o.label for o in asked.options] == ["상위 지역 (GAME_A)", "상위 지역 (GAME_B)"]
    assert [r.values for o in asked.options for r in o.refers] == [["GAME_A"], ["GAME_B"]]


@pytest.mark.parametrize(
    ("language", "phrase"), [("en", "Use codes from"), ("ja", "のコードを使います")]
)
def test_code_set_options_localize_host_description_and_keep_source_names(language, phrase):
    from core.query.asked_words import READER

    token = READER.set(language)
    try:
        _, asked = code_set_choice(KNOWN, _paid())
    finally:
        READER.reset(token)
    assert [o.label for o in asked.options] == ["상위 지역 (GAME_A)", "상위 지역 (GAME_B)"]
    assert all(phrase in o.description for o in asked.options)
    assert [r.values for o in asked.options for r in o.refers] == [["GAME_A"], ["GAME_B"]]


def test_a_set_alone_of_its_name_on_the_column_is_read_as_written():
    alone = KNOWN.model_copy(update={"code_sets": [GAME_A]})
    assert code_set_choice(alone, _paid()) == (_paid(), None)
