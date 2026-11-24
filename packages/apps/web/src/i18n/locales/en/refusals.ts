import type ko from '../ko/refusals';

/** Query refusal codes and parameters (core/query/refusals.py). */
export default {
  'membership.time':
    'Membership history is unavailable, so membership at the time of the event cannot be calculated. Current membership was not substituted.',
  'membership.unverified':
    'The keys and relationships needed for grouping by membership are not sufficiently verified.',
  'membership.unsupported':
    'Grouping by current membership currently supports only verified distinct counts grouped by one classification.',
  'across.sources':
    'Tables from different sources ({{tables}}) cannot be calculated together in one question.',
  'across.unreachable':
    "There is no way to break down or filter {{table_label}}'s figures by {{what}}: there is neither a connecting join nor a column with matching values.",
  'answer.nothing': 'Could not determine what to calculate.',
  'answer.unanswerable': '{{reason}}',
  'between.column':
    '{{measure}}: Leave column empty for a between measure; its value is the time between two dates.',
  'between.metric': '{{measure}}: between applies to a measure, not a metric.',
  'bug.additive': '{{measure}}: A non-additive value is being summed again using {{what}}.',
  'bug.base_table': 'The table {{table}} needed to execute the SQL is not in the knowledge.',
  'bug.combine': 'The calculations being combined have different {{detail}}.',
  'bug.contradiction':
    'The SQL requires {{column}} to have two different values at the same time (I17).',
  'bug.date_form': '{{column}}, whose date format is unknown, was used for {{use}}.',
  'bug.meet': 'The calculations being combined have different {{detail}}.',
  'bug.no_target':
    '{{measure}}: The SQL type cannot be determined because this value has no column to read.',
  'bug.node': '{{node}}: {{detail}}',
  'bug.note': 'Node {{node}} changed the meaning but has no explanatory note.',
  'bug.order': 'In the post-aggregation order (D11), {{above}} was placed above {{below}}.',
  'bug.output_type':
    'Output {{output}} has a SQL type different from its declaration ({{declared}}): {{lowered}}',
  'bug.partition':
    'The partitions of {{table}} were neither filtered nor explicitly marked for a full scan.',
  'bug.path': 'The plan contains two join paths to {{table}}: {{chains}}',
  'bug.period_column':
    "The period filter was applied to {{column}} instead of the measure's time dimension.",
  'bug.reads': "The plan's reads ({{plan}}) differ from the SQL's reads ({{sql}}).",
  'bug.scope': 'sql and checked_sql differ outside the allowed rules: {{detail}}',
  'bug.semi_rules':
    "Rows from {{table}} are being read without that table's {{rules}} rules (I10).",
  'bug.snapshot_days':
    '{{measure}}: snapshot counts are being added across multiple reference dates.',
  'bug.spine_own_time':
    'Calendar {{axis}} was cross-joined with grouping {{group}} on the same column.',
  'bug.unconsumed': 'The plan did not consume these spec fields: {{fields}}',
  'column.unknown': 'Column {{column}} does not exist in {{table}}.',
  'compare.index': 'This refers to a measure ({{measure}}) that has no comparison condition.',
  'compare.unlike':
    '{{measure}} is a {{kind}} value and cannot be compared with {{other}}. Numbers must be compared with numbers, and dates or text with values of the same type.',
  'compare.value': 'A comparison condition requires another measure or a single number.',
  'condition.entries_mixed':
    'Use entries on {{column}} only for persistent-state values ({{values}}). Put other values in separate conditions.',
  'condition.entries_where':
    'entries for {{column}} (entities newly taking that value on that day) can only be used in question or measure filters, on a column belonging to the table being counted. That table must have a date partition and a verified entity key.',
  'condition.reading_unneeded':
    'Do not use reading ({{reading}}) for the condition on {{column}}: the value changes daily or is not a persistent state. Leave reading empty.',
  'condition.sticky_reading':
    "{{values}} in {{column}} is a state that persists into the next day once reached. Set the condition's reading to entries (entities newly taking that value that day, but not the day before) or holders (entities with that value that day). Choose according to whether the question asks about an event (such as leaving or joining) or a state (such as being in a state, as of a date, or holding something).",
  'data.join_unmet':
    'Rows from {{start_label}} do not connect to rows from {{goal_label}}. The joins between them ({{joins}}) were measured and no rows matched a parent. Since the data does not connect the two, a different calculation will not produce an answer.',
  'data.join_unmet_scope':
    "Rows of {{start_label}} within the question's default scope (default filters) do not connect to rows of {{goal_label}}. The joins between them ({{joins}}) were measured to connect no rows in this scope. The data does not connect these two within this scope, so changing the calculation will not produce an answer.",
  'date.form_unknown': 'The date format of {{column}} is unknown, so it cannot be read as {{use}}.',
  'defined.funnel':
    "The definition of '{{term}}' cannot be applied to a funnel (steps reached) yet.",
  'defined.no_complement':
    "Counting everything except '{{term}}' needs the opposite of its definition, which cannot be counted yet.",
  'defined.paths':
    'Questions that use defined concepts ({{terms}}) are answered only by the path that counts them as defined, and that path could not answer: {{reason}}',
  'defined.undecidable':
    "Part of the definition of '{{term}}' ({{parts}}) cannot be decided from the data, so it cannot be counted as defined.",
  'defined.unknown':
    "The question was read as counting everything except '{{term}}', but no defined concept has that name. Ask again with a defined concept's name.",
  'defined.unread':
    "Could not read whether the question counts within '{{term}}' or everything except '{{term}}'. Say which in the question.",
  'derive.fields':
    '{{measure}}: derived values do not use {{fields}}. Put them on the source measure (of).',
  'derive.no_time':
    '{{measure}}: Cumulative values, moving averages, and previous values require a time dimension such as day, week, or month.',
  'derive.not_additive':
    "{{measure}}: {{of}} cannot be added across dimensions, so {{what}} cannot be calculated. For a cumulative count of unique entities, first find each entity's first day (over), then count by that day. For a share, divide by a separately counted total.",
  'derive.of':
    '{{measure}}: Derived values must use aggregated measures; index {{ref}} does not exist.',
  'derive.periods': '{{measure}}: a moving average requires a row count (periods) of at least 1.',
  'derive.snapshot_days':
    '{{measure}}: {{table_label}} is a daily snapshot, so the same entity appears as a row again each day. Summing {{of}} over multiple days would count the same entity each day, so {{what}} is not calculated.{{hint}}',
  'derive.two': '{{measure}}: {{op}} requires two measures (of, other).',
  'derive.within':
    '{{measure}}: Grouping dimension {{within}}, requested for the share calculation, does not exist.',
  'derive.within_whole':
    '{{measure}}: calculating a share within the only dimension makes every value 100%. Leave within empty to calculate a share of the overall total.',
  'dimension.bins':
    '{{dimension}}: Use bins to divide a numeric column by boundary values, without a time grain.',
  'family.columns_differ':
    '{{table}} and {{others}} have different columns or interpretations, so their rows cannot be read together as one table.',
  'family.joins_differ':
    '{{table}} and {{others}} have different joins to {{parent}}, so their combined rows cannot be joined to it.',
  'family.newest_differs':
    'The latest dates of {{table}} and {{others}} differ, so a single day (the latest partition or snapshot date) cannot be chosen for their combined rows. Specify a period in your question.',
  'family.not_partitioned':
    'The group containing {{table}} has not been confirmed as partitions of the same population, so its rows are not combined.',
  'fill.no_time':
    '{{dimension}}: filling empty periods (fill) is only available for dimensions grouped by a time unit.',
  'filter.between':
    'The between condition on {{column}} requires two values: [lower value, upper value].',
  'filter.code_set_column': 'The code set {{code_set}} is not a code set for {{column}}.',
  'filter.code_set_day':
    "Membership in code set {{code_set}} varies by day, but rows in {{table}} have no date and the dictionary's latest date is unknown.",
  'filter.code_set_op':
    'A code set condition on {{column}} only supports in (included in the set) or not in (excluded from the set), with values left empty: {{op}}.',
  'filter.code_set_unknown': 'Code set {{code_set}} does not exist.',
  'filter.empty_list':
    'The condition {{column}} {{op}} has no values (an empty list). Provide at least one value.',
  'filter.no_value': 'Condition {{column}} {{op}} has no value.',
  'filter.one_value': 'The condition {{column}} {{op}} takes only one value.',
  'filter.value_type':
    'Condition value {{value}} does not match the type of {{column}} ({{type}}).',
  'filter.value_unchecked':
    'Condition {{table}}.{{column}} {{op}} {{values}}: the knowledge has not verified what these codes mean (they appear in neither the code list, terms, nor the question). The name of what {{column}} refers to is in {{name_column}} on {{name_table}}. If the question uses a name, filter that name column (table {{name_table}}, column {{name_column}}) by the name instead of using a guessed code.',
  'funnel.fields': 'Do not use {{fields}} together with a funnel.',
  'funnel.filter_table': 'Funnel conditions can only filter columns on a step table: {{table}}.',
  'funnel.step_filter':
    "{{step}}: Apply step conditions to columns in that step's table ({{table}}).",
  'funnel.step_time': "{{step}}: a step on another table requires that table's time column (time).",
  'gap.between': '{{measure}}: Use either gap or between in a measure, not both.',
  'gap.column':
    '{{measure}}: leave column empty for a measure that calculates a gap (gap); the gap itself is the value.',
  'gap.metric':
    '{{measure}}: Do not attach gap to a metric. Specify table and aggregation for an ad hoc aggregation.',
  'join.day_form':
    '{{join}}: the child date ({{child}}) and parent date ({{parent}}) use different formats and cannot be matched to the same day.',
  'join.day_unmatched':
    "The state in {{table_label}} cannot be aligned to the day of the rows being counted. No join matching the two tables on the same day has been measured, so the state on the latest day ({{newest}}) would be read instead of each day's state in the requested period. Please ask about the current state without a period.",
  'join.unverified_scope':
    '{{join}}: the comparison conditions or query period are outside the verified scope. The connection must be verified again for this scope.',
  'measure.by':
    '{{measure}}: {{aggregation}} requires a value column (column) and an ordering column (by).',
  'measure.duplicate':
    'Some measures have different names but identical calculations. Conditions apply to the whole question; to compare separate groups, split by a dimension rather than by measures.',
  'measure.incomplete':
    '{{measure}}: Neither a metric nor a table and aggregation method were specified. For a registered metric, use metric; for a column to aggregate, specify its table in table.{{hint}}',
  'measure.needs_column':
    '{{measure}}: {{aggregation}} requires a column. Use count to count rows.',
  'measure.not_number':
    '{{measure}}: {{aggregation}} can only be used with numbers, but {{column_label}} is not numeric.',
  'measure.reading_unneeded':
    '{{measure}} does not use reading ({{reading}}): this metric does not count persistent states. Leave reading empty.',
  'measure.sticky_reading':
    "{{measure}} counts persistent states ({{values}}). Set the measure's reading to entries (entities newly entering that state that day, but not in it the previous day) or holders (entities in that state that day). Choose based on whether the question asks about an event, such as leaving, or a state, such as being in a state or holding something.",
  'measures.none':
    'Rows from the inner query (over) are not shown directly in the answer; they are aggregated again. Provide outer measures (measures). To list rows, ask without an inner query.',
  'metric.denominator_missing':
    'Denominator metric {{denominator}} for metric {{metric}} is missing from the knowledge.',
  'metric.invalid': 'The metric {{metric}} has not been verified: {{problems}}',
  'metric.rule_only':
    "Metric {{metric}} only counts rows excluded by a rule (rows where {{column}} = '{{value}}' are excluded from all figures), so it is always 0 under that rule. To count these rows, change the rule's scope in the knowledge.",
  'metric.unknown': 'Unknown metric: {{metric}}',
  'over.aggregation':
    '{{measure}}: Specify an aggregation method (aggregation) for aggregating the inner results again.',
  'over.measures': 'The inner query must contain measures to aggregate, without derived values.',
  'over.period':
    'The inner query and the outer question have different periods. Specify the period only in the inner query (over.period).',
  'path.ambiguous':
    'There are multiple connection paths from {{start}} to {{goal}}: {{chains}}. Choose which relationship the calculation should use.{{hint}}',
  'path.none': 'There is no verified join from {{start}} to {{goal}}.',
  'path.invalid':
    'The relationship specified for the calculation from {{start}} to {{goal}} is not valid in the current knowledge. Clarify the relationship in your question and try again.',
  'period.column_elsewhere':
    'The requested date {{column_label}} is not the date of the rows being counted. In your question, distinguish the counting period from date conditions on other data.',
  'period.column_not_time':
    'Column {{column_label}}, used for the period, is not a date column. Choose one of the date columns ({{dates}}).',
  'period.column_unused':
    '{{measure}} uses {{own}} to calculate the period, so the requested {{column_label}} is not used as its date. Say whether this date should be an additional condition or replace the date used for the counting period.',
  'period.from_day_named':
    'A named period ({{relative}}) is not counted from today, so it must not specify a reference day (from_day).',
  'period.from_day_range':
    'The reference date for a relative period (from_day) must be a single day, not {{start}}–{{end}}. Specify that day.',
  'period.key_condition': '{{said}}',
  'period.no_such_day': 'The date {{month}}/{{day}} does not exist.',
  'period.no_such_range': 'The range {{start}}–{{end}} contains a date that does not exist.',
  'period.no_time': '{{measure}}: {{table}} has no date column, so a period cannot be applied.',
  'period.order': 'The period starts ({{start}}) after it ends ({{end}}). Correct start and end.',
  'period.quote_not_asked':
    "The calculation stopped because it interpreted a period, '{{quote}}', that is not in your question. Ask again with the period you want to use.",
  'period.quote_without_year':
    "'{{quote}}' has no year, so the period could not be determined. Include the year or a reference such as 'March this year'.",
  'period.relative_fields':
    'For the relative period {{relative}}, specify {{needs}} and leave {{extra}} empty.',
  'period.relative_unresolved': 'The dates for the relative period have not been resolved yet.',
  'plan.unplanned': '{{field}}: the new compiler does not yet support this form of calculation.',
  'point.filter_table':
    'Conditions for selecting rows from {{table}} must use columns reachable from {{table}}: {{other}}.',
  'point.subject':
    'The entity for which to select a date in {{table}} is ambiguous ({{candidates}}). Specify the entity table in per.{{hint}}',
  'point.tie':
    'A unique join from rows in {{table}} to entity {{subject}} could not be determined.',
  'ratio.counted_apart':
    '{{measure}}: The numerator counts {{numerator}} while the denominator counts {{denominator}}, so they count different things. Count the same column in both, or use keys that count the same rows.',
  'records.population_unverified':
    'A query that preserves the requested record scope could not be confirmed.',
  'records.source_required': 'Could not determine the source of the requested records.',
  'review.condition_extra':
    'Comparing the answer with the question revealed a condition that was not requested, causing a different figure to be calculated: {{problem}}',
  'review.condition_missing':
    'Checking the answer against the question found a missing condition, so a different figure was calculated: {{problem}}',
  'review.figure':
    'Comparing the answer with the question revealed that a different figure was calculated from the one requested: {{problem}}',
  'review.relationship_unconfirmed':
    'Could not confirm that the answer preserves the relationship specified for the calculation.',
  'review.unresolved_empty':
    'Could not verify that the query answers the question, so an empty result cannot be confirmed as an absence of data: {{problem}}',
  'rows_in.dimension_fields':
    '{{dimension}}: dimensions based on the presence of rows in another table do not use time units, bins, or fill.',
  'rows_in.filter_table':
    'rows_in conditions must use columns from its own table ({{other}}), not {{table}}.',
  'rows_in.having_column':
    'To aggregate rows of {{table_label}} by {{aggregation}} for each entity, having requires a column.',
  'rows_in.having_days':
    "{{table_label}} records each day's state again. Aggregating multiple days per entity with {{aggregation}} would add the same state once per day. Specify a one-day period in that table's rows_in.",
  'rows_in.having_number':
    '{{column}} is not numeric, so it cannot be aggregated by {{aggregation}} for each entity and compared with a number.',
  'rows_in.not_yet': 'The data in {{table_label}} only extends through {{newest}}{{hint}}',
  'rows_in.of':
    "To examine the following period or date range in {{table_label}}, both date and the current row's date (of) are required.",
  'rows_in.opposite':
    "Requiring both the presence and absence of rows for the same entity leaves no rows. To compare the two, use a dimension that groups by that table's rows_in.",
  'rows_in.period_no_data':
    'The data for {{table_label}} ({{held}}) has no rows for {{start}}–{{end}}, so the entities in that period cannot be determined.',
  'rows_in.period_no_time':
    '{{table_label}} has no unambiguous date for its rows, so it cannot have its own period.',
  'rows_in.period_unquoted':
    "For {{table}}'s own rows_in period, copy the question's exact date wording, including the year, into quote.",
  'rows_in.period_with':
    'For rows_in on {{table_label}}, its own period cannot be combined with within=ever. Its own period or aggregation condition (having) cannot be combined with a following period (date) or a date range.',
  'rows_in.range':
    'A date range requires a start ({{start}}) and an end ({{end}}), with the start before the end.',
  'rows_in.subject':
    'The entity linking rows in {{table}} to the rows being counted is ambiguous ({{candidates}}). Specify the entity table in rows_in.subject.{{hint}}',
  'rows_in.tie':
    'A single join from the rows of {{table}} to the entity {{subject}} could not be determined.',
  'shift.over_unsupported':
    'Measures over an inner query (over) cannot use period_shift. Specify the shifted period on a measure inside the inner query.',
  'shift.period':
    'There is no period to shift. A previous-period or previous-year shift (period_shift) must be used with a period (period).',
  'shift.time_dimension':
    'A measure with a shifted period (period_shift) cannot be combined with a dimension grouped by a time grain.',
  'spec.contradiction':
    'The question requires {{column}} to have two different values at the same time. Specify a single condition.',
  'spec.over_dimension':
    '{{what}}: A {{kind}} over an inner query (over) must use a column from the inner result: table "over", column "d0"… (the order of the inner dimensions) or "m0"… (the order of the inner measures). It currently uses table {{table}}, column {{column}}.{{hint}}',
  'spec.over_measure':
    '{{what}}: {{kind}} above an inner query (over) must use columns from its results: table "over", column "d0"… (the order of the inner dimensions) or "m0"… (the order of the inner measures). The current reference is table {{table}}, column {{column}}.{{hint}}',
  'spec.parts_answerable':
    'Specify independent questions (parts) only when answerable is false. If the question can be answered in one calculation, leave parts empty.',
  'table.unknown':
    'Unknown table: {{table}}. Only tables in the catalog (database.table) can be used.',
  'time.ambiguous':
    '{{table_label}} has several dates. In your question, specify which date to use for the period ({{candidates}}).',
  'time.not_time':
    '{{column_label}} is not a date, so it cannot be grouped by a time unit (time_grain). Select a date column or leave time_grain empty.',
  'time.own_grouped':
    '{{column}} is grouped both by a time grain ({{grain}}) and by its raw value, so there is no calendar. Values spanning periods (previous values, moving averages, or cumulative values) and filling all periods cannot be answered.',
  'top.no_measure':
    'Top-n selection and skipping rows are based on measure rankings, but no measure is specified.',
  'top_per_group.index':
    'The top-per-group condition refers to a dimension ({{dimension}}) or measure ({{measure}}) that does not exist.',
  'top_share.along':
    '{{measure}}: top_share does not calculate derived values that require the whole group, such as shares or cumulative totals.',
  'top_share.bucketed':
    '{{dimension}}: Rank top_share within each outer dimension that uses an inner-result column unchanged. Put dimensions grouped by time grain or bins in the inner query (over).',
  'top_share.missing':
    '{{measure}}: ranked_by must be used with top_share (the top percentage to select).',
  'top_share.no_inner':
    'top_share counts rows from an inner query (over). An over query must first calculate a value for each entity.',
  'top_share.outer_filter':
    "When calculating top_share, put conditions in the inner query's (over) filters so they apply before ranking.",
  'top_share.percents':
    'Top percentages must be distinct values greater than 0 and no greater than 100: {{percents}}',
  'top_share.ranked_by':
    "{{measure}}: ranked_by must be a numeric inner measure (m0, m1…) used for ranking. It is currently '{{by}}'.",
  'top_share.unranked':
    'There is no measure for top_share. In ranked_by of the outer measure that counts only top rows, specify the inner measure (m0…) used for ranking.',
  'window.anchor_self': '{{text}}',
  'window.empty': '{{text}}',
  'window.unreachable':
    "The rows of {{table_label}} cannot reach the window's date ({{column_label}}). Put the window on the measure that has that date, and leave figures that can be counted without a window, such as the total entity count, unchanged.",
} satisfies Record<keyof typeof ko, string>;
