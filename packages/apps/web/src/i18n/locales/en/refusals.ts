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
    '{{measure}}: the time between the two dates could not be set up, so it was not calculated.',
  'between.metric':
    '{{measure}}: a registered metric cannot count the time between two dates, so it was not calculated.',
  'bug.additive': '{{measure}}: A non-additive value is being summed again using {{what}}.',
  'bug.base_table': 'The table {{table}} needed to execute the SQL is not in the knowledge.',
  'bug.combine': 'The calculations being combined have different {{detail}}.',
  'bug.contradiction':
    'The calculation was built to require two different values of {{column}} at once, so it was not run.',
  'bug.date_form': '{{column}}, whose date format is unknown, was used for {{use}}.',
  'bug.meet': 'The calculations being combined have different {{detail}}.',
  'bug.no_target':
    '{{measure}}: The SQL type cannot be determined because this value has no column to read.',
  'bug.node': '{{node}}: {{detail}}',
  'bug.note': 'Node {{node}} changed the meaning but has no explanatory note.',
  'bug.order':
    'The order after aggregation was built wrongly, so it was not run: {{above}} was placed above {{below}}.',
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
    "The condition on {{column}} mixed 'became that value' with 'holds that value', so it was not calculated. Please ask about each state separately.",
  'condition.entries_where':
    'entries for {{column}} (entities newly taking that value on that day) can only be used in question or measure filters, on a column belonging to the table being counted. That table must have a date partition and a verified entity key.',
  'condition.reading_unneeded':
    'The condition on {{column}} was read as a change of state, but that value is not a lasting state, so it was not calculated.',
  'condition.sticky_reading':
    '{{values}} of {{column}} is a state that lasts once reached. It could not be decided whether you mean those who newly reached it that day or those holding it that day. Please say which in the question.',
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
    '{{measure}}: a value derived from another carried settings it cannot have ({{fields}}), so it was not calculated.',
  'derive.no_time':
    '{{measure}}: Cumulative values, moving averages, and previous values require a time dimension such as day, week, or month.',
  'derive.not_additive':
    '{{measure}}: {{of}} cannot be added up across groups, so its {{what}} was not calculated.',
  'derive.of':
    '{{measure}}: Derived values must use aggregated measures; index {{ref}} does not exist.',
  'derive.periods': '{{measure}}: a moving average requires a row count (periods) of at least 1.',
  'derive.snapshot_days':
    '{{measure}}: {{table_label}} is a daily snapshot, so the same entity appears as a row again each day. Summing {{of}} over multiple days would count the same entity each day, so {{what}} is not calculated.{{hint}}',
  'derive.two':
    '{{measure}}: the two values this calculation needs could not be decided, so it was not calculated.',
  'derive.within':
    '{{measure}}: Grouping dimension {{within}}, requested for the share calculation, does not exist.',
  'derive.within_whole':
    '{{measure}}: a share within the only grouping is always 100%, so it was not calculated. If you mean the share of the whole, please ask so.',
  'dimension.bins':
    '{{dimension}}: it cannot be split into number ranges and time units at once, so it was not calculated.',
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
  'filter.empty_list': 'The condition on {{column}} has no value, so it was not calculated.',
  'filter.no_value': 'Condition {{column}} {{op}} has no value.',
  'filter.one_value': 'The condition {{column}} {{op}} takes only one value.',
  'filter.value_type':
    'Condition value {{value}} does not match the type of {{column}} ({{type}}).',
  'filter.value_unchecked':
    'It could not be confirmed what {{values}} codes for in {{table}}.{{column}}, so it was not calculated. The names are in {{name_column}} of {{name_table}}; please ask by the name instead of the code.',
  'funnel.fields': 'Do not use {{fields}} together with a funnel.',
  'funnel.filter_table': 'Funnel conditions can only filter columns on a step table: {{table}}.',
  'funnel.step_filter':
    "{{step}}: Apply step conditions to columns in that step's table ({{table}}).",
  'funnel.step_time': "{{step}}: a step on another table requires that table's time column (time).",
  'gap.between':
    '{{measure}}: a gap and the time between two dates cannot be counted as one value, so it was not calculated.',
  'gap.column': '{{measure}}: the gap to count could not be set up, so it was not calculated.',
  'gap.metric':
    '{{measure}}: a registered metric cannot be counted as a gap, so it was not calculated.',
  'join.day_form':
    '{{join}}: the child date ({{child}}) and parent date ({{parent}}) use different formats and cannot be matched to the same day.',
  'join.day_unmatched':
    "The state in {{table_label}} cannot be read on each counted row's day: no relationship joining the two tables day by day was confirmed, so only the newest day's ({{newest}}) state is read. Please ask as of now, without a period.",
  'join.unverified_scope':
    'The relationship joining the two tables is not verified for this period or condition, so it was not calculated.',
  'measure.by':
    '{{measure}}: the value and the order that {{aggregation}} needs could not be decided, so it was not calculated.',
  'measure.duplicate':
    'The same calculation appeared twice under different names, so it was not calculated. To compare groups, please say in the question what to split them by.',
  'measure.incomplete':
    '{{measure}}: what to count and how could not be decided, so it was not calculated.{{hint}}',
  'measure.needs_column':
    '{{measure}}: the value for {{aggregation}} could not be decided, so it was not calculated.',
  'measure.not_number':
    '{{measure}}: {{aggregation}} can only be used with numbers, but {{column_label}} is not numeric.',
  'measure.reading_unneeded':
    '{{measure}} was read as a change of state, but that metric does not count a lasting state, so it was not calculated.',
  'measure.sticky_reading':
    '{{measure}} counts a state that lasts once reached ({{values}}). It could not be decided whether you mean those who newly reached it that day or those in it that day. Please say which in the question.',
  'measures.none':
    'The final value of a calculation done in steps could not be decided, so it was not calculated.',
  'metric.denominator_missing':
    'Denominator metric {{denominator}} for metric {{metric}} is missing from the knowledge.',
  'metric.invalid': 'The metric {{metric}} has not been verified: {{problems}}',
  'metric.rule_only':
    "Metric {{metric}} only counts rows excluded by a rule (rows where {{column}} = '{{value}}' are excluded from all figures), so it is always 0 under that rule. To count these rows, change the rule's scope in the knowledge.",
  'metric.unknown': 'Unknown metric: {{metric}}',
  'near.distance':
    "A distance of {{distance}} m cannot be measured (more than 0 and less than a quarter of the earth's circumference).",
  'near.filter_table':
    "Conditions of the near rows are on their own table's ({{other}}) columns only: {{table}}.",
  'near.no_coordinates':
    '{{table}} has no coordinate columns (latitude, longitude), so no distance can be measured.',
  'near.table':
    "Nearness is read of the counted table's ({{counted}}) rows only: the relation is defined of the rows of {{table}}.",
  'order.index': 'The ranking or order refers to a measure ({{measure}}) that does not exist.',
  'over.aggregation':
    "{{measure}}: how to combine the step's results again could not be decided, so it was not calculated.",
  'over.measures': 'The inner query must contain measures to aggregate, without derived values.',
  'over.period':
    'In a calculation done in steps, the period was read twice differently, so it was not calculated.',
  'path.ambiguous':
    'There are multiple connection paths from {{start}} to {{goal}}: {{chains}}. Choose which relationship the calculation should use.{{hint}}',
  'path.none': 'There is no verified join from {{start}} to {{goal}}.',
  'path.invalid':
    'The relationship specified for the calculation from {{start}} to {{goal}} is not valid in the current knowledge. Clarify the relationship in your question and try again.',
  'period.column_elsewhere':
    'The requested date {{column_label}} is not the date of the rows being counted. In your question, distinguish the counting period from date conditions on other data.',
  'period.column_not_time':
    '{{column_label}} was chosen as the date for the period but is not a date, so it was not calculated. Please say which date ({{dates}}) to use.',
  'period.column_unused':
    '{{measure}} uses {{own}} to calculate the period, so the requested {{column_label}} is not used as its date. Say whether this date should be an additional condition or replace the date used for the counting period.',
  'period.from_day_named':
    'A reference day was read with a named period ({{relative}}), so it was not calculated.',
  'period.from_day_range':
    'The reference day of the relative period was read as {{start}} to {{end}} instead of one day, so it was not calculated.',
  'period.key_condition': '{{said}}',
  'period.no_such_day': 'The date {{month}}/{{day}} does not exist.',
  'period.no_such_range': 'The range {{start}}–{{end}} contains a date that does not exist.',
  'period.no_time': '{{measure}}: {{table}} has no date column, so a period cannot be applied.',
  'period.order':
    "The period's start ({{start}}) was read later than its end ({{end}}), so it was not calculated.",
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
    'Whose date to pick in {{table}} is not one ({{candidates}}). Please say in the question whom (or what) it is for.{{hint}}',
  'point.tie':
    'A unique join from rows in {{table}} to entity {{subject}} could not be determined.',
  'ratio.counted_apart':
    '{{measure}}: the numerator counts {{numerator}} and the denominator {{denominator}}, different things, so it was not calculated.',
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
    '{{table_label}} records each state again every day, so combining several days per subject with {{aggregation}} would add one state once per day; it was not calculated. Please say which day to look at.',
  'rows_in.having_number':
    '{{column}} is not numeric, so it cannot be aggregated by {{aggregation}} for each entity and compared with a number.',
  'rows_in.not_yet': 'The data in {{table_label}} only extends through {{newest}}{{hint}}',
  'rows_in.of':
    'The date to look at the next period or date range in {{table_label}} could not be decided, so it was not calculated.',
  'rows_in.opposite':
    'Both having and not having records were required of the same subjects, so none remain. To compare the two, please say so in the question.',
  'rows_in.period_no_data':
    'The data for {{table_label}} ({{held}}) has no rows for {{start}}–{{end}}, so the entities in that period cannot be determined.',
  'rows_in.period_no_time':
    '{{table_label}} has no unambiguous date for its rows, so it cannot have its own period.',
  'rows_in.period_unquoted':
    "The period put on {{table}} does not follow from the question's words, so it was not calculated. Please give the period with its year in the question.",
  'rows_in.period_with':
    'The period on {{table_label}} was read together with conditions it cannot be combined with, so it was not calculated.',
  'rows_in.range':
    'A date range requires a start ({{start}}) and an end ({{end}}), with the start before the end.',
  'rows_in.subject':
    'Which subject the records of {{table}} are counted for is not one ({{candidates}}). Please say in the question whom (or what) to count by.{{hint}}',
  'rows_in.tie':
    'A single join from the rows of {{table}} to the entity {{subject}} could not be determined.',
  'shift.over_unsupported':
    'A value calculated in steps cannot be compared with the previous or year-ago period, so it was not calculated.',
  'shift.period':
    'There is no period to compare with the previous or year-ago one, so it was not calculated. Please give the period in the question.',
  'shift.time_dimension':
    'A comparison with the previous or year-ago period is not calculated together with a split by time unit.',
  'spec.contradiction':
    'The question was read as requiring {{column}} to be two different values at once, so it was not calculated.',
  'spec.over_dimension':
    "{{what}}: the {{kind}} of a calculation done in steps could not be attached to the earlier step's result, so it was not calculated.{{hint}}",
  'spec.over_measure':
    "{{what}}: the {{kind}} of a calculation done in steps could not be attached to the earlier step's result, so it was not calculated.{{hint}}",
  'spec.parts_answerable':
    'A question answerable at once was split into several, so it was not calculated.',
  'table.unknown':
    'Table {{table}}, not in the knowledge, was to be read, so it was not calculated.',
  'time.ambiguous':
    '{{table_label}} has several dates. In your question, specify which date to use for the period ({{candidates}}).',
  'time.not_time': '{{column_label}} is not a date, so it cannot be split by time unit.',
  'time.own_grouped':
    '{{column}} is grouped both by a time grain ({{grain}}) and by its raw value, so there is no calendar. Values spanning periods (previous values, moving averages, or cumulative values) and filling all periods cannot be answered.',
  'top.no_measure':
    'Top-n selection and skipping rows are based on measure rankings, but no measure is specified.',
  'top_per_group.index':
    'The top-per-group condition refers to a dimension ({{dimension}}) or measure ({{measure}}) that does not exist.',
  'top_share.along':
    '{{measure}}: shares or running totals are not calculated together with a top percentage.',
  'top_share.bucketed':
    '{{dimension}}: a top percentage cannot be calculated per time unit or range grouping.',
  'top_share.missing':
    '{{measure}}: the top percentage could not be decided, so it was not calculated.',
  'top_share.no_inner':
    'The per-subject values to rank for a top percentage could not be decided, so it was not calculated.',
  'top_share.outer_filter':
    'The conditions could not be applied before the ranking for a top percentage, so it was not calculated.',
  'top_share.percents':
    'Top percentages must be distinct values greater than 0 and no greater than 100: {{percents}}',
  'top_share.ranked_by':
    "{{measure}}: ranked_by must be a numeric inner measure (m0, m1…) used for ranking. It is currently '{{by}}'.",
  'top_share.unranked':
    'The value to rank for a top percentage could not be decided, so it was not calculated.',
  'window.anchor_self': '{{text}}',
  'window.empty': '{{text}}',
  'window.unreachable':
    "The window's date ({{column_label}}) cannot be reached from the records of {{table_label}}, so it was not calculated.",
} satisfies Record<keyof typeof ko, string>;
