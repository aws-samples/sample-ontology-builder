"""What a spec asks for that no part of the compiler would compute: refused, with the
reason, rather than left out of the query without a word.

Each shape of a measure and a breakdown takes some fields and not others; a field set
where it is not taken would be read as nothing. Until the plan checks every field a
node consumes (phase 2), the combinations that were left out are named here.
"""

from knoria_core.query.compiler.result import CompileError
from knoria_core.query.spec import Period, QuerySpec, Window
from knoria_core.query.windows import degenerate, said


def _period(period: Period | None) -> None:
    if period is not None and period.start > period.end:
        raise CompileError("period.order", start=period.start, end=period.end)


def _window(window: Window | None, measure: str) -> None:
    code = degenerate(window) if window is not None else ""
    if window is not None and code:
        raise CompileError(code, text=said(code, window, measure))


def refuse_contradictions(spec: QuerySpec) -> None:
    """A spec whose fields say two things at once, or an empty range: refused, not read one
    way."""
    if spec.answerable and spec.clarify is not None:
        raise CompileError("spec.clarify_answerable")
    if spec.answerable and spec.parts:
        raise CompileError("spec.parts_answerable")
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
            raise CompileError("funnel.fields", fields=", ".join(extra))


def refuse_left_out(spec: QuerySpec) -> None:
    refuse_contradictions(spec)
    for measure in spec.measures:
        said = measure.label
        if measure.metric and (measure.gap or measure.between):
            raise CompileError("gap.metric" if measure.gap else "between.metric", measure=said)
        if measure.gap and measure.between:
            raise CompileError("gap.between", measure=said)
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
                raise CompileError("derive.fields", measure=said, fields=", ".join(extra))
    for dimension in spec.dimensions:
        if dimension.bins and dimension.time_grain:
            raise CompileError("dimension.bins", dimension=dimension.label)
