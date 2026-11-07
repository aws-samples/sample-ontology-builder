"""The role checker consumes a wire contract, never the producer or SQL interpreter."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import check_answer_roles as checker


def receipt(columns=None, roles=None, rows=None, types=None):
    return {
        "id": "independent",
        "question": "independent fixture",
        "status": "answered",
        "asked_at": "2024-03-01T01:00:00Z",
        "answer": {
            "status": "answered",
            "columns": ["unseen amount"] if columns is None else columns,
            "column_schema": {
                "version": 1,
                "columns": [{"role": "measure"}] if roles is None else roles,
            },
            "column_types": ["bigint"] if types is None else types,
            "rows": [["30"]] if rows is None else rows,
        },
    }


def expected(**extra):
    return {"q": "independent fixture", "expect": "answer", "gold": 30, **extra}


def check(item, want=None, base=None):
    return checker.check([item], expected() if want is None else want, base or Path("."))


@pytest.mark.parametrize("header", ["unseen amount", "count 581", "arbitrary currency 937"])
def test_header_spelling_is_not_a_selector(header):
    item = receipt(columns=[header])
    assert check(item).outcome == "PASS"


@pytest.mark.parametrize("index", [0, 1, 2])
def test_measure_position_and_appended_share_do_not_choose_the_value(index):
    columns, roles, values = ["a", "b"], [{"role": "dimension"}] * 2, ["30", "0.5"]
    columns.insert(index, "c")
    roles.insert(index, {"role": "measure"})
    values.insert(index, "30")
    item = receipt(columns, roles, [values], ["double"] * 3)
    assert check(item).outcome == "PASS"
    item["answer"]["rows"][0][index] = "999"
    assert check(item).outcome == "FAIL"


def test_duplicate_headers_are_unambiguous_when_roles_are_explicit():
    item = receipt(
        ["same", "same"],
        [{"role": "dimension"}, {"role": "measure"}],
        [["wrong", "30"]],
        ["varchar", "bigint"],
    )
    assert check(item).outcome == "PASS"


@pytest.mark.parametrize(
    "schema",
    [
        None,
        {},
        {"version": True, "columns": []},
        {"version": 2, "columns": []},
        {"version": 1, "columns": []},
        {"version": 1, "columns": ["measure"]},
        {"version": 1, "columns": [{"role": {"unexpected": 1}}]},
        {"version": 1, "columns": [{"role": "secret"}]},
        {"version": 1, "columns": [{"role": "measure", "binding": "private"}]},
        {"version": 1, "columns": [{"role": "measure", "of": None}]},
        {"version": 1, "columns": [{"role": "measure"}], "key": "private"},
    ],
)
def test_missing_unsupported_or_invalid_schema_is_unverified(schema):
    item = receipt()
    item["answer"]["column_schema"] = schema
    assert check(item).outcome == "UNVERIFIED"


@pytest.mark.parametrize("parent", [True, False, -1, 4, "0", 1.0, None])
def test_of_requires_a_current_zero_based_dimension_index(parent):
    item = receipt(
        ["key", "name", "m"],
        [{"role": "dimension"}, {"role": "dimension_label", "of": parent}, {"role": "measure"}],
        [["1", "item", "30"]],
        ["bigint", "varchar", "bigint"],
    )
    assert check(item).outcome == "UNVERIFIED"


def test_of_cannot_point_to_a_measure_or_itself():
    item = receipt(
        ["label", "m"],
        [{"role": "dimension_label", "of": 1}, {"role": "measure"}],
        [["item", "30"]],
        ["varchar", "bigint"],
    )
    assert check(item).outcome == "UNVERIFIED"
    item["answer"]["column_schema"]["columns"][0]["of"] = 0
    assert check(item).outcome == "UNVERIFIED"


@pytest.mark.parametrize("role", ["measure", "unknown"])
def test_a_second_measure_or_unknown_column_never_uses_the_one_matching_gold(role):
    item = receipt(
        ["a", "b"], [{"role": "measure"}, {"role": role}], [["30", "999"]], ["bigint", "bigint"]
    )
    assert check(item).outcome == "UNVERIFIED"


@pytest.mark.parametrize("types", [None, [], ["unknown"], ["varchar"], ["decimal(2,3)"], ["bool"]])
def test_numeric_type_is_required_without_guessing_from_cells(types):
    item = receipt()
    item["answer"]["column_types"] = types
    assert check(item).outcome == "UNVERIFIED"


def named():
    return receipt(
        ["new key", "new name", "new amount"],
        [{"role": "dimension"}, {"role": "dimension_label", "of": 0}, {"role": "measure"}],
        [["7", "Jane Peacock", "30"]],
        ["bigint", "varchar", "double"],
    )


def name_key():
    return {"mode": "name_label", "values": ["Peacock", "Jane Peacock"]}


def test_exact_predeclared_name_values_and_no_fullname_invention():
    item, want = named(), expected(key=name_key())
    assert check(item, want).outcome == "PASS"
    item["answer"]["rows"][0][1] = "Peacock"
    assert check(item, want).outcome == "PASS"
    item["answer"]["rows"][0][1] = "John Peacock"
    assert check(item, want).outcome == "FAIL"


def test_raw_id_header_that_looks_like_given_name_remains_a_dimension():
    item = named()
    item["answer"]["columns"][0] = "First name"
    assert check(item, expected(key=name_key())).outcome == "PASS"


def test_more_than_one_matching_identity_row_fails_even_with_different_allowed_forms():
    item = named()
    item["answer"]["rows"].append(["8", "Peacock", "30"])
    assert check(item, expected(key=name_key())).outcome == "FAIL"


def test_name_mode_never_falls_back_to_the_raw_dimension():
    item = receipt(
        ["name", "m"],
        [{"role": "dimension"}, {"role": "measure"}],
        [["Jane Peacock", "30"]],
        ["varchar", "double"],
    )
    assert check(item, expected(key=name_key())).outcome == "UNVERIFIED"
    assert (
        check(item, expected(key={"mode": "dimension", "values": ["Jane Peacock"]})).outcome
        == "PASS"
    )


@pytest.mark.parametrize("extra_role", ["dimension", "dimension_label"])
def test_multiple_dimensions_or_labels_cannot_be_disambiguated_using_values(extra_role):
    item = named()
    item["answer"]["columns"].insert(2, "additional")
    item["answer"]["column_types"].insert(2, "varchar")
    item["answer"]["rows"][0].insert(2, "unrelated")
    role = {"role": extra_role, **({"of": 0} if extra_role == "dimension_label" else {})}
    item["answer"]["column_schema"]["columns"].insert(2, role)
    assert check(item, expected(key=name_key())).outcome == "UNVERIFIED"


def test_given_surname_output_is_not_recombined_or_selected_by_header():
    item = receipt(
        ["First", "Last", "m"],
        [{"role": "dimension"}, {"role": "dimension"}, {"role": "measure"}],
        [["John", "Peacock", "30"]],
        ["varchar", "varchar", "double"],
    )
    assert check(item, expected(key=name_key())).outcome == "UNVERIFIED"


def test_column_permutation_uses_remapped_of_and_not_labels():
    item = named()
    a = item["answer"]
    for field in ("columns", "column_types"):
        a[field] = [a[field][2], a[field][1], a[field][0]]
    a["rows"] = [[a["rows"][0][2], a["rows"][0][1], a["rows"][0][0]]]
    a["column_schema"]["columns"] = [
        {"role": "measure"},
        {"role": "dimension_label", "of": 2},
        {"role": "dimension"},
    ]
    result = check(item, expected(key=name_key()))
    assert (result.outcome, result.measure_index, result.key_index) == ("PASS", 0, 1)


@pytest.mark.parametrize(
    "field,value",
    [
        ("preview_clipped", False),
        ("row_offset", 0),
        ("sql_truncated", False),
        ("next_offset", None),
    ],
)
def test_even_unclipped_compact_views_are_not_raw_numeric_inputs(field, value):
    item = receipt()
    item["answer"][field] = value
    assert check(item).reason == "full_data_required"


def test_scope_refusal_and_status_only_checks_do_not_require_a_result_schema():
    item = receipt()
    item["status"] = "not_answerable"
    del item["answer"]
    assert check(item, expected(expect="not_answerable")).outcome == "PASS"
    item["status"] = "needs_clarification"
    assert check(item, expected(expect="any")).outcome == "PASS"
    assert check(item, expected(expect="any", no_clarify=True)).outcome == "FAIL"


def test_any_still_checks_answered_numbers():
    item = receipt()
    assert check(item, expected(expect="any")).outcome == "PASS"
    item["answer"]["rows"] = [["999"]]
    assert check(item, expected(expect="any")).outcome == "FAIL"


def test_scalar_gold_cannot_arbitrarily_take_one_of_several_rows():
    item = receipt(rows=[["30"], ["10"]])
    assert check(item).reason == "scalar_requires_one_row"
    want = expected(ordered=True, order_by={"direction": "desc"})
    assert check(item, want).outcome == "PASS"
    item["answer"]["rows"][1][0] = "40"
    assert check(item, want).outcome == "FAIL"


def test_full_row_bag_keeps_duplicate_multiplicity_and_order_policy():
    item = receipt(
        ["key", "n"],
        [{"role": "dimension"}, {"role": "measure"}],
        [["B", "2"], ["A", "1"], ["A", "1"]],
        ["varchar", "bigint"],
    )
    want = {
        "q": "independent fixture",
        "expect": "answer",
        "gold_rows": [["A", 1], ["A", 1], ["B", 2]],
    }
    assert check(item, want).outcome == "PASS"
    assert check(item, {**want, "ordered": True}).outcome == "FAIL"
    item["answer"]["rows"][2] = ["B", "2"]
    assert check(item, want).outcome == "FAIL"


def test_truncated_rows_cannot_establish_full_bag_equality():
    item = receipt()
    item["answer"]["notes"] = [{"code": "answer.truncated"}]
    want = {"q": "independent fixture", "expect": "answer", "gold_rows": [[30]]}
    assert check(item, want).reason == "full_rows_unavailable"


def test_measure_and_key_selection_do_not_read_rows_gold_spec_or_sql():
    class Guard(dict):
        def get(self, name, *args):
            assert name not in {"rows", "gold", "gold_any", "spec", "sql", "source"}
            return super().get(name, *args)

    answer = Guard(named()["answer"])
    selected, roles = checker.measure_column(answer)
    assert selected == 2
    assert checker.key_column(roles, name_key()) == 1


@pytest.mark.parametrize("field", ["value_column", "gold_key"])
def test_old_alias_or_identity_selector_is_not_silently_reused(field):
    assert check(receipt(), expected(**{field: {}})).reason == "legacy_selector_unsupported"


def test_independent_csv_reference_and_period_check_still_apply(tmp_path):
    raw = b"Id,START\na,2023-03-01T00:00:00Z\nb,2024-02-29T12:00:00Z\nb,2024-02-29T12:00:00Z\n"
    (tmp_path / "reference.csv").write_bytes(raw)
    want = {
        "q": "independent fixture",
        "expect": "answer",
        "gold_source": {
            "kind": "recent_calendar_months_csv",
            "file": "reference.csv",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "months": 12,
            "question_timezone": "Asia/Seoul",
            "date_column": "START",
            "distinct_column": "Id",
        },
    }
    item = receipt(rows=[["2"]])
    item["answer"]["spec"] = {"period": {"start": "2023-03-01", "end": "2024-02-29"}}
    assert check(item, want, tmp_path).outcome == "PASS"
    item["answer"]["spec"]["period"]["start"] = "2023-03-02"
    assert check(item, want, tmp_path).outcome == "FAIL"
    item["answer"]["spec"] = None
    assert check(item, want, tmp_path).outcome == "UNVERIFIED"


def test_cli_reports_zero_unverified_without_printing_question_or_cells(tmp_path, capsys):
    log, gold, out = [tmp_path / name for name in ("raw.json", "gold.json", "out.json")]
    log.write_text(json.dumps([receipt()]))
    gold.write_text(json.dumps([expected()]))
    assert checker.main([str(log), str(gold), "--out", str(out)]) == 0
    stdout = capsys.readouterr().out
    assert json.loads(stdout)["outcomes"] == {"PASS": 1, "FAIL": 0, "UNVERIFIED": 0}
    assert "independent fixture" not in stdout and "unseen amount" not in stdout
    assert json.loads(out.read_text())["cases"][0]["measure_index"] == 0


def test_missing_or_duplicate_receipts_fail_before_cli_can_claim_success(tmp_path):
    log, gold, out = [tmp_path / name for name in ("raw.json", "gold.json", "out.json")]
    log.write_text("[]")
    gold.write_text(json.dumps([expected()]))
    with pytest.raises(ValueError, match="count"):
        checker.main([str(log), str(gold), "--out", str(out)])
    log.write_text(json.dumps([receipt(), copy.deepcopy(receipt())]))
    with pytest.raises(ValueError, match="duplicate"):
        checker.read_receipts(log)


def test_compat_cli_preserves_verdict_list_and_pass_lines_using_the_same_checker(tmp_path, capsys):
    log, gold, out = [tmp_path / name for name in ("run.log", "gold.json", "out.json")]
    earlier = receipt()
    earlier["status"] = "running"
    log.write_text(
        'INFO {"metadata": true}\n' + json.dumps(earlier) + "\n" + json.dumps(receipt()) + "\n"
    )
    gold.write_text(json.dumps([expected()]))
    assert checker.compat_main([str(log), str(gold), "--out", str(out)]) == 0
    values = json.loads(out.read_text())
    assert isinstance(values, list) and len(values) == 1
    assert values[0]["question"] == expected()["q"] and values[0]["outcome"] == "PASS"
    lines = capsys.readouterr().out.splitlines()
    assert sum("PASS" in line for line in lines) == 1
    summary = json.loads(next(line[9:] for line in lines if line.startswith("summary: ")))
    assert summary["outcomes"] == {"pass": 1, "fail": 0, "unverified": 0}
    assert checker.compat_main([str(log), str(gold)]) == 0


@pytest.mark.parametrize("problem", ["wrong", "missing_schema", "compact"])
def test_compat_cli_never_restores_legacy_header_or_value_inference(tmp_path, problem):
    item = receipt()
    if problem == "wrong":
        item["answer"]["rows"] = [["999"]]
    elif problem == "missing_schema":
        del item["answer"]["column_schema"]
    else:
        item["answer"]["preview_clipped"] = False
    log, gold, out = [tmp_path / name for name in ("run.log", "gold.json", "out.json")]
    log.write_text("log metadata\n" + json.dumps(item))
    gold.write_text(json.dumps([expected()]))
    assert checker.compat_main([str(log), str(gold), "--out", str(out)]) == 1
    result = json.loads(out.read_text())[0]
    assert result["outcome"] == ("FAIL" if problem == "wrong" else "UNVERIFIED")
