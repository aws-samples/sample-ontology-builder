"""Why a spec is not compiled: a code and its values, as a note is (query/notes.py).

Three kinds, three types. `ResolveError`: a name, a path or a date the knowledge does
not bind to one thing. `Unsupported`: a combination the compiler does not compute; both
are said to the person, and to the model on a retry, from the code. `PlanBug`: a plan
function built a plan that breaks an invariant; never a refusal, a test must catch it
and in operation it is an alarm.

The codes are a closed set: a code not listed here cannot be raised.
"""

from typing import Any

from knoria_core.query.code_values import SAID as VALUE_UNCHECKED
from knoria_core.query.over_columns import SAID as OVER_COLUMN

_KO = {
    # resolve
    "answer.unanswerable": "{reason}",
    "answer.nothing": "무엇을 계산할지 정하지 못했습니다.",
    "table.unknown": "없는 테이블 {table}",
    "column.unknown": "{table}에 없는 컬럼 {column}",
    "metric.unknown": "없는 지표 {metric}",
    "metric.invalid": "지표 {metric}은(는) 검증되지 않았습니다: {problems}",
    "metric.denominator_missing": "지표 {metric}의 분모 지표 {denominator}가 지식에 없습니다.",
    "metric.rule_only": (
        "지표 {metric}은(는) 규칙({column} = '{value}'인 행을 모든 수치에서 뺌)이 빼는 행만 "
        "세므로 규칙 아래에서는 늘 0입니다. 이 행을 세려면 지식에서 규칙의 적용 범위를 고쳐야 "
        "합니다."
    ),
    # A condition on a value held on day after day (query/sticky.py).
    "condition.sticky_reading": (
        "{column}의 {values}은(는) 한 번 그 값이 되면 다음 날에도 유지되는 상태입니다. "
        "조건의 reading을 정해 주세요: entries(그날 새로 그 값이 된 대상, 전날은 아님) 또는 "
        "holders(그날 그 값인 대상). 질문이 사건(이탈한, 가입한)을 묻는지 상태(~상태인, 기준, "
        "보유)를 묻는지로 정합니다."
    ),
    "condition.reading_unneeded": (
        "{column}의 조건에는 reading({reading})을 쓰지 않습니다: 그날그날 바뀌는 값이거나 "
        "유지되는 상태가 아닌 값입니다. reading을 비우세요."
    ),
    "condition.entries_mixed": (
        "{column}의 entries는 유지되는 상태인 값({values})에만 씁니다. 그 밖의 값은 조건을 "
        "나눠 적으세요."
    ),
    "measure.sticky_reading": (
        "{measure}의 지표는 한 번 그 값이 되면 이어지는 상태({values})를 셉니다. 측정값의 "
        "reading을 정해 주세요: entries(그날 새로 그 값이 된 대상, 전날은 아님) 또는 holders(그날 "
        "그 값인 대상). 질문이 사건(이탈한)을 묻는지 상태(~상태인, 기준, 보유)를 묻는지로 정합니다."
    ),
    "measure.reading_unneeded": (
        "{measure}에는 reading({reading})을 쓰지 않습니다: 그 지표는 이어지는 상태를 세지 "
        "않습니다. reading을 비우세요."
    ),
    "condition.entries_where": (
        "{column}의 entries(그날 새로 그 값이 된 대상)는 질문이나 측정값의 조건에서, 세는 "
        "테이블의 자기 컬럼에만 씁니다."
    ),
    "measure.incomplete": "{measure}: 지표도, 테이블과 집계 방법도 없습니다.",
    "measure.needs_column": "{measure}: {aggregation}에는 컬럼이 필요합니다.",
    "measure.not_number": (
        "{measure}: {aggregation}은(는) 숫자에만 쓸 수 있는데 {column}은(는) 숫자가 아닙니다."
    ),
    "measure.duplicate": (
        "이름만 다르고 계산이 같은 측정값이 있습니다. 대상을 나눠 비교하려면 측정값이 아니라 "
        "기준(dimension)으로 나누세요."
    ),
    "time.ambiguous": (
        "{table}에는 날짜가 여럿이라 기간을 어느 날짜로 셀지 정해 주세요({candidates}): "
        "period.column에 적습니다."
    ),
    "join.day_form": (
        "{join}: 자식 날짜({child})와 부모 날짜({parent})의 형식이 달라 같은 날로 맞출 수 없습니다."
    ),
    "time.not_time": "{column}은(는) 날짜가 아니라 시간 단위로 나눌 수 없습니다.",
    "period.no_time": "{measure}: {table}에는 날짜가 없어 기간을 걸 수 없습니다.",
    "period.order": "기간의 시작({start})이 끝({end})보다 늦습니다.",
    "period.column_not_time": (
        "기간을 거는 컬럼 {column}은(는) 날짜가 아닙니다. 날짜 컬럼({dates}) 중에서 적어 주세요."
    ),
    "period.column_elsewhere": (
        "기간을 거는 날짜 {column}은(는) 세는 행의 날짜가 아닙니다. 그 날짜로 거르려면 "
        "period.column 대신 조건(filters)에 between으로 적으세요."
    ),
    "period.column_unused": (
        "{measure}은(는) 제 날짜 {own}(으)로 기간을 세어, 기간을 건 {column}은(는) 쓰이지 "
        "않습니다. {own}(으)로 세려면 period.column을 비우고, {column}(으)로 거르려면 조건에 "
        "between으로 적으세요."
    ),
    "period.quote_not_asked": (
        "기간의 원문 '{quote}'이(가) 질문에 없습니다. 질문이 날짜를 말하지 않았으면 "
        "RelativePeriod로 다시 쓰세요."
    ),
    "period.quote_without_year": (
        "기간의 원문 '{quote}'에는 연도가 없습니다. 연도 없이 부른 달·날은 "
        "RelativePeriod(relative='named')로 쓰세요."
    ),
    "period.relative_fields": "상대 기간 {relative}에는 {needs}을(를) 적고 {extra}은(는) 비웁니다.",
    "period.no_such_day": "{month}월 {day}일은 없는 날짜입니다.",
    "path.none": "{start}에서 {goal}(으)로 이어지는 확인된 조인이 없습니다.",
    "path.ambiguous": (
        "{start}에서 {goal}(으)로 가는 조인 경로가 여럿이고 측정으로 가려지지 않습니다: {chains}."
    ),
    "filter.empty_list": "조건 {column} {op}에 값이 없습니다(빈 목록). 값을 하나 이상 주세요.",
    "filter.one_value": "조건 {column} {op}에는 값을 하나만 씁니다.",
    "filter.no_value": "조건 {column} {op}에 값이 없습니다.",
    "filter.code_set_unknown": "없는 코드 묶음 {code_set}입니다.",
    "filter.code_set_op": (
        "코드 묶음 조건 {column}에는 in(묶음에 드는 것)이나 not in(들지 않는 것)만 쓰고 "
        "값은 비웁니다: {op}."
    ),
    "filter.code_set_column": "코드 묶음 {code_set}은(는) {column}의 코드 묶음이 아닙니다.",
    "filter.code_set_day": (
        "코드 묶음 {code_set}에 드는지는 날마다 다른데, {table}의 행에는 그 날이 없고 "
        "사전의 최신 날짜도 알 수 없습니다."
    ),
    "filter.between": "조건 {column} between에는 [낮은 값, 높은 값] 두 값을 씁니다.",
    "filter.value_type": "조건 값 {value!r}이(가) {column}의 타입({type})에 맞지 않습니다.",
    "filter.value_unchecked": VALUE_UNCHECKED,
    "spec.over_dimension": OVER_COLUMN,
    "spec.over_measure": OVER_COLUMN,
    "rows_in.dimension_fields": (
        "{dimension}: 다른 테이블 유무로 나누는 기준에는 시간 단위·구간·fill을 쓰지 않습니다."
    ),
    "rows_in.filter_table": "rows_in의 조건은 그 테이블({other})의 컬럼에만 겁니다: {table}.",
    "rows_in.subject": (
        "{table}의 행을 세는 행과 이을 대상이 하나로 정해지지 않습니다({candidates}): "
        "rows_in.subject에 대상 테이블을 적어 주세요."
    ),
    "rows_in.tie": "{table}의 행을 대상 {subject}에 이을 조인이 하나로 정해지지 않습니다.",
    "rows_in.of": (
        "{table}에서 다음 기간이나 날짜 범위를 보려면 date와 이 행의 날짜(of)가 필요합니다."
    ),
    "rows_in.range": (
        "날짜 범위에는 시작({start})과 끝({end})이 필요하고 시작이 끝보다 앞서야 합니다."
    ),
    "rows_in.opposite": (
        "같은 대상에 행이 있음과 없음을 함께 걸면 남는 행이 없습니다. 둘을 비교하려면 그 테이블의 "
        "rows_in으로 나누는 기준(dimension)을 쓰세요."
    ),
    "rows_in.not_yet": (
        "{table}의 데이터가 {newest}까지라 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요."
    ),
    "gap.metric": (
        "{measure}: 지표에는 간격(gap)을 붙이지 않습니다. 임시 집계로 table·aggregation을 적으세요."
    ),
    "gap.between": "{measure}: 간격(gap)과 사이(between)는 한 측정값에 하나만 씁니다.",
    "between.column": (
        "{measure}: 사이(between)를 세는 측정값에는 column을 비웁니다(두 날짜 사이의 시간이 "
        "값입니다)."
    ),
    "between.metric": "{measure}: 사이(between)는 지표가 아닌 측정값에 씁니다.",
    "point.subject": (
        "{table}에서 날짜를 고를 대상이 하나로 정해지지 않습니다({candidates}): per에 대상 "
        "테이블을 적어 주세요."
    ),
    "point.tie": "{table}의 행을 대상 {subject}에 이을 조인이 하나로 정해지지 않습니다.",
    "point.filter_table": "{table}에서 고를 행의 조건은 {table}에서 닿는 컬럼에 겁니다: {other}.",
    "window.unreachable": "{table}의 행에서 기간 창의 날짜({column})에 닿지 않습니다.",
    # A window that tells no rows apart (query/windows.py: the words phase 1 says too).
    "window.empty": "{text}",
    "window.anchor_self": "{text}",
    "shift.period": (
        "옮길 기간이 없습니다: 직전·1년 전 기간(period_shift)은 기간(period)과 함께 씁니다."
    ),
    "shift.time_dimension": (
        "옮긴 기간의 측정값(period_shift)은 시간 단위로 나눈 기준과 함께 쓰지 않습니다."
    ),
    "gap.column": "{measure}: 간격(gap)을 세는 측정값에는 column을 비웁니다(간격이 값입니다).",
    "funnel.fields": "퍼널에는 {fields}을(를) 함께 쓰지 않습니다.",
    "funnel.step_time": "{step}: 다른 테이블의 단계에는 그 테이블의 시간 컬럼(time)이 필요합니다.",
    "funnel.step_filter": "{step}: 단계의 조건은 그 단계 테이블({table})의 컬럼에 겁니다.",
    "funnel.filter_table": "퍼널의 조건은 단계 테이블의 컬럼에만 겁니다: {table}.",
    "measure.by": (
        "{measure}: {aggregation}에는 값의 컬럼(column)과 순서의 컬럼(by)이 필요합니다."
    ),
    "dimension.bins": (
        "{dimension}: 구간(bins)은 숫자 컬럼을 경계값으로 나눌 때 쓰고, 시간 단위와 함께 "
        "쓰지 않습니다."
    ),
    "over.measures": "안쪽 질의에는 파생 값 없이 집계할 측정값을 둡니다.",
    "over.aggregation": "{measure}: 안쪽 결과를 다시 집계할 방법(aggregation)이 필요합니다.",
    "over.period": (
        "안쪽 질의와 바깥 질문의 기간이 다릅니다: 기간은 안쪽 질의(over.period) 하나에 적습니다."
    ),
    "over.column": "안쪽 결과에 없는 컬럼 {column}입니다(over의 d0…, m0…만 씁니다).",
    "top.no_measure": "상위 n개와 건너뛰기는 측정값의 순위로 정합니다: 측정값이 없습니다.",
    "derive.fields": (
        "{measure}: 파생 값에는 {fields}을(를) 쓰지 않습니다. 파생하는 측정값(of)에 적으세요."
    ),
    "derive.of": "{measure}: 파생 값은 집계한 측정값에서만 만듭니다(없는 순서 {ref}).",
    "derive.two": "{measure}: {op}에는 두 측정값(of, other)이 필요합니다.",
    "derive.periods": "{measure}: 이동 평균에는 1 이상의 행 수(periods)가 필요합니다.",
    "derive.within": "{measure}: 비중을 셀 그룹 {within}은(는) 없는 기준입니다.",
    "derive.within_whole": (
        "{measure}: 유일한 기준 안에서 비중을 세면 모두 100%입니다. 전체 대비 비중이면 "
        "within을 비우세요."
    ),
    "derive.no_time": (
        "{measure}: 누적·이동 평균·직전 값은 일·주·월 같은 시간 기준이 있어야 합니다."
    ),
    "top_per_group.index": (
        "그룹별 상위 조건이 없는 기준({dimension})이나 측정값({measure})을 가리킵니다."
    ),
    "compare.index": "비교 조건이 없는 측정값({measure})을 가리킵니다.",
    "compare.value": "비교 조건에는 다른 측정값이나 숫자 하나가 필요합니다.",
    "compare.unlike": (
        "{measure}은(는) {kind} 값이라 {other}와(과) 비교할 수 없습니다: 숫자는 숫자와, "
        "날짜·글자는 같은 종류의 값과 비교합니다."
    ),
    "fill.no_time": "{dimension}: 빈 기간 채우기(fill)는 시간 단위로 나눈 기준에만 씁니다.",
    # unsupported
    "plan.unplanned": "{field}: 이 모양은 새 컴파일러가 아직 계산하지 않습니다.",
    # A relative period not yet found on the calendar (query/relative_days.resolved).
    "period.relative_unresolved": "상대 기간의 날짜를 아직 찾지 않았습니다.",
    # A dated partition key fixed by a condition no period can say (query/key_days).
    "period.key_condition": "{said}",
    # A question requiring one column to equal two values (query/contradiction.in_spec).
    "spec.contradiction": "{column}이(가) 서로 다른 두 값이기를 질문이 동시에 요구합니다.",
    "across.unreachable": (
        "{table}의 수치를 {what}(으)로 나누거나 거를 방법이 없습니다: 이어지는 조인도, 같은 값을 "
        "가진 컬럼도 없습니다."
    ),
    "across.sources": "서로 다른 소스의 테이블({tables})은 한 질문에서 함께 계산하지 않습니다.",
    "date.form_unknown": "{column}의 날짜 형식을 몰라 {use}(으)로 읽을 수 없습니다.",
    "derive.not_additive": (
        "{measure}: {of}은(는) 기준마다 더할 수 없는 값이라 {what}을(를) 구하지 않습니다. 고유 "
        "대상의 누적은 대상마다 첫 날을 구한 뒤(over) 그 날로 세고, 비중은 전체를 따로 센 값과 "
        "나눕니다."
    ),
    "derive.snapshot_days": (
        "{measure}: {table}은(는) 날마다 찍은 스냅샷이라 같은 대상이 날마다 다시 한 행입니다. "
        "여러 날의 {of}을(를) 더하면 같은 대상을 날마다 다시 세니 {what}을(를) 구하지 "
        "않습니다. 하루로 묻거나, 날짜를 일 단위 기준으로 넣어 그날 안에서 구하세요."
    ),
    # plan bugs
    "bug.unconsumed": "계획이 spec 필드를 쓰지 않았습니다: {fields}",
    "bug.period_column": "기간 필터가 측정값의 시간 차원이 아닌 {column}에 걸렸습니다.",
    "bug.path": "{table}에 가는 조인 경로가 계획 안에서 둘입니다: {chains}",
    "bug.snapshot_days": "{measure}: 스냅샷의 건수를 여러 기준일에 걸쳐 더합니다.",
    "bug.date_form": "날짜 형식을 모르는 {column}이(가) {use}에 쓰였습니다.",
    "bug.scope": "sql과 checked_sql이 규칙 밖에서 다릅니다: {detail}",
    "bug.reads": "계획의 읽기 {plan}와(과) SQL의 읽기 {sql}이(가) 다릅니다.",
    "bug.note": "의미를 바꾼 노드 {node}에 노트가 없습니다.",
    "bug.partition": "{table}의 파티션을 거르지도, 전체 읽기를 밝히지도 않았습니다.",
    "bug.output_type": "출력 {output}의 SQL 타입이 선언({declared})과 다릅니다: {lowered}",
    "bug.combine": "합치는 계산들의 {detail}이(가) 서로 다릅니다.",
    "bug.additive": "{measure}: 더할 수 없는 값을 {what}(으)로 다시 더합니다.",
    "bug.meet": "만나는 계산들의 {detail}이(가) 서로 다릅니다.",
    "bug.semi_rules": "{table}의 행을 그 테이블의 규칙 {rules}개 없이 읽습니다(I10).",
    "bug.node": "{node}: {detail}",
    "bug.contradiction": "SQL이 {column}에 서로 다른 두 값을 동시에 요구합니다(I17).",
    "bug.order": "집계 뒤의 순서(D11)에서 {above}이(가) {below} 위에 놓였습니다.",
}

CODES = frozenset(_KO)


class _Coded(Exception):
    def __init__(self, code: str, **params: Any) -> None:
        if code not in _KO:
            raise ValueError(f"unknown refusal {code!r}")
        self.code = code
        self.params = params
        super().__init__(f"{code}: {self.text}")

    @property
    def text(self) -> str:
        """In Korean, for the person and a model's retry."""
        return _KO[self.code].format(**self.params)


class PlanRefusal(_Coded):
    """A spec refused with a code: what the person (or the model's retry) is told."""


class ResolveError(PlanRefusal):
    """A name, path or date the knowledge does not bind to one thing."""


class Unsupported(PlanRefusal):
    """A combination the compiler does not compute."""


class PlanBug(_Coded):
    """A plan that breaks an invariant: the plan function's mistake, never a refusal."""
