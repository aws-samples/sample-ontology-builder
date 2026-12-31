"""What each refusal code says, in Korean: the closed set of codes a spec or an answer is refused by
(query/plan/errors.py raises them).

In blocks by who keeps them, each sorted by code, so two units adding codes meet only
where their codes do: the plan's (query/plan), the snapshot block's, the answer's checks of
a spec, the sense of time's (query/settle.py), and the answer reviewer's (an answer it
doubts, refused). Phase 1's own block, and the list of the codes
it shared with the plan, went with phase 1.

One meaning per placeholder, for a reader of a refusal and the screen's words alike:
{table} and {column} are as the knowledge names them (database.table, a column's name;
{column} "table.column" where the text names no table); {table_label} and {column_label}
the person's names for them; every other placeholder words as the person reads them (the
spec's labels, values, lists), {said} words another module made, {hint} words the
compiler adds where it can say more ("" otherwise).
"""

import json
import re
from pathlib import Path

from core.languages import LANGUAGES
from core.query.code_values import SAID as VALUE_UNCHECKED
from core.query.notes import KO as NOTES
from core.query.over_columns import SAID as OVER_COLUMN

# The plan's (query/plan): each refusal made by a spec in test_plan_check, each bug.* by
# a test.
PLAN = {
    "across.sources": "서로 다른 소스의 테이블({tables})은 한 질문에서 함께 계산하지 않습니다.",
    "across.unreachable": (
        "{table_label}의 수치를 {what}(으)로 나누거나 거를 방법이 없습니다: 이어지는 조인도, "
        "같은 값을 가진 컬럼도 없습니다."
    ),
    "answer.nothing": "무엇을 계산할지 정하지 못했습니다.",
    "answer.unanswerable": "{reason}",
    "between.column": (
        "{measure}: 사이(between)를 세는 측정값에는 column을 비웁니다(두 날짜 사이의 시간이 "
        "값입니다)."
    ),
    "between.metric": "{measure}: 사이(between)는 지표가 아닌 측정값에 씁니다.",
    "bug.additive": "{measure}: 더할 수 없는 값을 {what}(으)로 다시 더합니다.",
    "bug.base_table": "SQL을 실행할 테이블 {table}이(가) 지식에 없습니다.",
    "bug.beside": "그룹 옆에 둔 전체 값과 그룹의 {detail}이(가) 서로 다릅니다.",
    "bug.combine": "합치는 계산들의 {detail}이(가) 서로 다릅니다.",
    "bug.contradiction": "SQL이 {column}에 서로 다른 두 값을 동시에 요구합니다(I17).",
    "bug.date_form": "날짜 형식을 모르는 {column}이(가) {use}에 쓰였습니다.",
    "bug.meet": "만나는 계산들의 {detail}이(가) 서로 다릅니다.",
    "bug.no_target": "{measure}: 읽을 열이 없는 값이라 SQL 타입을 정할 수 없습니다.",
    "bug.node": "{node}: {detail}",
    "bug.note": "의미를 바꾼 노드 {node}에 노트가 없습니다.",
    "bug.order": "집계 뒤의 순서(D11)에서 {above}이(가) {below} 위에 놓였습니다.",
    "bug.output_type": "출력 {output}의 SQL 타입이 선언({declared})과 다릅니다: {lowered}",
    "bug.partition": "{table}의 파티션을 거르지도, 전체 읽기를 밝히지도 않았습니다.",
    "bug.path": "{table}에 가는 조인 경로가 계획 안에서 둘입니다: {chains}",
    "bug.period_column": "기간 필터가 측정값의 시간 차원이 아닌 {column}에 걸렸습니다.",
    "bug.reads": "계획의 읽기 {plan}와(과) SQL의 읽기 {sql}이(가) 다릅니다.",
    "bug.roster": "등록된 항목을 모두 읽는 계획이 질문과 다릅니다: {detail}",
    "bug.scope": "sql과 checked_sql이 규칙 밖에서 다릅니다: {detail}",
    "bug.semi_rules": "{table}의 행을 그 테이블의 규칙 {rules}개 없이 읽습니다(I10).",
    "bug.snapshot_days": "{measure}: 스냅샷의 건수를 여러 기준일에 걸쳐 더합니다.",
    "bug.spine_own_time": "달력 {axis}이(가) 같은 컬럼의 기준 {group}과(와) 곱해졌습니다.",
    "bug.unconsumed": "계획이 spec 필드를 쓰지 않았습니다: {fields}",
    "column.unknown": "{table}에 없는 컬럼 {column}",
    "compare.index": "비교 조건이 없는 측정값({measure})을 가리킵니다.",
    "compare.unlike": (
        "{measure}은(는) {kind} 값이라 {other}와(과) 비교할 수 없습니다: 숫자는 숫자와, "
        "날짜·글자는 같은 종류의 값과 비교합니다."
    ),
    "compare.value": "비교 조건에는 다른 측정값이나 숫자 하나가 필요합니다.",
    "condition.entries_alternative": (
        "{column}의 entries(그날 새로 그 값이 된 대상)는 any_of·none_of 안에 쓰지 "
        "않습니다: 질문이나 측정값의 조건, 또는 그 all_of 안에만 씁니다."
    ),
    "condition.entries_mixed": (
        "{column}의 entries는 유지되는 상태인 값({values})에만 씁니다. 그 밖의 값은 조건을 "
        "나눠 적으세요."
    ),
    "condition.entries_where": (
        "{column}의 entries(그날 새로 그 값이 된 대상)는 질문이나 측정값의 조건에서, 세는 "
        "테이블의 자기 컬럼에만 씁니다. 그 테이블에 날짜 파티션과 검증된 대상 키가 있어야 합니다."
    ),
    "condition.grain": (
        "{field}: figure(그룹 수치의 비교)는 측정값 labels의 조건에만 씁니다. 행의 "
        "조건에는 컬럼의 조건이나 compared를 씁니다."
    ),
    "condition.one_row_order": (
        "{table_label}에는 {each}마다 한 행을 고를 순서가 없고 행을 가르는 키도 알 수 없어, 어느 "
        "행을 셀지 정하지 못했습니다."
    ),
    "condition.one_row_period": (
        "{column_label}은(는) {each}마다 어느 행이 마지막인지 정하는 열이라, 이 열로 기간을 나누면 "
        "뜻이 둘로 갈립니다: 그 기간 끝까지의 행 가운데 마지막 상태인지, 마지막 행이 그 기간에 든 "
        "것만인지. 어느 쪽인지 정해지지 않아 계산하지 않았습니다."
    ),
    "condition.reading_unneeded": (
        "{column}의 조건에는 reading({reading})을 쓰지 않습니다: 그날그날 바뀌는 값이거나 "
        "유지되는 상태가 아닌 값입니다. reading을 비우세요."
    ),
    "condition.sticky_reading": (
        "{column}의 {values}은(는) 한 번 그 값이 되면 다음 날에도 유지되는 상태입니다. "
        "조건의 reading을 정해 주세요: entries(그날 새로 그 값이 된 대상, 전날은 아님) 또는 "
        "holders(그날 그 값인 대상). 질문이 사건(이탈한, 가입한)을 묻는지 상태(~상태인, 기준, "
        "보유)를 묻는지로 정합니다."
    ),
    "condition.too_deep": (
        "{field}: 조건 묶음(all_of·any_of·none_of)은 {depth}겹까지 겹칩니다. 묶음을 펴서 적으세요."
    ),
    "condition.too_many": "{field}: 조건 하나에는 조건과 묶음이 모두 {nodes}개까지입니다.",
    "data.join_unmet": (
        "{start_label}의 행은 {goal_label}의 행과 이어지지 않습니다: 그 사이의 조인({joins})은 "
        "부모를 찾는 행이 하나도 없다고 측정됐습니다. 데이터가 이 둘을 잇지 않아, 다른 식으로 "
        "계산해도 답이 나오지 않습니다."
    ),
    "data.join_unmet_scope": (
        "질문의 기본 범위(기본 필터)에 드는 {start_label}의 행은 {goal_label}의 행과 이어지지 "
        "않습니다: 그 사이의 조인({joins})은 이 범위의 행을 하나도 잇지 못한다고 측정됐습니다. "
        "데이터가 이 범위에서 이 둘을 잇지 않아, 다른 식으로 계산해도 답이 나오지 않습니다."
    ),
    "date.form_unknown": "{column}의 날짜 형식을 몰라 {use}(으)로 읽을 수 없습니다.",
    "decimals.not_number": (
        "{measure}은(는) {kind} 값이라 소수 자리로 반올림할 수 없습니다: 소수 자리는 수치에만 "
        "정합니다."
    ),
    "decimals.unshown": (
        "{measure}은(는) 안쪽 질의의 값이라 답에 보이지 않습니다: 소수 자리는 답에 보이는 "
        "바깥 수치에 정합니다."
    ),
    "derive.cycle": (
        "{measure}: 이 값을 구하는 데 이 값 자신이 들어갑니다. 파생하는 측정값(of, other)의 순서를 "
        "고치세요."
    ),
    "derive.fields": (
        "{measure}: 파생 값에는 {fields}을(를) 쓰지 않습니다. 파생하는 측정값(of)에 적으세요."
    ),
    "derive.formula_kind": (
        "{measure}: 수치끼리의 식은 수로만 계산합니다. {of}은(는) {kind} 값입니다."
    ),
    "derive.no_time": (
        "{measure}: 누적·이동 평균·직전 값은 일·주·월 같은 시간 기준이 있어야 합니다."
    ),
    "derive.not_additive": (
        "{measure}: {of}은(는) 기준마다 더할 수 없는 값이라 {what}을(를) 구하지 않습니다. 고유 "
        "대상의 누적은 대상마다 첫 날을 구한 뒤(over) 그 날로 세고, 비중은 전체를 따로 센 값과 "
        "나눕니다."
    ),
    "derive.of": "{measure}: 파생 값이 가리키는 측정값이 없습니다(순서 {ref}).",
    "derive.periods": "{measure}: 이동 평균에는 1 이상의 행 수(periods)가 필요합니다.",
    "derive.rank_buckets": (
        "{measure}: 칸 수(buckets)는 ntile에만, ntile에는 반드시 2 이상으로 적습니다({op})."
    ),
    "derive.rank_kind": (
        "{measure}: 순위·백분위·칸은 수나 날짜 값으로 매깁니다. {of}은(는) {kind} 값입니다."
    ),
    "derive.rank_of_rank": (
        "{measure}: 순위·백분위·칸({of})으로 다시 순위를 매기지 않습니다. 그 바탕이 된 값으로 "
        "매기세요."
    ),
    "derive.rank_order": (
        "{measure}: 순위·백분위·칸을 매길 방향을 적으세요(lowest: true면 낮은 값부터, false면 "
        "높은 값부터)."
    ),
    "derive.rank_within_whole": (
        "{measure}: 유일한 기준 안에서 순위를 매기면 모두 1위입니다. 모든 행 사이의 순위면 "
        "within을 비우세요."
    ),
    "derive.snapshot_days": (
        "{measure}: {table_label}은(는) 날마다 찍은 스냅샷이라 같은 대상이 날마다 다시 한 "
        "행입니다. 여러 날의 {of}을(를) 더하면 같은 대상을 날마다 다시 세니 {what}을(를) 구하지 "
        "않습니다.{hint}"
    ),
    "derive.too_deep": (
        "{measure}: 파생 값에서 파생 값을 이어 만드는 것은 {steps}단계까지입니다. 단계를 줄여 "
        "적으세요."
    ),
    "derive.two": "{measure}: {op}에는 두 측정값(of, other)이 필요합니다.",
    "derive.within": "{measure}: 비중이나 순위를 셀 그룹 {within}은(는) 없는 기준입니다.",
    "derive.within_whole": (
        "{measure}: 유일한 기준 안에서 비중을 세면 모두 100%입니다. 전체 대비 비중이면 "
        "within을 비우세요."
    ),
    "dimension.bins": (
        "{dimension}: 구간(bins)은 숫자 컬럼을 경계값으로 나눌 때 쓰고, 시간 단위와 함께 "
        "쓰지 않습니다."
    ),
    "elapsed.not_time": (
        "{measure}: {column_label}({column})은(는) 날짜나 시각이 아니라 걸린 시간을 셀 수 없습니다."
    ),
    "elapsed.only_days": (
        "{measure}: {column_label}은(는) 날짜만 있고 시각이 없어, 하루보다 짧은 단위({unit})로 "
        "걸린 시간을 셀 수 없습니다. 날, 달, 해로만 셀 수 있습니다."
    ),
    "elapsed.same": "{measure}: 시작과 끝이 같은 때라 걸린 시간이 늘 0입니다.",
    "expression.aggregation": (
        "{measure}: 행마다 계산하는 식(expression)은 sum·avg·min·max·median으로 집계합니다"
        " ({aggregation}이(가) 아니라)."
    ),
    "expression.fields": (
        "{measure}: 식(expression)은 {fields}와(과) 함께 쓰지 않습니다: 식이 행마다의 값입니다."
    ),
    "expression.metric": (
        "{measure}: 식(expression)은 지표가 아닌 측정값에 씁니다(table과 aggregation으로)."
    ),
    "expression.not_number": (
        "{measure}: {column_label}({column})은(는) 수가 아니라 식의 수로 쓸 수 없습니다. "
        "값마다 수를 정했다면 mapped로 씁니다."
    ),
    "expression.too_precise": (
        "{measure}: 식의 소수 자릿수가 {scale}자리를 넘어 정확히 계산할 수 없습니다."
    ),
    "expression.value_unheld": (
        "{measure}: {column_label}({column})에는 '{value}' 값이 없습니다. 있는 값: {held}. "
        "mapped에는 컬럼에 저장된 값을 그대로 씁니다."
    ),
    "expression.values_unmeasured": (
        "{measure}: {column_label}({column})이(가) 어떤 값을 갖는지 측정되지 않아, 수로 읽을 "
        "값이 그 컬럼의 값인지 확인할 수 없습니다."
    ),
    # The definition table's family.combined: a family read combined, as one population
    # in parts.
    "family.columns_differ": (
        "{table}과(와) {others}는 컬럼이나 그 읽는 법이 달라 한 테이블의 행처럼 합쳐 읽지 않습니다."
    ),
    "family.joins_differ": (
        "{table}과(와) {others}는 {parent}에 잇는 조인이 같지 않아 합쳐 읽은 행을 잇지 않습니다."
    ),
    "family.newest_differs": (
        "{table}과(와) {others}의 최신 날이 달라, 합친 행을 하루로 읽을 날(최신 파티션, "
        "스냅샷의 날)을 하나로 정하지 않습니다. 기간을 넣어 물어 주세요."
    ),
    "family.not_partitioned": (
        "{table}의 묶음은 같은 모집단을 나눈 것으로 확인되지 않아 합쳐 읽지 않습니다."
    ),
    "fill.no_time": (
        "{dimension}: 이 기준에는 fill을 쓰지 않습니다. 날짜를 빠짐없이 보려면 시간 "
        "단위(time_grain)로 나누고, 숫자 구간(bins)에서는 fill을 빼세요."
    ),
    "fill.unlisted": (
        "{dimension}: 이 컬럼이 가리키는 항목을 모두 등록한 테이블이 하나로 정해지지 않아, 행이 "
        "없는 항목이 빠질 수 있습니다. fill은 그대로 두고, 그 항목을 등록한 테이블의 컬럼으로 "
        "나누세요."
    ),
    "fill.which_table": (
        "{dimension}: 이 값을 등록한 테이블이 {tables}로 여럿이라 어느 테이블의 항목을 모두 보일지 "
        "정하지 않습니다. 그 테이블의 컬럼으로 나누세요."
    ),
    "filter.between": "조건 {column} between에는 [낮은 값, 높은 값] 두 값을 씁니다.",
    "filter.between_order": (
        "조건 {column}({column_label})의 between은 [낮은 값, 높은 값]인데 {first}이(가) "
        "{second}보다 뒤라 맞는 행이 없습니다. 22시부터 6시처럼 자정을 넘는 구간은 두 조건의 "
        "any_of로 씁니다: >= 22, < 6. 금요일부터 월요일처럼 주나 해의 끝을 넘는 구간도 "
        "any_of입니다: >= 5, <= 1."
    ),
    "filter.code_set_column": "코드 묶음 {code_set}은(는) {column}의 코드 묶음이 아닙니다.",
    "filter.code_set_day": (
        "코드 묶음 {code_set}에 드는지는 날마다 다른데, {table}의 행에는 그 날이 없고 "
        "사전의 최신 날짜도 알 수 없습니다."
    ),
    "filter.code_set_op": (
        "코드 묶음 조건 {column}에는 in(묶음에 드는 것)이나 not in(들지 않는 것)만 쓰고 "
        "값은 비웁니다: {op}."
    ),
    "filter.code_set_unknown": "없는 코드 묶음 {code_set}입니다.",
    "filter.empty_list": "조건 {column} {op}에 값이 없습니다(빈 목록). 값을 하나 이상 주세요.",
    "filter.no_value": "조건 {column} {op}에 값이 없습니다.",
    "filter.one_value": "조건 {column} {op}에는 값을 하나만 씁니다.",
    "filter.value_type": "조건 값 {value!r}이(가) {column}의 타입({type})에 맞지 않습니다.",
    "filter.value_unchecked": VALUE_UNCHECKED,
    # A time by another clock than the column's: no one can tell how far apart the two are.
    "filter.value_zone": (
        "조건 값 {value!r}에 시차가 적혀 있습니다. {column}에는 시각이 시간대 없이 적혀 있으니 "
        "그 컬럼에 적힌 대로의 시각을 시차 없이 적으세요(예: 2026-07-31 09:00:00)."
    ),
    "funnel.fields": "퍼널에는 {fields}을(를) 함께 쓰지 않습니다.",
    "funnel.filter_table": "퍼널의 조건은 단계 테이블의 컬럼에만 겁니다: {table}.",
    "funnel.step_filter": "{step}: 단계의 조건은 그 단계 테이블({table})의 컬럼에 겁니다.",
    "funnel.step_subject": (
        "{step}: 이 단계는 대상을 {table_label}의 {column_label}(으)로, 앞 단계 {other}은(는) "
        "{other_label}(으)로 가리켜 같은 대상이 이어 갔는지 셀 수 없습니다. 두 단계 모두 "
        "{table_label}의 같은 컬럼을 가리키는 컬럼으로 대상을 셉니다."
    ),
    "funnel.step_time": "{step}: 다른 테이블의 단계에는 그 테이블의 시간 컬럼(time)이 필요합니다.",
    "gap.between": "{measure}: 간격(gap)과 사이(between)는 한 측정값에 하나만 씁니다.",
    "gap.column": "{measure}: 간격(gap)을 세는 측정값에는 column을 비웁니다(간격이 값입니다).",
    "gap.metric": (
        "{measure}: 지표에는 간격(gap)을 붙이지 않습니다. 임시 집계로 table·aggregation을 적으세요."
    ),
    # Of a person kept from what does say it: said of the rows they see, never that another does.
    "identity.unsaid": (
        "{table_label}의 일부 행은 {column_label}에 실제 값이 없어 어느 대상의 행인지 알 수 "
        "없습니다. 그래서 {column_label} 기준으로 세거나 나누지 않았습니다."
    ),
    "join.day_form": (
        "{join}: 자식 날짜({child})와 부모 날짜({parent})의 형식이 달라 같은 날로 맞출 수 없습니다."
    ),
    "join.day_unmatched": (
        "{table_label}의 상태는 세는 행의 날로 맞춰 읽을 수 없습니다: 두 표를 같은 날끼리 잇는 "
        "조인이 측정되지 않아, 기간 안 각 날의 상태 대신 최신일({newest})의 상태가 읽힙니다. "
        "기간 없이 지금 기준으로 물어 주세요."
    ),
    "join.unverified_scope": (
        "{join}: 비교 조건이나 조회 기간이 검증한 범위를 벗어납니다. "
        "이 범위에서 연결을 다시 확인해야 합니다."
    ),
    "json.list_rows": (
        "{column}은(는) JSON 목록이라 행마다 값이 하나가 아닙니다: 목록의 값을 행으로 펼쳐 "
        "세는 계산은 아직 하지 않습니다. 목록의 한 위치는 그 위치의 필드([0]부터)로 읽습니다."
    ),
    "labels.as_figure": (
        "{measure}은(는) 그룹의 이름표(labels)라 비교·순위·파생이나 다른 이름표의 "
        "수치로 쓰지 않습니다. 적은 차례대로 정렬하는 것은 sort로 합니다."
    ),
    "labels.fields": (
        "{label}: 이름표(labels)는 {fields}와(과) 함께 쓰지 않습니다: 이름표가 그 값입니다."
    ),
    "labels.figure_on_row": (
        "{dimension}: 차원의 이름표는 행의 조건(컬럼의 조건, compared)으로 고릅니다. "
        "그룹 수치(figure)로 고르는 이름표는 측정값의 labels에 둡니다."
    ),
    "labels.row_on_group": (
        "{measure}: 측정값의 이름표는 그룹의 수치(figure)로 고릅니다. 행의 조건으로 "
        "고르는 이름표는 차원의 labels에 둡니다."
    ),
    "measure.by": (
        "{measure}: {aggregation}에는 값의 컬럼(column)과 순서의 컬럼(by)이 필요합니다."
    ),
    "measure.by_shared": (
        "{measure}: {by_label}({by})이(가) 같은 행이 {whom_label}({whom})마다 하나씩 있어, "
        "이 값은 그중 아무 하나의 것이고 전체의 값이 아닙니다. over의 안쪽에서 {whom}(으)로 "
        "나눠 각각의 값을 낸 뒤 바깥에서 물은 대로 모으거나(합, 평균, 개수), {whom}(으)로 나눠 "
        "보이거나, 조건으로 하나만 고르세요."
    ),
    "measure.duplicate": (
        "이름만 다르고 계산이 같은 측정값이 있습니다. 조건은 질문 전체에 걸리니, 대상을 "
        "나눠 비교하려면 측정값이 아니라 기준(dimension)으로 나누세요."
    ),
    "measure.incomplete": (
        "{measure}: 지표도, 테이블과 집계 방법도 없습니다. 등록된 지표면 metric에, 집계할 "
        "컬럼이면 그 테이블을 table에 적으세요.{hint}"
    ),
    "measure.needs_column": (
        "{measure}: {aggregation}에는 컬럼이 필요합니다. 행 수를 세려면 count를 쓰세요."
    ),
    "measure.not_number": (
        "{measure}: {aggregation}은(는) 숫자에만 쓸 수 있는데 {column_label}은(는) 숫자가 아닙니다."
    ),
    "measure.reading_unneeded": (
        "{measure}에는 reading({reading})을 쓰지 않습니다: 그 지표는 이어지는 상태를 세지 "
        "않습니다. reading을 비우세요."
    ),
    "measure.sticky_reading": (
        "{measure}의 지표는 한 번 그 값이 되면 이어지는 상태({values})를 셉니다. 측정값의 "
        "reading을 정해 주세요: entries(그날 새로 그 값이 된 대상, 전날은 아님) 또는 holders(그날 "
        "그 값인 대상). 질문이 사건(이탈한)을 묻는지 상태(~상태인, 기준, 보유)를 묻는지로 정합니다."
    ),
    # An inner query's rows listed with no figure over them: they are only counted again.
    "measures.none": (
        "안쪽 질의(over)의 행은 답에 보이지 않고 그 위에서 다시 셉니다: 바깥 측정값(measures)을 "
        "주세요. 행 목록이 필요하면 안쪽 질의 없이 물으세요."
    ),
    "median.scale": (
        "{measure}: {column_label}은(는) 소수 38자리 수라, 그 중앙값(짝수 개면 두 가운데 값의 "
        "평균)은 소수 39자리가 필요할 수 있어 정확한 수로 담지 못합니다. 중앙값은 어림하지 "
        "않으므로 이 중앙값은 답하지 않습니다."
    ),
    "membership.time": (
        "발생 당시의 소속을 확인할 이력이 없어 계산할 수 없습니다. "
        "현재 소속으로 바꾸어 계산하지 않았습니다."
    ),
    "membership.unsupported": (
        "현재 소속별 집계는 검증된 고유 건수를 한 분류 기준으로 나누는 경우에만 지원합니다."
    ),
    "membership.unverified": "소속별 집계에 필요한 키와 관계의 검증이 충분하지 않습니다.",
    "metric.denominator_missing": "지표 {metric}의 분모 지표 {denominator}가 지식에 없습니다.",
    "metric.invalid": "지표 {metric}은(는) 검증되지 않았습니다: {problems}",
    "metric.rule_only": (
        "지표 {metric}은(는) 규칙({column} = '{value}'인 행을 모든 수치에서 뺌)이 빼는 행만 "
        "세므로 규칙 아래에서는 늘 0입니다. 이 행을 세려면 지식에서 규칙의 적용 범위를 고쳐야 "
        "합니다."
    ),
    "metric.unknown": "없는 지표 {metric}",
    "near.distance": (
        "거리 {distance}m는 잴 수 있는 거리(0보다 크고 지구 둘레의 4분의 1 미만)가 아닙니다."
    ),
    "near.filter_table": "가까운 행의 조건은 그 테이블({other})의 컬럼에만 겁니다: {table}.",
    "near.no_coordinates": "{table}에는 좌표 컬럼(위도·경도)이 없어 거리를 잴 수 없습니다.",
    "near.table": (
        "가까운지는 세는 테이블({counted})의 행으로만 봅니다: {table}의 행으로 정의한 관계입니다."
    ),
    "opening.period": (
        "기간이 시작할 때의 값(opening)을 셀 기간이 없습니다: 기간(period)과 함께 씁니다."
    ),
    "opening.time_dimension": (
        "기간이 시작할 때의 값(opening)은 시간 단위로 나눈 기준과 함께 쓰지 않습니다."
    ),
    "order.dimension": "순서를 정할 기준({dimension})이 없습니다.",
    "order.index": "순위나 순서를 정할 측정값({measure})이 없습니다.",
    "over.aggregation": "{measure}: 안쪽 결과를 다시 집계할 방법(aggregation)이 필요합니다.",
    "over.inner_along": (
        "{measure}: 안쪽 질의의 파생 값은 같은 대상의 두 값(차이·합·비율·증감률), 비중, "
        "순위·백분위·칸만 계산합니다. 시간 순으로 읽는 값(누적·이동 평균·직전 값)은 계산하지 "
        "않습니다."
    ),
    "over.measures": "안쪽 질의에는 대상마다 셀 측정값을 둡니다.",
    "over.period": (
        "안쪽 질의와 바깥 질문의 기간이 다릅니다: 기간은 안쪽 질의(over.period) 하나에 적습니다."
    ),
    "overall.along": (
        "{measure}: 질문 전체의 값(overall)으로는 두 값의 차이·합·비율·증감률만 만듭니다. "
        "비중·순위나 시간 순으로 읽는 값은 그룹의 값으로 만듭니다."
    ),
    "overall.derived": (
        "{measure}: 질문 전체의 값(overall)은 집계나 지표의 값입니다. 파생 값에는 두지 않고, "
        "overall을 둔 측정값으로 파생 값을 만듭니다."
    ),
    "overall.ranked": (
        "{measure}: 질문 전체의 값(overall)은 모든 그룹에 같은 값이라 순위나 정렬의 기준이 "
        "되지 않습니다. 그룹의 값으로 순위를 매깁니다."
    ),
    "overall.shift": (
        "{measure}: 옮긴 기간(period_shift)의 값에는 질문 전체의 값(overall)을 두지 않습니다."
    ),
    "overall.within": "{measure}: 질문 전체의 값을 나눌 기준 {within}은(는) 없는 기준입니다.",
    "overall.within_all": (
        "{measure}: overall.within이 모든 기준을 담으면 그룹의 값과 같습니다. 그보다 넓은 "
        "범위의 기준만 적거나, 질문의 모든 행이면 비웁니다."
    ),
    "path.ambiguous": (
        "{start_label}에서 {goal_label}(으)로 가는 관계가 여럿이라 어떤 기준인지 자동으로 "
        "선택할 수 없습니다: {routes}.{hint}"
    ),
    "path.invalid": (
        "{start_label}에서 {goal_label}(으)로 계산에 지정된 관계를 현재 지식에서 확인할 수 "
        "없습니다. 질문에 관계의 기준을 더 구체적으로 적어 다시 요청해 주세요."
    ),
    "path.none": "{start}에서 {goal}(으)로 이어지는 확인된 조인이 없습니다.",
    "period.column_elsewhere": (
        "기간을 거는 날짜 {column_label}은(는) 세는 행의 날짜가 아닙니다. 그 날짜로 거르려면 "
        "period.column 대신 조건(filters)에, 다른 테이블에 행이 있는지(rows_in)의 날짜면 그 "
        "rows_in의 filters에 between으로 적으세요."
    ),
    "period.column_not_time": (
        "기간을 거는 컬럼 {column_label}은(는) 날짜가 아닙니다. 날짜 컬럼({dates}) 중에서 "
        "적어 주세요."
    ),
    "period.column_one_day": (
        "{table_label}은(는) 날짜별로 나뉘어 있고, 세는 행과 같은 날끼리 잇는 조인이 측정되지 않아 "
        "최신일({newest})의 행만 이어집니다. {column_label}({column})(으)로 기간을 걸면 그 하루에 "
        "이어진 행만 세어집니다."
    ),
    "period.column_unused": (
        "{measure}은(는) 제 날짜 {own}(으)로 기간을 세어, 기간을 건 {column_label}은(는) 쓰이지 "
        "않습니다. {own}(으)로 세려면 period.column을 비우고, {column_label}(으)로 거르려면 조건에 "
        "between으로 적으세요."
    ),
    "period.from_day_named": (
        "이름으로 부른 기간({relative})은 오늘로부터 세지 않으므로 기준일(from_day)을 "
        "쓰지 않습니다."
    ),
    "period.from_day_range": (
        "상대 기간의 기준일(from_day)은 하루입니다: {start}~{end}. 그 하루를 적으세요."
    ),
    # A dated partition key fixed by a condition no period can say (query/key_days).
    "period.key_condition": "{said}",
    "period.no_such_day": "{month}월 {day}일은 없는 날짜입니다.",
    "period.no_such_range": "{start}~{end}에 없는 날짜가 있습니다.",
    "period.no_time": "{measure}: {table}에는 날짜가 없어 기간을 걸 수 없습니다.",
    "period.order": "기간의 시작({start})이 끝({end})보다 늦습니다. start와 end를 바로 적으세요.",
    "period.quote_not_asked": (
        "기간의 원문 '{quote}'이(가) 질문에 없습니다. 질문이 날짜를 말하지 않았으면 "
        "RelativePeriod로 다시 쓰세요."
    ),
    "period.quote_without_year": (
        "기간의 원문 '{quote}'에는 연도가 없습니다. 연도 없이 부른 달·날은 "
        "RelativePeriod(relative='named')로 쓰세요."
    ),
    "period.relative_fields": "상대 기간 {relative}에는 {needs}을(를) 적고 {extra}은(는) 비웁니다.",
    # A relative period not yet found on the calendar (query/relative_days.resolved).
    "period.relative_unresolved": "상대 기간의 날짜를 아직 찾지 않았습니다.",
    "plan.unplanned": "{field}: 이 모양은 새 컴파일러가 아직 계산하지 않습니다.",
    "point.filter_table": "{table}에서 고를 행의 조건은 {table}에서 닿는 컬럼에 겁니다: {other}.",
    "point.subject": (
        "{table}에서 날짜를 고를 대상이 하나로 정해지지 않습니다({candidates}): per에 대상 "
        "테이블을 적어 주세요.{hint}"
    ),
    "point.tie": "{table}의 행을 대상 {subject}에 이을 조인이 하나로 정해지지 않습니다.",
    "rows_in.dimension_fields": (
        "{dimension}: 다른 테이블 유무로 나누는 기준에는 시간 단위·구간·fill을 쓰지 않습니다."
    ),
    "rows_in.filter_table": "rows_in의 조건은 그 테이블({other})의 컬럼에만 겁니다: {table}.",
    "rows_in.having_column": (
        "{table_label}의 행을 대상마다 {aggregation}(으)로 집계하려면 having에 컬럼이 필요합니다."
    ),
    "rows_in.having_days": (
        "{table_label}은(는) 날마다 상태를 다시 적는 표라, 여러 날의 행을 대상마다 "
        "{aggregation}(으)로 모으면 같은 상태를 날 수만큼 더합니다. 그 표의 rows_in에 하루의 "
        "period를 적으세요."
    ),
    "rows_in.having_number": (
        "{column}은(는) 숫자가 아니라 대상마다 {aggregation}(으)로 집계해 숫자와 비교할 수 "
        "없습니다."
    ),
    "rows_in.not_yet": "{table_label}의 데이터가 {newest}까지라{hint}",
    "rows_in.of": (
        "{table_label}에서 다음 기간이나 날짜 범위를 보려면 date와 이 행의 날짜(of)가 필요합니다."
    ),
    "rows_in.opposite": (
        "같은 대상에 행이 있음과 없음을 함께 걸면 남는 행이 없습니다. 둘을 비교하려면 그 테이블의 "
        "rows_in으로 나누는 기준(dimension)을 쓰세요."
    ),
    "rows_in.period_no_data": (
        "{table_label}의 데이터({held})에는 {start}~{end}의 행이 없어 그 기간의 대상을 알 수 "
        "없습니다."
    ),
    "rows_in.period_no_time": (
        "{table_label}에는 행의 날짜가 하나로 정해지지 않아 제 기간(period)을 걸 수 없습니다."
    ),
    "rows_in.period_unquoted": (
        "{table}의 rows_in 제 기간(period)에는 그 날짜를 말한 질문의 말을 연도까지 quote에 "
        "그대로 적으세요."
    ),
    "rows_in.period_with": (
        "{table_label}의 rows_in: 제 기간(period)은 within=ever와 함께 쓰지 않고, 제 기간과 집계 "
        "조건(having)은 다음 기간(date)이나 날짜 범위와 함께 쓰지 않습니다."
    ),
    "rows_in.range": (
        "날짜 범위에는 시작({start})과 끝({end})이 필요하고 시작이 끝보다 앞서야 합니다."
    ),
    "rows_in.subject": (
        "{table}의 행을 세는 행과 이을 대상이 하나로 정해지지 않습니다({candidates}): "
        "rows_in.subject에 대상 테이블을 적어 주세요.{hint}"
    ),
    "rows_in.tie": "{table}의 행을 대상 {subject}에 이을 조인이 하나로 정해지지 않습니다.",
    # A figure over an inner query moved in time: the inner result has no period to move.
    "shift.over_unsupported": (
        "안쪽 질의(over) 위의 측정값은 기간을 옮겨(period_shift) 셀 수 없습니다: 옮길 기간은 "
        "안쪽 질의의 측정값에 적으세요."
    ),
    "shift.period": (
        "옮길 기간이 없습니다: 직전·1년 전 기간(period_shift)은 기간(period)과 함께 씁니다."
    ),
    "shift.time_dimension": (
        "옮긴 기간의 측정값(period_shift)은 시간 단위로 나눈 기준과 함께 쓰지 않습니다."
    ),
    # A question requiring one column to equal two values (query/contradiction.in_spec).
    "spec.contradiction": (
        "{column}이(가) 서로 다른 두 값이기를 질문이 동시에 요구합니다. 조건 하나로 적으세요."
    ),
    "spec.over_dimension": OVER_COLUMN,
    "spec.over_measure": OVER_COLUMN,
    # Independent questions (parts) read with a figure at once: two readings of one spec.
    "spec.parts_answerable": (
        "독립된 질문들(parts)은 answerable이 false일 때만 적습니다. 한 번에 답할 수 있으면 "
        "parts를 비우세요."
    ),
    "table.unknown": "없는 테이블 {table}입니다. 카탈로그의 테이블(database.table)만 씁니다.",
    "time.ambiguous": (
        "{table_label}에는 날짜가 여럿이라 기간을 어느 날짜로 셀지 정해 주세요({candidates}): "
        "period.column에 적습니다."
    ),
    "time.not_time": (
        "{column_label}은(는) 날짜가 아니라 시간 단위(time_grain)로 나누지 않습니다. 날짜 "
        "컬럼을 고르거나 time_grain을 비우세요."
    ),
    # A time bucket beside its own column's raw value (§2.3): no calendar, so none read
    # along it, nor every period filled.
    "time.own_grouped": (
        "{column}을(를) 시간 단위({grain})로도, 그 값 그대로도 나누어 달력이 없습니다: 기간을 "
        "이어 읽는 값(직전·이동평균·누적)이나 모든 기간 채우기는 답하지 않습니다."
    ),
    "top.no_measure": "상위 n개와 건너뛰기는 측정값의 순위로 정합니다: 측정값이 없습니다.",
    "top_per_group.index": (
        "그룹별 상위 조건이 없는 기준({dimension})이나 측정값({measure})을 가리킵니다."
    ),
    "top_share.along": (
        "{measure}: 상위 퍼센트(top_share)를 셀 때는 그룹 전체를 읽는 파생 값(비중, 누적)을 "
        "계산하지 않습니다."
    ),
    "top_share.bucketed": (
        "{dimension}: 상위 퍼센트(top_share)는 안쪽 결과의 컬럼 그대로인 바깥 기준마다 "
        "매깁니다. 시간 단위나 구간으로 묶는 기준은 안쪽 질의(over)에 둡니다."
    ),
    "top_share.missing": "{measure}: ranked_by는 top_share(상위 몇 %인지)와 함께 씁니다.",
    "top_share.no_inner": (
        "상위 퍼센트(top_share)는 안쪽 질의(over)의 행 중에서 셉니다: 대상마다의 값을 먼저 "
        "구하는 over가 필요합니다."
    ),
    "top_share.outer_filter": (
        "상위 퍼센트(top_share)를 셀 때 조건은 순위보다 먼저 걸리도록 안쪽 질의(over)의 "
        "filters에 둡니다."
    ),
    "top_share.percents": "상위 퍼센트는 0보다 크고 100 이하인 서로 다른 값입니다: {percents}",
    "top_share.ranked_by": (
        "{measure}: ranked_by는 순위를 매길 안쪽 측정값(m0, m1…, 숫자)입니다. 지금은 '{by}'입니다."
    ),
    "top_share.unranked": (
        "상위 퍼센트(top_share)를 셀 측정값이 없습니다: 상위 행만 셀 바깥 측정값의 ranked_by에 "
        "순위를 매길 안쪽 측정값(m0…)을 씁니다."
    ),
    "window.anchor_self": "{text}",
    # A window that tells no rows apart (query/windows.py: the words phase 1 says too).
    "window.empty": "{text}",
    "window.unreachable": (
        "{table_label}의 행에서 기간 창의 날짜({column_label})에 닿지 않습니다. 창은 그 날짜를 "
        "가진 측정값의 window에 적고, 창 없이 셀 수치(전체 대상 수 같은)는 그대로 두세요."
    ),
}

