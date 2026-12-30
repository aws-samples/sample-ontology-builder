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


@pytest.mark.parametrize("said", ["-12.5%", "\u201312.5%", "\u25bc12.5%", "(12.5%)"])
def test_explicit_negative_change(said):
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
            text.replace("30 미만 Amount", "30 미만 Weight"),
            text.replace("90 이상 Amount", "90 이상 Rate"),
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


@pytest.mark.parametrize("suffix", ["increase", "증가", "増加", "감소"])
def test_words_after_a_magnitude_cannot_establish_a_negative_sign(suffix):
    r = Results([Table(["Line", "Change"], [["Cedar", "-12.5"]])])
    text = "|Line|Change|\n|---|---|\n|Cedar|12.5% " + suffix + "|"
    assert any(d.kind == "paired" for d in r.doubts(text))


@pytest.mark.parametrize("both", [True, False])
@pytest.mark.parametrize(
    ("title", "first", "second"),
    [
        ("조건 2: 점수 90 이상", "점수 30 미만인 매출", "점수 90 이상인 매출"),
        ("B (over 90)", "Revenue under 30", "Revenue over 90"),
        ("Group 2: risk >=90", "Revenue for risk < 30", "Revenue for risk >= 90"),
        ("基準2\uff1aスコア90以上", "スコア30未満の合計", "スコア90以上の合計"),
        ("September 2026", "Revenue for March 2026", "Revenue for September 2026"),
        ("Unapproved orders", "Approved orders", "Unapproved orders"),
    ],
)
def test_section_scope_can_be_narrower_than_its_two_citations(both, title, first, second):
    a = replace(LOW, question=first, reference="a")
    b = replace(HIGH, question=second, reference="b")
    refs = (frozenset({"a", "b"}),) if both else ()
    for ordered in permutations([a, b]):
        results = Results(ordered, asked=first + " / " + second, section_sources=refs)
        assert not results.doubts(title + "\n\n" + show(b))
        assert any(d.kind == "paired" for d in results.doubts(title + "\n\n" + show(a)))


def test_contradictory_single_reference_needs_review_even_for_an_exact_copy():
    a = replace(LOW, question="under 30", reference="a")
    b = replace(HIGH, question="over 90", reference="b")
    r = Results([a, b], asked="under 30 / over 90", section_sources=(frozenset({"a"}),))
    assert r.doubts("over 90\n\n" + show(a))
    assert r.doubts("over 90\n\n" + show(b))


@pytest.mark.parametrize("suffix", ["만", " million", "%", "M", "万"])
def test_side_by_side_values_retain_their_original_scale(suffix):
    a = replace(LOW, question="under 30")
    b = replace(HIGH, question="over 90")
    r = Results([a, b], asked="under 30 / over 90")
    text = "|Line|under 30 Amount|over 90 Amount|\n|---|---|---|\n|Cedar|224|452|"
    assert not r.doubts(text)
    assert r.doubts(text.replace("224", "224" + suffix))


def test_followup_can_omit_only_the_shared_prefix_of_a_bound():
    a = replace(LOW, question="전체의 위험 점수가 30 미만인 경우")
    b = replace(HIGH, question="90 이상인 것은요?")
    r = Results([a, b], asked=a.question + " " + b.question)
    text = "|Line|위험 점수 30 미만|위험 점수 90 이상|\n|---|---|---|\n|Cedar|224|452|"
    assert not r.doubts(text)
    assert r.doubts(text.replace("90 이상", "90 이상 순위"))
    assert r.doubts(text.replace("점수 90", "개수 90"))


def test_numerical_bound_in_an_unresolved_title_cannot_be_silently_changed():
    one = replace(LOW, question="risk score < 30")
    two = replace(HIGH, question="risk score >= 90")
    r = Results([one, two], asked=one.question + " / " + two.question)
    assert not r.doubts("score >= 90\n\n" + show(two))
    assert r.doubts("score > 90\n\n" + show(two))
    assert r.doubts("score > 90\n\n" + show(one))


@pytest.mark.parametrize("title", ["Top 3", "Largest 3 by warehouse", "10 to 30, by warehouse"])
def test_an_unrelated_scalar_and_a_number_in_the_caption_do_not_veto_the_only_detail(title):
    scalar = Table(["Overall"], [[300]], question="sum of charges under 10 and over 30")
    detail = replace(LOW, question="three largest warehouses in the range, limit 3")
    r = Results([scalar, detail], asked="From 10 to 30, top 3")
    assert not [d for d in r.doubts(title + "\n\n" + show(detail)) if d.kind == "paired"]


