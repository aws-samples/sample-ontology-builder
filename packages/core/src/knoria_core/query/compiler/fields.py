"""What a spec asks for that no part of the compiler would compute: refused, with the
reason, rather than left out of the query without a word.

Each shape of a measure and a breakdown takes some fields and not others; a field set
where it is not taken would be read as nothing. Until the plan checks every field a
node consumes (phase 2), the combinations that were left out are named here.
"""

from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import QuerySpec


def refuse_left_out(spec: QuerySpec) -> None:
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