# The snapshot block (query/plan's sense of a snapshot's day): its codes to come.
SNAPSHOT: dict[str, str] = {}

# The answer's checks of a spec before the plan compiles it (query/ratio_keys.py), and of
# the concepts people defined it uses (query/defined_concepts.py, answer._held).
SPEC = {
    # A spec's answer that does not show an output the question asks to see, measured on
    # its columns (answer._spec_unshown): refused, never served without it.
    "answer.asked_unshown": (
        "질문이 보여 달라고 한 {outputs}을(를) 물은 대로 보일 수 없어 답하지 않았습니다."
    ),
    "defined.funnel": "'{term}'의 정의를 단계별 도달(퍼널) 계산에는 아직 적용하지 못합니다.",
    "defined.no_complement": (
        "'{term}'을(를) 빼고 세려면 그 정의의 반대가 필요한데, 이 정의의 반대는 아직 셀 수 "
        "없습니다."
    ),
    "defined.paths": (
        "정의한 개념({terms})이 쓰인 질문은 정의대로 세는 경로로만 답하는데, 그 경로로 답하지 "
        "못했습니다: {reason}"
    ),
    "defined.undecidable": (
        "'{term}' 정의 중 데이터로 판정할 수 없는 부분({parts})이 있어, 정의대로 셀 수 없습니다."
    ),
    "defined.unknown": (
        "'{term}'을(를) 빼고 세라고 읽었지만 그런 이름의 정의한 개념이 없습니다. 정의한 개념의 "
        "이름으로 다시 물어 주세요."
    ),
    "defined.unread": (
        "질문이 '{term}' 안에서 세는지, '{term}'을(를) 빼고 세는지 읽지 못했습니다. 둘 중 "
        "어느 쪽인지 질문에 적어 주세요."
    ),
    "definition.unplaced": (
        "스펙의 정의 참조({at})가 정의로 바뀌지 않은 채 남아 계산하지 못했습니다."
    ),
    # An average, a middle or a spread of a parent's columns read over its child's rows
    # (query/parent_figures.py).
    "figure.parent_over_child_rows": (
        "{measure}: {parent}({parent_id})의 컬럼만 읽는 수치를 {table}({table_id})의 행마다 "
        "계산해, {parent}의 한 행이 이어진 {table} 행 수만큼 거듭 세이고 {table} 행이 없는 "
        "{parent} 행은 빠집니다. over를 {table}의 키로 묶어 같은 값을 다시 읽어도 같은 "
        "계산입니다. {parent}의 행마다 한 번씩 세려면 이 수치의 table을 {parent_id}로 쓰세요. "
        "다른 수치는 저마다 세는 table에 두면 breakdown에서 만납니다. 어떤 {table} 행이 있는 "
        "{parent}와 그 밖의 {parent}로 나누는 질문이면, over를 {parent}의 키로 묶어 이 수치와 "
        "그 조건에 맞는 {table} 행의 수를 저마다의 table로 함께 구하고, 바깥에서 그 수가 "
        "0보다 큰지로 labels를 나누세요."
    ),
    # A definition the person gave in this conversation, held (core.query.held): placed by
    # the code (plan/held.py), never left to the model's writing. One told anew of each day, week
    # or month (HeldDefinition.anew), in a question that names none.
    "held.anew_day": (
        "'{term}'은(는) 날마다 새로 정해지는 말이라, 어느 날을 묻는지에 따라 답이 달라집니다. 어느 "
        "날인지 알려 주세요."
    ),
    "held.anew_month": (
        "'{term}'은(는) 달마다 새로 정해지는 말이라, 어느 달을 묻는지에 따라 답이 달라집니다. 어느 "
        "달인지 알려 주세요."
    ),
    "held.anew_week": (
        "'{term}'은(는) 주마다 새로 정해지는 말이라, 어느 주를 묻는지에 따라 답이 달라집니다. 어느 "
        "주인지 알려 주세요."
    ),
    "held.beside_unsettled": (
        "'{said}'은(는) '{term}'의 정의에 이미 든 말이라, 함께 물은 {measures}도 '{said}'인 것만 "
        "세는지 정하지 못했습니다. {measures}을(를) 전체로 셀지, '{said}'인 것만 셀지 알려 주세요."
    ),
    "held.cycle": "'{term}'의 정의가 자기 자신을 가리켜 계산할 수 없습니다.",
    "held.gone": (
        "이 대화에서 앞서 정한 정의가 더는 없어, 그 정의로 계산한 답을 다시 셀 수 없습니다. "
        "정의를 다시 알려 주세요."
    ),
    # What is said beside a document's calculation that asks for either of two numbers, or
    # for one that is the same whatever the data hold; or of the whole question, and may be
    # the calculation's alone (query/restated_rows.py).
    "held.rows_constant": (
        "'{term}'을(를) {conditions}인 행만으로 세면 데이터와 상관없이 늘 같은 값이 되어 답하지 "
        "않았습니다. 정의 그대로 셀지, 다른 조건으로 좁힐지 알려 주세요."
    ),
    # A definition decided by the many rows of each thing, in a question of a period
    # (HeldDefinition.undated).
    "held.rows_undated": (
        "'{term}'은(는) 대상마다 그 기록을 보고 정하는 말입니다. 질문한 기간의 기록만 볼지, "
        "기간과 상관없이 모든 기록을 볼지 알려 주세요."
    ),
    "held.rows_unsettled": (
        "'{term}'을(를) 정의 그대로 셀지, 정의의 모든 수를 {conditions}인 행만으로 셀지 정하지 "
        "못했습니다. 어느 쪽인지 알려 주세요."
    ),
    "held.size": (
        "대화에서 정한 정의를 넣은 식이나 조건이 한 질의가 담을 수 있는 크기를 넘어 계산하지 "
        "못했습니다."
    ),
    "held.unapplied": (
        "'{term}'은(는) 이 대화에서 정한 정의가 있는데, 해석이 그 정의와 다르게 계산하려 해 "
        "답하지 않았습니다. 정의대로 다시 묻거나 정의를 다시 알려 주세요."
    ),
    "held.unknown": "해석이 이 대화에 없는 정의({definition})를 가리켜 계산하지 못했습니다.",
    # A period whose days the data does not hold (knowledge.sql.coverage, notes.period.*).
    "period.no_data": NOTES["period.no_data"],
    "period.no_data_before": NOTES["period.no_data_before"],
    "ratio.counted_apart": (
        "{measure}: 분자는 {numerator}(으)로, 분모는 {denominator}(으)로 세어 서로 다른 것을 "
        "셉니다. 분자와 분모를 같은 컬럼(또는 같은 행을 세는 키)으로 세세요."
    ),
    "records.population_unverified": "요청한 기록 범위를 유지하는 조회를 확정하지 못했습니다.",
    "records.source_required": "요청한 기록의 기준을 확정하지 못했습니다.",
    # A default filter that the person asking may not read (query/withheld_defaults.py).
    "scope.default_withheld_unreached": (
        "프로젝트에서 정한 기본 조건을 이 질문의 수치마다 걸 수 없어, 걸지 않은 채로는 답하지 "
        "않았습니다. 그 이유에는 볼 권한이 없는 내용이 있어 자세히 표시하지 않습니다."
    ),
    # A reading of locked roles read again to mend another part of it, into other
    # relationships than it selected (answer._relationship_unkept).
    "spec.relationship_unkept": (
        "처음 해석의 한 부분을 고치려고 다시 해석했지만, 다시 한 해석이 이 질문에 고른 관계를 "
        "바꾸어 답하지 않았습니다."
    ),
}

