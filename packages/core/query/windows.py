"""A window that tells no rows apart, refused with words the reading can act on (the
5.1 live answer, 5.1.1): one of no days, or one whose anchor is the row's own date with
nothing picked. Each row's date against itself: a window before it holds no row, one
around it every row, whatever the data. The days around one date are a measure's
conditions on its date (filters, between), which the words say so that the reading sent
back can write them."""

from core.query.spec import Window

EMPTY = (
    "{measure}: 창의 시작(start_days={start})은 끝(end_days={end})보다 앞이어야 합니다. 끝은 "
    "포함하지 않으니, 기준일 전 7일은 -7과 0입니다."
)
ANCHOR_SELF = (
    "{measure}: 창의 기준일(anchor)이 세는 행의 날짜 자신({column})이라 행마다 늘 창 안이거나 늘 "
    "밖입니다. 특정 날짜의 앞뒤 며칠이면 창 대신 그 측정값의 조건(filters)에 날짜 범위를 "
    "between으로 적으세요(예: 3월 10일 전 3일은 between [3월 7일, 3월 9일]). 대상마다의 "
    "가장 이른·늦은 날 기준이면 anchor_pick을 적으세요."
)


def degenerate(window: Window) -> str:
    """The code a window is refused by ("window.empty", "window.anchor_self"), or ""."""
    if window.start_days >= window.end_days:
        return "window.empty"
    same = (window.anchor.table, window.anchor.column, window.anchor.via) == (
        window.column.table,
        window.column.column,
        window.column.via,
    )
    if same and window.anchor_pick is None:
        return "window.anchor_self"
    return ""


def said(code: str, window: Window, measure: str) -> str:
    """The words of a window's refusal."""
    template = EMPTY if code == "window.empty" else ANCHOR_SELF
    return template.format(
        measure=measure, start=window.start_days, end=window.end_days, column=window.column.column
    )
