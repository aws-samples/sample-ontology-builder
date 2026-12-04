"""A sheet's header rows as a model reads them, held to the sheet (header_roles)."""

from core.documents.header_roles import (
    HeaderAnswer,
    HeaderRoles,
    HeaderRow,
    candidates,
    checked,
    read_header_roles,
)

SHEET = [
    (1, ["테이블", "컬럼", "PK", "설명"]),
    (2, ["orders", "id", "Y", "주문 ID"]),
    (3, ["orders", "status", "N", "상태 (화면 표시 진행)"]),
    (5, ["Billing codes", "", "", ""]),
    (6, ["코드", "뜻", "", ""]),
    (7, ["A", "활성", "", ""]),
]


def test_candidates_are_the_first_rows_of_each_block_with_the_values_under_them():
    found = candidates([("s", SHEET)])
    # A block's first two rows of two or more cells: after the sheet's start, and after
    # the empty row 4 and the one-cell title of row 5.
    assert [c.row for c in found] == [1, 2, 6, 7]
    [header, *_] = found
    assert header.values[2] == ["Y", "N"]
    # A value holding a bracket is shown first: a screen label written inside a meaning.
    assert header.samples[3][0] == "상태 (화면 표시 진행)"
    assert "values" not in header.model_dump()


def answer(*rows):
    return HeaderAnswer.model_validate({"rows": list(rows)})


def test_a_reading_is_held_to_the_rows_it_was_shown():
    shown = candidates([("s", SHEET)])
    kept = checked(
        shown,
        answer(
            {
                "sheet": "s",
                "row": 1,
                "header": True,
                "columns": [
                    {"column": 0, "role": "collection"},
                    {"column": 1, "role": "column"},
                    # One column per role: the second `column` is dropped.
                    {"column": 3, "role": "column"},
                    {"column": 2, "role": "primary_key", "unmarked": ["N", "없음"]},
                    # Past the row, and an empty cell: dropped.
                    {"column": 9, "role": "type"},
                ],
            },
            # A row not shown, a row said to be no header: nothing.
            {"sheet": "s", "row": 4, "header": True, "columns": [{"column": 0, "role": "code"}]},
            {"sheet": "s", "row": 2, "header": False, "columns": [{"column": 0, "role": "code"}]},
            {
                "sheet": "s",
                "row": 6,
                "header": True,
                "columns": [
                    {"column": 0, "role": "code"},
                    {"column": 1, "role": "meaning", "display_marker": "화면 표시"},
                    {"column": 2, "role": "display"},
                ],
            },
        ),
    )
    assert [(r.row, [(c.column, c.role) for c in r.columns]) for r in kept] == [
        (1, [(0, "collection"), (1, "column"), (2, "primary_key")]),
        (6, [(0, "code"), (1, "meaning")]),
    ]
    # A mark meaning "no" is one the column holds; display words are words its values hold.
    assert kept[0].columns[2].unmarked == ["N"]
    assert kept[1].columns[1].display_marker == ""


def test_a_header_written_again_lower_down_is_the_same_header():
    roles = HeaderRoles(
        rows=[HeaderRow(sheet="s", row=1, cells=["Code", "Meaning", ""], columns=[])]
    )
    assert roles.of("s", 1) is not None
    assert roles.of("s", 9, ["code ", "Meaning"]) is not None
    assert roles.of("s", 9, ["Code", "Other"]) is None
    assert roles.of("t", 9, ["Code", "Meaning"]) is None


def test_an_answer_the_model_gives_unusably_twice_reads_no_header():
    calls = []

    def invoke(body):
        calls.append(body)
        return {"output": {"message": {"content": [{"text": "no tool"}]}}}

    found = read_header_roles(candidates([("s", SHEET)]), invoke)
    assert found.rows == [] and len(calls) == 2
