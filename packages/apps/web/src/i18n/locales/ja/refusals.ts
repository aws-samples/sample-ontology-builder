import type ko from '../ko/refusals';

/** Query refusal codes and parameters (core/query/refusals.py). */
export default {
  'membership.time':
    '発生当時の所属を確認できる履歴がないため計算できません。現在の所属で代わりに計算していません。',
  'membership.unverified': '所属別集計に必要なキーと関係が十分に検証されていません。',
  'membership.unsupported':
    '現在の所属別集計では、検証済みのユニーク件数を1つの分類基準で分ける場合のみ対応しています。',
  'across.sources':
    '異なるソースのテーブル({{tables}})を一つの質問でまとめて計算することはできません。',
  'across.unreachable':
    '{{table_label}}の数値を{{what}}で分類したり絞り込んだりする方法がありません。接続する結合も、対応する値を持つ列もありません。',
  'answer.nothing': '何を計算するか決められませんでした。',
  'answer.unanswerable': '{{reason}}',
  'between.column':
    '{{measure}}: betweenを計算する測定値ではcolumnを空にしてください。二つの日付の間の時間が値になります。',
  'between.metric': '{{measure}}：between は指標ではなく測定値に使用します。',
  'bug.additive': '{{measure}}: 加算できない値を{{what}}で再び合計しようとしています。',
  'bug.base_table': 'SQL の実行に必要なテーブル{{table}}がナレッジにありません。',
  'bug.combine': '結合する計算の{{detail}}が一致しません。',
  'bug.contradiction': 'SQL が{{column}}に異なる二つの値を同時に要求しています（I17）。',
  'bug.date_form': '日付形式が不明な{{column}}が{{use}}に使われています。',
  'bug.meet': '組み合わせる計算の{{detail}}が互いに異なります。',
  'bug.no_target': '{{measure}}: 読み取る列がない値のため、SQLの型を決められません。',
  'bug.node': '{{node}}：{{detail}}',
  'bug.note': '意味を変更したノード{{node}}に説明の注記がありません。',
  'bug.order': '集計後の順序（D11）で、{{above}}が{{below}}の上に配置されています。',
  'bug.output_type': '出力{{output}}のSQLの型が宣言({{declared}})と異なります: {{lowered}}',
  'bug.partition':
    '{{table}}のパーティションが絞り込まれておらず、全件読み取りも明示されていません。',
  'bug.path': '計画内に{{table}}への結合経路が二つあります: {{chains}}',
  'bug.period_column':
    '期間フィルターが測定値の時間ディメンションではなく、{{column}}に適用されています。',
  'bug.reads': '計画の読み取り内容({{plan}})とSQLの読み取り内容({{sql}})が異なります。',
  'bug.scope': 'sql と checked_sql にルールで許可されていない差分があります：{{detail}}',
  'bug.semi_rules':
    '{{table}}の行を、そのテーブルの{{rules}}件のルールを適用せずに読み取っています(I10)。',
  'bug.snapshot_days':
    '{{measure}}：スナップショットの件数を複数の基準日にまたがって加算しています。',
  'bug.spine_own_time':
    'カレンダー{{axis}}が同じ列のグループ化基準{{group}}と直積結合されています。',
  'bug.unconsumed': '計画で次の spec フィールドが使用されていません：{{fields}}',
  'column.unknown': '{{table}}に列{{column}}はありません。',
  'compare.index': '比較条件のない測定値（{{measure}}）を参照しています。',
  'compare.unlike':
    '{{measure}}は{{kind}}の値のため、{{other}}と比較できません。数値は数値と、日付や文字列は同じ種類の値と比較してください。',
  'compare.value': '比較条件には別の測定値または一つの数値が必要です。',
  'condition.entries_mixed':
    '{{column}}のentriesは、状態が維持される値({{values}})にのみ使えます。それ以外の値は条件を分けて指定してください。',
  'condition.entries_where':
    '{{column}}の entries（その日に新たにその値になった対象）は、質問または測定値の条件で、集計するテーブル自身の列にのみ使用できます。そのテーブルには日付パーティションと検証済みの対象キーが必要です。',
  'condition.reading_unneeded':
    '{{column}}の条件にはreading({{reading}})を使いません。日ごとに変わる値、または維持される状態ではない値です。readingを空にしてください。',
  'condition.sticky_reading':
    '{{column}}の{{values}}は、一度その値になると翌日も続く状態です。条件の reading に entries（その日に新たにその値になり、前日はそうではなかった対象）または holders（その日にその値である対象）を指定してください。質問が離脱・加入などの出来事を尋ねているか、状態・基準日時点・保有などの状態を尋ねているかに応じて選びます。',
  'data.join_unmet':
    '{{start_label}}の行は{{goal_label}}の行につながりません。間の結合({{joins}})を測定したところ、親に一致する行が一つもありませんでした。データが両者を結び付けていないため、別の式で計算しても答えは得られません。',
  'data.join_unmet_scope':
    '質問の既定範囲（既定フィルター）に含まれる{{start_label}}の行は、{{goal_label}}の行につながりません。間の結合（{{joins}}）では、この範囲の行が一件も接続されないことが測定されています。この範囲ではデータ上の接続がないため、計算方法を変えても回答は得られません。',
  'date.form_unknown': '{{column}}の日付形式が不明なため、{{use}}として読み取れません。',
  'defined.funnel':
    '「{{term}}」の定義は、段階ごとの到達（ファネル）の計算にはまだ適用できません。',
  'defined.no_complement':
    '「{{term}}」を除いて数えるには定義の反対が必要ですが、この定義の反対はまだ数えられません。',
  'defined.paths':
    '定義した概念（{{terms}}）を使う質問は定義どおりに数える経路でのみ答えますが、その経路では答えられませんでした: {{reason}}',
  'defined.undecidable':
    '「{{term}}」の定義のうちデータで判定できない部分（{{parts}}）があるため、定義どおりに数えられません。',
  'defined.unknown':
    '「{{term}}」を除いて数えると読みましたが、その名前の定義した概念はありません。定義した概念の名前でもう一度質問してください。',
  'defined.unread':
    '質問が「{{term}}」の中で数えるのか、「{{term}}」を除いて数えるのか読み取れませんでした。どちらかを質問に書いてください。',
  'derive.fields':
    '{{measure}}：派生値では{{fields}}を使用しません。派生元の測定値（of）に指定してください。',
  'derive.no_time':
    '{{measure}}: 累積値、移動平均、直前の値には、日・週・月などの時間基準が必要です。',
  'derive.not_additive':
    '{{measure}}：{{of}}はディメンション間で加算できない値のため、{{what}}を求めません。一意な対象の累計は、まず対象ごとの最初の日を求め（over）、その日で数えます。構成比は、別に数えた全体の値で割ります。',
  'derive.of':
    '{{measure}}: 派生値は集計済みの測定値からのみ作成できます。指定した順番{{ref}}は存在しません。',
  'derive.periods': '{{measure}}：移動平均には1以上の行数（periods）が必要です。',
  'derive.snapshot_days':
    '{{measure}}: {{table_label}}は日次スナップショットのため、同じ対象が日ごとに再び一行として記録されます。複数日の{{of}}を合計すると同じ対象を毎日数えることになるため、{{what}}は求めません。{{hint}}',
  'derive.two': '{{measure}}：{{op}}には二つの測定値（of、other）が必要です。',
  'derive.within': '{{measure}}: 割合を計算するグループ化基準{{within}}は存在しません。',
  'derive.within_whole':
    '{{measure}}：唯一のディメンション内で構成比を計算すると、すべて100%になります。全体に対する構成比なら within を空にしてください。',
  'dimension.bins':
    '{{dimension}}: binsは数値列を境界値で区切る場合に使います。時間単位とは併用できません。',
  'family.columns_differ':
    '{{table}}と{{others}}は列やその解釈が異なるため、一つのテーブルの行として結合して読み取りません。',
  'family.joins_differ':
    '{{table}}と{{others}}では{{parent}}への結合が異なるため、まとめて読み取った行を結合できません。',
  'family.newest_differs':
    '{{table}}と{{others}}は最新日が異なるため、結合した行を読み取る日（最新パーティションまたはスナップショットの日）を一つに決められません。期間を指定して質問してください。',
  'family.not_partitioned':
    '{{table}}のグループは同じ母集団を分割したものと確認できていないため、まとめて読み取りません。',
  'fill.no_time':
    '{{dimension}}：空の期間を埋める fill は、時間単位で分けたディメンションにのみ使用できます。',
  'filter.between': '{{column}}のbetween条件には、[小さい値, 大きい値]の二つを指定してください。',
  'filter.code_set_column': 'コード集合{{code_set}}は{{column}}のコード集合ではありません。',
  'filter.code_set_day':
    'コード集合{{code_set}}に含まれるかどうかは日によって異なりますが、{{table}}の行にはその日付がなく、辞書の最新日も不明です。',
  'filter.code_set_op':
    '{{column}}のコード集合条件には in（集合に含まれる）または not in（含まれない）のみを使用し、値は空にしてください：{{op}}。',
  'filter.code_set_unknown': 'コード集合{{code_set}}は存在しません。',
  'filter.empty_list':
    '条件{{column}} {{op}}に値がありません（空のリスト）。値を一つ以上指定してください。',
  'filter.no_value': '条件{{column}} {{op}}に値がありません。',
  'filter.one_value': '条件{{column}} {{op}}には値を一つだけ指定してください。',
  'filter.value_type': '条件の値{{value}}は{{column}}の型({{type}})に合いません。',
  'filter.value_unchecked':
    '条件{{table}}.{{column}} {{op}} {{values}}：これらが何を表すコードか、ナレッジで確認できていません（コード一覧・用語・質問のいずれにもありません）。{{column}}が指す対象の名前は、{{name_table}}の{{name_column}}にあります。質問が名前で指定している場合は、推測したコードではなく、その名前の列（table {{name_table}}、column {{name_column}}）を名前で絞り込んでください。',
  'funnel.fields': 'ファネルには{{fields}}を併用できません。',
  'funnel.filter_table': 'ファネルの条件は、ステップのテーブルの列にのみ適用できます：{{table}}。',
  'funnel.step_filter':
    '{{step}}: ステップの条件は、そのステップのテーブル({{table}})の列に指定してください。',
  'funnel.step_time':
    '{{step}}：別のテーブルのステップには、そのテーブルの時刻列（time）が必要です。',
  'gap.between': '{{measure}}: 一つの測定値にはgapとbetweenのどちらか一方だけを指定してください。',
  'gap.column':
    '{{measure}}：間隔（gap）を計算する測定値では column を空にしてください。間隔そのものが値になります。',
  'gap.metric':
    '{{measure}}: 指標にはgapを付けられません。一時的な集計としてtableとaggregationを指定してください。',
  'join.day_form':
    '{{join}}：子の日付（{{child}}）と親の日付（{{parent}}）の形式が異なり、同じ日に対応付けられません。',
  'join.day_unmatched':
    '{{table_label}}の状態を、数える行の日付に合わせて読み取れません。同じ日同士で二つのテーブルを結ぶ結合が測定されていないため、期間内の各日の状態ではなく最新日({{newest}})の状態が読み取られます。期間を指定せず、現在の状態について質問してください。',
  'join.unverified_scope':
    '{{join}}：比較条件または照会期間が検証済みの範囲外です。この範囲で接続を再確認する必要があります。',
  'measure.by': '{{measure}}: {{aggregation}}には、値の列(column)と順序の列(by)が必要です。',
  'measure.duplicate':
    '名前だけが異なり、計算が同じ測定値があります。条件は質問全体に適用されるため、対象を分けて比較するには、測定値ではなくディメンション（dimension）で分けてください。',
  'measure.incomplete':
    '{{measure}}: 指標も、テーブルと集計方法も指定されていません。登録済みの指標ならmetricに、集計する列ならそのテーブルをtableに指定してください。{{hint}}',
  'measure.needs_column':
    '{{measure}}：{{aggregation}}には列が必要です。行数を数える場合は count を使用してください。',
  'measure.not_number':
    '{{measure}}: {{aggregation}}は数値にのみ使えますが、{{column_label}}は数値ではありません。',
  'measure.reading_unneeded':
    '{{measure}}では reading（{{reading}}）を使用しません。この指標は継続する状態を数えないため、reading を空にしてください。',
  'measure.sticky_reading':
    '{{measure}}の指標は、一度その値になると維持される状態({{values}})を数えます。測定値のreadingをentries(その日に新しくその状態になり、前日はそうでなかった対象)またはholders(その日にその状態の対象)に指定してください。質問が離脱などの出来事を尋ねているか、状態や保有を尋ねているかで選びます。',
  'measures.none':
    '内側のクエリ（over）の行は回答に直接表示されず、その上で再集計されます。外側の測定値（measures）を指定してください。行の一覧が必要な場合は、内側のクエリを使わずに質問してください。',
  'metric.denominator_missing':
    '指標{{metric}}の分母となる指標{{denominator}}がナレッジにありません。',
  'metric.invalid': '指標{{metric}}は検証されていません：{{problems}}',
  'metric.rule_only':
    "指標{{metric}}はルール({{column}} = '{{value}}'の行をすべての数値から除外)で除かれる行だけを数えるため、そのルールの下では常に0になります。この行を数えるには、ナレッジでルールの適用範囲を変更する必要があります。",
  'metric.unknown': '存在しない指標です：{{metric}}',
  'over.aggregation': '{{measure}}: 内側の結果を再集計する方法(aggregation)を指定してください。',
  'over.measures': '内側のクエリには、派生値を含めず、集計する測定値を指定してください。',
  'over.period':
    '内側のクエリと外側の質問で期間が異なります。期間は内側のクエリ(over.period)に一つだけ指定してください。',
  'path.ambiguous':
    '{{start}}から{{goal}}への接続経路が複数あります：{{chains}}。どの関係を基準に計算するかを選んでください。{{hint}}',
  'path.none': '{{start}}から{{goal}}につながる確認済みの結合がありません。',
  'path.invalid':
    '計算で指定された{{start}}から{{goal}}への関係を現在の知識で確認できません。質問に関係の基準をより具体的に記載して、もう一度お試しください。',
  'period.column_elsewhere':
    '指定された日付{{column_label}}は、集計する行の日付とは異なります。集計期間と、他のデータに対する日付の条件を区別して質問してください。',
  'period.column_not_time':
    '期間を指定する列{{column_label}}は日付列ではありません。日付列({{dates}})から選んでください。',
  'period.column_unused':
    '{{measure}}は{{own}}を基準に期間を計算するため、指定された{{column_label}}は期間の基準には使われません。この日付を追加条件にするのか、集計期間の基準日を変更するのかを質問に記載してください。',
  'period.from_day_named':
    '名前で指定する期間({{relative}})は今日から数えるものではないため、基準日(from_day)を指定できません。',
  'period.from_day_range':
    '相対期間の基準日（from_day）は一日です。{{start}}～{{end}}ではなく、その一日を指定してください。',
  'period.key_condition': '{{said}}',
  'period.no_such_day': '{{month}}月{{day}}日は存在しない日付です。',
  'period.no_such_range': '{{start}}～{{end}}に存在しない日付が含まれています。',
  'period.no_time': '{{measure}}：{{table}}には日付がないため、期間を指定できません。',
  'period.order': '期間の開始({{start}})が終了({{end}})より後です。startとendを修正してください。',
  'period.quote_not_asked':
    '質問にない期間「{{quote}}」と解釈されたため、計算を中止しました。使用する期間を記載して、もう一度質問してください。',
  'period.quote_without_year':
    '「{{quote}}」には年がないため、期間を確定できませんでした。年を記載するか、「今年の3月」のように基準を指定してください。',
  'period.relative_fields':
    '相対期間{{relative}}では{{needs}}を指定し、{{extra}}を空にしてください。',
  'period.relative_unresolved': '相対期間の日付がまだ確定していません。',
  'plan.unplanned': '{{field}}：この形式の計算は、新しいコンパイラーではまだ対応していません。',
  'point.filter_table':
    '{{table}}から選ぶ行の条件は、{{table}}から到達できる列に指定してください: {{other}}。',
  'point.subject':
    '{{table}}で日付を選ぶ対象が一つに決まりません（{{candidates}}）。per に対象のテーブルを指定してください。{{hint}}',
  'point.tie': '{{table}}の行を対象{{subject}}につなぐ結合を一つに決められません。',
  'ratio.counted_apart':
    '{{measure}}: 分子は{{numerator}}、分母は{{denominator}}で数えているため、異なるものを数えています。分子と分母を同じ列、または同じ行を数えるキーで数えてください。',
  'records.population_unverified': '要求されたレコード範囲を維持するクエリを確定できませんでした。',
  'records.source_required': '要求されたレコードの基準となるソースを確定できませんでした。',
  'review.condition_extra':
    '回答を質問と照合したところ、質問にない条件が適用され、異なる数値が計算されていました：{{problem}}',
  'review.condition_missing':
    '回答を質問と照合したところ、質問に含まれる条件が抜けており、異なる数値を計算していました: {{problem}}',
  'review.figure':
    '回答を質問と照合したところ、質問で求められたものとは異なる数値が計算されていました：{{problem}}',
  'review.relationship_unconfirmed':
    '計算で指定された関係を維持した回答かどうか確認できませんでした。',
  'review.unresolved_empty':
    'クエリが質問に合っているか確認できていないため、空の結果をデータがないものと確定できません: {{problem}}',
  'rows_in.dimension_fields':
    '{{dimension}}：別のテーブルの行の有無で分けるディメンションには、時間単位・区間・fill を使用しません。',
  'rows_in.filter_table':
    'rows_inの条件は、そのテーブル({{other}})の列にのみ指定できます。{{table}}の列は使えません。',
  'rows_in.having_column':
    '{{table_label}}の行を対象ごとに{{aggregation}}で集計するには、having に列が必要です。',
  'rows_in.having_days':
    '{{table_label}}は状態を日ごとに記録し直すテーブルのため、複数日の行を対象ごとに{{aggregation}}で集約すると、同じ状態を日数分だけ加算します。そのテーブルのrows_inに一日分のperiodを指定してください。',
  'rows_in.having_number':
    '{{column}}は数値ではないため、対象ごとに{{aggregation}}で集計して数値と比較できません。',
  'rows_in.not_yet': '{{table_label}}のデータは{{newest}}までのため{{hint}}',
  'rows_in.of':
    '{{table_label}}で次の期間や日付範囲を調べるには、date とこの行の日付（of）が必要です。',
  'rows_in.opposite':
    '同じ対象に行がある条件とない条件を同時に指定すると、行が残りません。両者を比較するには、そのテーブルのrows_inで分けるdimensionを使ってください。',
  'rows_in.period_no_data':
    '{{table_label}}のデータ（{{held}}）には{{start}}～{{end}}の行がなく、その期間の対象を確認できません。',
  'rows_in.period_no_time':
    '{{table_label}}では行の日付を一つに決められないため、個別の期間(period)を指定できません。',
  'rows_in.period_unquoted':
    '{{table}}の rows_in 自身の期間（period）では、その日付を指定した質問の文言を、年も含めて quote にそのまま記載してください。',
  'rows_in.period_with':
    '{{table_label}}のrows_inでは、個別の期間(period)をwithin=everと併用できません。また、個別の期間や集計条件(having)は、次の期間(date)や日付範囲と併用できません。',
  'rows_in.range':
    '日付範囲には開始（{{start}}）と終了（{{end}}）が必要で、開始が終了より前でなければなりません。',
  'rows_in.subject':
    '{{table}}の行を数える行につなぐ対象を一つに決められません({{candidates}})。rows_in.subjectに対象テーブルを指定してください。{{hint}}',
  'rows_in.tie': '{{table}}の行を対象{{subject}}につなぐ結合を一つに決められません。',
  'shift.over_unsupported':
    '内側のクエリ(over)の結果に対する測定値では、period_shiftで期間をずらせません。ずらす期間は内側のクエリの測定値に指定してください。',
  'shift.period':
    '移動する期間がありません。直前・1年前への移動（period_shift）は期間（period）と一緒に使用してください。',
  'shift.time_dimension':
    '期間をずらした測定値(period_shift)は、時間単位で分ける基準と併用できません。',
  'spec.contradiction':
    '質問が{{column}}に異なる二つの値を同時に要求しています。一つの条件で指定してください。',
  'spec.over_dimension':
    '{{what}}: 内側のクエリ(over)の結果に対する{{kind}}には、内側の結果の列を指定してください。tableは"over"、columnは"d0"…(内側のdimensionsの順番)または"m0"…(内側のmeasuresの順番)です。現在はtable {{table}}、column {{column}}です。{{hint}}',
  'spec.over_measure':
    '{{what}}：内側のクエリ（over）の上にある{{kind}}は、内側の結果の列で指定してください。table "over"、column "d0"…（内側の dimensions の順）または "m0"…（内側の measures の順）です。現在は table {{table}}、column {{column}}です。{{hint}}',
  'spec.parts_answerable':
    '独立した質問(parts)はanswerableがfalseの場合にのみ指定してください。一度に回答できる場合はpartsを空にしてください。',
  'table.unknown':
    '存在しないテーブルです：{{table}}。カタログ内のテーブル（database.table）のみを使用してください。',
  'time.ambiguous':
    '{{table_label}}には複数の日付があります。期間の基準にする日付を質問に記載してください（{{candidates}}）。',
  'time.not_time':
    '{{column_label}}は日付ではないため、時間単位（time_grain）で分けられません。日付列を選ぶか、time_grain を空にしてください。',
  'time.own_grouped':
    '{{column}}を時間単位({{grain}})と元の値の両方でグループ化しているため、カレンダーがありません。期間をまたぐ値(直前の値・移動平均・累積値)や、全期間を補完する計算には回答できません。',
  'top.no_measure':
    '上位 n 件の選択と行のスキップには測定値の順位を使用しますが、測定値がありません。',
  'top_per_group.index':
    'グループ別の上位条件が、存在しない基準({{dimension}})または測定値({{measure}})を参照しています。',
  'top_share.along':
    '{{measure}}：上位パーセント（top_share）の計算では、構成比や累計など、グループ全体を読む派生値を計算しません。',
  'top_share.bucketed':
    '{{dimension}}: top_shareは、内側の結果の列をそのまま使う外側の基準ごとに順位を付けます。時間単位や区間でまとめる基準は、内側のクエリ(over)に置いてください。',
  'top_share.missing':
    '{{measure}}：ranked_by は top_share（上位何%を選ぶか）と一緒に使用してください。',
  'top_share.no_inner':
    'top_shareは内側のクエリ(over)の行から数えます。まず対象ごとの値を求めるoverが必要です。',
  'top_share.outer_filter':
    '上位パーセント（top_share）を計算する場合は、順位付けの前に条件が適用されるよう、内側のクエリ（over）の filters に条件を指定してください。',
  'top_share.percents':
    '上位割合には、0より大きく100以下の重複しない値を指定してください: {{percents}}',
  'top_share.ranked_by':
    '{{measure}}：ranked_by は順位付けに使用する内側の数値測定値（m0、m1…）です。現在は「{{by}}」です。',
  'top_share.unranked':
    'top_shareを数える測定値がありません。上位の行だけを数える外側の測定値のranked_byに、順位付けに使う内側の測定値(m0…)を指定してください。',
  'window.anchor_self': '{{text}}',
  'window.empty': '{{text}}',
  'window.unreachable':
    '{{table_label}}の行から期間ウィンドウの日付（{{column_label}}）に到達できません。その日付を持つ測定値の window に指定し、全対象数などウィンドウなしで数えられる数値はそのままにしてください。',
} satisfies Record<keyof typeof ko, string>;
