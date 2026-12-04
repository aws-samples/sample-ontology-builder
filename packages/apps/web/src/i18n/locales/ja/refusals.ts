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
  'between.column': '{{measure}}: 二つの日付の間の時間を数える形にできず、計算しませんでした。',
  'between.metric':
    '{{measure}}: 登録済みの指標では二つの日付の間の時間を数えられないため、計算しませんでした。',
  'bug.additive': '{{measure}}: 加算できない値を{{what}}で再び合計しようとしています。',
  'bug.base_table': 'SQL の実行に必要なテーブル{{table}}がナレッジにありません。',
  'bug.combine': '結合する計算の{{detail}}が一致しません。',
  'bug.contradiction':
    '計算が{{column}}に二つの異なる値を同時に求める形になったため、実行しませんでした。',
  'bug.date_form': '日付形式が不明な{{column}}が{{use}}に使われています。',
  'bug.meet': '組み合わせる計算の{{detail}}が互いに異なります。',
  'bug.no_target': '{{measure}}: 読み取る列がない値のため、SQLの型を決められません。',
  'bug.node': '{{node}}：{{detail}}',
  'bug.note': '意味を変更したノード{{node}}に説明の注記がありません。',
  'bug.order':
    '集計後の並び順が誤って作られたため実行しませんでした: {{above}}が{{below}}の上に置かれました。',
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
    '{{column}}の条件に「新たにその値になった対象」と「その値である対象」の読みが混ざったため、計算しませんでした。状態ごとに分けて質問してください。',
  'condition.entries_where':
    '{{column}}の entries（その日に新たにその値になった対象）は、質問または測定値の条件で、集計するテーブル自身の列にのみ使用できます。そのテーブルには日付パーティションと検証済みの対象キーが必要です。',
  'condition.reading_unneeded':
    '{{column}}の条件を状態の変化として読もうとしましたが、その値は続く状態ではないため計算しませんでした。',
  'condition.sticky_reading':
    '{{column}}の{{values}}は一度その値になると続く状態です。その日に新たにその値になった対象か、その日その値である対象かを決められませんでした。どちらかを質問に書いてください。',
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
    '{{measure}}: ほかの値から求める値に合わない設定（{{fields}}）が入ったため、計算しませんでした。',
  'derive.no_time':
    '{{measure}}: 累積値、移動平均、直前の値には、日・週・月などの時間基準が必要です。',
  'derive.not_additive':
    '{{measure}}: {{of}}は基準ごとに足し合わせられない値のため、{{what}}を求めませんでした。',
  'derive.of':
    '{{measure}}: 派生値は集計済みの測定値からのみ作成できます。指定した順番{{ref}}は存在しません。',
  'derive.periods': '{{measure}}：移動平均には1以上の行数（periods）が必要です。',
  'derive.snapshot_days':
    '{{measure}}: {{table_label}}は日次スナップショットのため、同じ対象が日ごとに再び一行として記録されます。複数日の{{of}}を合計すると同じ対象を毎日数えることになるため、{{what}}は求めません。{{hint}}',
  'derive.two': '{{measure}}: この計算に必要な二つの値を決められず、計算しませんでした。',
  'derive.within': '{{measure}}: 割合を計算するグループ化基準{{within}}は存在しません。',
  'derive.within_whole':
    '{{measure}}: 唯一の基準の中で比率を数えるとすべて100%になるため、計算しませんでした。全体に対する比率なら、そのように質問してください。',
  'dimension.bins':
    '{{dimension}}: 数値の区間と時間単位で同時に分けられないため、計算しませんでした。',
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
  'filter.empty_list': '条件{{column}}に値がないため、計算しませんでした。',
  'filter.no_value': '条件{{column}} {{op}}に値がありません。',
  'filter.one_value': '条件{{column}} {{op}}には値を一つだけ指定してください。',
  'filter.value_type': '条件の値{{value}}は{{column}}の型({{type}})に合いません。',
  'filter.value_unchecked':
    '条件{{table}}.{{column}}の値{{values}}が何のコードか知識で確認できず、計算しませんでした。名前は{{name_table}}の{{name_column}}にあるので、コードではなく名前で質問してください。',
  'funnel.fields': 'ファネルには{{fields}}を併用できません。',
  'funnel.filter_table': 'ファネルの条件は、ステップのテーブルの列にのみ適用できます：{{table}}。',
  'funnel.step_filter':
    '{{step}}: ステップの条件は、そのステップのテーブル({{table}})の列に指定してください。',
  'funnel.step_time':
    '{{step}}：別のテーブルのステップには、そのテーブルの時刻列（time）が必要です。',
  'gap.between':
    '{{measure}}: 間隔と二つの日付の間の時間を一つの値として同時に数えられないため、計算しませんでした。',
  'gap.column': '{{measure}}: 間隔を数える形にできず、計算しませんでした。',
  'gap.metric': '{{measure}}: 登録済みの指標には間隔を付けて数えられないため、計算しませんでした。',
  'join.day_form':
    '{{join}}：子の日付（{{child}}）と親の日付（{{parent}}）の形式が異なり、同じ日に対応付けられません。',
  'join.day_unmatched':
    '{{table_label}}の状態は数える行の日付に合わせて読めません。二つの表を同じ日同士でつなぐ関係が確認されておらず、期間内の各日の状態ではなく最新日（{{newest}}）の状態だけが読まれます。期間なしで現在基準で質問してください。',
  'join.unverified_scope':
    '二つの表をつなぐ関係がこの期間や条件では検証されていないため、計算しませんでした。',
  'measure.by':
    '{{measure}}: {{aggregation}}に必要な値と順序の基準を決められず、計算しませんでした。',
  'measure.duplicate':
    '名前だけ違い計算が同じ値が二回入ったため、計算しませんでした。対象を分けて比べるなら、何で分けるかを質問に書いてください。',
  'measure.incomplete': '{{measure}}: 何をどう数えるかを決められず、計算しませんでした。{{hint}}',
  'measure.needs_column': '{{measure}}: {{aggregation}}に使う値を決められず、計算しませんでした。',
  'measure.not_number':
    '{{measure}}: {{aggregation}}は数値にのみ使えますが、{{column_label}}は数値ではありません。',
  'measure.reading_unneeded':
    '{{measure}}を状態の変化として読もうとしましたが、その指標は続く状態を数えないため計算しませんでした。',
  'measure.sticky_reading':
    '{{measure}}は一度その値になると続く状態（{{values}}）を数えます。その日に新たにその状態になった対象か、その日その状態である対象かを決められませんでした。どちらかを質問に書いてください。',
  'measures.none': '段階に分けて計算する質問の最終的な値を決められず、計算しませんでした。',
  'metric.denominator_missing':
    '指標{{metric}}の分母となる指標{{denominator}}がナレッジにありません。',
  'metric.invalid': '指標{{metric}}は検証されていません：{{problems}}',
  'metric.rule_only':
    "指標{{metric}}はルール({{column}} = '{{value}}'の行をすべての数値から除外)で除かれる行だけを数えるため、そのルールの下では常に0になります。この行を数えるには、ナレッジでルールの適用範囲を変更する必要があります。",
  'metric.unknown': '存在しない指標です：{{metric}}',
  'near.distance':
    '距離{{distance}}mは測れる距離（0より大きく地球の周の4分の1未満）ではありません。',
  'near.filter_table': '近い行の条件はそのテーブル（{{other}}）の列にだけかけます：{{table}}。',
  'near.no_coordinates': '{{table}}には座標の列（緯度・経度）がないため距離を測れません。',
  'near.table':
    '近いかどうかは数えるテーブル（{{counted}}）の行でだけ見ます：{{table}}の行で定義した関係です。',
  'order.index': '順位または並び順を決める測定値({{measure}})がありません。',
  'over.aggregation':
    '{{measure}}: 段階ごとの結果を再び集める方法を決められず、計算しませんでした。',
  'over.measures': '内側のクエリには、派生値を含めず、集計する測定値を指定してください。',
  'over.period': '段階に分けて計算する質問で期間が二回異なって読まれたため、計算しませんでした。',
  'path.ambiguous':
    '{{start}}から{{goal}}への接続経路が複数あります：{{chains}}。どの関係を基準に計算するかを選んでください。{{hint}}',
  'path.none': '{{start}}から{{goal}}につながる確認済みの結合がありません。',
  'path.invalid':
    '計算で指定された{{start}}から{{goal}}への関係を現在の知識で確認できません。質問に関係の基準をより具体的に記載して、もう一度お試しください。',
  'period.column_elsewhere':
    '指定された日付{{column_label}}は、集計する行の日付とは異なります。集計期間と、他のデータに対する日付の条件を区別して質問してください。',
  'period.column_not_time':
    '期間をかける日付として{{column_label}}を選びましたが日付ではないため、計算しませんでした。日付（{{dates}}）のどれで見るかを質問に書いてください。',
  'period.column_unused':
    '{{measure}}は{{own}}を基準に期間を計算するため、指定された{{column_label}}は期間の基準には使われません。この日付を追加条件にするのか、集計期間の基準日を変更するのかを質問に記載してください。',
  'period.from_day_named':
    '名前で呼んだ期間（{{relative}}）に基準日が一緒に読まれたため、計算しませんでした。',
  'period.from_day_range':
    '相対期間の基準日が一日ではなく{{start}}〜{{end}}と読まれたため、計算しませんでした。',
  'period.key_condition': '{{said}}',
  'period.no_such_day': '{{month}}月{{day}}日は存在しない日付です。',
  'period.no_such_range': '{{start}}～{{end}}に存在しない日付が含まれています。',
  'period.no_time': '{{measure}}：{{table}}には日付がないため、期間を指定できません。',
  'period.order':
    '期間の開始（{{start}}）が終了（{{end}}）より遅く読まれたため、計算しませんでした。',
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
    '{{table}}で日付を選ぶ対象が一つに決まりません（{{candidates}}）。誰（何）を基準に見るかを質問に書いてください。{{hint}}',
  'point.tie': '{{table}}の行を対象{{subject}}につなぐ結合を一つに決められません。',
  'ratio.counted_apart':
    '{{measure}}: 分子は{{numerator}}、分母は{{denominator}}で数えると異なるものを数えることになるため、計算しませんでした。',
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
    '{{table_label}}は毎日状態を書き直す表のため、複数日を対象ごとに{{aggregation}}でまとめると同じ状態を日数分足すことになり、計算しませんでした。どの一日を基準に見るかを質問に書いてください。',
  'rows_in.having_number':
    '{{column}}は数値ではないため、対象ごとに{{aggregation}}で集計して数値と比較できません。',
  'rows_in.not_yet': '{{table_label}}のデータは{{newest}}までのため{{hint}}',
  'rows_in.of': '{{table_label}}で次の期間や日付範囲を見る日付を決められず、計算しませんでした。',
  'rows_in.opposite':
    '同じ対象に記録があることとないことを同時に求めたため、残る対象がありません。二つを比べるなら、比べると質問に書いてください。',
  'rows_in.period_no_data':
    '{{table_label}}のデータ（{{held}}）には{{start}}～{{end}}の行がなく、その期間の対象を確認できません。',
  'rows_in.period_no_time':
    '{{table_label}}では行の日付を一つに決められないため、個別の期間(period)を指定できません。',
  'rows_in.period_unquoted':
    '{{table}}にかけた期間が質問の言葉とつながらないため、計算しませんでした。期間を年まで質問に書いてください。',
  'rows_in.period_with':
    '{{table_label}}にかけた期間とほかの条件が一緒に使えない組み合わせで読まれたため、計算しませんでした。',
  'rows_in.range':
    '日付範囲には開始（{{start}}）と終了（{{end}}）が必要で、開始が終了より前でなければなりません。',
  'rows_in.subject':
    '{{table}}の記録をどの対象とつないで数えるかが一つに決まりません（{{candidates}}）。誰（何）を基準に数えるかを質問に書いてください。{{hint}}',
  'rows_in.tie': '{{table}}の行を対象{{subject}}につなぐ結合を一つに決められません。',
  'shift.over_unsupported':
    '段階に分けて計算する値は直前・1年前の期間と比べて数えられないため、計算しませんでした。',
  'shift.period':
    '直前・1年前の期間と比べる基準の期間がないため、計算しませんでした。期間を質問に書いてください。',
  'shift.time_dimension':
    '直前・1年前の期間との比較は、時間単位で分けた結果と一緒には計算しません。',
  'spec.contradiction':
    '{{column}}が二つの異なる値であることを同時に求める質問として読まれたため、計算しませんでした。',
  'spec.over_dimension':
    '{{what}}: 段階に分けて計算する質問の{{kind}}を前の段階の結果につなげられず、計算しませんでした。{{hint}}',
  'spec.over_measure':
    '{{what}}: 段階に分けて計算する質問の{{kind}}を前の段階の結果につなげられず、計算しませんでした。{{hint}}',
  'spec.parts_answerable': '一度に答えられる質問を複数に分けようとしたため、計算しませんでした。',
  'table.unknown': '知識にないテーブル{{table}}を読もうとしたため、計算しませんでした。',
  'time.ambiguous':
    '{{table_label}}には複数の日付があります。期間の基準にする日付を質問に記載してください（{{candidates}}）。',
  'time.not_time': '{{column_label}}は日付ではないため、時間単位で分けられません。',
  'time.own_grouped':
    '{{column}}を時間単位({{grain}})と元の値の両方でグループ化しているため、カレンダーがありません。期間をまたぐ値(直前の値・移動平均・累積値)や、全期間を補完する計算には回答できません。',
  'top.no_measure':
    '上位 n 件の選択と行のスキップには測定値の順位を使用しますが、測定値がありません。',
  'top_per_group.index':
    'グループ別の上位条件が、存在しない基準({{dimension}})または測定値({{measure}})を参照しています。',
  'top_share.along': '{{measure}}: 上位パーセントを数えるときは、比率・累計を一緒に計算しません。',
  'top_share.bucketed':
    '{{dimension}}: 上位パーセントは時間単位や区間でまとめた基準ごとには計算できません。',
  'top_share.missing': '{{measure}}: 上位何%かを決められず、計算しませんでした。',
  'top_share.no_inner': '上位パーセントを数える対象ごとの値を決められず、計算しませんでした。',
  'top_share.outer_filter':
    '上位パーセントを数えるとき、条件を順位より先にかけられず計算しませんでした。',
  'top_share.percents':
    '上位割合には、0より大きく100以下の重複しない値を指定してください: {{percents}}',
  'top_share.ranked_by':
    '{{measure}}：ranked_by は順位付けに使用する内側の数値測定値（m0、m1…）です。現在は「{{by}}」です。',
  'top_share.unranked': '上位パーセントを付ける値を決められず、計算しませんでした。',
  'window.anchor_self': '{{text}}',
  'window.empty': '{{text}}',
  'window.unreachable':
    '{{table_label}}の記録から期間ウィンドウの日付（{{column_label}}）に届かないため、計算しませんでした。',
} satisfies Record<keyof typeof ko, string>;
