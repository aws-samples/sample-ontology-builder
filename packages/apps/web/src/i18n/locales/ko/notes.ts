/**
 * How an answer was computed, one message per note code (core/query/notes.py,
 * whose Korean these are). A note's values are filled in; a value that is a phrase is
 * said first, in the same language.
 */
export default {
  text: '{{text}}',
  unit: {
    year: '꽉 찬 해',
    month: '꽉 찬 달',
    day: '일',
    hour: '시간',
    minute: '분',
    second: '초',
  },
  moment: {
    first_of: '{{moments}} 중 값이 있는 첫 번째',
    latest_of: '{{moments}} 중 가장 늦은 것',
    earliest_of: '{{moments}} 중 가장 이른 것',
  },
  round: {
    down: '버림한',
    up: '올림한',
    nearest: '반올림한',
  },
  all: '전체',
  whose: {
    same: '같은 {{subject}}의 ',
    each: '{{subject}}마다',
  },
  point: {
    column: '{{column}}',
    latest: '{{whose}} 가장 늦은 {{table}}의 {{column}}',
    earliest: '{{whose}} 가장 이른 {{table}}의 {{column}}',
    none: '{{table}}에서 {{conditions}}인 행이 없어 기준 시점({{column}})을 찾지 못했습니다. 조건의 값을 카탈로그에서 확인하고 다시 답하세요.',
    none_any:
      '{{table}}에 {{column}} 값이 있는 행이 없어 기준 시점을 찾지 못했습니다. 다른 기준 날짜로 다시 답하세요.',
  },
  days: {
    range: '{{start}}~{{end}}',
    from: '{{start}}부터',
    to: '{{end}}까지',
  },
  span: {
    before: '{{anchor}} 전 {{low}}일',
    before_range: '{{anchor}} 전 {{low}}일~{{high}}일',
    within: '{{anchor}}부터 {{high}}일 이내',
    range: '{{anchor}} 기준 {{low}}일 이상 {{high}}일 미만',
  },
  window: {
    phrase: '{{column}}이(가) {{span}}',
    rows: '{{window}}인 행만 셌습니다.',
    rows_partial:
      '{{window}}인 행만 셌습니다. 그 기간이 아직 다 지나지 않은 대상은 지난 만큼만 들어갑니다.',
  },
  between: '{{start}}부터 {{end}}까지 {{unit}} 수',
  later: {
    span: ' {{anchor}}부터 {{start}}일 이상 {{end}}일 미만에',
    day: ' {{n}}일 뒤에',
    week: ' {{n}}주 뒤에',
    month: ' {{n}}달 뒤에',
  },
  thing: {
    comes_to: '같은 {{subject}}의 {{when}}{{other}}에서 {{figure}} {{op}} {{value}}',
    naming: '{{column}}(으)로 이 행을 가리키는 {{other}}에서 {{figure}} {{op}} {{value}}',
    naming_of:
      '{{column}}(으)로 이 행이 딸린 행을 가리키는 {{other}}에서 {{figure}} {{op}} {{value}}',
    same_day: '같은 날 ',
    same_week: '같은 주 ',
    same_month: '같은 달 ',
    later_day: '{{n}}일 뒤 ',
    later_week: '{{n}}주 뒤 ',
    later_month: '{{n}}달 뒤 ',
    unknown:
      '{{column}}이(가) 비어 있는 행이 있다면 {{other}}에 무엇이 있는지 알 수 없어, 그것을 묻는 조건에 맞는 쪽에도 아닌 쪽에도 넣지 않았습니다.',
  },
  one_row: {
    once: '{{measure}}: {{each}}이(가) 같은 행은 한 번만 셌습니다.',
    once_per_group:
      '{{measure}}: {{each}}이(가) 같은 행은 그룹마다 한 번만 셌습니다. 같은 것이 여러 그룹에 들 수 있어, 그룹별 값을 더하면 전체보다 클 수 있습니다.',
    graded:
      '{{each}}마다 한 번만 셌습니다. 어디에 드는지는 {{condition}}인 행으로 정했고, 그런 행이 없는 것은 나머지에 넣었습니다.',
    unordered:
      '{{table}}은(는) {{each}}마다 한 행만 셌습니다. 어느 행인지 정하는 순서가 없어 {{key}}이(가) 가장 작은 행을 골랐으므로, {{columns}}에서 나온 값은 고른 행에 따라 달라질 수 있습니다.',
  },
  having: {
    sum: '{{column}} 합계',
    count: '행 수',
    count_distinct: '{{column}} 고유 수',
    avg: '{{column}} 평균',
    min: '{{column}} 최솟값',
    max: '{{column}} 최댓값',
    median: '{{column}} 중앙값',
    p90: '{{column}} 90번째 백분위',
    p95: '{{column}} 95번째 백분위',
    p99: '{{column}} 99번째 백분위',
    var_pop: '{{column}} 분산(개수로 나눔)',
    var_samp: '{{column}} 분산(개수보다 하나 적은 수로 나눔)',
    stddev_pop: '{{column}} 표준편차(개수로 나눔)',
    stddev_samp: '{{column}} 표준편차(개수보다 하나 적은 수로 나눔)',
    of_rows: '{{condition}}인 행의 {{figure}}',
    made: '{{left}} {{op}} {{right}}',
  },
  periods: { day: '{{n}}일', week: '{{n}}주', month: '{{n}}달', year: '{{n}}년' },
  same_rows: {
    on: '{{day}} 분석에서',
    undated: '분석한 데이터에서',
    counted: '연결된 {{table}} {{n}}행이 각각',
    uncounted: '연결된 행이 각각',
  },
  during: {
    each: '{{column}}이(가) {{whose}}{{periods}} 기간({{start}}~{{end}}) 안에 든 행만 셌습니다. 기간이 겹치면 기간마다 한 번씩 셉니다.',
    once: '{{column}}이(가) {{whose}}{{periods}} 기간({{start}}~{{end}}) 안에 든 행만 셌습니다. 여러 기간에 든 행도 한 번만 셉니다.',
  },
  groups: {
    labels: '{{dimension}}: 행마다 처음 맞는 조건의 이름표로 나눴습니다: {{branches}}.',
    date_part: '{{dimension}}: {{column}} 값으로 나눴습니다.',
    elsewhere: '{{label}}: {{other}}에 행이 있는 대상과 없는 대상으로 나눴습니다.',
    named:
      '{{label}}: 다른 {{table}} 행이 {{column}}(으)로 가리키는 행과 그렇지 않은 행으로 나눴습니다.',
    named_of: '{{label}}: 딸린 {{table}} 행을 다른 행이 {{column}}(으)로 가리키는지로 나눴습니다.',
    other_identifier:
      '{{label}}: {{other}}(으)로 구분되는 행이라 이 식별자의 이름을 찾을 수 없어 비워 두었습니다.',
    lookback_only:
      '{{names}}은(는) 질문 기간에 행이 없어 뺐습니다. 기간을 {{start}}부터로 잡으면 보입니다.',
    lookback_only_more:
      '{{names}} 등 {{n}}개 그룹은 질문 기간에 행이 없어 뺐습니다. 기간을 {{start}}부터로 잡으면 보입니다.',
  },
  ratio: {
    numerator: '{{measure}}의 분자',
    denominator: '{{measure}}의 분모',
    expression_all_rows: '{{measure}}: 값의 합을 전체 입력 행 수로 나눴습니다.',
    defined_rows:
      '{{measure}}: 분모는 {{columns}} 값이 있는 행만 셌습니다(값이 없는 행은 비교할 수 없어 분자에도 들지 않습니다).',
  },
  metric: {
    caveat: '{{metric}}: {{text}}',
    read_as: '{{metric}}: {{sense}} 기준으로 셌습니다. {{others}} 기준 지표도 있습니다.',
    sense_missing: '{{metric}}: {{sense}} 기준으로 센 지표가 없습니다({{have}} 기준만 있습니다).',
  },
  sense: {
    current_rows: '{{measure}}: 날짜로 나뉘지 않는 표라 지금 있는 행으로 셌습니다.',
    no_time: '{{measure}}에는 기간을 읽을 시간이 없습니다.',
    own_date: '{{measure}}: {{column}}이(가) 기간 안인 행을 셌습니다.',
    dated_by: '{{measure}}: {{column}}이(가) {{days}}인 행으로 계산했습니다.',
    undated: '{{measure}}: 날짜 조건 없이 계산했습니다.',
    event_period:
      '{{measure}}: 일어난 일을 담은 표의 값이라 기간 동안 일어난 것으로만 셉니다. {{sense}} 기준으로 센 지표는 없습니다.',
    state_newest:
      '{{measure}}: 조건이나 기준을 그날 상태로 읽을 표({{table}})가 행마다 그 행의 날과 이어지지 않아 최신일의 상태로만 읽힙니다. 그날 상태 기준으로 셀 수 없습니다.',
    snapshot_state:
      '{{measure}}: 날마다의 상태를 담은 표의 값이라 그날 상태로만 셉니다. {{sense}} 기준으로 센 지표는 없습니다.',
  },
  presence: {
    has: '{{measure}}: {{other}}에{{later}} 행이 있는 대상만 셌습니다.',
    lacks: '{{measure}}: {{other}}에{{later}} 행이 없는 대상만 셌습니다.',
    named: '{{measure}}: 다른 {{table}} 행이 {{column}}(으)로 가리키는 행만 셌습니다.',
    unnamed: '{{measure}}: 다른 {{table}} 행이 {{column}}(으)로 가리키는 행은 뺐습니다.',
    named_of: '{{measure}}: 다른 행이 {{column}}(으)로 가리키는 {{table}} 행에 딸린 행만 셌습니다.',
    unnamed_of:
      '{{measure}}: 다른 행이 {{column}}(으)로 가리키는 {{table}} 행에 딸린 행은 뺐습니다.',
  },
  measure: {
    when_missing:
      '{{measure}}: 세는 행 중 값이 없는 행이 하나라도 있으면 모르는 값으로 보아 비워 둡니다.',
    labels: '{{measure}}: 그룹마다 수치가 처음 맞는 조건의 이름표입니다: {{branches}}.',
    filter_tree: '{{measure}}: {{condition}}인 행만 셌습니다.',
    history_period:
      '{{metric}}: 마지막 활동 시각만 남은 현재 상태로는 지난 기간을 다 셀 수 없어, 같은 대상의 활동 이력을 담은 {{other}}(으)로 읽었습니다.',
    last_activity_past:
      '{{metric}}: 현재 상태의 마지막 활동 시각({{as_of}} 기준)으로 셌습니다. 그 기간에 활동한 뒤 다시 활동한 대상은 빠지므로 실제보다 적을 수 있습니다(기간을 담은 활동 이력이 없습니다).',
    covering_period:
      '{{metric}}: 이 지표의 데이터가 기간을 다 담지 못해({{first}}부터) 같은 대상을 마지막 활동 시각으로 세는 {{other}}(으)로 읽었습니다.',
    namesake_period:
      '{{metric}}: 기간을 묻는 질문이라 기간에 걸쳐 센 지표로 읽었습니다(날마다의 상태로 센 같은 이름의 지표도 있습니다).',
    partition_range:
      '각 측정값의 조건이 읽는 파티션 범위를 정했습니다: 그 범위 밖에만 있는 그룹은 보이지 않습니다.',
    period_on: '{{measure}}: 기간을 {{column}} 기준으로 셌습니다.',
    bucket_on: '{{measure}}: {{dimension}}은(는) 제 날짜인 {{column}} 기준으로 나눴습니다.',
    window: '{{measure}}: {{window}}인 행만 셌습니다.',
    gap: '{{measure}}: 같은 {{per}}의 직전 행부터 이 행까지 {{unit}} 수를 행마다 계산했습니다 (대상의 첫 행은 빼고).',
    gap_no_subject:
      '{{measure}}: {{per}} 값이 없는 행은 어느 대상의 행도 아니라 간격을 세지 않았습니다.',
    between: '{{measure}}: {{between}}를 행마다 계산했습니다.',
    expression: '{{measure}}: 행마다 {{formula}}을(를) 계산해 집계했습니다.',
    formula: '{{measure}}: 집계한 수치로 {{formula}}을(를) 계산했습니다.',
    overall: '{{measure}}: 그룹마다가 아니라 질문의 모든 행으로 센 값입니다.',
    overall_within: '{{measure}}: 그룹마다가 아니라 {{within}}마다 그 모든 행으로 센 값입니다.',
  },
  expression: {
    case: '{{measure}}: {{case}}은(는) 행마다 처음 맞는 조건의 값입니다: {{branches}}.',
    mapped:
      '{{measure}}: {{column}}의 값을 수로 읽었습니다({{numbers}}). 그 밖의 값과 값이 없는 행은 {{otherwise}}입니다.',
    mapped_unlisted:
      '{{measure}}: {{column}}의 값을 수로 읽었습니다({{numbers}}). 그 밖의 값과 값이 없는 행은 수로 대응되지 않습니다.',
    divided: '{{measure}}: 0으로 나누는 행은 값이 없는 것으로 보았습니다.',
    undefined: '{{measure}}: {{function}} 값이 정해지지 않는 행은 값이 없는 것으로 보았습니다.',
    elapsed: '{{measure}}: {{elapsed}}은(는) {{between}}입니다.',
    rounded: '{{measure}}: {{rounded}}은(는) {{of}}을(를) 행마다 {{unit}} 단위로 {{way}} 값입니다.',
  },
  condition: {
    no_label: '그 밖에는 이름표 없음',
    by_day: '{{time}}은(는) 시각이 있는 값이라 날짜만 {{day}}와(과) 비교했습니다.',
    no_value: '그 밖에는 값 없음',
    otherwise: '그 밖에는 {{value}}',
    next: '{{first}}, {{rest}}',
    then: '{{condition}}이면 {{value}}',
    not: '{{condition}}이(가) 아님',
    or: '{{left}} 또는 {{right}}',
    and: '{{left}} 그리고 {{right}}',
    group: '({{condition}})',
    age_reference: '{{column}}의 나이·기간 조건은 기간의 마지막 날({{day}}) 기준으로 셌습니다.',
    entries:
      '{{column}}의 {{value}}은(는) 한 번 그 값이 되면 이어지는 상태라, 그날 새로 {{value}}이(가) 된 대상(전날은 {{value}}이(가) 아님)으로 셌습니다. 그날 {{value}}인 대상 전체를 보려면 상태로 물어 주세요.',
    holders:
      '{{column}}의 {{value}}은(는) 한 번 그 값이 되면 이어지는 상태라, 그날 {{value}}인 대상 전체로 셌습니다. 그날 새로 {{value}}이(가) 된 대상만 보려면 사건으로 물어 주세요.',
  },
  rows: {
    excluded: '{{column}} = {{value}}인 행은 집계에서 뺐습니다.',
    inherited: '{{table}}에서 {{rule}}인 대상의 행은 집계에서 뺐습니다.',
    inherited_day: '{{table}}은(는) {{day}} 기준의 상태로 읽었습니다.',
    inherited_row_day: '{{table}}은(는) 각 행의 날짜의 상태로 읽었습니다.',
    hidden_rule: '볼 권한이 없는 기준으로 정해진 행도 규칙대로 집계에서 뺐습니다.',
  },
  document: {
    route: "{{reference}}: 문서 '{{document}}'의 규칙대로 읽었습니다(자료 기준, 미승인).",
    route_conflict:
      '{{reference}}: 문서 {{documents}}의 규칙이 서로 다른 관계를 말해 어느 규칙도 따르지 않았습니다. 어느 문서가 맞는지 확인해 주세요.',
    route_partial:
      '{{reference}}: 문서 {{documents}}의 규칙은 일부 행에만 해당하거나 어느 행에 해당하는지 확인되지 않아 따르지 않았습니다.',
    whole_list:
      "{{breakdown}}: 문서 '{{document}}'의 규칙대로 해당하는 행이 없는 항목도 표에 실었습니다(자료 기준, 미승인).",
    rows_once:
      "{{table}}: 문서 '{{document}}'의 규칙대로 {{each}}이(가) 같은 행은 하나만 셌습니다(자료 기준, 미승인).",
    copies_out:
      "{{table}}: 문서 '{{document}}'의 규칙대로 다른 행을 되풀이한 행은 세지 않았습니다(자료 기준, 미승인).",
    rows_every:
      "{{table}}: 되풀이된 행 자체를 묻는 질문이라 모든 행을 셌습니다. 문서 '{{document}}'의 규칙은 하나만 세는 것입니다.",
    unit_given:
      "{{columns}}: 문서 '{{document}}'의 규칙대로 {{kept}} 단위로 저장된 값을 {{given}} 단위로 바꿔 보였습니다({{by}}, 자료 기준, 미승인).",
    unit_compared:
      "{{said}}은(는) {{given}} 단위로 읽고, 저장된 단위인 {{kept}}에 맞춰 {{number}}(으)로 견주었습니다(문서 '{{document}}' 기준, 미승인).",
    unit_kept:
      "{{figures}}: 저장된 단위인 {{kept}} 그대로입니다. 문서 '{{document}}'은(는) 이런 값을 {{given}} 단위로 보입니다.",
    rows_left_out:
      "{{table}}: 문서 '{{document}}'의 규칙대로 {{condition}}인 행은 세지 않았습니다(자료 기준, 미승인).",
    rows_left_in:
      "{{table}}: {{condition}}인 행 자체를 묻는 질문이라 모든 행을 셌습니다. 문서 '{{document}}'의 규칙은 이 행을 어느 집계에도 넣지 않는 것입니다.",
  },
  join: {
    selected: '{{reference}}: {{relationship}} 관계로 계산했습니다.',
    same_rows:
      '{{table}}에 이르는 관계가 여럿이지만, {{when}} {{seen}} 어느 관계로 읽어도 같은 {{table}}에 연결되어 {{relationship}} 관계로 읽었습니다. 그 뒤에 들어온 행은 확인하지 않았습니다.',
    newest_day: '{{table}}의 조건·기준은 최신일({{day}}) 기준의 상태로 읽었습니다.',
    parent_repeats:
      '{{table}}에는 같은 키의 행이 둘인 키가 {{keys}}개 있어, 그 키를 가리키는 행은 두 번 셌을 수 있습니다.',
  },
  defined: {
    empty:
      "'{{term}}'의 정의({{parts}})에 드는 것 중 {{condition}}인 것은 없어, 정의대로 빈 결과로 셌습니다.",
    excluded: "'{{term}}'은(는) 정의({{parts}})에 드는 것을 빼고 셌습니다.",
    data_ends:
      "{{other}}의 자료는 {{newest}}까지라, '{{term}}' 정의의 기간 중 그 뒤의 날에는 행이 없는 것으로 셌습니다.",
    conditions: "'{{term}}'은(는) 정의대로 {{conditions}}인 것만 셌습니다.",
    rows: "'{{term}}'은(는) 정의대로 {{start}}~{{end}}에 {{other}} 행이 있는 대상만 셌습니다.",
    no_rows: "'{{term}}'은(는) 정의대로 {{start}}~{{end}}에 {{other}} 행이 없는 대상만 셌습니다.",
    rows_ever: "'{{term}}'은(는) 정의대로 {{other}} 행이 있는 대상만 셌습니다.",
    no_rows_ever: "'{{term}}'은(는) 정의대로 {{other}} 행이 없는 대상만 셌습니다.",
    unlisted: "질문의 '{{term}}'은(는) 정의대로 세지 않았습니다: 정의한 개념으로 읽지 않았습니다.",
    undated:
      "'{{term}}' 정의의 '{{other}} {{days}}일' 조건은 날짜를 읽을 컬럼을 알 수 없어 반영하지 않았습니다.",
    unplaced: "'{{term}}' 정의 중 데이터에 없는 조건({{parts}})은 반영하지 않았습니다.",
    near: "'{{term}}'은(는) 정의대로 {{target}}에서 {{within}} 곳만 셌습니다.",
    near_none: "'{{term}}'은(는) 정의대로 {{target}}에서 {{within}} 곳이 없는 것만 셌습니다.",
    near_answered: "'{{term}}' 정의의 '{{part}}'은(는) 답한 대로 {{metres}}m로 셌습니다.",
  },
  rows_in: {
    range_partial:
      '{{other}}의 데이터가 {{newest}}까지라, {{anchor}}부터 {{end}}일이 그 뒤로 넘어가는 대상은 덜 셌을 수 있습니다.',
    partial:
      '{{other}}의 다음 기간은 {{end}}까지인데 데이터가 {{newest}}까지만 있어, 돌아온 대상이 적게 잡힐 수 있습니다.',
    within: '{{other}}의 행은 질문 기간({{start}}~{{end}}) 안의 것만 봤습니다.',
    ever: '{{other}}의 행은 기간과 상관없이 모두 봤습니다.',
    named: '다른 행이 {{column}}(으)로 가리키는 {{table}} 행만 셌습니다.',
    unnamed: '다른 행이 {{column}}(으)로 가리키는 {{table}} 행은 뺐습니다.',
    named_of: '다른 행이 {{column}}(으)로 가리키는 {{table}} 행에 딸린 행만 셌습니다.',
    unnamed_of: '다른 행이 {{column}}(으)로 가리키는 {{table}} 행에 딸린 행은 뺐습니다.',
    naming_ever: '가리키는 {{other}} 행은 기간과 상관없이 모두 봤습니다.',
    own_days:
      '{{other}}의 행에는 질문 기간을 걸지 않고, 따로 정한 {{dates}} 조건에 맞는 것만 봤습니다.',
    latest: '{{other}}의 행은 기간을 지정하지 않아 최신 데이터({{latest}})만 봤습니다.',
    undated: '{{other}}에는 날짜가 없어 기간으로 거르지 않고 모든 행을 봤습니다.',
    conditions: '{{other}}의 행은 {{conditions}}인 것만 봤습니다.',
    own_period: '{{other}}의 행은 질문 기간과 따로 {{start}}~{{end}}의 것만 봤습니다.',
    period_partial:
      '{{other}}의 데이터가 {{newest}}까지라, {{start}}~{{end}} 중 그 뒤의 날은 읽지 못했습니다.',
    having:
      '{{other}}의 그 행을 대상마다 모은 {{figure}}이(가) {{op}} {{value}}인 대상만 셌습니다.',
    no_subject:
      '{{column}}이(가) 비어 있는 행이 있다면 {{other}}에 행이 있는지 알 수 없어 뺐습니다.',
  },
  membership: {
    current: '조회할 때의 현재 소속 기준으로 분류했습니다.',
    overlap:
      '한 건이 여러 소속에 포함될 수 있어 소속별 고유 건수의 합은 전체 고유 건수와 다를 수 있습니다.',
    unclassified:
      '현재 조회 범위의 미분류 건수는 {{count}}건입니다. 미분류 건은 별도 그룹에 포함합니다.',
    subset_totals:
      '고른 소속 전체로는 중복 없이 {{distinct}}건입니다. 소속별 건수를 더하면 {{summed}}건으로, 여러 소속에 함께 든 건은 소속마다 셌습니다.',
    has: '{{other}}에{{later}} 행이 있는 {{subject}}만 셌습니다.',
    lacks: '{{other}}에{{later}} 행이 없는 {{subject}}만 셌습니다.',
  },
  near: {
    at_most: '직선 거리 {{metres}}m 이내',
    less_than: '직선 거리 {{metres}}m 미만',
    has: '{{other}}이(가) {{within}}에 있는 행만 셌습니다.',
    lacks: '{{other}}이(가) {{within}}에 하나도 없는 행만 셌습니다.',
    no_place:
      '{{rows}}의 좌표({{lat}}, {{lng}})가 비었거나 위도·경도의 범위를 벗어난 행은 가까운지 알 수 없어 뺐습니다.',
  },
  period: {
    data_year: '연도 없이 말한 {{asked}}은(는) 데이터가 있는 {{year}}년으로 읽었습니다.',
    month_last_week:
      '{{month}}월 마지막 주는 그 달 마지막 날이 든 월~일 주({{start}}~{{end}})로 읽었습니다.',
    week_before: '그 전주는 그 앞 월~일 주({{start}}~{{end}})입니다.',
    recent_default: "기간 길이 없이 '최근'이라고 해서 최근 {{days}}일로 읽었습니다.",
    range: '{{start}}~{{end}} 기준입니다.',
    relative: '{{asked}}({{start}}~{{end}}) 기준입니다.',
    covered_until: '데이터가 {{newest}}까지만 있어 {{start}}~{{newest}}의 값입니다.',
    unstated:
      '질문의 기간을 질문이 말한 날짜로 읽지 못했습니다. 연도를 넣은 날짜(2026년 7월)나 지난달·최근 7일처럼 다시 물어 주세요.',
    unheld:
      '질문이 말한 기간({{words}})의 행만 세는 계산인지 확인하지 못해, 구조화 질의로는 답하지 않았습니다. 어느 날짜를 기준으로 셀지 함께 물어 주세요.',
    read_back:
      '{{measures}}: 질문 기간 앞의 {{start}}~{{end}}도 읽어 계산했습니다. 보이는 행은 질문 기간의 것뿐입니다.',
    snapshot_last:
      '{{table}}은(는) 날마다 찍은 스냅샷이라, 건수는 {{each}} 마지막 기준일의 행으로 셌습니다.',
    snapshot_last_asked:
      '{{table}}은(는) 날마다 찍은 스냅샷이라, 건수는 {{each}} 조건에 맞는 마지막 기준일의 행으로 셌습니다.',
    each_bucket: '구간마다',
    the_period: '기간의',
    on: '기간은 {{column}} 기준으로 셌습니다.',
    snapshot:
      '스냅샷 테이블의 합계는 기준일마다의 값을 더했습니다. 잔액처럼 쌓인 값이면 마지막 기준일로 물어 주세요.',
    no_data:
      '요청 기간({{start}}~{{end}})에는 데이터가 없습니다. 최신 데이터는 {{newest}}까지입니다.',
    counted_to_data:
      '데이터의 최신 {{column}} {{newest}} 기준 {{asked}}({{start}}~{{end}})로 셌습니다.',
    data_clock:
      '데이터 최신일({{newest}}) 기준으로 {{asked}}({{start}}~{{end}})을(를) 세면 {{figure}}입니다.',
    no_data_before:
      '요청 기간({{start}}~{{end}})에는 데이터가 없습니다. 데이터는 {{earliest}}부터 있습니다.',
    whole: '기간을 지정하지 않아 전체 기간을 읽었습니다.',
    latest: '기간을 지정하지 않아 최신 데이터({{latest}}) 기준입니다.',
    late_rows: '{{table}}: 최근 {{n}}일은 늦게 들어오는 행이 더 있을 수 있습니다.',
    partition_lag:
      '{{table}}: 날짜가 적재된 파티션과 떨어진 만큼(측정: 기간 앞 {{before}}일, 뒤 {{after}}일) 파티션을 넓혀 읽었습니다. 측정은 최신 파티션들에서 했습니다.',
    spine_from_rows:
      '{{tables}}: 데이터가 언제부터 있는지 아직 재지 않아, 기간은 질문 기간(없으면 행이 있는 기간)의 구간마다 셌습니다. 재고 나면 데이터가 덮는 구간만 셉니다.',
    lag_unmeasured:
      '{{table}}: 날짜가 적재된 파티션과 얼마나 떨어지는지 재지 않아 모든 파티션을 읽었습니다. 다시 분석하면 재어 필요한 파티션만 읽습니다.',
    partition_other:
      '{{tables}}: 파티션은 기간의 날짜 범위로만 읽어, 늦게 적재된 행은 빠졌을 수 있습니다.',
    newest_unmeasured:
      '{{table}}은(는) 커서(스캔 약 {{size}}GB) 최신 날짜를 새로 재지 않았습니다. 데이터가 어디까지 있는지는 분석 때 기준입니다.',
    newest_unsized:
      '{{table}}은(는) 크기를 알 수 없어 최신 날짜를 새로 재지 않았습니다. 데이터가 어디까지 있는지는 분석 때 기준입니다.',
  },
  fallthrough: {
    other_path: '구조화 질의로는 이 계산을 표현하지 못해 다른 경로로 계산했습니다.',
  },
  across: {
    dates: '{{table}}의 수치를 각각 제 날짜로 집계해 기준 시간으로 맞췄습니다.',
    axis: '{{a}}와(과) {{b}}을(를) 같은 기준으로 맞췄습니다(값 {{n}}개가 같음).',
    met: '{{tables}}의 수치를 각각 집계해 {{breakdown}} 기준으로 맞췄습니다. 한쪽에 행이 없는 항목의 건수·합계는 0이고, 다른 값은 빈칸입니다.',
    met_along:
      '{{tables}}의 수치를 각각 집계해 {{breakdown}} 기준으로 맞췄습니다. 한쪽에 행이 없는 기간의 건수·합계는 0이고, 다른 값은 빈칸입니다.',
    figures_unmet:
      '{{figures}}은(는) 계산하지 못했습니다: {{start}}의 행이 이 질문에서 {{goal}}의 행과 이어지지 않는다고 측정됐습니다. 나머지 수치는 각각 집계해 답했습니다.',
  },
  roster: {
    every:
      '{{table}}에 있는 {{breakdown}} 항목은 맞는 행이 없어도 빠뜨리지 않고 계산했습니다. 이런 항목의 건수와 합계는 0이고, 평균이나 비율처럼 계산할 수 없는 값은 비어 있습니다.',
    every_blank:
      '{{table}}에 있는 {{breakdown}} 항목은 맞는 행이 없어도 빠뜨리지 않고 계산했습니다. 이런 항목의 수치는 0으로 적지 않고 비워 두었습니다.',
    never_named:
      "'{{called}}'은(는) {{table}} 가운데 {{column}}이(가) {{kinds}}인 항목으로 보았습니다. 기간과 상관없이 {{counted}}의 {{reference}}에서 찾을 수 없는 나머지 {{n}}개({{left}})는 표에 싣지 않았습니다.",
    or_empty: '{{kinds}} 또는 빈칸',
    unlisted:
      '{{table}} 가운데 {{column}}이(가) {{left}}인 항목은 맞는 행이 없으면 표에 싣지 않았습니다.',
  },
  empty: {
    snapshot:
      '{{table}}은(는) 날마다 찍은 스냅샷이라, 스냅샷이 없는 기간이 있다면 그 값은 0이 아니라 빈칸이고 그 기간을 읽는 값(직전 값, 이동 평균)도 빈칸입니다.',
    snapshot_days:
      '{{table}}은(는) 날마다 찍은 스냅샷인데 {{start}}~{{end}}의 {{all}} 중 스냅샷이 있는 것은 {{taken}}입니다. 스냅샷이 없는 기간의 값은 0이 아니라 빈칸이고, 그 기간을 읽는 값(직전 값, 이동 평균)도 빈칸입니다.',
    snapshot_asked_days:
      '{{table}}은(는) 날마다 찍은 스냅샷인데 {{start}}~{{end}}의 {{all}} 중 조건에 맞는 날의 스냅샷이 있는 것은 {{taken}}입니다. 그런 스냅샷이 없는 기간의 값은 0이 아니라 빈칸이고, 그 기간을 읽는 값(직전 값, 이동 평균)도 빈칸입니다.',
    snapshot_asked_average:
      '{{measure}}: {{table}}은(는) 날마다 찍은 스냅샷인데 {{start}}~{{end}}의 {{all}} 중 조건에 맞는 날의 스냅샷이 있는 것은 {{taken}}뿐이라 {{window}} 이동 평균을 낼 수 없습니다. 날짜별 값이나 더 짧은 창으로 물어 보세요.',
    snapshot_average:
      '{{measure}}: {{table}}은(는) 날마다 찍은 스냅샷인데 {{start}}~{{end}}의 {{all}} 중 스냅샷이 있는 것은 {{taken}}뿐이라 {{window}} 이동 평균을 낼 수 없습니다. 날짜별 값이나 더 짧은 창으로 물어 보세요.',
    after_newest: '{{table}}의 데이터는 {{newest}}까지라, 그 뒤 기간의 값은 0이 아니라 빈칸입니다.',
    before_earliest:
      '{{table}}의 데이터는 {{earliest}}부터라, 그 앞 기간의 값은 0이 아니라 빈칸입니다.',
  },
  shift: {
    previous: '직전 기간은 {{start}}~{{end}}로 계산했습니다.',
    year_ago: '1년 전은 {{start}}~{{end}}로 계산했습니다.',
    opening: '기간이 시작할 때의 값은 바로 전날인 {{start}}의 값으로 계산했습니다.',
    previous_opening: '직전 기간이 시작할 때의 값은 {{start}}의 값으로 계산했습니다.',
    year_ago_opening: '1년 전 기간이 시작할 때의 값은 {{start}}의 값으로 계산했습니다.',
  },
  top: {
    per_group: '{{dimension}}마다 {{measure}} 상위 {{n}}개만 남겼습니다.',
    ties_key:
      '{{table}}의 행마다 골랐습니다. {{measure}}이(가) 같으면 {{key}}이(가) 큰 행이 먼저입니다.',
    ties_key_low:
      '{{table}}의 행마다 골랐습니다. {{measure}}이(가) 같으면 {{key}}이(가) 작은 행이 먼저입니다.',
    ties_columns:
      '{{table}}에는 행을 구별하는 키가 없어, {{columns}}이(가) 모두 같은 행을 한 행으로 보고 골랐습니다. {{measure}}이(가) 같으면 {{columns}}이(가) 큰 행이 먼저입니다.',
    ties_columns_low:
      '{{table}}에는 행을 구별하는 키가 없어, {{columns}}이(가) 모두 같은 행을 한 행으로 보고 골랐습니다. {{measure}}이(가) 같으면 {{columns}}이(가) 작은 행이 먼저입니다.',
  },
  rank: {
    all: '모든 행',
    each: '같은 {{dimension}}의 행',
    highest: '높은 순으로',
    lowest: '낮은 순으로',
    rank: '{{measure}}: {{among}} 중 {{of}}이(가) {{order}} 몇 번째인지입니다. 같은 값은 같은 순위이고 다음 순위는 그 수만큼 건너뜁니다(1, 1, 3). {{of}} 값이 없는 행은 순위 없이 빼고 셌습니다.',
    dense_rank:
      '{{measure}}: {{among}} 중 {{of}}이(가) {{order}} 몇 번째인지입니다. 같은 값은 같은 순위이고 다음 순위는 건너뛰지 않습니다(1, 1, 2). {{of}} 값이 없는 행은 순위 없이 빼고 셌습니다.',
    percent_rank:
      '{{measure}}: {{among}} 중 {{of}}이(가) {{order}} 센 순위에서 1을 빼고, 값이 있는 행 수에서 1을 뺀 수로 나눈 백분위 순위입니다(0%~100%, 행이 하나면 0%). 같은 값은 같은 순위입니다.',
    cume_dist:
      '{{measure}}: {{among}} 중 {{of}}이(가) {{order}} 그 값까지(같은 값 포함) 오는 행의 비율입니다(0%~100%). {{of}} 값이 없는 행은 빼고 셌습니다.',
    ntile:
      '{{measure}}: {{among}}을(를) {{of}}이(가) {{order}} {{buckets}}개 칸으로 나눈 몇 번째 칸입니다(1부터). 행 수가 나누어떨어지지 않으면 앞 칸부터 한 행씩 더 들고, {{of}}이(가) 같은 행은 {{ties}} 순으로 칸이 나뉩니다. {{of}} 값이 없는 행은 빼고 셌습니다.',
  },
  compare: {
    kept: '{{measure}} {{op}} {{other}}인 경우만 남겼습니다.',
    unknown: '{{n}}개 그룹은 {{measures}} 값이 없어 비교하지 않았습니다.',
    none_kept: '조건을 만족하는 그룹이 없습니다. 값이 없는 그룹은 비교하지 않았습니다.',
  },
  over: {
    population: '대상은 {{measures}}이(가) 있는 {{by}}만입니다.',
    population_any: '대상은 {{measures}} 중 하나라도 있는 {{by}}만입니다.',
    inner_top:
      '{{measure}}이(가) 큰 순으로 처음 {{n}}개 {{by}}만 셌습니다. 같은 값이면 {{by}} 순입니다.',
    inner_bottom:
      '{{measure}}이(가) 작은 순으로 처음 {{n}}개 {{by}}만 셌습니다. 같은 값이면 {{by}} 순입니다.',
    table_ignored: '{{what}}: 적힌 테이블 {{table}}은(는) 읽지 않고 안쪽 질의의 결과로 셉니다.',
    top_share:
      '{{measures}}: {{within}} 안쪽 행 중 {{by}}이(가) 0보다 큰 행을 큰 순으로 세워 상위 {{percents}}%만 셌습니다. 커트라인은 행 수 * 퍼센트 / 100을 올린 수이고, 같은 값은 {{order}} 순으로 끊었습니다.',
    twice: '먼저 {{by}}마다 {{measures}}을(를) 구한 뒤, 그 값을 다시 집계했습니다.',
  },
  funnel: {
    steps:
      '{{tables}}에서 대상마다 단계별로 처음 한 때를 보고, 앞 단계 뒤에 한 단계만 도달로 셌습니다.',
    same_day: '{{step}}: 날짜만 있어, 앞 단계와 같은 날이면 그 뒤에 한 것으로 셌습니다.',
  },
  group: {
    named: '{{column}} 옆에 {{table}}의 {{name}}을(를) 찾아 보였습니다.',
    no_value: "{{column}}의 값이 없는 행은 '{{shown}}'(으)로 묶어 보였습니다.",
  },
  value: {
    document_names:
      "{{column}}의 값 이름은 문서 '{{document}}'의 표기(자료 기준, 미승인)이고, 괄호 안은 카탈로그의 이름입니다.",
    document_labels: "{{column}}의 값 이름은 문서 '{{document}}'의 정의(자료 기준, 미승인)입니다.",
  },
  table: {
    picked_by_value:
      "{{table}}을(를) 읽었습니다: {{column}} 값 '{{value}}'은(는) {{others}}에는 없고 이 테이블에만 있습니다.",
    alike: '이름이나 구조가 같은 테이블 {{others}}도 있습니다. 이 답은 {{table}} 기준입니다.',
    each: '{{tables}} 각각의 값입니다(앞에서 고른 대로 합치지 않았습니다).',
    chosen_before:
      '{{table}} 기준입니다(앞에서 고른 범위). 다른 범위는 질문에 그 이름을 넣어 물어 주세요.',
    default_scope:
      "질문이 {{others}} 중 어느 것인지 말하지 않아, 기본으로 정해 둔 {{table}} 기준으로 답했습니다(용어 '{{term}}').",
    combined:
      '같은 모집단을 나눈 테이블 {{n}}개({{tables}})의 행을 합쳐 셌습니다. 하나만 보려면 질문에 그 이름을 넣어 주세요.',
    combined_days: '합친 테이블의 마지막 날이 다릅니다: {{days}}.',
    partition_part:
      '{{table}}은(는) 같은 모집단을 나눈 테이블 중 하나라, 이 답은 그 일부만 셉니다. {{others}}의 행과 합쳐 세는 답이 필요합니다. 하나만 보려면 질문에 그 이름을 넣어 주세요.',
  },
  clarify: {
    options_agree:
      "'{{term}}'을(를) {{options}} 중 어느 뜻으로 읽어도 이 질문의 답은 같아 묻지 않고 답했습니다.",
  },
  service: {
    each_unchecked:
      '질문이 서비스를 말하지 않아 {{services}} 각각의 값을 나란히 보였습니다(합치지 않았습니다). 서비스마다 가진 ID: {{held}}. {{unchecked}}에는 이 ID를 찾을 열이 없어 확인하지 못했고 답에서 빠졌습니다.',
    each_ids:
      '질문이 서비스를 말하지 않아 {{services}} 각각의 값을 나란히 보였습니다(합치지 않았습니다). 서비스마다 가진 ID: {{held}}. 어느 서비스에도 없는 ID: {{unheld}}.',
    registry: '서비스를 정하지 않아 모든 서비스를 모은 등록 대장({{table}}) 기준으로 셌습니다.',
    only: '질문이 서비스를 말하지 않았지만 이 데이터는 {{service}}에만 있어 {{service}} 기준으로 답했습니다. {{others}}에는 이런 데이터가 없습니다.',
    each: '질문이 서비스를 말하지 않아 {{services}} 각각의 값을 나란히 보였습니다(합치지 않았습니다).',
    elsewhere_empty:
      '{{service}}의 {{table}}에서는 해당하는 행이 없었습니다. {{concept}}은(는) {{others}}에도 있습니다. 다른 서비스로 보려면 질문에 그 서비스를 넣어 주세요.',
    by_term:
      "'{{term}}'은(는) {{service}}의 말이라 {{service}} 기준으로 셌습니다. {{others}}로 보려면 질문에 그 서비스를 넣어 주세요.",
    assumed:
      '질문이 서비스를 말하지 않았는데 {{service}} 기준으로 셌습니다. {{others}}에도 {{concept}}이(가) 따로 있습니다.',
  },
  scope: {
    default_filter:
      "질문이 {{column}}을(를) 말하지 않아, 기본 필터로 정해 둔 '{{term}}'({{values}})의 행만 셌습니다. 다른 값이나 전체를 보려면 질문에 넣어 주세요.",
    default_filter_unapplied:
      "기본 필터로 정해 둔 '{{term}}'({{column}}: {{values}})을(를) 이 답에는 걸지 못해, 다른 값의 행까지 셌을 수 있습니다.",
    default_filter_unreached:
      "기본 필터로 정해 둔 '{{term}}'({{column}}: {{values}})을(를) 이 질문의 수치마다 걸 수 없어, 걸지 않은 채로는 답하지 않았습니다.",
    default_filter_uncovered:
      "기본 필터로 정해 둔 '{{term}}'({{values}})이(가) {{tables}}에는 정해져 있지 않아, 그 표의 행은 이 필터 없이 셌습니다. 그 표에도 걸려면 '{{term}}'에 그 컬럼을 더해 주세요.",
    default_filter_picked_all:
      "'{{asked_as}}' 기준으로 고른 대로 기본 필터 '{{term}}'({{values}})을(를) 걸지 않고 전체를 셌습니다.",
    default_filter_chosen_all:
      "고른 대로 기본 필터 '{{term}}'({{values}})을(를) 걸지 않고 볼 수 있는 전체 범위에서 셌습니다. 데이터 접근 범위와 행 규칙은 그대로입니다.",
    lookup_in_copy:
      "기본 필터 기준으로 읽은 테이블에는 '{{value}}'의 행이 없어, 같은 모양의 다른 테이블 {{table}}에서 같은 조건으로 찾은 행으로 답했습니다.",
    lookup_found_in_copy:
      "기본 필터 기준으로 이 테이블에는 '{{value}}'의 행이 없습니다. 같은 모양의 다른 테이블 {{tables}}에는 있습니다.",
    default_filter_lifted:
      "질문이 {{column}}의 다른 값이나 전체, 또는 그 값별로 나눠 묻는 것으로 보고, 기본 필터로 정해 둔 '{{term}}'({{values}})을(를) 걸지 않았습니다.",
    default_withheld:
      '프로젝트에서 정한 기본 조건에 맞는 행만 셌습니다. 볼 권한이 없는 조건이라 그 내용은 SQL과 설명에 표시하지 않습니다.',
    default_withheld_unreached:
      '프로젝트에서 정한 기본 조건을 이 질문의 수치마다 걸 수 없어, 걸지 않은 채로는 답하지 않았습니다. 그 이유에는 볼 권한이 없는 내용이 있어 자세히 표시하지 않습니다.',
    default_withheld_unapplied:
      '이 답에는 프로젝트에서 정한 기본 조건을 걸지 않아, 그 조건에 맞지 않는 행도 셌을 수 있습니다. 볼 권한이 없는 조건이라 그 내용은 표시하지 않습니다.',
    previous_left_out: '앞 질문의 조건({{conditions}})을 빼고 계산했습니다.',
  },
  word: {
    read_as: "'{{word}}'은(는) 지식에 정의된 말이 아니어서 다음과 같이 읽었습니다: {{meaning}}",
    read_by: "'{{word}}'은(는) 자료나 대화에 있는 말을 근거로 다음과 같이 읽었습니다: {{meaning}}",
  },
  told: {
    number_unheld: "'{{term}}'의 정의가 말한 {{number}}이(가) SQL에 없습니다: {{words}}",
    value_unheld:
      "'{{term}}'의 정의가 따옴표로 말한 '{{value}}'을(를) SQL이 그대로 쓰지 않았습니다: {{words}}",
    column_unread: "'{{term}}'의 정의가 가리키는 {{column}}을(를) SQL이 읽지 않았습니다.",
    part_unheld:
      "'{{term}}'의 정의 중 '{{words}}'을(를) 적용했다고 했지만 SQL에 {{missing}}이(가) 없습니다.",
    mapping_unsourced:
      '{{column}}의 값을 읽은 수({{mapping}}) 중 {{numbers}}은(는) 질문, 답해 주신 말, 문서, 정의 어디에도 없는 수입니다.',
    assumed:
      "이번 분석의 가정: {{assumption}} ('{{term}}'). 이 대화에서만 쓰고 지식에는 저장하지 않았습니다.",
    declined: "'{{term}}'의 정의 중 '{{words}}'은(는) 적용하지 않았습니다: {{why}}",
    misbound:
      "'{{term}}'의 정의는 {{number}}을(를) {{told}}에 쓰는데, 이 답은 {{written}}에 썼습니다.",
  },
  held: {
    applied: "'{{term}}'은(는) 이 대화에서 정한 정의대로 계산했습니다: {{words}}",
    changed: "'{{term}}'의 정의가 바뀌어, 바뀐 정의로 다시 계산했습니다.",
    applied_over:
      "처음 해석이 '{{term}}'을(를) 정한 정의와 다르게 써서, 정한 정의로 바꿔 계산했습니다.",
    otherwise: "이 답의 수치는 '{{term}}'을(를) 정한 정의와 다른 식으로 계산했습니다.",
    restated: "'{{said}}'은(는) '{{term}}'의 정의에 든 말로 읽어, 세는 행을 더 좁히지 않았습니다.",
    narrowed: "'{{measure}}'은(는) 정의의 모든 수를 {{conditions}}인 행만으로 셌습니다.",
    same_rows: "'{{measure}}'은(는) 조건에 맞는 행이 모두 분자로도 세어져 1(100%)입니다.",
  },
  sent_back: {
    untold_value:
      "처음 쓴 쿼리가 질문, 답해 주신 말, 정의 어디에도 없는 값({{column}} = '{{value}}')으로 행을 걸러 다시 쓰게 했습니다.",
    mapping_unsourced:
      '처음 쓴 쿼리가 아무도 주지 않은 수로 {{column}}의 값을 읽어({{mapping}}) 다시 쓰게 했습니다.',
    restricting_dropped:
      "처음 쓴 쿼리가 질문의 '{{word}}'(으)로 행을 좁히지 않아 다시 쓰게 했습니다.",
    restricting_guessed:
      "처음 쓴 쿼리가 '{{word}}'의 기준값({{condition}})을 주어진 것 없이 정해 다시 쓰게 했습니다.",
    unkept: '앞 답을 고친 처음 쿼리가 앞 답의 {{part}}을(를) 빠뜨려 다시 쓰게 했습니다.',
    unplaced:
      '앞 답을 고친 처음 쿼리가 {{condition}} 조건을 {{table}}의 행을 순위 매기거나 자른 뒤에야 걸어 다시 쓰게 했습니다.',
    condition_dropped:
      "처음 해석이 질문의 '{{words}}'을(를) 조건으로 담지 않아 다시 해석하게 했습니다.",
    missing_found:
      '처음 해석이 없다고 한 {{names}}이(가) 카탈로그나 이 대화에 있어 다시 해석하게 했습니다.',
    formula_uncomputed:
      '처음 해석이 문서가 정의한 {{words}}을(를) 그 정의대로 계산하지 않아 다시 해석하게 했습니다.',
    period_undated:
      '처음 해석이 {{measures}}의 기간을 세는 행의 날짜로 적지 않아 다시 해석하게 했습니다.',
  },
  figure: {
    document_definition_used:
      "'{{word}}'은(는) 문서 '{{document}}'의 정의(자료 기준, 미승인)로 셌습니다: {{definition}}",
    document_rules_unfound:
      "'{{word}}'에 대해 문서가 정한 다음 규칙이 이 답에 적용됐는지 확인하지 못했습니다: {{rules}}",
    document_example_apart:
      "문서의 규칙과 계산 보기가 '{{word}}'을(를) 다르게 셈합니다. 보기의 수로 규칙은 {{by_rule}}, 보기에 적힌 결과는 {{written}}입니다. 어느 쪽이 맞는지 아직 정해지지 않았습니다.",
    document_left_open:
      "문서가 '{{word}}'에 대해 정하지 않은 것이 있어, 정해지면 이 수치가 달라질 수 있습니다: {{asks}}",
    definition_value_unseen:
      "'{{word}}'의 정의는 {{column}}이(가) {{values}}인 행을 봅니다. 분석한 데이터에는 그런 행이 없어서, 이 조건에 맞는 것이 없습니다.",
    values_unnumbered:
      '{{column}}의 {{values}}에는 정해진 수가 없어, 읽은 {{of}}행 중 {{rows}}행이 이 수를 쓰는 계산에서 빠졌습니다.',
    rows_left_out:
      '읽은 {{of}}행 중 {{rows}}행은 더하거나 빼는 값 가운데 하나가 비어 있어 계산되지 않았고, 합계와 평균에도 들어가지 않습니다. 값이 없는 항목: {{items}}.',
    definition_before_day:
      "문서에는 '{{word}}'의 정의가 '{{name}}'이(가) {{day}} 이후인 행에 적용된다고 적혀 있습니다. 이 답이 읽은 {{of}}행 중 {{rows}}행은 그보다 앞이고, 그 행을 어떻게 세는지는 적혀 있지 않습니다.",
    repeated_once:
      "'{{word}}': 한 {{group}}에 같은 {{subject}}이(가) 여러 번 있어도 한 번만 셌습니다. {{by}}",
    repeated_each:
      "'{{word}}': 한 {{group}}에 같은 {{subject}}이(가) 여러 번 있으면 있는 횟수만큼 셌습니다. {{by}}",
    repeated_by_owner: '담당자가 정한 기준입니다.',
    repeated_by_document: '문서가 정한 기준입니다.',
    document_definition:
      "문서 '{{document}}'에도 '{{word}}'의 정의가 있습니다: {{definition}} 데이터의 지표와 같은지 아직 비교하지 못해, 지표의 정의로 답했습니다.",
    other_definition:
      '{{metric}}({{table}})과(와) 같은 수치를 다르게 정의한 지표 {{other}}({{other_table}})도 있습니다. 측정한 날들에 둘의 값이 달랐고, 이 프로젝트가 어느 쪽을 뜻하는지는 아직 정해지지 않았습니다.',
    project_definition:
      '이 프로젝트의 정의는 {{project}}({{project_table}})입니다. 이 답은 다른 정의인 {{metric}}({{table}})으로 셌습니다.',
  },
  filter: {
    tree_null: "값이 없는 행은 그 값의 조건을 만족하지 않는 것으로 보아, '아님' 조건에는 듭니다.",
    tree: '{{condition}}인 행만 셌습니다.',
    case: '{{case}}은(는) 행마다 처음 맞는 조건의 값입니다: {{branches}}.',
    elapsed: '{{elapsed}}은(는) {{between}}입니다.',
    rounded: '{{rounded}}은(는) {{of}}을(를) 행마다 {{unit}} 단위로 {{way}} 값입니다.',
    matched_values: "{{column}}: '{{pattern}}'를 낱말로 담은 값 {{n}}개를 셌습니다: {{values}}.",
    shared_name:
      "{{table}}에는 {{column}}이(가) '{{value}}'인 행이 {{n}}개({{keys}}) 있어 모두 함께 셌습니다.",
    value_unheld:
      "{{table}}의 {{column}}에 '{{value}}'에 해당하는 값이 없어, 이 조건에 맞는 행이 없습니다.",
    value_unheld_near:
      "{{table}}의 {{column}}에 '{{value}}'에 해당하는 값이 없어, 이 조건에 맞는 행이 없습니다. 가장 가까운 값: {{values}}.",
    matched_picked: "'{{pattern}}'는 고른 값으로 셌습니다: {{values}}.",
    stored_values:
      "{{column}}: '{{value}}'은(는) 뒤의 공백 수만 다른 값 {{n}}개로 저장되어 있어 모두 셌습니다: {{values}}.",
    value_unnamed:
      '{{table}}.{{column}}: 값 {{values}}은(는) 지식이 이름으로 확인하지 못한 코드입니다. 이름으로 거르면 이름 목록에 없는 행을 잃을 수 있어 코드 그대로 셌습니다.',
    null_kept:
      '{{column}} {{op}} {{value}}: {{column}} 값이 없는 행이 있다면 그 값이 아니므로 남겼습니다. 빼려면 {{column}} 값이 있는 행만 보라고 해 주세요.',
  },
  relative: {
    today: '오늘',
    yesterday: '어제',
    this_week: '이번 주',
    last_week: '지난주',
    this_month: '이번 달',
    last_month: '지난달',
    this_year: '올해',
    last_year: '작년',
    last_n_days: '최근 {{n}}일',
    last_n_months: '최근 {{n}}개월',
    named_month: '{{month}}월',
    named_day: '{{month}}월 {{day}}일',
    named_range: '{{month}}월 {{day}}일~{{to_month}}월 {{to_day}}일',
    month_last_week: '{{month}}월 마지막 주',
    data_month: '데이터 최신일 {{day}} 기준 {{asked}}',
    from_day: '{{day}}로부터 {{asked}}',
  },
  scan: {
    all_partitions:
      '{{table}}은(는) 기간을 {{column}} 기준으로 세어, 파티션({{key}})으로 거르지 않고 모두 읽었습니다.',
    no_newest: '{{table}}의 최신 파티션을 몰라 모든 파티션을 읽었습니다.',
    lag: '{{table}}: 최근 파티션({{first}}~{{last}}, {{rows}}행) 기준 {{column}}과(와) 파티션({{key}})의 시차 {{low}}~{{high}}일로 파티션 {{start}}~{{end}}를 읽었습니다. 그보다 늦게 도착한 행은 빠질 수 있으며, 시차는 분석할 때마다 다시 잽니다.',
    lag_unmeasured:
      '{{table}}: {{column}}과(와) 파티션({{key}})의 시차를 재지 않아 파티션을 기간과 같은 {{start}}~{{end}}로 읽었습니다. 파티션 날짜와 {{column}}이(가) 다른 행은 빠질 수 있습니다.',
  },
  date: {
    form_unmeasured:
      '{{column}}의 날짜 형식을 재지 않아 YYYY-MM-DD와 YYYYMMDD 두 형식으로 읽었습니다.',
  },
  cost: {
    estimate:
      '이 질문은 실행 전에 약 {{size}}를 읽는 것으로 재어져 한도({{limit}})를 넘습니다. 기간을 좁히거나 조건을 더해 다시 물어 주세요.',
    estimate_fits:
      '이 질문은 실행 전에 약 {{size}}를 읽는 것으로 재어져 한도({{limit}})를 넘습니다. 기간을 {{n}}일로 좁히면 한도 안에 듭니다.',
    cap: '{{start}}~{{end}}을(를) 읽다가 스캔 상한에 닿아 멈췄습니다({{spent}} 읽음). 기간을 좁히거나 조건을 더해 다시 물어 주세요.',
    cap_whole:
      '기간 없이 읽다가 스캔 상한에 닿아 멈췄습니다({{spent}} 읽음). 기간을 정하거나 조건을 더해 다시 물어 주세요.',
  },
  source: {
    unreachable: '데이터 원본에 접속하지 못해 질문을 실행하지 못했습니다. {{reason}}',
  },
  documents: {
    evidence_partial:
      '문서 근거를 모두 읽지 못해, 함께 보인 문서 근거는 일부이거나 없을 수 있습니다.',
  },
  answer: {
    retried: '첫 해석이 실패해 다시 해석했습니다: {{reason}}',
    retried_unreadable: '첫 해석이 형식에 맞지 않아 다시 해석했습니다.',
    retried_relative_days:
      '첫 해석이 질문이 날짜로 말하지 않은 기간의 날짜를 직접 적어, 다시 해석했습니다.',
    retried_calendar:
      '첫 해석이 데이터나 프로젝트가 정하는 달력(회계연도 등)의 기간을 짐작한 날짜로 적어, 다시 해석했습니다.',
    retried_matched_values: '첫 해석의 조건이 맞은 값들을 보고 다시 해석했습니다.',
    retried_compile: '첫 해석을 쿼리로 만들 수 없어 다시 해석했습니다.',
    retried_run: '첫 쿼리가 실행되지 않아 다시 해석했습니다.',
    retried_picked_none: '첫 해석이 고른 기준 시점에 행이 없어 다시 해석했습니다.',
    retried_unlinked:
      '첫 해석의 수치와 나누는 기준이 데이터에서 이어지지 않는 테이블에 있어 다시 해석했습니다.',
    retried_empty: '첫 결과의 수치가 모두 비어 다시 해석했습니다.',
    retried_doubted: '첫 결과가 질문과 다른 계산으로 보여 다시 해석했습니다.',
    retried_constant_figure:
      '첫 결과의 한 수치가 모든 그룹에서 같아(다른 수치는 그룹마다 달라) 다시 해석했습니다.',
    retried_items_empty:
      '첫 결과에서 더하거나 빼는 값 가운데 하나가 비어 있는 행이 계산에서 빠져 다시 해석했습니다.',
    retried_figure_blank: '첫 결과의 한 수치가 모든 행에서 비어 있어 다시 해석했습니다.',
    retried_rate_zero: '첫 결과에서 견주는 비율 가운데 하나가 모든 행에서 0이라 다시 해석했습니다.',
    retried_figure_twice: '첫 결과에서 이름이 다른 두 수치의 계산이 같아 다시 해석했습니다.',
    retried_name_unheld:
      '첫 결과는 데이터에 없는 값으로 걸러 맞는 행이 없었기 때문에 다시 해석했습니다.',
    retried_partial:
      '첫 해석이 계산할 수 없는 수치 하나 때문에 질문 전체에 답하지 않아, 나머지를 답하도록 다시 해석했습니다.',
    retried_missing_found:
      '첫 해석이 카탈로그나 이 대화에 있는 것을 없다며 답하지 않아 다시 해석했습니다.',
    retried_unshown: '첫 결과가 질문이 보여 달라고 한 것을 보이지 않아 다시 해석했습니다.',
    retried_sent_back: '첫 해석이 질문이나 답해 주신 말의 일부를 담지 않아 다시 해석했습니다.',
    figure_left_out: "'{{figure}}'은(는) 계산하지 않았습니다. 계산에 필요한 것: {{needs}}",
    constant_figure_kept: '{{measure}}은(는) 모든 그룹에서 {{value}}(으)로 같습니다.',
    blank_figure_kept: '{{measures}}: 모든 행에서 값이 비어 있습니다.',
    log_base_e: '문서의 식은 log의 밑을 적지 않았습니다. 이 답은 자연로그(밑 e)로 계산했습니다.',
    log_base:
      '문서의 식은 log의 밑을 적지 않았습니다. 이 답은 밑이 {{base}}인 로그로 계산했습니다.',
    catalog_linked: '질문과 관련된 테이블만 골라 자세히 보냈습니다(다른 테이블은 이름만).',
    asked_unshown: '질문이 보여 달라고 한 {{outputs}}을(를) 결과가 물은 대로 보이지 않습니다.',
    catalog_trimmed:
      '지식이 커서 질문에 싣는 카탈로그의 일부(값 표본, 동의어 등)를 줄여 보냈습니다.',
    prefix_read:
      "'{{prefix}}…'은(는) 끝이 잘린 값으로 보고 '{{prefix}}'(으)로 시작하는 값으로 찾았습니다.",
    prefix_read_one:
      "'{{prefix}}…'은(는) 끝이 잘린 값으로 보고 '{{prefix}}'(으)로 시작하는 값으로 찾았습니다: 맞은 값은 '{{value}}' 하나입니다.",
    truncated:
      '결과가 {{limit}}행에서 잘렸습니다. 조건이나 기간으로 좁혀 물으면 나머지도 볼 수 있습니다.',
    literal_unlike_values:
      '조건 값의 모양이 컬럼에 저장된 값과 달라 맞는 행이 없었을 수 있습니다: {{columns}}. 0건이 데이터의 답인지는 값의 표기를 맞춰 다시 확인해야 합니다.',
    truncated_newest:
      '결과가 {{limit}}행에서 잘려 가장 최근 {{limit}}행만 보였습니다. 그 전은 기간을 정해 물어 주세요.',
    rows_counted: '조건에 맞는 행은 모두 {{total}}행이며, 그중 {{limit}}행만 보였습니다.',
    rows_uncounted:
      '전체 행 수는 세지 못했습니다. {{limit}}행보다 많으며, {{limit}}행이 전체 수는 아닙니다.',
    selection_uncounted: '행 선택 범위가 지정된 결과이며, 전체 건수는 별도로 확인하지 않았습니다.',
  },
};