# The question's sense of time read on its figures before the plan compiles them
# (query/settle.by_sense): a sense no figure of it has, refused in the words the answer says
# it by ({sense}, {have}: semantics, in the reader's language).
SENSE = {
    "metric.sense_missing": NOTES["metric.sense_missing"],
    "sense.event_period": NOTES["sense.event_period"],
    "sense.no_time": NOTES["sense.no_time"],
    "sense.snapshot_state": NOTES["sense.snapshot_state"],
    "sense.state_newest": NOTES["sense.state_newest"],
}

UNRESOLVED_EMPTY = "review.unresolved_empty"


# The answer reviewer's (query/review.py): an answer doubted in a difference no doubted
# answer was found right in (review.REFUSED_KINDS), refused with the doubt's {problem}
# ({stated}: the question's words for it, for the screen).
REVIEW = {
    "review.condition_extra": (
        "답을 질문과 대조해 보니 질문에 없는 조건이 걸려 다른 수치를 계산했습니다: {problem}"
    ),
    "review.condition_missing": (
        "답을 질문과 대조해 보니 질문이 말한 조건이 빠져 다른 수치를 계산했습니다: {problem}"
    ),
    "review.figure": (
        "답을 질문과 대조해 보니 질문이 묻는 것과 다른 수치를 계산했습니다: {problem}"
    ),
    "review.relationship_unconfirmed": "계산에 지정된 관계를 유지한 답인지 확인하지 못했습니다.",
    "review.unresolved_empty": (
        "조회가 질문에 맞는지 확인하지 못해, 빈 결과를 자료 없음으로 확정할 수 없습니다: {problem}"
    ),
}