def test_a_row_copied_from_a_second_result_is_not_rewritten_using_only_the_first_citation():
    a = replace(LOW, reference="a", question="Revenue from period 2019")
    b = replace(HIGH, reference="b", question="Revenue from period 2020")
    text = "period 2019\n\n" + show(a) + "\n\nperiod 2020\n\n" + show(b)
    for tables in permutations([a, b]):
        results = Results(
            tables, asked="period 2019 and period 2020", section_sources=(frozenset({"a"}),)
        )
        paired = [d for d in results.doubts(text) if d.kind == "paired"]
        assert len(paired) == 3
        for d in paired:
            assert "of" not in d.facts
            assert {c["question"] for c in d.facts["candidates"]} == {a.question, b.question}


def test_repetition_in_an_earlier_table_cannot_hide_a_single_wrong_row_in_a_later_table():
    a = replace(LOW, reference="a", question="Revenue from period 2019")
    b = replace(HIGH, reference="b", question="Revenue from period 2020")
    start = "period 2019\n\n" + show(a) + "\n\nperiod 2020\n\n"
    for tables in permutations([a, b]):
        results = Results(
            tables, asked="period 2019 and period 2020", section_sources=(frozenset({"a", "b"}),)
        )
        paired = [
            d for d in results.doubts(start + show(b).replace("452", "224")) if d.kind == "paired"
        ]
        assert len(paired) == 1 and paired[0].start >= len(start)


@pytest.mark.parametrize(
    "form",
    [
        "기준 {i}: 온도 {bound} 측정",
        "기준 {i} \u2013 온도 {bound} 측정",
        "기준 {i} - 온도 {bound} 측정",
        "기준 {i}. 온도 {bound} 측정",
        "{i}. 온도 {bound} 측정",
        "{i}) 온도 {bound} 측정",
        "기준 {i} (온도 {bound} 측정)",
        "온도 {bound} 측정",
        "{bound} 측정",
        "온도 {unit} 측정",
        "온도가 {bound}인 측정",
        "온도 {bound} 측정의 Line별 합계",
        "온도 {operator}",
        "기준 {i}",
        "",
    ],
)
def test_one_citation_and_an_exact_table_survive_an_abbreviated_title(form):
    a = replace(LOW, question="온도가 30 미만인 측정의 합계", reference="a")
    b = replace(HIGH, question="온도가 90 이상인 측정의 합계", reference="b")

    def section(table, i, bound, unit, operator):
        title = form.format(i=i, bound=bound, unit=unit, operator=operator)
        return ("**" + title + "**\n\n" if title else "") + show(table)

    text = (
        section(a, 1, "30 미만", "30도 미만", "< 30")
        + "\n\x1e\n"
        + section(b, 2, "90 이상", "90도 이상", "≥ 90")
    )
    for tables in permutations([a, b]):
        results = Results(
            tables,
            asked=a.question + " / " + b.question,
            section_sources=(frozenset({"a"}), frozenset({"b"})),
        )
        assert not results.doubts(text)
        for wrong in (text.replace("765", "334"), text.replace(show(b), show(a))):
            assert any(
                d.kind == "paired" and wrong[d.start : d.end].startswith("|")
                for d in results.doubts(wrong)
            )


@pytest.mark.parametrize(
    ("caption", "own", "other"),
    [
        ("기준 1 \u2013 온도 90 이상 측정", "온도가 30 미만인 측정", "온도가 90 이상인 측정"),
        ("1) 온도 90 이상 측정", "온도가 30 미만인 측정", "온도가 90 이상인 측정"),
        ("over 90", "under 30", "over 90"),
        ("temperature > 30", "total where temperature < 30", "total where temperature >= 90"),
        ("temperature ≥ 30", "temperature < 30", "temperature >= 90"),
        ("temperature < 30", "temperature <= 30", "temperature <= 90"),
        ("temperature <= 30", "temperature > 30", "temperature > 90"),
        ("기준 1 - 온도 ≥ 30", "온도 < 30", "온도 ≥ 90"),
        ("Group 1: temperature > 30", "temperature < 30", "temperature > 90"),
        ("Group 1 (temperature > 30)", "temperature < 30", "temperature > 90"),
        ("温度 ≥ 30", "温度 < 30", "温度 ≥ 90"),
        ("rate > -3.5%", "rate <= -3.5%", "rate >= 9%"),
    ],
)
def test_a_conflict_on_a_cited_copy_questions_the_caption_not_the_rows(caption, own, other):
    a = replace(LOW, question=own, reference="a")
    b = replace(HIGH, question=other, reference="b")
    marked = "**" + caption + "**"
    text = show(b) + "\n\x1e\n" + marked + "\n\n" + show(a)
    for tables in permutations([a, b]):
        results = Results(
            tables,
            asked=own + " / " + other,
            section_sources=(frozenset({"b"}), frozenset({"a"})),
        )
        [doubt] = results.doubts(text)
        assert doubt.kind == "paired"
        assert text[doubt.start : doubt.end] == marked
        assert doubt.facts["candidates"] == [{"question": own}]


