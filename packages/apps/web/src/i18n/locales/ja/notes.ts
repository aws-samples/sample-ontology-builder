import type { Messages } from '../../messages';
import type ko from '../ko/notes';

export default {
  text: '{{text}}',
  unit: { year: '満年', month: '満月', day: '日', hour: '時間', minute: '分', second: '秒' },
  moment: {
    first_of: '{{moments}}のうち値がある最初のもの',
    latest_of: '{{moments}}のうち最も遅いもの',
    earliest_of: '{{moments}}のうち最も早いもの',
  },
  round: {
    down: '切り捨てた',
    up: '切り上げた',
    nearest: '四捨五入した',
  },
  all: '全体',
  whose: { same: '同じ{{subject}}の', each: '{{subject}}ごと' },
  point: {
    column: '{{column}}',
    latest: '{{whose}}で最も遅い{{table}}の{{column}}',
    earliest: '{{whose}}で最も早い{{table}}の{{column}}',
    none: '{{table}}に{{conditions}}の行がないため、基準時点（{{column}}）が見つかりませんでした。条件の値をカタログで確認して答え直してください。',
    none_any:
      '{{table}}に{{column}}の値がある行がないため、基準時点が見つかりませんでした。別の基準日で答え直してください。',
  },
  days: {
    range: '{{start}}〜{{end}}',
    from: '{{start}}以降',
    to: '{{end}}以前',
  },
  span: {
    before: '{{anchor}}の{{low}}日前まで',
    before_range: '{{anchor}}の{{low}}日前〜{{high}}日前',
    within: '{{anchor}}から{{high}}日以内',
    range: '{{anchor}}から{{low}}日以上{{high}}日未満',
  },
  window: {
    phrase: '{{column}}が{{span}}',
    rows: '{{window}}の行だけを数えました。',
    rows_partial:
      '{{window}}の行だけを数えました。期間がまだ終わっていない対象は経過した分だけ入ります。',
  },
  between: '{{start}}から{{end}}までの{{unit}}数',
  later: {
    day: '{{n}}日後に',
    week: '{{n}}週後に',
    month: '{{n}}か月後に',
    span: '{{anchor}}から{{start}}日以上{{end}}日未満に',
  },
  thing: {
    comes_to: '同じ{{subject}}の{{when}}{{other}}で{{figure}} {{op}} {{value}}',
    naming: '{{column}}でこの行を指す{{other}}で{{figure}} {{op}} {{value}}',
    naming_of: '{{column}}でこの行の属する行を指す{{other}}で{{figure}} {{op}} {{value}}',
    same_day: '同じ日の',
    same_week: '同じ週の',
    same_month: '同じ月の',
    later_day: '{{n}}日後の',
    later_week: '{{n}}週後の',
    later_month: '{{n}}か月後の',
    unknown:
      '{{column}}が空の行があれば、{{other}}に何があるか分からないため、それを問う条件に当てはまる側にも当てはまらない側にも入れませんでした。',
  },
  one_row: {
    once: '{{measure}}: {{each}}が同じ行は1回だけ数えました。',
    once_per_group:
      '{{measure}}: {{each}}が同じ行はグループごとに1回だけ数えました。同じものが複数のグループに入ることがあるため、グループ別の値を足すと全体より大きくなることがあります。',
    graded:
      '{{each}}ごとに1回だけ数えました。どこに入るかは{{condition}}の行で決め、そのような行がないものは残りに入れました。',
    unordered:
      '{{table}}は{{each}}ごとに1行だけ数えました。どの行かを決める順序がないため、{{key}}が最も小さい行を選びました。{{columns}}から出た値は、選んだ行によって変わることがあります。',
  },
  having: {
    sum: '{{column}}の合計',
    count: '行数',
    count_distinct: '{{column}}のユニーク数',
    avg: '{{column}}の平均',
    min: '{{column}}の最小値',
    max: '{{column}}の最大値',
    median: '{{column}}の中央値',
    p90: '{{column}}の90パーセンタイル',
    p95: '{{column}}の95パーセンタイル',
    p99: '{{column}}の99パーセンタイル',
    var_pop: '{{column}}の分散（件数で割る）',
    var_samp: '{{column}}の分散（件数より1少ない数で割る）',
    stddev_pop: '{{column}}の標準偏差（件数で割る）',
    stddev_samp: '{{column}}の標準偏差（件数より1少ない数で割る）',
    of_rows: '{{condition}}の行の{{figure}}',
    made: '{{left}} {{op}} {{right}}',
  },
  periods: { day: '{{n}}日', week: '{{n}}週', month: '{{n}}か月', year: '{{n}}年' },
  same_rows: {
    on: '{{day}}の分析では、',
    undated: '分析したデータでは、',
    counted: 'つながりのある{{table}}の{{n}}行はそれぞれ、',
    uncounted: 'つながりのある行はそれぞれ、',
  },
  during: {
    each: '{{column}}が{{whose}}{{periods}}の期間（{{start}}〜{{end}}）に入る行だけを数えました。期間が重なると期間ごとに1回ずつ数えます。',
    once: '{{column}}が{{whose}}{{periods}}の期間（{{start}}〜{{end}}）に入る行だけを数えました。複数の期間に入る行も1回だけ数えます。',
  },
  groups: {
    labels: '{{dimension}}: 行ごとに最初に当てはまる条件のラベルで分けました: {{branches}}。',
    date_part: '{{dimension}}: {{column}}の値で分けました。',
    elsewhere: '{{label}}: {{other}}に行がある対象とない対象に分けました。',
    named: '{{label}}: 別の{{table}}の行が{{column}}で指している行と、そうでない行に分けました。',
    named_of:
      '{{label}}: 属する{{table}}の行を別の行が{{column}}で指しているかどうかで分けました。',
    other_identifier:
      '{{label}}: {{other}}で区別される行はこの識別子の名前が見つからず、空にしました。',
    lookback_only:
      '{{names}}は質問期間に行がないため除きました。期間を{{start}}からにすると表示されます。',
    lookback_only_more:
      '{{names}}など{{n}}個のグループは質問期間に行がないため除きました。期間を{{start}}からにすると表示されます。',
  },
  ratio: {
    numerator: '{{measure}}の分子',
    denominator: '{{measure}}の分母',
    expression_all_rows:
      '{{measure}} は値の合計を、この指標の対象となる全レコード数で割って計算しました。',
    defined_rows:
      '{{measure}}: 分母は {{columns}} に値がある行だけを数えました(値のない行は比較できず、分子にも入りません)。',
  },
  metric: {
    caveat: '{{metric}}: {{text}}',
    read_as: '{{metric}}: {{sense}}の基準で数えました。{{others}}の基準の指標もあります。',
    sense_missing: '{{metric}}: {{sense}}の基準で数えた指標がありません（{{have}}の基準のみ）。',
  },
  sense: {
    current_rows: '{{measure}}：日付で分かれない表なので、今ある行で数えました。',
    no_time: '{{measure}}には期間を読む時間がありません。',
    own_date: '{{measure}}：{{column}}が期間内の行を数えました。',
    dated_by: '{{measure}}：{{column}}が{{days}}の行で計算しました。',
    undated: '{{measure}}：日付の条件なしで計算しました。',
    event_period:
      '{{measure}}：出来事を持つ表の値なので、期間中に起きたこととしてのみ数えます。{{sense}}の基準で数えた指標はありません。',
    state_newest:
      '{{measure}}：条件や基準をその日の状態として読む表（{{table}}）が行ごとにその行の日と結びつかず、最新日の状態としてしか読めません。その日の状態の基準では数えられません。',
    snapshot_state:
      '{{measure}}：日ごとの状態を持つ表の値なので、その日の状態としてのみ数えます。{{sense}}の基準で数えた指標はありません。',
  },
  presence: {
    has: '{{measure}}: {{other}}に{{later}}行がある対象だけを数えました。',
    lacks: '{{measure}}: {{other}}に{{later}}行がない対象だけを数えました。',
    named: '{{measure}}: 別の{{table}}の行が{{column}}で指している行だけを数えました。',
    unnamed: '{{measure}}: 別の{{table}}の行が{{column}}で指している行は除きました。',
    named_of:
      '{{measure}}: 別の行が{{column}}で指している{{table}}の行に属する行だけを数えました。',
    unnamed_of: '{{measure}}: 別の行が{{column}}で指している{{table}}の行に属する行は除きました。',
  },
  measure: {
    when_missing:
      '{{measure}}: 数える行のうち値のない行が1つでもあれば、不明な値として空欄にします。',
    labels: '{{measure}}: グループごとに数値が最初に当てはまる条件のラベルです: {{branches}}。',
    filter_tree: '{{measure}}: {{condition}}の行だけを数えました。',
    history_period:
      '{{metric}}：最終活動時刻のみの現在の状態では過去の期間を数えきれないため、同じ対象の活動履歴を持つ{{other}}で読みました。',
    last_activity_past:
      '{{metric}}：現在の状態の最終活動時刻（{{as_of}}時点）で数えました。期間中に活動しその後も活動した対象は含まれないため、実際より少ない可能性があります（期間を含む活動履歴がありません）。',
    covering_period:
      '{{metric}}：この指標のデータが期間をすべて含まないため（{{first}}から）、同じ対象を最終活動時刻で数える{{other}}で読みました。',
    namesake_period:
      '{{metric}}：期間を問う質問のため、期間にわたって数えた指標で読みました（日ごとの状態で数えた同名の指標もあります）。',
    partition_range:
      '各指標の条件が読むパーティションの範囲を決めました。その範囲の外にしかないグループは表示されません。',
    period_on: '{{measure}}：期間は{{column}}基準で数えました。',
    bucket_on: '{{measure}}：{{dimension}}は自身の日付である{{column}}基準で分けました。',
    window: '{{measure}}: {{window}}の行だけを数えました。',
    gap: '{{measure}}: 同じ{{per}}の直前の行からこの行までの{{unit}}数を行ごとに計算しました（対象の最初の行は除く）。',
    gap_no_subject:
      '{{measure}}: {{per}}の値がない行はどの対象の行でもないため、間隔を数えませんでした。',
    between: '{{measure}}: {{between}}を行ごとに計算しました。',
    expression: '{{measure}}: 行ごとに{{formula}}を計算して集計しました。',
    formula: '{{measure}}: 集計した数値から{{formula}}を計算しました。',
    overall: '{{measure}}: グループごとではなく、質問のすべての行で数えた値です。',
    overall_within:
      '{{measure}}: グループごとではなく、{{within}}ごとにそのすべての行で数えた値です。',
  },
  expression: {
    case: '{{measure}}: {{case}}は行ごとに最初に当てはまる条件の値です: {{branches}}。',
    mapped:
      '{{measure}}: {{column}}の値を数として読みました({{numbers}})。それ以外の値と値のない行は{{otherwise}}です。',
    mapped_unlisted:
      '{{measure}}: {{column}}の値を数として読みました({{numbers}})。それ以外の値と値のない行は数値に対応しません。',
    divided: '{{measure}}: 0で割る行は値がないものとしました。',
    undefined: '{{measure}}: {{function}}の値が定まらない行は値がないものとしました。',
    elapsed: '{{measure}}: {{elapsed}}は{{between}}です。',
    rounded: '{{measure}}: {{rounded}}は{{of}}を行ごとに{{unit}}単位で{{way}}値です。',
  },
  condition: {
    no_label: 'それ以外はラベルなし',
    by_day: '{{time}}は時刻を含む値のため、日付だけを{{day}}と比較しました。',
    no_value: 'それ以外は値なし',
    otherwise: 'それ以外は{{value}}',
    next: '{{first}}、{{rest}}',
    then: '{{condition}}なら{{value}}',
    not: '{{condition}}ではない',
    or: '{{left}} または {{right}}',
    and: '{{left}} かつ {{right}}',
    group: '({{condition}})',
    age_reference: '{{column}}の年齢・期間の条件は、期間の最終日（{{day}}）を基準に数えました。',
    entries:
      '{{column}}の{{value}}は一度なると続く状態のため、その日に新たに{{value}}になった対象（前日は{{value}}ではない）として数えました。その日に{{value}}である対象全体を見るには、状態として尋ねてください。',
    holders:
      '{{column}}の{{value}}は一度なると続く状態のため、その日に{{value}}である対象全体として数えました。その日に新たになった対象だけを見るには、出来事として尋ねてください。',
  },
  rows: {
    excluded: '{{column}} = {{value}}の行は集計から除きました。',
    inherited: '{{table}}で{{rule}}の対象の行は集計から除きました。',
    inherited_day: '{{table}}は{{day}}時点の状態で読みました。',
    inherited_row_day: '{{table}}は各行の日付時点の状態で読みました。',
    hidden_rule: '閲覧権限のない基準で決まる行も、ルールどおり集計から除きました。',
  },
  document: {
    route: '{{reference}}: 文書「{{document}}」の規則どおりに読みました（資料基準、未承認）。',
    route_conflict:
      '{{reference}}: 文書 {{documents}} の規則が異なる関係を示しているため、どちらの規則にも従いませんでした。どの文書が正しいか確認してください。',
    route_partial:
      '{{reference}}: 文書 {{documents}} の規則は一部の行だけに当たるか、どの行に当たるか確認できないため、従いませんでした。',
    whole_list:
      '{{breakdown}}: 文書「{{document}}」の規則どおり、該当する行がない項目も表に載せました（資料基準、未承認）。',
    rows_once:
      '{{table}}: 文書「{{document}}」の規則どおり、{{each}}が同じ行は1件だけ数えました（資料基準、未承認）。',
    copies_out:
      '{{table}}: 文書「{{document}}」の規則どおり、ほかの行を繰り返した行は数えませんでした（資料基準、未承認）。',
    rows_every:
      '{{table}}: 繰り返された行そのものについての質問なので、すべての行を数えました。文書「{{document}}」の規則では1件だけ数えます。',
    unit_given:
      '{{columns}}: 文書「{{document}}」の規則どおり、{{kept}}単位で記録された値を{{given}}単位に直して示しました（{{by}}、資料基準、未承認）。',
    unit_compared:
      '{{said}}は{{given}}単位と読み、記録された単位の{{kept}}に合わせて{{number}}で比べました（文書「{{document}}」基準、未承認）。',
    unit_kept:
      '{{figures}}: 記録された単位の{{kept}}のままです。文書「{{document}}」ではこのような値を{{given}}単位で示します。',
    rows_left_out:
      '{{table}}: 文書「{{document}}」の規則どおり、{{condition}} の行は数えませんでした（資料基準、未承認）。',
    rows_left_in:
      '{{table}}: {{condition}} の行そのものについての質問なので、すべての行を数えました。文書「{{document}}」の規則では、この行をどの集計にも入れません。',
  },
  join: {
    selected: '{{reference}}: {{relationship}} の関係で計算しました。',
    same_rows:
      '{{table}}に至る関係は複数ありますが、{{when}}{{seen}}どの関係をたどっても同じ{{table}}につながったため、{{relationship}}の関係で読みました。その後に追加された行は確認していません。',
    newest_day: '{{table}}の条件・基準は最新日({{day}})時点の状態で読みました。',
    parent_repeats:
      '{{table}}には同じキーの行が2つあるキーが{{keys}}個あり、そのキーを指す行は2回数えられた可能性があります。',
  },
  defined: {
    empty:
      '「{{term}}」の定義（{{parts}}）に当たるもののうち {{condition}} のものはないため、定義どおり空の結果として数えました。',
    excluded: '「{{term}}」は定義（{{parts}}）に当たるものを除いて数えました。',
    data_ends:
      '{{other}}のデータは{{newest}}までのため、「{{term}}」の定義の期間のうちそれ以降の日は行がないものとして数えました。',
    conditions: '「{{term}}」は定義どおり、{{conditions}} のものだけを数えました。',
    rows: '「{{term}}」は定義どおり、{{start}}〜{{end}}に{{other}}の行がある対象だけを数えました。',
    no_rows:
      '「{{term}}」は定義どおり、{{start}}〜{{end}}に{{other}}の行がない対象だけを数えました。',
    rows_ever: '「{{term}}」は定義どおり、{{other}}の行がある対象だけを数えました。',
    no_rows_ever: '「{{term}}」は定義どおり、{{other}}の行がない対象だけを数えました。',
    unlisted:
      '質問の「{{term}}」は定義どおりに数えていません。定義した概念として読みませんでした。',
    undated:
      '「{{term}}」の定義のうち「{{other}} {{days}}日」の条件は、日付を読む列がわからないため反映していません。',
    unplaced: '「{{term}}」の定義のうちデータにない条件（{{parts}}）は反映していません。',
    near: '「{{term}}」は定義どおり、{{target}}が{{within}}にある所だけを数えました。',
    near_none: '「{{term}}」は定義どおり、{{target}}が{{within}}にない所だけを数えました。',
    near_answered: '「{{term}}」の定義の「{{part}}」は、回答どおり{{metres}}mで数えました。',
  },
  rows_in: {
    range_partial:
      '{{other}}のデータは{{newest}}までのため、{{anchor}}から{{end}}日がその後に及ぶ対象は少なく数えられている可能性があります。',
    partial:
      '{{other}}の次の期間は{{end}}までですが、データが{{newest}}までしかないため、戻った対象が少なく出ることがあります。',
    within: '{{other}}の行は質問期間（{{start}}〜{{end}}）内のものだけを見ました。',
    ever: '{{other}}の行は期間に関係なくすべて見ました。',
    named: '別の行が{{column}}で指している{{table}}の行だけを数えました。',
    unnamed: '別の行が{{column}}で指している{{table}}の行は除きました。',
    named_of: '別の行が{{column}}で指している{{table}}の行に属する行だけを数えました。',
    unnamed_of: '別の行が{{column}}で指している{{table}}の行に属する行は除きました。',
    naming_ever: '行を指している{{other}}の行は、期間に関係なくすべて見ました。',
    own_days:
      '{{other}}の行は質問の期間では絞らず、別に指定された{{dates}}の条件に合うものだけを見ました。',
    latest: '{{other}}の行は、期間の指定がないため最新データ（{{latest}}）のみを見ました。',
    undated: '{{other}}には日付がないため、期間で絞らずすべての行を見ました。',
    conditions: '{{other}}の行は{{conditions}}のものだけを見ました。',
    own_period: '{{other}}の行は質問の期間とは別に{{start}}〜{{end}}のものだけを見ました。',
    period_partial:
      '{{other}}のデータは{{newest}}までのため、{{start}}〜{{end}}のうちそれ以降の日は読めませんでした。',
    having: '{{other}}の行を対象ごとにまとめた{{figure}}が{{op}} {{value}}の対象だけを数えました。',
    no_subject: '{{column}}が空の行があれば、{{other}}に行があるか分からないため除きました。',
  },
  membership: {
    current: '照会時点の現在の所属に基づいて分類しました。',
    overlap:
      '1件が複数の所属に含まれる場合があるため、所属別のユニーク件数の合計は全体のユニーク件数と異なることがあります。',
    unclassified:
      '今回の参照範囲の未分類件数は{{count}}件です。未分類の項目は別のグループに含めます。',
    subset_totals:
      '選んだ所属全体では重複なしで{{distinct}}件です。所属別の件数を足すと{{summed}}件で、複数の所属に入る項目は所属ごとに数えています。',
    has: '{{other}}に{{later}}行がある{{subject}}だけを数えました。',
    lacks: '{{other}}に{{later}}行がない{{subject}}だけを数えました。',
  },
  near: {
    at_most: '直線距離{{metres}}m以内',
    less_than: '直線距離{{metres}}m未満',
    has: '{{other}}が{{within}}にある行だけを数えました。',
    lacks: '{{other}}が{{within}}に一つもない行だけを数えました。',
    no_place:
      '{{rows}}の座標（{{lat}}、{{lng}}）が空か緯度・経度の範囲外の行は、近いかどうかわからないため除きました。',
  },
  period: {
    data_year: '年なしの{{asked}}は、データがある{{year}}年として読みました。',
    month_last_week:
      '{{month}}月の最終週は、その月の末日を含む月〜日の週（{{start}}~{{end}}）として読みました。',
    week_before: 'その前の週は、その前の月〜日の週（{{start}}~{{end}}）です。',
    recent_default: '期間の長さなしに「最近」とあったため、直近{{days}}日として読みました。',
    range: '{{start}}〜{{end}}の値です。',
    relative: '{{asked}}（{{start}}〜{{end}}）の値です。',
    covered_until: 'データは{{newest}}までのため、{{start}}〜{{newest}}の値です。',
    unstated:
      '質問の期間を質問が述べた日付として読めませんでした。年を入れた日付(2026年7月)か、先月・直近7日のように聞き直してください。',
    unheld:
      '質問が述べた期間（{{words}}）の行だけを数える計算かどうか確認できなかったため、構造化クエリでは回答しませんでした。どの日付で数えるかも合わせて聞いてください。',
    read_back:
      '{{measures}}：質問期間の前の{{start}}〜{{end}}も読んで計算しました。表示する行は質問期間のものだけです。',
    snapshot_last:
      '{{table}}は毎日のスナップショットのため、件数は{{each}}最終基準日の行で数えました。',
    snapshot_last_asked:
      '{{table}}は毎日のスナップショットのため、件数は{{each}}基準日のうち条件に合う最後の日の行で数えました。',
    each_bucket: '区間ごとの',
    the_period: '期間の',
    on: '期間は{{column}}基準で数えました。',
    snapshot:
      'スナップショットの合計は基準日ごとの値を足しました。残高のように積み上がる値なら最終基準日でお尋ねください。',
    no_data: '指定期間（{{start}}〜{{end}}）のデータはありません。最新データは{{newest}}までです。',
    counted_to_data:
      'データの最新の{{column}} {{newest}} 基準で{{asked}}({{start}}~{{end}})を数えました。',
    data_clock:
      'データの最新日({{newest}})基準で{{asked}}({{start}}~{{end}})を数えると {{figure}} です。',
    no_data_before:
      '指定期間（{{start}}〜{{end}}）のデータはありません。データは{{earliest}}からです。',
    whole: '期間の指定がないため全期間を読みました。',
    latest: '期間の指定がないため最新データ（{{latest}}）基準です。',
    late_rows: '{{table}}: 直近 {{n}} 日は遅れて入る行がまだあるかもしれません。',
    partition_lag:
      '{{table}}: 日付が取り込まれたパーティションから離れている分（測定: 期間の前 {{before}} 日、後 {{after}} 日）パーティションを広げて読みました。測定は最新のパーティションで行いました。',
    spine_from_rows:
      '{{tables}}: データがいつからあるかまだ測っていないため、質問の期間（ない場合は行がある期間）の区間ごとに数えました。測定後はデータがある区間だけを数えます。',
    lag_unmeasured:
      '{{table}}: 日付が取り込まれたパーティションからどれだけ離れているか測っていないため、すべてのパーティションを読みました。再分析すると測定し、必要なパーティションだけを読みます。',
    partition_other:
      '{{tables}}: パーティションは期間の日付の範囲だけを読んだため、遅れて取り込まれた行は漏れている可能性があります。',
    newest_unmeasured:
      '{{table}}は大きいため（スキャン約{{size}}GB）最新日を測り直していません。データがどこまであるかは分析時点の基準です。',
    newest_unsized:
      '{{table}}はサイズが不明なため最新日を測り直していません。データがどこまであるかは分析時点の基準です。',
  },
  fallthrough: {
    other_path: '構造化クエリではこの計算を表せなかったため、別の経路で計算しました。',
  },
  across: {
    dates: '{{table}}の数値をそれぞれの日付で集計し、時間の基準で合わせました。',
    axis: '{{a}}と{{b}}を同じ基準として揃えました（共通する値{{n}}個）。',
    met: '{{tables}}の数値をそれぞれ集計し、{{breakdown}}基準で揃えました。片方に行がない項目の件数・合計は0、その他の値は空欄です。',
    met_along:
      '{{tables}}の数値をそれぞれ集計し、{{breakdown}}基準で揃えました。片方に行がない期間の件数・合計は0、その他の値は空欄です。',
    figures_unmet:
      '{{figures}}は計算できませんでした：この質問では{{start}}の行が{{goal}}の行とつながらないと測定されました。残りの数値はそれぞれ集計して回答しました。',
  },
  roster: {
    every:
      '{{table}}にある{{breakdown}}の項目は、該当する行がないものも除かずに計算しました。そのような項目の件数と合計は0で、平均や比率のように計算できない値は空欄です。',
    every_blank:
      '{{table}}にある{{breakdown}}の項目は、該当する行がないものも除かずに計算しました。そのような項目の数値は0と書かず、空欄にしています。',
    never_named:
      '「{{called}}」は、{{table}}のうち{{column}}が{{kinds}}の項目と読みました。期間にかかわらず{{counted}}の{{reference}}に見つからない残り{{n}}件（{{left}}）は表に載せていません。',
    or_empty: '{{kinds}}または空欄',
    unlisted:
      '{{table}}のうち{{column}}が{{left}}の項目は、該当する行がなければ表に載せていません。',
  },
  empty: {
    snapshot:
      '{{table}}は毎日のスナップショットのため、スナップショットがない期間があればその値は0ではなく空欄で、その期間を読む値（直前の値、移動平均）も空欄です。',
    snapshot_days:
      '{{table}}は毎日のスナップショットで、{{start}}〜{{end}}の{{all}}のうちスナップショットがあるのは{{taken}}です。スナップショットがない期間の値は0ではなく空欄で、その期間を読む値（直前の値、移動平均）も空欄です。',
    snapshot_asked_days:
      '{{table}}は毎日のスナップショットで、{{start}}〜{{end}}の{{all}}のうち条件に合う日のスナップショットがあるのは{{taken}}です。それがない期間の値は0ではなく空欄で、その期間を読む値（直前の値、移動平均）も空欄です。',
    snapshot_asked_average:
      '{{measure}}: {{table}}は毎日のスナップショットで、{{start}}〜{{end}}の{{all}}のうち条件に合う日のスナップショットがあるのは{{taken}}だけのため、{{window}}の移動平均を出せません。日付ごとの値か、より短い期間で聞いてください。',
    snapshot_average:
      '{{measure}}: {{table}}は毎日のスナップショットで、{{start}}〜{{end}}の{{all}}のうちスナップショットがあるのは{{taken}}だけのため、{{window}}の移動平均を出せません。日付ごとの値か、より短い期間で聞いてください。',
    after_newest:
      '{{table}}のデータは{{newest}}までのため、それ以降の期間の値は0ではなく空欄です。',
    before_earliest:
      '{{table}}のデータは{{earliest}}からのため、それ以前の期間の値は0ではなく空欄です。',
  },
  shift: {
    previous: '直前の期間は{{start}}〜{{end}}で計算しました。',
    year_ago: '1年前は{{start}}〜{{end}}で計算しました。',
    opening: '期間が始まる時点の値は、直前の日である{{start}}の値で計算しました。',
    previous_opening: '直前の期間が始まる時点の値は、{{start}}の値で計算しました。',
    year_ago_opening: '1年前の期間が始まる時点の値は、{{start}}の値で計算しました。',
  },
  top: {
    per_group: '{{dimension}}ごとに{{measure}}の上位{{n}}件だけを残しました。',
    ties_key: '{{table}}の行ごとに選びました。{{measure}}が同じなら{{key}}が大きい行が先です。',
    ties_key_low: '{{table}}の行ごとに選びました。{{measure}}が同じなら{{key}}が小さい行が先です。',
    ties_columns:
      '{{table}}には行を区別するキーがないため、{{columns}}がすべて同じ行を1行として選びました。{{measure}}が同じなら{{columns}}が大きい行が先です。',
    ties_columns_low:
      '{{table}}には行を区別するキーがないため、{{columns}}がすべて同じ行を1行として選びました。{{measure}}が同じなら{{columns}}が小さい行が先です。',
  },
  rank: {
    all: 'すべての行',
    each: '同じ{{dimension}}の行',
    highest: '高い順に',
    lowest: '低い順に',
    rank: '{{measure}}: {{among}}の中で{{of}}が{{order}}何番目かです。同じ値は同じ順位で、次の順位はその数だけ飛ばします(1, 1, 3)。{{of}}の値がない行は順位なしで除いて数えました。',
    dense_rank:
      '{{measure}}: {{among}}の中で{{of}}が{{order}}何番目かです。同じ値は同じ順位で、次の順位は飛ばしません(1, 1, 2)。{{of}}の値がない行は順位なしで除いて数えました。',
    percent_rank:
      '{{measure}}: {{among}}の中で{{of}}が{{order}}数えた順位から1を引き、値がある行数から1を引いた数で割ったパーセント順位です(0%〜100%、行が一つなら0%)。同じ値は同じ順位です。',
    cume_dist:
      '{{measure}}: {{among}}の中で{{of}}が{{order}}その値まで(同じ値を含む)来る行の割合です(0%〜100%)。{{of}}の値がない行は除いて数えました。',
    ntile:
      '{{measure}}: {{among}}を{{of}}が{{order}}{{buckets}}個の区分に分けた何番目の区分かです(1から)。行数が割り切れないときは前の区分から1行ずつ多く入り、{{of}}が同じ行は{{ties}}の順で区分が分かれます。{{of}}の値がない行は除いて数えました。',
  },
  compare: {
    kept: '{{measure}} {{op}} {{other}}の場合だけを残しました。',
    unknown: '{{n}}個のグループは{{measures}}の値がないため比較していません。',
    none_kept: '条件を満たすグループはありません。値のないグループは比較していません。',
  },
  over: {
    twice: 'まず{{by}}ごとに{{measures}}を求め、その値を再び集計しました。',
    population: '対象は{{measures}}がある{{by}}のみです。',
    population_any: '対象は{{measures}}のいずれかがある{{by}}のみです。',
    inner_top:
      '{{measure}}が大きい順に最初の{{n}}件の{{by}}のみ数えました。同じ値なら{{by}}の順です。',
    inner_bottom:
      '{{measure}}が小さい順に最初の{{n}}件の{{by}}のみ数えました。同じ値なら{{by}}の順です。',
    table_ignored: '{{what}}：記載のテーブル{{table}}は読まず、内側のクエリの結果で数えます。',
    top_share:
      '{{measures}}：{{within}}内側の行のうち{{by}}が0より大きい行を大きい順に並べ、上位{{percents}}%のみ数えました。カットラインは行数*パーセント/100の切り上げで、同じ値は{{order}}の順で区切りました。',
  },
  funnel: {
    steps:
      '{{tables}}で対象ごとに各ステップを最初に行った時を見て、前のステップの後に行ったものだけを到達として数えました。',
    same_day: '{{step}}: 日付だけのため、前の段階と同じ日なら後に行ったものとして数えました。',
  },
  group: {
    named: '{{column}} の横に {{table}} の {{name}} を示しました。',
    no_value: "{{column}} の値がない行は '{{shown}}' としてまとめました。",
  },
  value: {
    document_names:
      "{{column}} の値の名前は文書 '{{document}}' の表記(資料基準、未承認)で、括弧内はカタログの名前です。",
    document_labels: "{{column}} の値の名前は文書 '{{document}}' の定義(資料基準、未承認)です。",
  },
  table: {
    picked_by_value:
      "{{table}} を読みました: {{column}} の値 '{{value}}' は {{others}} にはなく、このテーブルにだけあります。",
    alike:
      '名前または構造が同じテーブル {{others}} もあります。この答えは {{table}} によるものです。',
    each: '{{tables}} それぞれの値です(先に選んだとおり合計していません)。',
    chosen_before:
      '{{table}} で答えました(この会話で先に選んだ範囲)。別の範囲は質問にその名前を入れて聞いてください。',
    default_scope:
      '質問が {{others}} のどれかを言っていないため、既定に定めた {{table}} で答えました(用語「{{term}}」)。',
    combined:
      '一つの母集団を分けたテーブル {{n}} 個({{tables}})の行を合わせて数えました。一つだけ見るには質問にその名前を入れてください。',
    combined_days: '合わせたテーブルの最終日が異なります: {{days}}。',
    partition_part:
      '{{table}} は一つの母集団を分けたテーブルの一つのため、この答えはその一部だけを数えます。{{others}} の行と合わせて数える答えが必要です。一つだけ見るには質問にその名前を入れてください。',
  },
  clarify: {
    options_agree:
      '「{{term}}」を {{options}} のどの意味で読んでもこの質問の答えは同じため、尋ねずに答えました。',
  },
  service: {
    each_unchecked:
      '質問がサービスを言っていないため、{{services}} それぞれの値を並べて示しました(合計していません)。サービスごとに持つID: {{held}}。{{unchecked}} にはこのIDを探す列がなく、確認できなかったため答えに含まれていません。',
    each_ids:
      '質問がサービスを言っていないため、{{services}} それぞれの値を並べて示しました(合計していません)。サービスごとに持つID: {{held}}。どのサービスにもないID: {{unheld}}。',
    registry:
      'サービスが指定されていないため、すべてのサービスをまとめた登録台帳({{table}})で数えました。',
    only: '質問がサービスを言っていませんが、このデータは {{service}} にしかないため {{service}} で答えました。{{others}} にはこのようなデータがありません。',
    each: '質問がサービスを言っていないため、{{services}} それぞれの値を並べて示しました(合計していません)。',
    elsewhere_empty:
      '{{service}} の {{table}} には該当する行がありませんでした。{{concept}} は {{others}} にもあります。ほかのサービスで見るには質問にそのサービスを入れてください。',
    by_term:
      '「{{term}}」は{{service}}の用語なので、{{service}}で数えました。{{others}}で見るには、質問にそのサービスを入れてください。',
    assumed:
      '質問がサービスを言っていませんが、{{service}} で数えました。{{others}} にも {{concept}} が別にあります。',
  },
  scope: {
    default_filter:
      '質問が{{column}}を指定していないため、デフォルトフィルターとして設定された「{{term}}」({{values}})の行だけを数えました。ほかの値や全体を見るには質問に含めてください。',
    default_filter_unapplied:
      'デフォルトフィルター「{{term}}」({{column}}: {{values}})をこの回答には適用できず、ほかの値の行も数えている可能性があります。',
    default_filter_unreached:
      'デフォルトフィルター「{{term}}」({{column}}: {{values}})をこの質問のすべての数値に適用できないため、適用しないままでは回答しませんでした。',
    default_filter_uncovered:
      'デフォルトフィルター「{{term}}」({{values}})は{{tables}}には設定されていないため、その表の行はこのフィルターなしで数えました。その表にも適用するには「{{term}}」にその列を加えてください。',
    default_filter_picked_all:
      '「{{asked_as}}」の基準として選ばれたとおり、デフォルトフィルター「{{term}}」({{values}})を適用せず全体を数えました。',
    default_filter_chosen_all:
      '選ばれたとおり、デフォルトフィルター「{{term}}」({{values}})を適用せず、閲覧できる全体を数えました。データのアクセス範囲と行ルールはそのままです。',
    lookup_in_copy:
      '既定のフィルターで読んだテーブルに「{{value}}」の行がないため、同じ列の別テーブル{{table}}から同じ条件で見つけた行で答えました。',
    lookup_found_in_copy:
      '既定のフィルターではこのテーブルに「{{value}}」の行がありません。同じ列の別テーブル{{tables}}にはあります。',
    default_filter_lifted:
      '質問が{{column}}のほかの値や全体、またはその値ごとの内訳を求めていると読み、デフォルトフィルター「{{term}}」({{values}})は適用しませんでした。',
    default_withheld:
      'プロジェクトで決めた既定の条件に合う行だけを数えました。閲覧権限のない条件のため、内容はSQLと説明に表示しません。',
    default_withheld_unreached:
      'プロジェクトで決めた既定の条件をこの質問のすべての数値に適用できないため、適用しないままでは回答しませんでした。その理由には閲覧権限のない内容が含まれるため、詳細は表示しません。',
    default_withheld_unapplied:
      'この回答にはプロジェクトで決めた既定の条件を適用していないため、条件に合わない行も数えている可能性があります。閲覧権限のない条件のため、内容は表示しません。',
    previous_left_out: '前の質問の条件({{conditions}})を外して計算しました。',
  },
  word: {
    read_as: "'{{word}}' は知識に定義がないため、次のように読みました: {{meaning}}",
    read_by: "'{{word}}' は資料や会話にある言葉を根拠に、次のように読みました: {{meaning}}",
  },
  told: {
    number_unheld: "'{{term}}' の定義が述べる {{number}} が SQL にありません: {{words}}",
    value_unheld:
      "'{{term}}' の定義が引用符で示した '{{value}}' を SQL がそのまま書いていません: {{words}}",
    column_unread: "'{{term}}' の定義が指す {{column}} を SQL が読んでいません。",
    part_unheld:
      "'{{term}}' の定義のうち '{{words}}' を適用したとしましたが、SQL に {{missing}} がありません。",
    mapping_unsourced:
      '{{column}} の値を読んだ数 ({{mapping}}) のうち {{numbers}} は、質問、いただいた回答、文書、定義のどこにもない数です。',
    assumed:
      "この分析の仮定: {{assumption}} ('{{term}}')。この会話でのみ使い、知識には保存していません。",
    declined: "'{{term}}' の定義のうち '{{words}}' は適用しませんでした: {{why}}",
    misbound:
      "'{{term}}' の定義は {{number}} を {{told}} に使いますが、この答えは {{written}} に使いました。",
  },
  held: {
    applied: "'{{term}}' はこの会話で決めた定義どおりに計算しました: {{words}}",
    changed: "'{{term}}' の定義が変わったため、新しい定義で計算し直しました。",
    applied_over:
      "最初の解釈が '{{term}}' を決めた定義と違う形で使ったため、決めた定義に直して計算しました。",
    otherwise: "この回答の数値は、'{{term}}' を決めた定義とは別の式で計算しています。",
    restated:
      "'{{said}}' は '{{term}}' の定義に含まれる言葉として読み、数える行をさらに絞り込みませんでした。",
    narrowed: "'{{measure}}' は、定義のすべての数を {{conditions}} の行だけで数えました。",
    same_rows: "'{{measure}}' は、条件に合う行がすべて分子にも数えられるため 1(100%)です。",
  },
  sent_back: {
    untold_value:
      "最初のクエリが、質問にもご回答にも定義にもない値({{column}} = '{{value}}')で行を絞り込んだため、書き直させました。",
    mapping_unsourced:
      '最初のクエリが誰も与えていない数で {{column}} の値を読んだ ({{mapping}}) ため、書き直させました。',
    restricting_dropped:
      "最初のクエリが質問の '{{word}}' で行を絞り込まなかったため、書き直させました。",
    restricting_guessed:
      "最初のクエリが '{{word}}' の基準値({{condition}})を与えられたものなしに決めたため、書き直させました。",
    unkept: '前の回答を直した最初のクエリが前の回答の {{part}} を落としたため、書き直させました。',
    unplaced:
      '前の回答を直した最初のクエリが、{{table}} の行を順位付けまたは切り詰めた後でしか条件 {{condition}} をかけなかったため、書き直させました。',
    condition_dropped:
      "最初の解釈が質問の '{{words}}' を条件として持たなかったため、解釈し直させました。",
    missing_found:
      '最初の解釈がないとした {{names}} がカタログまたはこの会話にあるため、解釈し直させました。',
    formula_uncomputed:
      '最初の解釈が文書の定義する {{words}} をその定義どおりに計算しなかったため、解釈し直させました。',
    period_undated:
      '最初の解釈が {{measures}} の期間を、数える行の日付で書かなかったため、解釈し直させました。',
  },
  figure: {
    document_definition_used:
      "'{{word}}' は文書 '{{document}}' の定義(資料基準、未承認)で数えました: {{definition}}",
    document_rules_unfound:
      "'{{word}}' について文書が定める次の規則が、この回答に適用されているか確認できませんでした: {{rules}}",
    document_example_apart:
      "文書の規則と計算例とで '{{word}}' の計算が異なります。例の数値で、規則では {{by_rule}}、例に書かれた結果は {{written}} です。どちらが正しいかはまだ決まっていません。",
    document_left_open:
      "'{{word}}' について文書が定めていない点があり、決まるとこの数値は変わることがあります: {{asks}}",
    definition_value_unseen:
      "'{{word}}' の定義は {{column}} が {{values}} の行を見ます。分析したデータにそのような行がないため、この条件に合うものはありません。",
    values_unnumbered:
      '{{column}}の{{values}}には決まった数値がないため、読み取った{{of}}行のうち{{rows}}行が、この数値を使う計算から外れています。',
    rows_left_out:
      '読み取った{{of}}行のうち{{rows}}行は、足し引きする値の一つが空のため計算されておらず、合計や平均にも含まれていません。値のない項目: {{items}}。',
    definition_before_day:
      "文書では '{{word}}' の定義は '{{name}}' が {{day}} 以降の行に適用するとされています。この回答が読み取った {{of}} 行のうち {{rows}} 行はそれより前で、その数え方は書かれていません。",
    repeated_once:
      "'{{word}}': 同じ {{subject}} が 1 つの {{group}} に複数回あっても 1 回だけ数えました。{{by}}",
    repeated_each:
      "'{{word}}': 同じ {{subject}} が 1 つの {{group}} に複数回あれば、その回数だけ数えました。{{by}}",
    repeated_by_owner: '担当者が決めた基準です。',
    repeated_by_document: '文書が決めた基準です。',
    document_definition:
      "文書 '{{document}}' にも '{{word}}' の定義があります: {{definition}} データの指標と同じかまだ比較できていないため、指標の定義で答えました。",
    other_definition:
      '{{metric}}({{table}})と同じ数値を別に定義した指標 {{other}}({{other_table}})もあります。測った日に両者の値が異なり、このプロジェクトがどちらを指すかはまだ決まっていません。',
    project_definition:
      'このプロジェクトの定義は {{project}}({{project_table}})です。この回答はもう一方の定義 {{metric}}({{table}})で数えました。',
  },
  filter: {
    tree_null: '値がない行はその値の条件を満たさないものとし、「ではない」条件には含めました。',
    tree: '{{condition}}の行だけを数えました。',
    case: '{{case}}は行ごとに最初に当てはまる条件の値です: {{branches}}。',
    elapsed: '{{elapsed}}は{{between}}です。',
    rounded: '{{rounded}}は{{of}}を行ごとに{{unit}}単位で{{way}}値です。',
    matched_values: "{{column}}：'{{pattern}}'を語として含む値{{n}}件を数えました：{{values}}。",
    shared_name:
      "{{table}}には{{column}}が'{{value}}'の行が{{n}}件（{{keys}}）あり、すべて合わせて数えました。",
    value_unheld:
      "{{table}}の{{column}}に'{{value}}'に当たる値がないため、この条件に合う行はありません。",
    value_unheld_near:
      "{{table}}の{{column}}に'{{value}}'に当たる値がないため、この条件に合う行はありません。最も近い値：{{values}}。",
    matched_picked: "'{{pattern}}'は選んだ値で数えました：{{values}}。",
    stored_values:
      "{{column}}：'{{value}}'は末尾の空白の数だけが異なる{{n}}個の値として保存されているため、すべて数えました：{{values}}。",
    value_unnamed:
      '{{table}}.{{column}}: 値 {{values}} は、知識が名前で確かめられなかったコードです。名前で絞ると名前の一覧にない行を失うおそれがあるため、コードのまま数えました。',
    null_kept:
      '{{column}} {{op}} {{value}}: {{column}}の値がない行があれば、その値ではないため残しました。除くには{{column}}の値がある行だけと指定してください。',
  },
  relative: {
    today: '今日',
    yesterday: '昨日',
    this_week: '今週',
    last_week: '先週',
    this_month: '今月',
    last_month: '先月',
    this_year: '今年',
    last_year: '昨年',
    last_n_days: '直近{{n}}日',
    last_n_months: '直近 {{n}} か月',
    named_month: '{{month}}月',
    named_day: '{{month}}月{{day}}日',
    named_range: '{{month}}月{{day}}日〜{{to_month}}月{{to_day}}日',
    month_last_week: '{{month}}月の最終週',
    data_month: 'データの最新日（{{day}}）を基準とした{{asked}}',
    from_day: '{{day}}から{{asked}}',
  },
  scan: {
    all_partitions:
      '{{table}}は期間を{{column}}で数えるため、パーティション（{{key}}）で絞らずすべて読みました。',
    no_newest: '{{table}}の最新パーティションが不明なため、すべてのパーティションを読みました。',
    lag: '{{table}}：直近のパーティション（{{first}}〜{{last}}、{{rows}}行）で測った{{column}}とパーティション（{{key}}）の差{{low}}〜{{high}}日で、パーティション{{start}}〜{{end}}を読みました。それより遅れて届いた行は漏れることがあり、差は分析のたびに測り直します。',
    lag_unmeasured:
      '{{table}}：{{column}}とパーティション（{{key}}）の差を測っていないため、期間と同じ{{start}}〜{{end}}のパーティションを読みました。パーティションの日付と{{column}}が異なる行は漏れることがあります。',
  },
  date: {
    form_unmeasured:
      '{{column}}の日付形式を測っていないため、YYYY-MM-DDとYYYYMMDDの両方で読みました。',
  },
  cost: {
    estimate:
      '実行前の見積もりでは約 {{size}} を読み、上限（{{limit}}）を超えます。期間を狭めるか条件を加えて聞き直してください。',
    estimate_fits:
      '実行前の見積もりでは約 {{size}} を読み、上限（{{limit}}）を超えます。期間を {{n}} 日に狭めれば上限内に収まります。',
    cap: '{{start}}~{{end}}を読む途中でスキャン上限に達して止まりました（{{spent}} 読込）。期間を狭めるか条件を加えて聞き直してください。',
    cap_whole:
      '期間なしで読む途中でスキャン上限に達して止まりました（{{spent}} 読込）。期間を決めるか条件を加えて聞き直してください。',
  },
  source: {
    unreachable: 'データソースに接続できなかったため、質問を実行できませんでした。{{reason}}',
  },
  documents: {
    evidence_partial:
      '文書の根拠をすべて読めなかったため、表示した文書の根拠は一部だけか、ない場合があります。',
  },
  answer: {
    retried: '最初の解釈が失敗したため、解釈し直しました: {{reason}}',
    retried_unreadable: '最初の解釈が形式に合わなかったため、解釈し直しました。',
    retried_relative_days:
      '最初の解釈が質問の述べていない期間の日付を直接書いたため、解釈し直しました。',
    retried_calendar:
      '最初の解釈がデータやプロジェクトの定める暦（会計年度など）の期間を推測した日付で書いたため、解釈し直しました。',
    retried_matched_values: '最初の解釈の条件に合った値を見て、もう一度解釈しました。',
    retried_compile: '最初の解釈をクエリにできなかったため、解釈し直しました。',
    retried_run: '最初のクエリが実行できなかったため、解釈し直しました。',
    retried_picked_none: '最初の解釈が選んだ基準時点に行がなかったため、解釈し直しました。',
    retried_unlinked:
      '最初の解釈の数値と分け方の基準が、データでつながらないテーブルにあったため、解釈し直しました。',
    retried_empty: '最初の結果の数値がすべて空だったため、解釈し直しました。',
    retried_doubted: '最初の結果が質問と異なる計算に見えたため、解釈し直しました。',
    retried_constant_figure:
      '最初の結果のある数値がすべてのグループで同じ（他の数値はグループごとに異なる）だったため、解釈し直しました。',
    retried_items_empty:
      '最初の結果では、足し引きする値の一つが空の行が計算から外れていたため、解釈し直しました。',
    retried_figure_blank: '最初の結果のある数値がすべての行で空だったため、解釈し直しました。',
    retried_rate_zero: '最初の結果で比べる割合の一つがすべての行で0だったため、解釈し直しました。',
    retried_figure_twice:
      '最初の結果では、名前の異なる二つの数値が同じ計算だったため、解釈し直しました。',
    retried_name_unheld:
      '最初の結果はデータにない値で絞り込まれ、合う行がなかったため、解釈し直しました。',
    retried_partial:
      '最初の解釈が計算できない数値ひとつのために質問全体に答えなかったため、残りに答えるよう解釈し直しました。',
    retried_missing_found:
      '最初の解釈がカタログまたはこの会話にあるものをないとして答えなかったため、解釈し直しました。',
    retried_unshown: '最初の結果が質問の求めた表示を示していなかったため、解釈し直しました。',
    retried_sent_back:
      '最初の解釈が質問やいただいた回答の一部を反映していなかったため、解釈し直しました。',
    figure_left_out: "'{{figure}}' は計算していません。計算に必要なもの: {{needs}}",
    constant_figure_kept: '{{measure}}はすべてのグループで{{value}}です。',
    blank_figure_kept: '{{measures}}: どの行にも値がありません。',
    log_base_e: '文書の式は log の底を書いていません。この回答は自然対数（底 e）で計算しました。',
    log_base: '文書の式は log の底を書いていません。この回答は底 {{base}} の対数で計算しました。',
    catalog_linked: '質問に関係するテーブルだけを詳しく送りました（他のテーブルは名前のみ）。',
    asked_unshown: '質問が表示を求めた{{outputs}}を、結果は求められた形で表示していません。',
    catalog_trimmed:
      'ナレッジが大きいため、質問に添えるカタログの一部（値のサンプル、同義語など）を減らして送りました。',
    prefix_read: '「{{prefix}}…」は末尾が切れた値とみなし、「{{prefix}}」で始まる値を探しました。',
    prefix_read_one:
      '「{{prefix}}…」は末尾が切れた値とみなし、「{{prefix}}」で始まる値を探しました。一致した値は「{{value}}」のひとつです。',
    truncated: '結果が{{limit}}行で切れました。条件や期間で絞って聞くと、残りも確認できます。',
    literal_unlike_values:
      '条件の値の形式が列に保存された値と異なるため、一致する行がなかった可能性があります: {{columns}}。0件がデータの答えかどうかは、表記を合わせて確認する必要があります。',
    truncated_newest:
      '結果が{{limit}}行で切れたため、最新の{{limit}}行だけを表示しました。それより前は期間を指定して聞いてください。',
    rows_counted: '条件に合う行は全部で{{total}}行で、そのうち{{limit}}行だけを表示しました。',
    rows_uncounted:
      '全体の行数は数えられませんでした。{{limit}}行より多く、{{limit}}行は全体の数ではありません。',
    selection_uncounted: '行の選択範囲が指定された結果です。全体の行数は別途確認していません。',
  },
} satisfies Messages<typeof ko>;
