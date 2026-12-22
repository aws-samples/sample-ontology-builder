"""A data result carries each numeric column's highest and lowest, computed by code
(mcp_contract.views.column_extremes): what an answer calls highest is that, never read off
the rows by a model (2026-12-03: 81 traders' averages, the wrong one called highest)."""

from mcp_contract.views import answer_view, column_extremes

from application.questions.agent_context import compacted

ROWS = [
    ["TR27625", "0.0056", "Below"],
    ["TR81713", "0.6071", "Above"],
    ["TR52729", "0.654", "Above"],
]


def test_each_numeric_column_s_highest_and_lowest_with_its_row():
    assert column_extremes(["trader", "avg_omi", "flag"], ROWS) == [
        {
            "column": "avg_omi", "highest": "0.654", "highest_row": "TR52729",
            "lowest": "0.0056", "lowest_row": "TR27625", "rows": 3,
        }
    ]  # fmt: skip
    # A share as its rows show it; the one number of a column is not its highest.
    shares = column_extremes(["g", "share"], [["a", "0.25"], ["b", "0.5"]], {1})
    assert (shares[0]["highest"], shares[0]["lowest"]) == ("50%", "25%")
    assert column_extremes(["g", "n"], [["a", "1"], ["b", None]]) == []
    assert column_extremes(["n"], []) == []


def test_a_result_carries_them_unless_its_rows_are_cut_and_keeps_them_compacted():
    question = {
        "id": "q", "status": "answered", "conversation_id": "c",
        "answer": {"status": "answered", "columns": ["trader", "avg_omi", "flag"], "rows": ROWS},
    }  # fmt: skip
    shown = answer_view("p", question)
    assert shown["column_extremes"][0]["highest_row"] == "TR52729"
    assert shown["value_counts"] == [{"column": "flag", "counts": {"Above": 2, "Below": 1}}]
    for facts in ("column_extremes", "value_counts"):
        assert compacted(shown)[facts] == shown[facts]
    cut = {**question, "answer": {**question["answer"], "truncated": True}}
    assert answer_view("p", cut)["column_extremes"] is None
    assert "value_counts" not in answer_view("p", cut)


def test_displayed_mcp_amounts_keep_the_usd_rule_in_rows_and_extremes():
    question = {
        "id": "q",
        "status": "answered",
        "answer": {
            "columns": ["Market", "Revenue", "Sales"],
            "rows": [["A", "1220.85", "2"], ["B", "912.0", "1"]],
            "column_readings": ["", "usd", "number"],
        },
    }
    result = answer_view("p", question)
    assert result["rows"] == [["A", "$1,220.85", "2"], ["B", "$912.00", "1"]]
    assert result["column_extremes"][0]["highest"] == "$1,220.85"
    assert question["answer"]["rows"][0][1] == "1220.85"
