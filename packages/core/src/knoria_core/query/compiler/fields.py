"""What a spec asks for that no part of the compiler would compute: refused, with the
reason, rather than left out of the query without a word.

Each shape of a measure and a breakdown takes some fields and not others; a field set
where it is not taken would be read as nothing. Until the plan checks every field a
node consumes (phase 2), the combinations that were left out are named here.
"""

from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import Period, QuerySpec, Window


def _period(period: Period | None) -> None:
    if period is not None and period.start > period.end:
        raise CompileError(
            f"기간의 시작({period.start})이 끝({period.end})보다 늦습니다. "
            "start와 end를 바로 적으세요."
        )


def _window(window: Window | None, said: str) -> None:
    if window is not None and window.start_days >= window.end_days:
        raise CompileError(
            f"{said}: 창의 시작(start_days={window.start_days})은 "
            f"끝(end_days={window.end_days})보다 앞이어야 합니다. 끝은 포함하지 않으니, 기준일 "
            "전 7일은 -7과 0입니다."
        )


def refuse_contradictions(spec: QuerySpec) -> None:
    """A spec whose fields say two things at once, or an empty range: refused, not read one
    way."""
    if spec.answerable and spec.clarify is not None:
        raise CompileError(
            "되물을 것(clarify)이 있으면 answerable은 false입니다. 답할 수 있으면 clarify를 "
            "비우세요."
        )
    _period(spec.period)
    if spec.over is not None:
        _period(spec.over.period)
        for window in spec.over.windows:
            _window(window, "안쪽 질의의 창")
    for window in spec.windows:
        _window(window, "질문의 창")
    for measure in spec.measures:
        _window(measure.window, measure.label)
    if spec.funnel is not None:
        extra = [
            name
            for name, value in (
                ("measures", spec.measures),
                ("top", spec.top),
                ("top_per_group", spec.top_per_group),
                ("compare", spec.compare),
                ("offset", spec.offset),
            )
            if value
        ]
        if extra:
            raise CompileError(
                f"퍼널은 단계마다 도달한 대상 수를 셉니다: {', '.join(extra)}을(를) 비우세요."
            )


def refuse_left_out(spec: QuerySpec) -> None:
    refuse_contradictions(spec)
    for measure in spec.measures:
        said = measure.label
        if measure.metric and (measure.gap or measure.between):
            raise CompileError(
                f"{said}: 지표에는 간격(gap)이나 사이(between)를 붙이지 않습니다. 임시 집계로 "
                "table·column·aggregation을 적으세요."
            )
        if measure.gap and measure.between:
            raise CompileError(f"{said}: 간격(gap)과 사이(between)는 한 측정값에 하나만 씁니다.")
        if measure.derive is not None:
            extra = [
                name
                for name, value in (
                    ("period_shift", measure.period_shift),
                    ("gap", measure.gap),
                    ("between", measure.between),
                    ("window", measure.window),
                    ("rows_in", measure.rows_in),
                    ("filters", measure.filters),
                )
                if value
            ]
            if extra:
                raise CompileError(
                    f"{said}: 파생 값에는 {', '.join(extra)}을(를) 쓰지 않습니다. 파생하는 "
                    "측정값(of)에 적으세요."
                )
    for dimension in spec.dimensions:
        if dimension.bins and dimension.time_grain:
            raise CompileError(
                f"{dimension.label}: 구간(bins)과 시간 단위(time_grain)는 한 기준에 하나만 씁니다."
            )
