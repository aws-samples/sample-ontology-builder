/** Query refusal codes and parameters (core/query/refusals.py). */
export default {
  'membership.time':
    '발생 당시의 소속을 확인할 이력이 없어 계산할 수 없습니다. 현재 소속으로 바꾸어 계산하지 않았습니다.',
  'membership.unverified': '소속별 집계에 필요한 키와 관계의 검증이 충분하지 않습니다.',
  'membership.unsupported':
    '현재 소속별 집계는 검증된 고유 건수를 한 분류 기준으로 나누는 경우에만 지원합니다.',
  'across.sources': '서로 다른 소스의 테이블({{tables}})은 한 질문에서 함께 계산하지 않습니다.',
  'across.unreachable':
    '{{table_label}}의 수치를 {{what}}(으)로 나누거나 거를 방법이 없습니다: 이어지는 조인도, 같은 값을 가진 컬럼도 없습니다.',
  'answer.nothing': '무엇을 계산할지 정하지 못했습니다.',
  'answer.unanswerable': '{{reason}}',
  'between.column': '{{measure}}: 두 날짜 사이의 시간을 셀 값을 정하지 못해 계산하지 않았습니다.',
  'between.metric':
    '{{measure}}: 등록된 지표로는 두 날짜 사이의 시간을 셀 수 없어 계산하지 않았습니다.',
  'bug.additive': '{{measure}}: 더할 수 없는 값을 {{what}}(으)로 다시 더합니다.',
  'bug.base_table': 'SQL을 실행할 테이블 {{table}}이(가) 지식에 없습니다.',
  'bug.combine': '합치는 계산들의 {{detail}}이(가) 서로 다릅니다.',
  'bug.contradiction':
    '계산이 {{column}}에 서로 다른 두 값을 동시에 요구하게 만들어져 실행하지 않았습니다.',
  'bug.date_form': '날짜 형식을 모르는 {{column}}이(가) {{use}}에 쓰였습니다.',
  'bug.meet': '만나는 계산들의 {{detail}}이(가) 서로 다릅니다.',
  'bug.no_target': '{{measure}}: 읽을 열이 없는 값이라 SQL 타입을 정할 수 없습니다.',
  'bug.node': '{{node}}: {{detail}}',
  'bug.note': '의미를 바꾼 노드 {{node}}에 노트가 없습니다.',
  'bug.order':
    '집계한 뒤의 순서가 잘못 만들어져 실행하지 않았습니다: {{above}}이(가) {{below}} 위에 놓였습니다.',
  'bug.output_type': '출력 {{output}}의 SQL 타입이 선언({{declared}})과 다릅니다: {{lowered}}',
  'bug.partition': '{{table}}의 파티션을 거르지도, 전체 읽기를 밝히지도 않았습니다.',
  'bug.path': '{{table}}에 가는 조인 경로가 계획 안에서 둘입니다: {{chains}}',
  'bug.period_column': '기간 필터가 측정값의 시간 차원이 아닌 {{column}}에 걸렸습니다.',
  'bug.reads': '계획의 읽기 {{plan}}와(과) SQL의 읽기 {{sql}}이(가) 다릅니다.',
  'bug.scope': 'sql과 checked_sql이 규칙 밖에서 다릅니다: {{detail}}',
  'bug.semi_rules': '{{table}}의 행을 그 테이블의 규칙 {{rules}}개 없이 읽습니다(I10).',
  'bug.snapshot_days': '{{measure}}: 스냅샷의 건수를 여러 기준일에 걸쳐 더합니다.',
  'bug.spine_own_time': '달력 {{axis}}이(가) 같은 컬럼의 기준 {{group}}과(와) 곱해졌습니다.',
  'bug.unconsumed': '계획이 spec 필드를 쓰지 않았습니다: {{fields}}',
  'column.unknown': '{{table}}에 없는 컬럼 {{column}}',
  'compare.index': '비교 조건이 없는 측정값({{measure}})을 가리킵니다.',
  'compare.unlike':
    '{{measure}}은(는) {{kind}} 값이라 {{other}}와(과) 비교할 수 없습니다: 숫자는 숫자와, 날짜·글자는 같은 종류의 값과 비교합니다.',
  'compare.value': '비교 조건에는 다른 측정값이나 숫자 하나가 필요합니다.',
  'condition.entries_mixed':
    "{{column}}의 조건에 '새로 그 값이 된 대상'과 '그 값인 대상'의 읽기가 섞여 계산하지 않았습니다. 상태별로 나눠 물어 주세요.",
  'condition.entries_where':
    '{{column}}의 entries(그날 새로 그 값이 된 대상)는 질문이나 측정값의 조건에서, 세는 테이블의 자기 컬럼에만 씁니다. 그 테이블에 날짜 파티션과 검증된 대상 키가 있어야 합니다.',
  'condition.reading_unneeded':
    '{{column}}의 조건을 상태의 변화로 읽으려 했지만 그 값은 이어지는 상태가 아니어서 계산하지 않았습니다.',
  'condition.sticky_reading':
    '{{column}}의 {{values}}은(는) 한 번 그 값이 되면 이어지는 상태입니다. 그날 새로 그 값이 된 대상인지, 그날 그 값인 대상인지 정하지 못했습니다. 질문에 어느 쪽인지 적어 주세요.',
  'data.join_unmet':
    '{{start_label}}의 행은 {{goal_label}}의 행과 이어지지 않습니다: 그 사이의 조인({{joins}})은 부모를 찾는 행이 하나도 없다고 측정됐습니다. 데이터가 이 둘을 잇지 않아, 다른 식으로 계산해도 답이 나오지 않습니다.',
  'data.join_unmet_scope':
    '질문의 기본 범위(기본 필터)에 드는 {{start_label}}의 행은 {{goal_label}}의 행과 이어지지 않습니다: 그 사이의 조인({{joins}})은 이 범위의 행을 하나도 잇지 못한다고 측정됐습니다. 데이터가 이 범위에서 이 둘을 잇지 않아, 다른 식으로 계산해도 답이 나오지 않습니다.',
  'date.form_unknown': '{{column}}의 날짜 형식을 몰라 {{use}}(으)로 읽을 수 없습니다.',
  'defined.funnel': "'{{term}}'의 정의를 단계별 도달(퍼널) 계산에는 아직 적용하지 못합니다.",
  'defined.no_complement':
    "'{{term}}'을(를) 빼고 세려면 그 정의의 반대가 필요한데, 이 정의의 반대는 아직 셀 수 없습니다.",
  'defined.paths':
    '정의한 개념({{terms}})이 쓰인 질문은 정의대로 세는 경로로만 답하는데, 그 경로로 답하지 못했습니다: {{reason}}',
  'defined.undecidable':
    "'{{term}}' 정의 중 데이터로 판정할 수 없는 부분({{parts}})이 있어, 정의대로 셀 수 없습니다.",
  'defined.unknown':
    "'{{term}}'을(를) 빼고 세라고 읽었지만 그런 이름의 정의한 개념이 없습니다. 정의한 개념의 이름으로 다시 물어 주세요.",
  'defined.unread':
    "질문이 '{{term}}' 안에서 세는지, '{{term}}'을(를) 빼고 세는지 읽지 못했습니다. 둘 중 어느 쪽인지 질문에 적어 주세요.",
  'derive.fields':
    '{{measure}}: 다른 값에서 구하는 값에 맞지 않는 설정({{fields}})이 들어가 계산하지 않았습니다.',
  'derive.no_time':
    '{{measure}}: 누적·이동 평균·직전 값은 일·주·월 같은 시간 기준이 있어야 합니다.',
  'derive.not_additive':
    '{{measure}}: {{of}}은(는) 기준마다 더할 수 없는 값이라 {{what}}을(를) 구하지 않았습니다.',
  'derive.of': '{{measure}}: 파생 값은 집계한 측정값에서만 만듭니다(없는 순서 {{ref}}).',
  'derive.periods': '{{measure}}: 이동 평균에는 1 이상의 행 수(periods)가 필요합니다.',
  'derive.snapshot_days':
    '{{measure}}: {{table_label}}은(는) 날마다 찍은 스냅샷이라 같은 대상이 날마다 다시 한 행입니다. 여러 날의 {{of}}을(를) 더하면 같은 대상을 날마다 다시 세니 {{what}}을(를) 구하지 않습니다.{{hint}}',
  'derive.two': '{{measure}}: 이 계산에 필요한 두 값을 정하지 못해 계산하지 않았습니다.',
  'derive.within': '{{measure}}: 비중을 셀 그룹 {{within}}은(는) 없는 기준입니다.',
  'derive.within_whole':
    '{{measure}}: 하나뿐인 기준 안에서 비중을 세면 모두 100%라 계산하지 않았습니다. 전체 대비 비중이면 그렇게 물어 주세요.',
  'dimension.bins': '{{dimension}}: 숫자 구간과 시간 단위로 함께 나눌 수 없어 계산하지 않았습니다.',
  'family.columns_differ':
    '{{table}}과(와) {{others}}는 컬럼이나 그 읽는 법이 달라 한 테이블의 행처럼 합쳐 읽지 않습니다.',
  'family.joins_differ':
    '{{table}}과(와) {{others}}는 {{parent}}에 잇는 조인이 같지 않아 합쳐 읽은 행을 잇지 않습니다.',
  'family.newest_differs':
    '{{table}}과(와) {{others}}의 최신 날이 달라, 합친 행을 하루로 읽을 날(최신 파티션, 스냅샷의 날)을 하나로 정하지 않습니다. 기간을 넣어 물어 주세요.',
  'family.not_partitioned':
    '{{table}}의 묶음은 같은 모집단을 나눈 것으로 확인되지 않아 합쳐 읽지 않습니다.',
  'fill.no_time': '{{dimension}}: 빈 기간 채우기(fill)는 시간 단위로 나눈 기준에만 씁니다.',
  'filter.between': '조건 {{column}} between에는 [낮은 값, 높은 값] 두 값을 씁니다.',
  'filter.code_set_column': '코드 묶음 {{code_set}}은(는) {{column}}의 코드 묶음이 아닙니다.',
  'filter.code_set_day':
    '코드 묶음 {{code_set}}에 드는지는 날마다 다른데, {{table}}의 행에는 그 날이 없고 사전의 최신 날짜도 알 수 없습니다.',
  'filter.code_set_op':
    '코드 묶음 조건 {{column}}에는 in(묶음에 드는 것)이나 not in(들지 않는 것)만 쓰고 값은 비웁니다: {{op}}.',
  'filter.code_set_unknown': '없는 코드 묶음 {{code_set}}입니다.',
  'filter.empty_list': '조건 {{column}}에 값이 없어 계산하지 않았습니다.',
  'filter.no_value': '조건 {{column}} {{op}}에 값이 없습니다.',
  'filter.one_value': '조건 {{column}} {{op}}에는 값을 하나만 씁니다.',
  'filter.value_type': '조건 값 {{value}}이(가) {{column}}의 타입({{type}})에 맞지 않습니다.',
  'filter.value_unchecked':
    '조건 {{table}}.{{column}}의 값 {{values}}이(가) 무엇의 코드인지 지식에서 확인하지 못해 계산하지 않았습니다. 이름은 {{name_table}}의 {{name_column}}에 있으니, 코드 대신 이름으로 물어 주세요.',
  'funnel.fields': '퍼널에는 {{fields}}을(를) 함께 쓰지 않습니다.',
  'funnel.filter_table': '퍼널의 조건은 단계 테이블의 컬럼에만 겁니다: {{table}}.',
  'funnel.step_filter': '{{step}}: 단계의 조건은 그 단계 테이블({{table}})의 컬럼에 겁니다.',
  'funnel.step_time': '{{step}}: 다른 테이블의 단계에는 그 테이블의 시간 컬럼(time)이 필요합니다.',
  'gap.between':
    '{{measure}}: 간격과 두 날짜 사이의 시간을 한 값으로 함께 셀 수 없어 계산하지 않았습니다.',
  'gap.column': '{{measure}}: 간격을 셀 값을 정하지 못해 계산하지 않았습니다.',
  'gap.metric': '{{measure}}: 등록된 지표에는 간격을 붙여 셀 수 없어 계산하지 않았습니다.',
  'join.day_form':
    '{{join}}: 자식 날짜({{child}})와 부모 날짜({{parent}})의 형식이 달라 같은 날로 맞출 수 없습니다.',
  'join.day_unmatched':
    '{{table_label}}의 상태는 세는 행의 날짜에 맞춰 읽을 수 없습니다. 두 표를 같은 날끼리 잇는 관계가 확인되지 않아, 기간 안 각 날의 상태 대신 최신일({{newest}})의 상태만 읽힙니다. 기간 없이 지금 기준으로 물어 주세요.',
  'join.unverified_scope':
    '두 표를 잇는 관계가 이 기간이나 조건에서는 검증되지 않아 계산하지 않았습니다.',
  'measure.by':
    '{{measure}}: {{aggregation}}에 필요한 값과 순서의 기준을 정하지 못해 계산하지 않았습니다.',
  'measure.duplicate':
    '이름만 다르고 계산이 같은 값이 두 번 들어가 계산하지 않았습니다. 대상을 나눠 비교하려면 무엇으로 나눌지 질문에 적어 주세요.',
  'measure.incomplete': '{{measure}}: 무엇을 어떻게 셀지 정하지 못해 계산하지 않았습니다.{{hint}}',
  'measure.needs_column': '{{measure}}: {{aggregation}}에 쓸 값을 정하지 못해 계산하지 않았습니다.',
  'measure.not_number':
    '{{measure}}: {{aggregation}}은(는) 숫자에만 쓸 수 있는데 {{column_label}}은(는) 숫자가 아닙니다.',
  'measure.reading_unneeded':
    '{{measure}}을(를) 상태의 변화로 읽으려 했지만 그 지표는 이어지는 상태를 세지 않아 계산하지 않았습니다.',
  'measure.sticky_reading':
    '{{measure}}은(는) 한 번 그 값이 되면 이어지는 상태({{values}})를 셉니다. 그날 새로 그 상태가 된 대상인지, 그날 그 상태인 대상인지 정하지 못했습니다. 질문에 어느 쪽인지 적어 주세요.',
  'measures.none': '단계를 나눠 계산하는 질문의 최종 값을 정하지 못해 계산하지 않았습니다.',
  'metric.denominator_missing': '지표 {{metric}}의 분모 지표 {{denominator}}가 지식에 없습니다.',
  'metric.invalid': '지표 {{metric}}은(는) 검증되지 않았습니다: {{problems}}',
  'metric.rule_only':
    "지표 {{metric}}은(는) 규칙({{column}} = '{{value}}'인 행을 모든 수치에서 뺌)이 빼는 행만 세므로 규칙 아래에서는 늘 0입니다. 이 행을 세려면 지식에서 규칙의 적용 범위를 고쳐야 합니다.",
  'metric.unknown': '없는 지표 {{metric}}',
  'near.distance':
    '거리 {{distance}}m는 잴 수 있는 거리(0보다 크고 지구 둘레의 4분의 1 미만)가 아닙니다.',
  'near.filter_table': '가까운 행의 조건은 그 테이블({{other}})의 컬럼에만 겁니다: {{table}}.',
  'near.no_coordinates': '{{table}}에는 좌표 컬럼(위도·경도)이 없어 거리를 잴 수 없습니다.',
  'near.table':
    '가까운지는 세는 테이블({{counted}})의 행으로만 봅니다: {{table}}의 행으로 정의한 관계입니다.',
  'order.index': '순위나 순서를 정할 측정값({{measure}})이 없습니다.',
  'over.aggregation':
    '{{measure}}: 단계별 결과를 다시 모을 방법을 정하지 못해 계산하지 않았습니다.',
  'over.measures': '안쪽 질의에는 파생 값 없이 집계할 측정값을 둡니다.',
  'over.period': '단계를 나눠 계산하는 질문에서 기간이 서로 다르게 두 번 읽혀 계산하지 않았습니다.',
  'path.ambiguous':
    '{{start}}에서 {{goal}}(으)로 이어지는 연결 경로가 여럿입니다: {{chains}}. 어떤 관계를 기준으로 계산할지 선택해야 합니다.{{hint}}',
  'path.none': '{{start}}에서 {{goal}}(으)로 이어지는 확인된 조인이 없습니다.',
  'path.invalid':
    '{{start}}에서 {{goal}}(으)로 계산에 지정된 관계를 현재 지식에서 확인할 수 없습니다. 질문에 관계의 기준을 더 구체적으로 적어 다시 요청해 주세요.',
  'period.column_elsewhere':
    '요청한 날짜 {{column_label}}은(는) 집계할 행의 날짜와 다릅니다. 집계 기간과 다른 자료의 날짜 조건을 구분해서 질문해 주세요.',
  'period.column_not_time':
    '기간을 걸 날짜로 {{column_label}}을(를) 골랐지만 날짜가 아니어서 계산하지 않았습니다. 날짜({{dates}}) 중 무엇으로 볼지 질문에 적어 주세요.',
  'period.column_unused':
    '{{measure}}은(는) {{own}}을(를) 기준으로 기간을 계산하므로, 요청한 {{column_label}}은(는) 기간 기준으로 쓰이지 않습니다. 이 날짜를 추가 조건으로 쓸지, 집계 기간의 기준을 바꿀지 질문에 적어 주세요.',
  'period.from_day_named':
    '이름으로 부른 기간({{relative}})에 기준일이 함께 읽혀 계산하지 않았습니다.',
  'period.from_day_range':
    '상대 기간의 기준일이 하루가 아니라 {{start}}~{{end}}로 읽혀 계산하지 않았습니다.',
  'period.key_condition': '{{said}}',
  'period.no_such_day': '{{month}}월 {{day}}일은 없는 날짜입니다.',
  'period.no_such_range': '{{start}}~{{end}}에 없는 날짜가 있습니다.',
  'period.no_time': '{{measure}}: {{table}}에는 날짜가 없어 기간을 걸 수 없습니다.',
  'period.order': '기간의 시작({{start}})이 끝({{end}})보다 늦게 읽혀 계산하지 않았습니다.',
  'period.quote_not_asked':
    "질문에 없는 기간 '{{quote}}'으로 해석되어 계산을 멈췄습니다. 사용할 기간을 질문에 적어 다시 물어 주세요.",
  'period.quote_without_year':
    "'{{quote}}'에는 연도가 없어 기간을 확정하지 못했습니다. 연도를 함께 적거나 '올해 3월'처럼 기준을 알려 주세요.",
  'period.relative_fields':
    '상대 기간 {{relative}}에는 {{needs}}을(를) 적고 {{extra}}은(는) 비웁니다.',
  'period.relative_unresolved': '상대 기간의 날짜를 아직 찾지 않았습니다.',
  'plan.unplanned': '{{field}}: 이 모양은 새 컴파일러가 아직 계산하지 않습니다.',
  'point.filter_table':
    '{{table}}에서 고를 행의 조건은 {{table}}에서 닿는 컬럼에 겁니다: {{other}}.',
  'point.subject':
    '{{table}}에서 날짜를 고를 대상이 하나로 정해지지 않습니다({{candidates}}). 누구(무엇)를 기준으로 볼지 질문에 적어 주세요.{{hint}}',
  'point.tie': '{{table}}의 행을 대상 {{subject}}에 이을 조인이 하나로 정해지지 않습니다.',
  'ratio.counted_apart':
    '{{measure}}: 분자는 {{numerator}}(으)로, 분모는 {{denominator}}(으)로 세어 서로 다른 것을 세게 되어 계산하지 않았습니다.',
  'records.population_unverified': '요청한 기록 범위를 유지하는 조회를 확정하지 못했습니다.',
  'records.source_required': '요청한 기록의 기준을 확정하지 못했습니다.',
  'review.condition_extra':
    '답을 질문과 대조해 보니 질문에 없는 조건이 걸려 다른 수치를 계산했습니다: {{problem}}',
  'review.condition_missing':
    '답을 질문과 대조해 보니 질문이 말한 조건이 빠져 다른 수치를 계산했습니다: {{problem}}',
  'review.figure': '답을 질문과 대조해 보니 질문이 묻는 것과 다른 수치를 계산했습니다: {{problem}}',
  'review.relationship_unconfirmed': '계산에 지정된 관계를 유지한 답인지 확인하지 못했습니다.',
  'review.unresolved_empty':
    '조회가 질문에 맞는지 확인하지 못해, 빈 결과를 자료 없음으로 확정할 수 없습니다: {{problem}}',
  'rows_in.dimension_fields':
    '{{dimension}}: 다른 테이블 유무로 나누는 기준에는 시간 단위·구간·fill을 쓰지 않습니다.',
  'rows_in.filter_table': 'rows_in의 조건은 그 테이블({{other}})의 컬럼에만 겁니다: {{table}}.',
  'rows_in.having_column':
    '{{table_label}}의 행을 대상마다 {{aggregation}}(으)로 집계하려면 having에 컬럼이 필요합니다.',
  'rows_in.having_days':
    '{{table_label}}은(는) 날마다 상태를 다시 적는 표라, 여러 날을 대상마다 {{aggregation}}(으)로 모으면 같은 상태를 날 수만큼 더하게 되어 계산하지 않았습니다. 어느 하루를 기준으로 볼지 질문에 적어 주세요.',
  'rows_in.having_number':
    '{{column}}은(는) 숫자가 아니라 대상마다 {{aggregation}}(으)로 집계해 숫자와 비교할 수 없습니다.',
  'rows_in.not_yet': '{{table_label}}의 데이터가 {{newest}}까지라{{hint}}',
  'rows_in.of':
    '{{table_label}}에서 다음 기간이나 날짜 범위를 볼 날짜를 정하지 못해 계산하지 않았습니다.',
  'rows_in.opposite':
    '같은 대상에 기록이 있음과 없음을 함께 요구해 남는 대상이 없습니다. 둘을 비교하려면 비교한다고 질문에 적어 주세요.',
  'rows_in.period_no_data':
    '{{table_label}}의 데이터({{held}})에는 {{start}}~{{end}}의 행이 없어 그 기간의 대상을 알 수 없습니다.',
  'rows_in.period_no_time':
    '{{table_label}}에는 행의 날짜가 하나로 정해지지 않아 제 기간(period)을 걸 수 없습니다.',
  'rows_in.period_unquoted':
    '{{table}}에 건 기간이 질문의 말과 이어지지 않아 계산하지 않았습니다. 기간을 연도까지 질문에 적어 주세요.',
  'rows_in.period_with':
    '{{table_label}}에 건 기간과 다른 조건이 함께 쓸 수 없는 조합으로 읽혀 계산하지 않았습니다.',
  'rows_in.range':
    '날짜 범위에는 시작({{start}})과 끝({{end}})이 필요하고 시작이 끝보다 앞서야 합니다.',
  'rows_in.subject':
    '{{table}}의 기록을 어느 대상과 이어 셀지 하나로 정해지지 않습니다({{candidates}}). 누구(무엇)를 기준으로 셀지 질문에 적어 주세요.{{hint}}',
  'rows_in.tie': '{{table}}의 행을 대상 {{subject}}에 이을 조인이 하나로 정해지지 않습니다.',
  'shift.over_unsupported':
    '단계를 나눠 계산하는 값은 직전·1년 전 기간과 비교해 셀 수 없어 계산하지 않았습니다.',
  'shift.period':
    '직전·1년 전 기간과 비교할 기준 기간이 없어 계산하지 않았습니다. 기간을 질문에 적어 주세요.',
  'shift.time_dimension':
    '직전·1년 전 기간과의 비교는 시간 단위로 나눈 결과와 함께 계산하지 않습니다.',
  'spec.contradiction':
    '{{column}}이(가) 서로 다른 두 값이기를 동시에 요구하는 질문으로 읽혀 계산하지 않았습니다.',
  'spec.over_dimension':
    '{{what}}: 단계를 나눠 계산하는 질문의 {{kind}}을(를) 앞 단계의 결과에 이어 붙이지 못해 계산하지 않았습니다.{{hint}}',
  'spec.over_measure':
    '{{what}}: 단계를 나눠 계산하는 질문의 {{kind}}을(를) 앞 단계의 결과에 이어 붙이지 못해 계산하지 않았습니다.{{hint}}',
  'spec.parts_answerable':
    '한 번에 답할 수 있는 질문을 여러 질문으로 나누려 해 계산하지 않았습니다.',
  'table.unknown': '지식에 없는 테이블 {{table}}을(를) 읽으려 해 계산하지 않았습니다.',
  'time.ambiguous':
    '{{table_label}}에는 날짜가 여럿입니다. 기간을 계산할 기준 날짜를 질문에 적어 주세요({{candidates}}).',
  'time.not_time': '{{column_label}}은(는) 날짜가 아니어서 시간 단위로 나눌 수 없습니다.',
  'time.own_grouped':
    '{{column}}을(를) 시간 단위({{grain}})로도, 그 값 그대로도 나누어 달력이 없습니다: 기간을 이어 읽는 값(직전·이동평균·누적)이나 모든 기간 채우기는 답하지 않습니다.',
  'top.no_measure': '상위 n개와 건너뛰기는 측정값의 순위로 정합니다: 측정값이 없습니다.',
  'top_per_group.index':
    '그룹별 상위 조건이 없는 기준({{dimension}})이나 측정값({{measure}})을 가리킵니다.',
  'top_share.along': '{{measure}}: 상위 퍼센트를 셀 때는 비중·누적을 함께 계산하지 않습니다.',
  'top_share.bucketed':
    '{{dimension}}: 상위 퍼센트는 시간 단위나 구간으로 묶은 기준마다 계산할 수 없습니다.',
  'top_share.missing': '{{measure}}: 상위 몇 %인지 정하지 못해 계산하지 않았습니다.',
  'top_share.no_inner': '상위 퍼센트를 셀 대상마다의 값을 정하지 못해 계산하지 않았습니다.',
  'top_share.outer_filter':
    '상위 퍼센트를 셀 때 조건을 순위보다 먼저 걸지 못해 계산하지 않았습니다.',
  'top_share.percents': '상위 퍼센트는 0보다 크고 100 이하인 서로 다른 값입니다: {{percents}}',
  'top_share.ranked_by':
    "{{measure}}: ranked_by는 순위를 매길 안쪽 측정값(m0, m1…, 숫자)입니다. 지금은 '{{by}}'입니다.",
  'top_share.unranked': '상위 퍼센트를 매길 값을 정하지 못해 계산하지 않았습니다.',
  'window.anchor_self': '{{text}}',
  'window.empty': '{{text}}',
  'window.unreachable':
    '{{table_label}}의 기록에서 기간 창의 날짜({{column_label}})에 닿지 않아 계산하지 않았습니다.',
} as const;