@pytest.mark.parametrize("title", ["temperature ≤ 30", "30 ≥ temperature", "Temperature <= 30"])
def test_equivalent_comparisons_do_not_conflict(title):
    a = replace(LOW, reference="a", question="temperature <= 30")
    b = replace(HIGH, reference="b", question="temperature > 90")
    r = Results([a, b], asked=a.question + " / " + b.question, section_sources=(frozenset({"a"}),))
    assert not r.doubts(title + "\n\n" + show(a))


def test_a_title_cannot_cross_a_section_boundary():
    a = replace(LOW, question="under 30", reference="a")
    b = replace(HIGH, question="over 90", reference="b")
    r = Results(
        [a, b], asked="under 30 / over 90", section_sources=(frozenset({"b"}), frozenset({"a"}))
    )
    assert not r.doubts("over 90\n\x1e\n" + show(a))


def test_separator_grouping_is_allowed_only_on_intact_rows():
    a = replace(source(["1234.56", "765", "453"]), question="under 30", reference="a")
    b = replace(HIGH, question="over 90", reference="b")
    r = Results([a, b], asked="under 30 / over 90", section_sources=(frozenset({"a"}),))
    text = "over 90\n\n" + show(a)
    [doubt] = r.doubts(text.replace("1234.56", "1,234.56"))
    assert doubt.said == "over 90"
    for changed in ("12,34.56", "1,234.56%", "-1,234.56", "1,234.55"):
        wrong = text.replace("1234.56", changed)
        assert any(wrong[d.start : d.end].startswith("|") for d in r.doubts(wrong))


@pytest.mark.parametrize("refs", [(), ("a", "b"), ("missing",)])
def test_uncertain_title_still_needs_review_without_a_unique_cited_result(refs):
    a = replace(LOW, question="temperature < 30", reference="a")
    b = replace(HIGH, question="temperature >= 90", reference="b")
    result = Results(
        [a, b], asked=a.question + " / " + b.question, section_sources=(frozenset(refs),)
    )
    text = "temperature > 30\n\n" + show(a)
    assert any(text[d.start : d.end].startswith("|") for d in result.doubts(text))


def test_incomplete_copies_do_not_bypass_ambiguous_scope_review():
    a = replace(LOW, question="temperature < 30", reference="a")
    b = replace(HIGH, question="temperature >= 90", reference="b")
    text = "temperature > 30\n\n" + show(a)
    for table, written in (
        (a, text.rsplit("\n", 1)[0]),
        (a, text.replace("Line", "Shop")),
        (a, text.replace("Birch", "Cedar")),
        (replace(a, whole=False), text),
    ):
        result = Results(
            [table, b], asked=a.question + " / " + b.question, section_sources=(frozenset({"a"}),)
        )
        assert any(written[d.start : d.end].startswith("|") for d in result.doubts(written))


@pytest.mark.parametrize(
    ("title", "own"),
    [
        ("% > 30", "temperature < 30"),
        ("cost > 30", "temperature < 30"),
        ("temperature > 30", "temperature < -30"),
        ("temperature > 30", "temperature < 30 and cost > 90"),
        ("temperature < 30", "temperature < 30 and cost > 90"),
        ("1) temperature < 30", "temperature < 30"),
    ],
)
def test_do_not_infer_a_changed_operator_without_the_same_field_and_single_bound(title, own):
    a = replace(LOW, question=own, reference="a")
    b = replace(HIGH, question="temperature >= 90", reference="b")
    result = Results(
        [a, b], asked=a.question + " / " + b.question, section_sources=(frozenset({"a"}),)
    )
    assert not result.doubts(title + "\n\n" + show(a))


def _measurements():
    return (
        source(["1234.56", "-765.49", "453.905"], reference="a", question="temperature < 30"),
        replace(HIGH, reference="b", question="temperature >= 90"),
    )


def _report(a, b, refs=("a",)):
    return Results(
        [a, b], asked=a.question + " / " + b.question, section_sources=(frozenset(refs),)
    )


@pytest.mark.parametrize(
    "amounts",
    [
        ["1,234.56", "-765.49", "453.905"],
        ["1,235", "-765", "454"],
        ["1,234.6", "-765.5", "453.9"],
        ["1,234.56", "-765.49", "453.91"],
    ],
)
def test_displayed_rows_keep_their_own_values_in_any_order(amounts):
    a, b = _measurements()
    title = "**Group 1 - temperature < 30**"
    for order in permutations(source(amounts).rows):
        written = title + "\n\n" + show(replace(a, rows=order))
        for tables in permutations([a, b]):
            assert not _report(*tables).doubts(written)


