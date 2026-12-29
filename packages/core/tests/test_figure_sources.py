"""When the same breakdown is requested twice, keep each comparison with its source."""

from dataclasses import replace
from itertools import permutations

import pytest

from core.query.said_figures import Results, Table


def source(values, **kw):
    return Table(
        ["Line", "Amount"], list(zip(["Cedar", "Birch", "Willow"], values, strict=True)), **kw
    )


LOW = source([224, 765, 453])
HIGH = source([452, 334, 781])


def show(table):
    return "| Line | Amount |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in table.rows)


def test_separate_coherent_tables_do_not_disprove_each_other():
    for a, b in permutations([LOW, HIGH]):
        text = "A\n\n" + show(a) + "\n\nB\n\n" + show(b)
        for tables in permutations([LOW, HIGH]):
            assert not Results(tables).doubts(text)


def test_cannot_alternate_sources_within_a_table():
    text = show(LOW).replace("765", "334")
    assert any(d.kind == "paired" for d in Results([LOW, HIGH]).doubts(text))


def test_attach_the_row_to_the_question_its_section_cites():
    a = replace(LOW, reference="first")
    b = replace(HIGH, reference="second")
    text = show(a) + "\n\x1e\n" + show(b)
    for tables in permutations([a, b]):
        r = Results(tables, section_sources=(frozenset({"first"}), frozenset({"second"})))
        assert not r.doubts(text)
        for bad in (show(a), show(b).replace("334", "765")):
            doubts = r.doubts(show(a) + "\n\x1e\n" + bad)
            assert doubts and all(d.start > len(show(a)) for d in doubts)
            assert any(d.said == "765" for d in doubts)


def test_ambiguous_single_row_presents_both_sources_to_reviewer():
    first = replace(LOW, question="Opening period")
    second = replace(HIGH, question="Closing period")
    text = show(first).split("\n| Birch")[0]
    for tables in permutations([first, second]):
        doubts = [d for d in Results(tables).doubts(text) if d.kind == "paired"]
        assert doubts
        assert "of" not in doubts[0].facts
        assert {v["question"]: v["row"]["Amount"] for v in doubts[0].facts["candidates"]} == {
            "Opening period": 224,
            "Closing period": 452,
        }


@pytest.mark.parametrize("said", ["-12.5%", "\u201312.5%", "\u25bc12.5%", "(12.5%)", "12.5% 감소"])
def test_downward_or_described_change(said):
    r = Results([Table(["Line", "Change"], [["Cedar", "-12.5"]])])
    assert not r.doubts("|Line|Change|\n|---|---|\n|Cedar|" + said + "|")


@pytest.mark.parametrize("said", ["12.5%", "+12.5%", "\u25b212.5%", "12.5% (1)", "12.5% USD"])
def test_positive_or_unmarked_size_does_not_overrule_negative_value(said):
    r = Results([Table(["Line", "Change"], [["Cedar", "-12.5"]])])
    assert any(
        d.kind == "paired" for d in r.doubts("|Line|Change|\n|---|---|\n|Cedar|" + said + "|")
    )


def test_down_arrow_is_not_positive():
    r = Results([Table(["Line", "Change"], [["Cedar", "12.5"]])])
    assert r.doubts("|Line|Change|\n|---|---|\n|Cedar|\u25bc12.5%|")


def test_a_bullet_cannot_lend_another_section_its_amount():
    a = replace(LOW, reference="first")
    b = replace(HIGH, reference="second")
    r = Results([a, b], section_sources=(frozenset({"first"}), frozenset({"second"})))
    text = "- Cedar: 224\n\x1e\n- Cedar: 452"
    assert not r.doubts(text)
    assert any(d.kind == "paired" for d in r.doubts(text.replace("452", "224")))


def test_put_two_questions_beside_the_same_unique_key():
    one = replace(LOW, question="점수가 30 미만인 건의 합계")
    two = replace(HIGH, question="점수가 90 이상인 건의 합계")
    text = (
        "|Line|점수 30 미만 Amount|점수 90 이상 Amount|\n|---|---|---|\n"
        "|Cedar|224|452|\n|Birch|765|334|\n|Willow|453|781|"
    )
    for ts in permutations([one, two]):
        r = Results(ts, asked=one.question + " " + two.question)
        assert not r.doubts(text)
        for changed in (
            text.replace("30 미만", "30 이상"),
            text.replace("224|452", "452|224"),
            text.replace("334", "781"),
            text.replace("452", "-452"),
            text.replace("90 이상", "30 미만"),
            text.replace("Line", "Depot"),
        ):
            assert any(d.kind == "paired" for d in r.doubts(changed))
    assert any(
        d.kind == "paired"
        for d in Results([one, replace(two, rows=[*two.rows, two.rows[0]])]).doubts(text)
    )
    assert any(d.kind == "paired" for d in Results([one, replace(two, question="")]).doubts(text))


def test_each_measure_uses_its_own_result_for_the_same_line():
    text = "|Line|Weight|Amount|\n|---|---|---|\n|Cedar|452|224|\n|Birch|334|765|\n|Willow|781|453|"
    r = Results([LOW, replace(HIGH, columns=["Line", "Weight"])])
    assert not r.doubts(text)
    assert r.doubts(text.replace("452|224", "224|452"))
    assert r.doubts(text.replace("334", "781"))


def test_whole_table_from_the_wrong_period_is_not_a_valid_copy():
    recent = replace(LOW, question="closing amount for period 2022")
    late = replace(HIGH, question="closing amount for period 2023")
    r = Results([recent, late], asked="period 2022 / period 2023")
    text = "period 2022\n\n" + show(LOW) + "\n\nperiod 2023\n\n" + show(HIGH)
    assert not r.doubts(text)
    changed = text.replace(show(HIGH), show(LOW))
    assert sum(d.kind == "paired" for d in r.doubts(changed)) == 3