KO = {**PLAN, **SNAPSHOT, **SPEC, **SENSE, **REVIEW}


# What a person reads of a refusal: the screen's catalogue in each language (refusal_texts/
# {ko,en,ja}.json, the web's locales import them), said by the answer too in the reader's
# language (answer.answer, to_person), so an API, MCP or agent reader of a question in English
# reads what the screen shows it (the notes beside it stay the answer's, said by their codes
# as the screen says them). KO stays what the model is sent back with; Korean's
# catalogue says KO's words but where they are the model's to mend (a spec's field named,
# told what to write): PERSON's codes, said in the person's words, which never name a spec
# field, an operator or an id. Placeholders are i18next's ({{name}}), the same in every
# language and each a value the refusal carries (test_person_refusals).
PERSON = frozenset(
    {
        "between.column",
        "between.metric",
        "bug.contradiction",
        "bug.order",
        "condition.entries_alternative",
        "condition.entries_mixed",
        "condition.grain",
        "condition.reading_unneeded",
        "condition.sticky_reading",
        "condition.too_deep",
        "condition.too_many",
        "derive.cycle",
        "derive.fields",
        "derive.not_additive",
        "derive.too_deep",
        "derive.two",
        "derive.rank_within_whole",
        "derive.within_whole",
        "dimension.bins",
        "expression.aggregation",
        "expression.fields",
        "expression.metric",
        "expression.not_number",
        "expression.value_unheld",
        "figure.parent_over_child_rows",
        "filter.between_order",
        "filter.empty_list",
        "filter.value_unchecked",
        "gap.between",
        "gap.column",
        "gap.metric",
        "join.day_unmatched",
        "join.unverified_scope",
        "labels.as_figure",
        "labels.fields",
        "labels.figure_on_row",
        "labels.row_on_group",
        "measure.by",
        "measure.by_shared",
        "measure.duplicate",
        "measure.incomplete",
        "measure.needs_column",
        "measure.reading_unneeded",
        "measure.sticky_reading",
        "measures.none",
        "opening.period",
        "opening.time_dimension",
        "over.aggregation",
        "over.period",
        "period.column_elsewhere",
        "period.column_not_time",
        "period.column_one_day",
        "period.column_unused",
        "period.from_day_named",
        "period.from_day_range",
        "period.order",
        "period.quote_not_asked",
        "period.quote_without_year",
        "point.subject",
        "ratio.counted_apart",
        "rows_in.having_days",
        "rows_in.of",
        "rows_in.opposite",
        "rows_in.period_unquoted",
        "rows_in.period_with",
        "rows_in.subject",
        "shift.over_unsupported",
        "shift.period",
        "shift.time_dimension",
        "spec.contradiction",
        "spec.over_dimension",
        "spec.over_measure",
        "spec.parts_answerable",
        "table.unknown",
        "time.ambiguous",
        "time.not_time",
        "top_share.along",
        "top_share.bucketed",
        "top_share.missing",
        "top_share.no_inner",
        "top_share.outer_filter",
        "top_share.unranked",
        "window.unreachable",
    }
)

SAID: dict[str, dict[str, str]] = {
    language: json.loads(
        (Path(__file__).with_name("refusal_texts") / f"{language}.json").read_text("utf-8")
    )
    for language in LANGUAGES
}
_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def to_person(code: str, params: dict[str, object], language: str = "ko") -> str | None:
    """A refusal as the screen says it in `language` (SAID; Korean's where it has none); None
    where the catalogue has no such code (an answer's own words, not a refusal's), or a value
    its words need is missing. In Korean only PERSON's: the answer's Korean words are KO's
    already, with what a path adds to them (a default filter's note it was refused by)."""
    if language not in SAID:
        language = "ko"
    if language == "ko" and code not in PERSON:
        return None
    text = SAID[language].get(code)
    if text is None or any(name not in params for name in _PLACEHOLDER.findall(text)):
        return None
    return _PLACEHOLDER.sub(lambda found: str(params[found[1]]), text)