@pytest.mark.parametrize(
    "title", ["temperature > 30", "temperature >= 30", "temperature >= 90", "other field < 30"]
)
def test_presented_rows_do_not_certify_an_unverified_caption(title):
    a, b = _measurements()
    written = title + "\n\n" + show(source(["1235", "-765", "454"]))
    for tables in permutations([a, b]):
        held = {written[d.start : d.end] for d in _report(*tables).doubts(written)}
        assert set(written.splitlines()[-3:]) <= held


@pytest.mark.parametrize(
    ("refs", "held"),
    [
        ((), False),
        (("a", "missing"), False),
        (("a", "b"), False),
        (("missing",), True),
        (("b",), True),
    ],
)
def test_a_presentation_is_of_the_result_its_caption_names_among_those_cited(refs, held):
    a, b = _measurements()
    written = "Group 1 - temperature < 30\n\n" + show(source(["1235", "-765", "454"]))
    doubts = _report(a, b, refs).doubts(written)
    assert any(written[d.start : d.end].startswith("|") for d in doubts) is held


def test_a_different_cell_or_source_cannot_settle_a_presentation():
    a, b = _measurements()
    title = "Group 1 - temperature < 30\n\n"
    valid = title + show(source(["1,235", "-765", "454"]))
    for wrong in (
        valid.replace("1,235", "1,234"),
        valid.replace("-765", "765"),
        valid.replace("454", "45.4%"),
        valid.replace("1,235", "$1,235"),
        valid.replace("1,235", "01,235"),
        valid.replace("1,235", "12,35"),
        valid.replace("1,235", "1,235.0"),
        valid.replace("454", "781"),
        valid.replace("454", "1,235").replace("Cedar | 1,235", "Cedar | 454"),
        valid.replace("Willow | 454", "Cedar | 1,235"),
        valid.replace("Willow", "Birch"),
        valid.replace("Amount", "Unrelated"),
        valid.rsplit("\n", 1)[0],
        valid + "\n| Total | 924 |",
        title + show(b),
    ):
        assert any(wrong[d.start : d.end].startswith("|") for d in _report(a, b).doubts(wrong))
    for left, right in (
        (replace(a, whole=False), b),
        (replace(a, question=""), replace(b, question="temperature >= 30")),
        (a, replace(b, reference="a")),
    ):
        assert any(
            valid[d.start : d.end].startswith("|") for d in _report(left, right).doubts(valid)
        )


def test_wrong_grouped_amount_with_all_the_right_digits_except_one_is_not_a_copy():
    a, b = _measurements()
    text = "Group 1 - temperature < 30\n\n" + show(a).replace("1234.56", "1,234.55")
    # Each line is proved by itself: the two right ones stay beside it.
    held = {text[d.start : d.end] for d in _report(a, b).doubts(text)}
    assert held == {"| Cedar | 1,234.55 |"}


def test_round_each_column_against_its_own_row_without_a_float_detour():
    a, b = _measurements()
    both = [
        replace(
            t, columns=[*t.columns, "Other"], rows=[[*r, "1000000000000000.014"] for r in t.rows]
        )
        for t in (a, b)
    ]
    body = (
        "Group 1 - temperature < 30\n\n| Line | Amount | Other |\n|---|---|---|\n"
        "| Birch | -765 | 1000000000000000.01 |\n"
        "| Willow | 454 | 1000000000000000.01 |\n"
        "| Cedar | 1235 | 1000000000000000.01 |"
    )
    r = _report(*both)
    assert not r.doubts(body)
    for wrong in (
        body.replace("000.01", "000.02", 1),
        body.replace("-765 | 1000000000000000.01", "1000000000000000.01 | -765"),
    ):
        assert any(wrong[d.start : d.end].startswith("|") for d in r.doubts(wrong))


def test_displayed_rows_can_use_equivalent_signs_but_need_a_unique_condition():
    a, b = _measurements()
    a = replace(a, question="temperature <= 30")
    written = "temperature ≤ 30\n\n" + show(source(["1,235", "-765", "454"]))
    assert not _report(a, b).doubts(written)
    also = replace(b, question="other warehouses where temperature <= 30")
    assert any(written[d.start : d.end].startswith("|") for d in _report(a, also).doubts(written))


@pytest.mark.parametrize(
    ("title", "question"),
    [
        ("30", "temperature < 30"),
        ("temperature < 30", "temperature < 30%"),
        ("temperature < 30", "temperature < 30 and weight > 41"),
        ("temperature < 30", "temperature < -30"),
        ("temperature 30", "temperature != 30"),
        ("temperature != 30", "temperature = 30"),
    ],
)
def test_a_bound_alone_or_a_changed_condition_cannot_release_rows(title, question):
    a, b = _measurements()
    written = "Group 1 - " + title + "\n\n" + show(source(["1,235", "-765", "454"]))
    result = _report(replace(a, question=question), b)
    assert any(written[d.start : d.end].startswith("|") for d in result.doubts(written))
