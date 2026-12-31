import type { Messages } from '../../messages';
import type ko from '../ko/notes';

export default {
  text: '{{text}}',
  unit: {
    year: 'full years',
    month: 'full months',
    day: 'days',
    hour: 'hours',
    minute: 'minutes',
    second: 'seconds',
  },
  moment: {
    first_of: 'the first of {{moments}} that has a value',
    latest_of: 'the latest of {{moments}}',
    earliest_of: 'the earliest of {{moments}}',
  },
  round: {
    down: 'rounded down to a',
    up: 'rounded up to a',
    nearest: 'rounded to the nearest',
  },
  all: 'overall',
  whose: { same: 'of the same {{subject}} ', each: 'per {{subject}}' },
  point: {
    column: '{{column}}',
    latest: 'the latest {{column}} of {{table}} ({{whose}})',
    earliest: 'the earliest {{column}} of {{table}} ({{whose}})',
    none: 'No row of {{table}} is {{conditions}}, so no reference date ({{column}}) was found. Check the values of the conditions in the catalog and answer again.',
    none_any:
      'No row of {{table}} has a {{column}}, so no reference date was found. Answer again with another reference date.',
  },
  days: {
    range: '{{start}} to {{end}}',
    from: '{{start}} or later',
    to: '{{end}} or earlier',
  },
  span: {
    before: 'within {{low}} days before {{anchor}}',
    before_range: '{{low}} to {{high}} days before {{anchor}}',
    within: 'within {{high}} days from {{anchor}}',
    range: 'from {{low}} up to {{high}} days after {{anchor}}',
  },
  window: {
    phrase: '{{column}} {{span}}',
    rows: 'Counted only rows where {{window}}.',
    rows_partial:
      'Counted only rows where {{window}}. Subjects whose window has not fully passed count only what has.',
  },
  between: '{{unit}} from {{start}} to {{end}}',
  later: {
    day: ' {{n}} days later',
    week: ' {{n}} weeks later',
    month: ' {{n}} months later',
    span: ' from {{start}} up to {{end}} days after {{anchor}}',
  },
  thing: {
    comes_to: '{{figure}} {{op}} {{value}} in {{other}} of the same {{subject}}{{when}}',
    naming: '{{figure}} {{op}} {{value}} in {{other}} whose {{column}} names this row',
    naming_of:
      '{{figure}} {{op}} {{value}} in {{other}} whose {{column}} names the row this one belongs to',
    same_day: ' on the same day',
    same_week: ' in the same week',
    same_month: ' in the same month',
    later_day: ' {{n}} days later',
    later_week: ' {{n}} weeks later',
    later_month: ' {{n}} months later',
    unknown:
      'For rows without a {{column}}, if any, what they have in {{other}} is unknown: they were counted neither as meeting a condition on it nor as not meeting it.',
  },
  one_row: {
    once: '{{measure}}: rows with the same {{each}} were counted once.',
    once_per_group:
      '{{measure}}: rows with the same {{each}} were counted once in each group. The same one can be in several groups, so the group values can add up to more than the total.',
    graded:
      'Each {{each}} was counted once. The row where {{condition}} decides its group, and one with no such row was counted with the rest.',
    unordered:
      'One row of {{table}} was counted for each {{each}}. Nothing says which one, so the row with the smallest {{key}} was taken, and what comes from {{columns}} can depend on that choice.',
  },
  having: {
    sum: 'the sum of {{column}}',
    count: 'the number of rows',
    count_distinct: 'the distinct {{column}}',
    avg: 'the average {{column}}',
    min: 'the lowest {{column}}',
    max: 'the highest {{column}}',
    median: 'the median {{column}}',
    p90: 'the 90th percentile of {{column}}',
    p95: 'the 95th percentile of {{column}}',
    p99: 'the 99th percentile of {{column}}',
    var_pop: 'the variance of {{column}} (divided by the count)',
    var_samp: 'the variance of {{column}} (divided by the count less one)',
    stddev_pop: 'the standard deviation of {{column}} (divided by the count)',
    stddev_samp: 'the standard deviation of {{column}} (divided by the count less one)',
    of_rows: '{{figure}} where {{condition}}',
    made: '{{left}} {{op}} {{right}}',
  },
  periods: { day: '{{n}} days', week: '{{n}} weeks', month: '{{n}} months', year: '{{n}} years' },
  same_rows: {
    on: 'in the analysis of {{day}}',
    undated: 'in the analyzed data',
    counted: 'each of the {{n}} linked rows of {{table}}',
    uncounted: 'each linked row',
  },
  during: {
    each: 'Counted only rows whose {{column}} falls within a {{whose}}{{periods}} period ({{start}}–{{end}}). A row in overlapping periods counts once for each.',
    once: 'Counted only rows whose {{column}} falls within a {{whose}}{{periods}} period ({{start}}–{{end}}). A row in several periods counts once.',
  },
  groups: {
    labels:
      '{{dimension}}: rows grouped by the label of the first condition each meets: {{branches}}.',
    date_part: '{{dimension}}: rows grouped by {{column}}.',
    elsewhere: '{{label}}: split into subjects with rows in {{other}} and those without.',
    named:
      '{{label}}: split into the rows another row of {{table}} names in {{column}} and the others.',
    named_of:
      '{{label}}: split by whether another row names, in {{column}}, the row of {{table}} each belongs to.',
    other_identifier:
      '{{label}}: rows told apart by {{other}} have no name of this identifier, left empty.',
    lookback_only:
      '{{names}}: no rows in the question’s period, so left out. Start the period at {{start}} to see them.',
    lookback_only_more:
      '{{names}} and others, {{n}} groups in all: no rows in the question’s period, so left out. Start the period at {{start}} to see them.',
  },
  ratio: {
    numerator: '{{measure}} (numerator)',
    denominator: '{{measure}} (denominator)',
    expression_all_rows:
      '{{measure}} sums the available values and divides by the number of all input records for this measure.',
    defined_rows:
      '{{measure}}: the denominator counts only rows with a value in {{columns}} (a row without one cannot be compared, so it is in neither side).',
  },
  metric: {
    caveat: '{{metric}}: {{text}}',
    read_as: '{{metric}}: counted as {{sense}}. There are metrics counting {{others}} too.',
    sense_missing: '{{metric}}: no metric counts it as {{sense}} (only {{have}}).',
  },
  sense: {
    current_rows: '{{measure}}: a table not split by date, so its current rows were counted.',
    no_time: '{{measure}} has no time to read a period by.',
    own_date: '{{measure}}: counted the rows whose {{column}} falls in the period.',
    dated_by: '{{measure}}: computed from the rows whose {{column}} is {{days}}.',
    undated: '{{measure}}: computed with no condition on a date.',
    event_period:
      '{{measure}}: a value of a table of events is counted as what happened over the period only; no metric counts it as {{sense}}.',
    state_newest:
      '{{measure}}: the table a condition or breakdown reads as the day’s state ({{table}}) does not meet each row on its own day, so only its newest day’s state is read; it cannot be counted as of that day.',
    snapshot_state:
      '{{measure}}: a value of a table that holds each day’s state is counted as a day’s state only; no metric counts it as {{sense}}.',
  },
  presence: {
    has: '{{measure}}: counted only subjects with rows in {{other}}{{later}}.',
    lacks: '{{measure}}: counted only subjects without rows in {{other}}{{later}}.',
    named: '{{measure}}: counted only the rows another row of {{table}} names in {{column}}.',
    unnamed: '{{measure}}: left out the rows another row of {{table}} names in {{column}}.',
    named_of:
      '{{measure}}: counted only what belongs to a row of {{table}} that another row names in {{column}}.',
    unnamed_of:
      '{{measure}}: left out what belongs to a row of {{table}} that another row names in {{column}}.',
  },
  measure: {
    when_missing: '{{measure}}: left empty, as unknown, where any row it counts has no value.',
    labels:
      "{{measure}}: each group's label is that of the first condition its figures meet: {{branches}}.",
    filter_tree: '{{measure}}: counted only rows where {{condition}}.',
    history_period:
      '{{metric}}: the current state keeps only the last activity and cannot count a past period, so {{other}}, the activity history of the same subjects, was read.',
    last_activity_past:
      '{{metric}}: counted by the last activity of the current state (as of {{as_of}}). Subjects active in the period and again since are left out, so the count may be low (no activity history covers the period).',
    covering_period:
      '{{metric}}: its data does not cover the whole period (from {{first}}), so {{other}}, counting the same subjects by their last activity, was read.',
    namesake_period:
      '{{metric}}: the question asks over a period, so the figure counted over a period was read (one of the same name counts each day’s state).',
    partition_range:
      'Each figure’s condition set the partitions read: a group only outside them is not shown.',
    period_on: '{{measure}}: the period is counted by {{column}}.',
    bucket_on: '{{measure}}: {{dimension}} is read by {{column}}, its own date.',
    window: '{{measure}}: counted only rows where {{window}}.',
    gap: '{{measure}}: {{unit}} since the previous row of the same {{per}}, for each row (a subject’s first row left out).',
    gap_no_subject:
      '{{measure}}: rows without a {{per}} belong to no subject, so no gap was counted for them.',
    between: '{{measure}}: {{between}}, for each row.',
    expression: '{{measure}}: {{formula}}, computed for each row and then aggregated.',
    formula: '{{measure}}: {{formula}}, computed from the aggregated figures.',
    overall: '{{measure}}: counted over all of the question’s rows, not each group’s.',
    overall_within: '{{measure}}: counted over all the rows of each {{within}}, not each group’s.',
  },
  expression: {
    case: '{{measure}}: {{case}} is, on each row, the value of the first condition the row meets: {{branches}}.',
    mapped:
      '{{measure}}: {{column}} read as numbers ({{numbers}}). Any other value, and rows without one, count as {{otherwise}}.',
    mapped_unlisted:
      '{{measure}}: {{column}} read as numbers ({{numbers}}). Rows of any other value, or none, have no mapped number.',
    divided: '{{measure}}: rows that would divide by 0 have no value.',
    undefined: '{{measure}}: rows where {{function}} is not defined have no value.',
    elapsed: '{{measure}}: {{elapsed}} is the {{between}}.',
    rounded: '{{measure}}: {{rounded}} is {{of}}, {{way}} multiple of {{unit}} on each row.',
  },
  condition: {
    no_label: 'no label otherwise',
    by_day: '{{time}} includes a time of day, so only its date was compared with {{day}}.',
    no_value: 'no value otherwise',
    otherwise: '{{value}} otherwise',
    next: '{{first}}, {{rest}}',
    then: '{{value}} if {{condition}}',
    not: 'not {{condition}}',
    or: '{{left}} or {{right}}',
    and: '{{left}} and {{right}}',
    group: '({{condition}})',
    age_reference:
      'The age or tenure condition on {{column}} is held on the last day of the period ({{day}}).',
    entries:
      '{{value}} in {{column}} is a state that lasts once entered, so this counts those who entered {{value}} that day (not {{value}} the day before). To see everyone holding {{value}} that day, ask for the state.',
    holders:
      '{{value}} in {{column}} is a state that lasts once entered, so this counts everyone holding {{value}} that day. To see only those who entered it that day, ask for the event.',
  },
  rows: {
    excluded: 'Rows where {{column}} = {{value}} are left out of every figure.',
    inherited: 'Rows of subjects {{table}} marks {{rule}} are left out of every figure.',
    inherited_day: '{{table}} was read as it stood on {{day}}.',
    inherited_row_day: '{{table}} was read as it stood on each row’s own day.',
    hidden_rule: 'Rows a rule excludes by data you may not see are left out as well.',
  },
  document: {
    route:
      "{{reference}}: read as the rule of the document '{{document}}' says (source-based, not approved).",
    route_conflict:
      '{{reference}}: the documents {{documents}} give rules that read it through different relations, so neither was followed. Please check which document is right.',
    route_partial:
      '{{reference}}: the rule given in {{documents}} is for only some of the rows, or for rows that could not be determined, so it was not followed.',
    whole_list:
      "{{breakdown}}: those with no matching rows are listed too, as the rule of the document '{{document}}' says (source-based, not approved).",
    rows_once:
      "{{table}}: rows with the same {{each}} were counted once, as the rule of the document '{{document}}' says (source-based, not approved).",
    copies_out:
      "{{table}}: rows that repeat another were not counted, as the rule of the document '{{document}}' says (source-based, not approved).",
    rows_every:
      "{{table}}: the question asks about the repeated rows themselves, so every row was counted. The rule of the document '{{document}}' counts them once.",
    unit_given:
      "{{columns}}: kept in {{kept}} and shown in {{given}} ({{by}}), as the rule of the document '{{document}}' says (source-based, not approved).",
    unit_compared:
      "{{said}} was read in {{given}} and compared as {{number}} {{kept}}, the unit the data is kept in, as the document '{{document}}' says (source-based, not approved).",
    unit_kept:
      "{{figures}}: shown in {{kept}}, the unit it is kept in. The document '{{document}}' gives such amounts in {{given}}.",
    rows_left_out:
      "{{table}}: rows where {{condition}} were not counted, as the rule of the document '{{document}}' says (source-based, not approved).",
    rows_left_in:
      "{{table}}: the question asks about the rows where {{condition}} themselves, so every row was counted. The rule of the document '{{document}}' leaves them out of every figure.",
  },
  join: {
    selected: '{{reference}}: calculated using the {{relationship}} relationship.',
    same_rows:
      'Several relationships lead to {{table}}, but {{when}} {{seen}} reached the same {{table}} whichever was followed, so it was read through {{relationship}}. Rows added since then were not checked.',
    newest_day:
      'Conditions and breakdowns on {{table}} were read as it stood on its newest day ({{day}}).',
    parent_repeats:
      '{{table}} has {{keys}} keys held by two rows each: a row naming one of them may be counted twice.',
  },
  defined: {
    empty:
      "Nothing defined as '{{term}}' ({{parts}}) has {{condition}}: counted as defined, an empty result.",
    excluded: "'{{term}}' was counted out: everything defined as it ({{parts}}) was left out.",
    data_ends:
      "The data of {{other}} goes up to {{newest}}: the days of the definition of '{{term}}' after it were counted as having no rows.",
    conditions: "'{{term}}' was counted as defined: only where {{conditions}}.",
    rows: "'{{term}}' was counted as defined: only subjects with rows of {{other}} in {{start}}–{{end}}.",
    no_rows:
      "'{{term}}' was counted as defined: only subjects with no rows of {{other}} in {{start}}–{{end}}.",
    rows_ever: "'{{term}}' was counted as defined: only subjects with rows of {{other}}.",
    no_rows_ever: "'{{term}}' was counted as defined: only subjects with no rows of {{other}}.",
    unlisted:
      "'{{term}}' in the question was not counted as defined: it was not read as the defined concept.",
    undated:
      "The '{{other}}, {{days}} days' part of the definition of '{{term}}' was not applied: no column tells the days of its rows.",
    unplaced:
      "The conditions of the definition of '{{term}}' that are not in the data ({{parts}}) were not applied.",
    near: "'{{term}}' was counted as defined: only places with {{target}} {{within}}.",
    near_none: "'{{term}}' was counted as defined: only places with no {{target}} {{within}}.",
    near_answered:
      "The '{{part}}' of the definition of '{{term}}' was counted as answered: {{metres}} m.",
  },
  rows_in: {
    range_partial:
      'The data of {{other}} goes up to {{newest}}: a subject whose {{end}} days after {{anchor}} run past it may be undercounted.',
    partial:
      'The next period in {{other}} runs to {{end}} but the data ends on {{newest}}: fewer may show as returning.',
    within: "Rows of {{other}} are read within the question's period ({{start}}–{{end}}) only.",
    ever: 'Rows of {{other}} are read whatever their period.',
    named: 'Counted only the rows of {{table}} that another row names in {{column}}.',
    unnamed: 'Left out the rows of {{table}} that another row names in {{column}}.',
    named_of:
      'Counted only what belongs to a row of {{table}} that another row names in {{column}}.',
    unnamed_of: 'Left out what belongs to a row of {{table}} that another row names in {{column}}.',
    naming_ever: 'The rows of {{other}} that name one are read whatever their period.',
    own_days:
      "Rows of {{other}} are read by the days asked of {{dates}}, not by the question's period.",
    latest:
      'Rows of {{other}}: no period was given, so only the newest data ({{latest}}) was read.',
    undated: '{{other}} has no date, so every row of it was read, whatever the period.',
    conditions: 'Of {{other}}, only the rows where {{conditions}} were read.',
    own_period:
      "Of {{other}}, only the rows of {{start}}–{{end}} were read, apart from the question's period.",
    period_partial:
      '{{other}} holds data up to {{newest}}, so the days of {{start}}–{{end}} after it were not read.',
    having:
      'Only the subjects whose rows of {{other}} come to {{figure}} {{op}} {{value}} were counted.',
    no_subject:
      'Rows without a {{column}}, if any, belong to no subject, so whether they have rows in {{other}} is unknown: they were left out.',
  },
  membership: {
    current: 'Classified using memberships at the time of this query.',
    overlap:
      'An item can belong to several groups, so the sum of group distinct counts can differ from the overall distinct count.',
    unclassified:
      'There are {{count}} unclassified items in the current view. Unclassified items are included in a separate group.',
    subset_totals:
      'Across the chosen groups there are {{distinct}} distinct items. The group counts add up to {{summed}}, because an item in several chosen groups is counted once in each.',
    has: 'Counted only {{subject}} with rows in {{other}}{{later}}.',
    lacks: 'Counted only {{subject}} without rows in {{other}}{{later}}.',
  },
  near: {
    at_most: 'within {{metres}} m in a straight line',
    less_than: 'less than {{metres}} m away in a straight line',
    has: 'Counted only rows with {{other}} {{within}}.',
    lacks: 'Counted only rows with no {{other}} {{within}}.',
    no_place:
      'Rows of {{rows}} whose coordinates ({{lat}}, {{lng}}) are empty or out of the latitude and longitude ranges were left out: whether they are near is not known.',
  },
  period: {
    data_year: '{{asked}}, said without a year, was read as {{year}}, the year the data holds.',
    month_last_week:
      'The last week of month {{month}} was read as the Monday–Sunday week holding its last day ({{start}}~{{end}}).',
    week_before: 'The week before is the Monday–Sunday week before it ({{start}}~{{end}}).',
    recent_default: 'No length was given with "recent", so it was read as the last {{days}} days.',
    range: 'Counted over {{start}}–{{end}}.',
    relative: 'Counted over {{asked}} ({{start}}–{{end}}).',
    covered_until: 'The data goes up to {{newest}}: these are the values of {{start}}–{{newest}}.',
    unstated:
      'The period could not be read as days the question states. Ask again with the year (July 2026) or as last month, the last 7 days.',
    unheld:
      'Not answered as a structured query: it could not be confirmed that only the rows of the period asked ({{words}}) would be counted. Ask again with the date to count by.',
    read_back:
      '{{measures}}: {{start}}–{{end}}, before the period asked, was read to compute it. Only the period asked is shown.',
    snapshot_last: '{{table}} is a daily snapshot: counts are read on the last day of {{each}}.',
    snapshot_last_asked:
      '{{table}} is a daily snapshot: of the days in {{each}} that meet the conditions, counts are read on the last one.',
    each_bucket: 'each period',
    the_period: 'the period',
    on: 'The period is counted by {{column}}.',
    snapshot:
      "Sums over a snapshot table add each day's values; for a balance, ask for the last day.",
    no_data: 'There is no data for {{start}}–{{end}}. The newest data is from {{newest}}.',
    counted_to_data:
      "Counted for {{asked}} ({{start}}~{{end}}), back from the data's newest {{column}}, {{newest}}.",
    data_clock:
      "Counted back from the data's newest day ({{newest}}), {{asked}} ({{start}}~{{end}}) is {{figure}}.",
    no_data_before: 'There is no data for {{start}}–{{end}}. The data begins on {{earliest}}.',
    whole: 'No period was given, so every period there is was read.',
    latest: 'No period was given: this is the newest data ({{latest}}).',
    late_rows: '{{table}}: the last {{n}} days may still gain rows that arrive late.',
    partition_lag:
      '{{table}}: partitions read wider by how far its dates were measured from their partitions ({{before}} days before the period, {{after}} after), measured on the newest partitions.',
    spine_from_rows:
      '{{tables}}: when its data begins is not measured yet, so every period of the question (of its rows, without one) is counted; once measured, only the periods its data covers are.',
    lag_unmeasured:
      '{{table}}: every partition was read, as how far its dates lie from their partitions was not measured; a new analysis measures it and reads only those needed.',
    partition_other:
      "{{tables}}: partitions read over the period's dates only; rows loaded late may be missing.",
    newest_unmeasured:
      '{{table}} is too large to measure its newest day again (about {{size}} GB to scan): how far its data goes is as of analysis.',
    newest_unsized:
      'The size of {{table}} is unknown, so its newest day was not measured again: how far its data goes is as of analysis.',
  },
  fallthrough: {
    other_path:
      'The structured query could not express this calculation, so another path computed it.',
  },
  across: {
    dates:
      'The figures of {{table}} were each counted by their own date and met on the time breakdown.',
    axis: '{{a}} and {{b}} were taken as the same breakdown ({{n}} values in common).',
    met: 'The figures of {{tables}} were aggregated apart and met on {{breakdown}}. Where one side has no rows for an item, its counts and sums are 0 there and other values are left empty.',
    met_along:
      'The figures of {{tables}} were aggregated apart and met on {{breakdown}}. Where one side has no rows in a period, its counts and sums are 0 there and other values are left empty.',
    figures_unmet:
      '{{figures}} could not be computed: the rows of {{start}} were measured not to link to the rows of {{goal}} for this question. The other figures were each aggregated apart and answered.',
  },
  roster: {
    every:
      'Every {{breakdown}} in {{table}} was computed, including those with no matching rows. For those, counts and sums are 0, and values that cannot be computed, such as an average or a ratio, are left empty.',
    every_blank:
      'Every {{breakdown}} in {{table}} was computed, including those with no matching rows. The figures of those are left empty, not written as 0.',
    never_named:
      "'{{called}}' was read as those in {{table}} whose {{column}} is {{kinds}}. The other {{n}} ({{left}}) are not listed: none is found as {{reference}} in {{counted}} on any day.",
    or_empty: '{{kinds}} or empty',
    unlisted:
      'Those in {{table}} whose {{column}} is {{left}} are not listed where they have no matching rows.',
  },
  empty: {
    snapshot:
      '{{table}} is a daily snapshot: a period with no snapshot, if any, is left empty rather than 0, and so is what reads it (the previous value, a moving average).',
    snapshot_days:
      '{{table}} is a daily snapshot: of the {{all}} from {{start}} to {{end}}, {{taken}} have a snapshot. A period with no snapshot is left empty rather than 0, and so is what reads it (the previous value, a moving average).',
    snapshot_asked_days:
      '{{table}} is a daily snapshot: of the {{all}} from {{start}} to {{end}}, {{taken}} have a snapshot of a day that meets the conditions. A period with none is left empty rather than 0, and so is what reads it (the previous value, a moving average).',
    snapshot_asked_average:
      '{{measure}}: {{table}} is a daily snapshot, and of the {{all}} from {{start}} to {{end}} only {{taken}} have a snapshot of a day that meets the conditions, so no {{window}} moving average can be computed. Ask for the values by date or for a shorter window.',
    snapshot_average:
      '{{measure}}: {{table}} is a daily snapshot, and of the {{all}} from {{start}} to {{end}} only {{taken}} have a snapshot, so no {{window}} moving average can be computed. Ask for the values by date or for a shorter window.',
    after_newest:
      'The data of {{table}} goes up to {{newest}}: periods after it are left empty rather than 0.',
    before_earliest:
      'The data of {{table}} starts on {{earliest}}: periods before it are left empty rather than 0.',
  },
  shift: {
    previous: 'The period before is {{start}}–{{end}}.',
    year_ago: 'A year before is {{start}}–{{end}}.',
    opening: 'What the period opens with is the value of the day before it, {{start}}.',
    previous_opening: 'What the period before opens with is the value of {{start}}.',
    year_ago_opening: 'What the period a year before opens with is the value of {{start}}.',
  },
  top: {
    per_group: 'Kept the top {{n}} by {{measure}} within each {{dimension}}.',
    ties_key:
      'Each row of {{table}} was picked on its own; rows tied on {{measure}} are taken by {{key}}, highest first.',
    ties_key_low:
      'Each row of {{table}} was picked on its own; rows tied on {{measure}} are taken by {{key}}, lowest first.',
    ties_columns:
      '{{table}} has no key telling its rows apart: rows alike in {{columns}} were read as one, and rows tied on {{measure}} are taken by {{columns}}, highest first.',
    ties_columns_low:
      '{{table}} has no key telling its rows apart: rows alike in {{columns}} were read as one, and rows tied on {{measure}} are taken by {{columns}}, lowest first.',
  },
  rank: {
    all: 'all rows',
    each: 'the rows of the same {{dimension}}',
    highest: 'from the highest',
    lowest: 'from the lowest',
    rank: '{{measure}}: the place of {{of}} among {{among}}, counted {{order}}. Equal values share a place and the next place skips as many (1, 1, 3). Rows with no {{of}} have no place and were not counted.',
    dense_rank:
      '{{measure}}: the place of {{of}} among {{among}}, counted {{order}}. Equal values share a place and the next place skips none (1, 1, 2). Rows with no {{of}} have no place and were not counted.',
    percent_rank:
      '{{measure}}: the percent rank of {{of}} among {{among}}, counted {{order}}: its place minus 1, divided by the number of rows with a value minus 1 (0% to 100%, 0% when there is one row). Equal values share a place.',
    cume_dist:
      '{{measure}}: the share of {{among}}, counted by {{of}} {{order}}, that come up to its value, equal values included (0% to 100%). Rows with no {{of}} were not counted.',
    ntile:
      '{{measure}}: which of {{buckets}} buckets (from 1) the row falls in when {{among}} are split by {{of}} {{order}}. When the rows do not divide evenly, the first buckets hold one row more, and rows tied on {{of}} are split in the order of {{ties}}. Rows with no {{of}} were not counted.',
  },
  compare: {
    kept: 'Kept only the groups where {{measure}} {{op}} {{other}}.',
    unknown: '{{n}} groups have no value of {{measures}} and were not compared.',
    none_kept: 'No group meets the condition. Groups with no value were not compared.',
  },
  over: {
    twice: 'First {{measures}} for each {{by}}, then those values aggregated again.',
    population: 'Subjects: only the {{by}} with {{measures}}.',
    population_any: 'Subjects: only the {{by}} with any of {{measures}}.',
    inner_top:
      'Only the first {{n}} {{by}} by {{measure}}, highest first, were counted; ties are broken by {{by}}.',
    inner_bottom:
      'Only the first {{n}} {{by}} by {{measure}}, lowest first, were counted; ties are broken by {{by}}.',
    table_ignored:
      '{{what}}: the table written, {{table}}, is not read; the inner query’s rows are counted.',
    top_share:
      '{{measures}}: of the inner rows {{within}} whose {{by}} is above 0, ranked highest first, only the top {{percents}}% are counted. The cut-off is the row count * percent / 100 rounded up; ties are broken by {{order}}.',
  },
  funnel: {
    steps:
      'In {{tables}}, each subject’s first time at each step was taken; a step counts only when reached after the one before it.',
    same_day:
      '{{step}}: written as a day only, so a row on the day of the step before counts as after it.',
  },
  group: {
    named: '{{name}} from {{table}} is shown beside {{column}}.',
    no_value: "Rows with no {{column}} are grouped as '{{shown}}'.",
  },
  value: {
    document_names:
      "The names of the {{column}} values are as the document '{{document}}' writes them (source-based, not approved); the catalog's names are in parentheses.",
    document_labels:
      "The names of the {{column}} values are the document '{{document}}' definition (source-based, not approved).",
  },
  table: {
    picked_by_value:
      "Read {{table}}: the {{column}} value '{{value}}' is in this table only, not in {{others}}.",
    alike:
      'Other tables share its name or its structure: {{others}}. This answer is from {{table}}.',
    each: 'These are the values of {{tables}} each, not summed, as picked earlier.',
    chosen_before:
      'This answer is from {{table}}, the scope picked earlier in this conversation. Name another in the question to ask of it.',
    default_scope:
      "The question did not say which of {{others}} it meant, so this answer is from {{table}}, set as the default (term '{{term}}').",
    combined:
      'The rows of {{n}} tables that split one population ({{tables}}) were counted together. Name one in the question to read it alone.',
    combined_days: 'The tables read together end on different days: {{days}}.',
    partition_part:
      '{{table}} is one of the tables that split one population, so this answer counts only part of it. The answer needs its rows counted with those of {{others}}. Name one in the question to read it alone.',
  },
  clarify: {
    options_agree:
      "Read as any of {{options}}, '{{term}}' gives this question the same answer, so it was answered without asking.",
  },
  service: {
    each_unchecked:
      'The question named no service, so the values of {{services}} are shown side by side, not summed. IDs each service holds: {{held}}. {{unchecked}} has no column to look the ID up in: not checked, and not in the answer.',
    each_ids:
      'The question named no service, so the values of {{services}} are shown side by side, not summed. IDs each service holds: {{held}}. IDs no service holds: {{unheld}}.',
    registry:
      'The question named no service, so this was counted from the registry of every service ({{table}}).',
    only: 'The question named no service, but only {{service}} holds this data, so this answer is from {{service}}. {{others}} have no such data.',
    each: 'The question named no service, so the values of {{services}} are shown side by side, not summed.',
    elsewhere_empty:
      '{{service}}’s {{table}} had no matching rows. {{others}} hold {{concept}} too: name one of them in the question to see it.',
    by_term:
      "'{{term}}' is {{service}}'s word, so this was counted from {{service}}. To see {{others}}, name that service in the question.",
    assumed:
      'The question named no service, yet this was counted from {{service}}. {{others}} hold {{concept}} apart too.',
  },
  scope: {
    default_filter:
      "The question did not name a {{column}}, so only the rows of '{{term}}' ({{values}}), set as the default filter, were counted. Name another value, or ask for all, to count those.",
    default_filter_unapplied:
      "The default filter '{{term}}' ({{column}}: {{values}}) could not be applied to this answer, so rows of other values may be counted.",
    default_filter_unreached:
      "The default filter '{{term}}' ({{column}}: {{values}}) could not be applied to every figure of this question, so it was not answered without it.",
    default_filter_uncovered:
      "The default filter '{{term}}' ({{values}}) is not set on {{tables}}, so that table's rows were counted without it. Add its column to '{{term}}' to apply it there too.",
    default_filter_picked_all:
      "As picked for '{{asked_as}}', the default filter '{{term}}' ({{values}}) was not applied: every row was counted.",
    default_filter_chosen_all:
      "As picked, the default filter '{{term}}' ({{values}}) was not applied: every row you may read was counted, your data access and row rules as they are.",
    lookup_in_copy:
      "The table read within the default filter holds no row of '{{value}}': answered from {{table}}, a table of the same columns, with the same conditions.",
    lookup_found_in_copy:
      "No row of '{{value}}' in this table within the default filter; {{tables}}, of the same columns, holds it.",
    default_filter_lifted:
      "The question was read as asking for another {{column}}, all of them, or a breakdown by it, so the default filter '{{term}}' ({{values}}) was not applied.",
    default_withheld:
      'Only the rows that meet a default condition set for this project were counted. You do not have access to that condition, so the SQL and the explanation do not show it.',
    default_withheld_unreached:
      'A default condition set for this project could not be applied to every figure of this question, so it was not answered without it. The reason involves something you do not have access to, so it is not shown in full.',
    default_withheld_unapplied:
      'The default condition set for this project was not applied to this answer, so rows that do not meet it may be counted. You do not have access to that condition, so it is not shown.',
    previous_left_out:
      'Computed without these conditions of the previous question: {{conditions}}.',
  },
  word: {
    read_as: "'{{word}}' is not defined in the knowledge, so it was read as: {{meaning}}",
    read_by:
      "'{{word}}' was read by what the documents, the data or this conversation say: {{meaning}}",
  },
  told: {
    number_unheld:
      "The definition of '{{term}}' states {{number}}, which the SQL does not hold: {{words}}",
    value_unheld:
      "The definition of '{{term}}' gives '{{value}}' in quote marks, which the SQL does not write as given: {{words}}",
    column_unread: "The definition of '{{term}}' names {{column}}, which the SQL does not read.",
    part_unheld:
      "'{{words}}' of the definition of '{{term}}' was said to be applied, but the SQL holds no {{missing}}.",
    mapping_unsourced:
      "Of the numbers {{column}}'s values were read as ({{mapping}}), {{numbers}} is given by neither the question, your answers, a document nor a definition.",
    assumed:
      "This analysis's assumption: {{assumption}} ('{{term}}'). Used in this conversation only, not saved to the knowledge.",
    declined: "'{{words}}' of the definition of '{{term}}' was not applied: {{why}}",
    misbound:
      "The definition of '{{term}}' uses {{number}} for {{told}}, but this answer used it for {{written}}.",
  },
  held: {
    applied: "'{{term}}' was calculated by the definition given in this conversation: {{words}}",
    changed: "The definition of '{{term}}' changed, so it was calculated again by the new one.",
    applied_over:
      "The first reading used '{{term}}' unlike its definition, so it was calculated by the definition given.",
    otherwise:
      "The figure in this answer is calculated by another formula than the definition of '{{term}}'.",
    restated:
      "'{{said}}' was read as part of the definition of '{{term}}', so the rows it counts were not narrowed further.",
    narrowed:
      "Every figure of the definition of '{{measure}}' was counted on these rows only: {{conditions}}.",
    same_rows:
      "'{{measure}}' is 1 (100%): every row that meets the condition is counted in the numerator too.",
  },
  sent_back: {
    untold_value:
      "The first query kept rows by a value that neither the question, your answers nor any definition says ({{column}} = '{{value}}'), so it was written again.",
    mapping_unsourced:
      'The first query read the values of {{column}} as numbers no one gave ({{mapping}}), so it was written again.',
    restricting_dropped:
      "The first query did not narrow the rows by the question's '{{word}}', so it was written again.",
    restricting_guessed:
      "The first query set a cut-off for '{{word}}' ({{condition}}) that nothing given says, so it was written again.",
    unkept:
      'The first query editing the previous answer dropped its {{part}}, so it was written again.',
    unplaced:
      'The first query editing the previous answer applied the condition {{condition}} only after the rows of {{table}} were ranked or limited, so it was written again.',
    condition_dropped:
      "The first reading did not hold the question's '{{words}}' as a condition, so it was read again.",
    missing_found:
      'The first reading said {{names}} were missing, which the catalog or this conversation holds, so it was read again.',
    formula_uncomputed:
      'The first reading did not compute {{words}} as the document defines it, so it was read again.',
    period_undated:
      'The first reading did not put the period of {{measures}} on a date of the rows it counts, so it was read again.',
  },
  figure: {
    document_definition_used:
      "'{{word}}' was counted by the definition in the document '{{document}}' (source-based, not approved): {{definition}}",
    document_rules_unfound:
      "It could not be confirmed that this answer follows these rules the document states for '{{word}}': {{rules}}",
    document_example_apart:
      "The document's rule and its worked example compute '{{word}}' differently: with the example's numbers the rule gives {{by_rule}}, and the example says {{written}}. Which one is right is not decided yet.",
    document_left_open:
      "The document leaves something open about '{{word}}', and this figure may change once it is settled: {{asks}}",
    definition_value_unseen:
      "The definition of '{{word}}' looks at rows whose {{column}} is {{values}}. The analysed data has no such row, so nothing meets this condition.",
    values_unnumbered:
      '{{column}}: no number is set for {{values}}, so {{rows}} of the {{of}} rows read are left out of what is computed with it.',
    rows_left_out:
      '{{rows}} of the {{of}} rows read have no figure here because one of the values added or subtracted is empty, and totals and averages leave them out. Empty there: {{items}}.',
    definition_before_day:
      "The document applies its definition of '{{word}}' to rows whose '{{name}}' is {{day}} or later. {{rows}} of the {{of}} rows this answer reads are earlier, and it does not say how to count them.",
    repeated_once:
      "'{{word}}': a {{subject}} that appears more than once in a {{group}} was counted once. {{by}}",
    repeated_each:
      "'{{word}}': a {{subject}} that appears more than once in a {{group}} was counted each time. {{by}}",
    repeated_by_owner: 'Its owner decided this.',
    repeated_by_document: 'Its document says so.',
    document_definition:
      "The document '{{document}}' defines '{{word}}' too: {{definition}} Whether it is the same as the data's metric is not compared yet, so the metric's definition was used.",
    other_definition:
      '{{metric}} ({{table}}) has another definition of the same figure: {{other}} ({{other_table}}). Their values differed on the days measured, and which one this project means is not decided yet.',
    project_definition:
      "This project's definition is {{project}} ({{project_table}}). This answer counted the other one, {{metric}} ({{table}}).",
  },
  filter: {
    tree_null:
      "A row with no value meets no condition on that value, so it is in each 'not' condition.",
    tree: 'Counted only rows where {{condition}}.',
    case: '{{case}} is, on each row, the value of the first condition the row meets: {{branches}}.',
    elapsed: '{{elapsed}} is the {{between}}.',
    rounded: '{{rounded}} is {{of}}, {{way}} multiple of {{unit}} on each row.',
    matched_values:
      "{{column}}: counted the {{n}} values holding '{{pattern}}' as a word: {{values}}.",
    shared_name:
      "{{table}} has {{n}} rows whose {{column}} is '{{value}}' ({{keys}}); all were counted together.",
    value_unheld:
      "No row meets this condition: no value of {{table}}'s {{column}} matches '{{value}}'.",
    value_unheld_near:
      "No row meets this condition: no value of {{table}}'s {{column}} matches '{{value}}'. Closest values: {{values}}.",
    matched_picked: "'{{pattern}}' was counted as the values picked: {{values}}.",
    stored_values:
      "{{column}}: '{{value}}' is stored as {{n}} values that differ only in their trailing spaces, so all of them were counted: {{values}}.",
    value_unnamed:
      '{{table}}.{{column}}: the knowledge does not tie the value {{values}} to a name. Filtering by the name could lose the rows its list of names lacks, so the code was counted as given.',
    null_kept:
      '{{column}} {{op}} {{value}}: rows without a {{column}}, if any, are not that value, so they were kept. To leave them out, ask for rows with a {{column}} only.',
  },
  relative: {
    today: 'today',
    yesterday: 'yesterday',
    this_week: 'this week',
    last_week: 'last week',
    this_month: 'this month',
    last_month: 'last month',
    this_year: 'this year',
    last_year: 'last year',
    last_n_days: 'the last {{n}} days',
    last_n_months: 'the last {{n}} months',
    named_month: 'month {{month}}',
    named_day: '{{month}}/{{day}}',
    named_range: '{{month}}/{{day}}–{{to_month}}/{{to_day}}',
    month_last_week: 'the last week of month {{month}}',
    data_month: '{{asked}} relative to the latest data ({{day}})',
    from_day: '{{asked}} from {{day}}',
  },
  scan: {
    all_partitions:
      'The period of {{table}} is counted by {{column}}, so its partitions ({{key}}) were all read, not pruned.',
    no_newest: 'The newest partition of {{table}} is unknown, so every partition was read.',
    lag: '{{table}}: {{column}} was measured {{low}} to {{high}} days from its partition ({{key}}) over the recent partitions ({{first}}–{{last}}, {{rows}} rows), so partitions {{start}}–{{end}} were read. Rows arriving later than that may be missed; the lag is measured again at every analysis.',
    lag_unmeasured:
      '{{table}}: how far {{column}} is from its partition ({{key}}) was not measured, so partitions {{start}}–{{end}}, the period itself, were read. Rows whose partition day differs from {{column}} may be missed.',
  },
  date: {
    form_unmeasured:
      'How {{column}} writes days was not measured: it was read both as YYYY-MM-DD and as YYYYMMDD.',
  },
  cost: {
    estimate:
      'Measured before running, this question would read about {{size}}, over the {{limit}} limit. Ask again with a narrower period or another condition.',
    estimate_fits:
      'Measured before running, this question would read about {{size}}, over the {{limit}} limit. A period of {{n}} days fits.',
    cap: 'Stopped at the scan limit reading {{start}}–{{end}} ({{spent}} read). Ask again with a narrower period or another condition.',
    cap_whole:
      'Stopped at the scan limit reading with no period ({{spent}} read). Ask again with a period or another condition.',
  },
  source: {
    unreachable: 'Could not reach the data source, so the question was not run. {{reason}}',
  },
  documents: {
    evidence_partial:
      'Not every document could be read for this answer, so the document evidence shown may be partial or missing.',
  },
  answer: {
    retried: 'The first reading failed and the question was read again: {{reason}}',
    retried_unreadable:
      'The first reading was not in the expected form, so the question was read again.',
    retried_relative_days: 'The first reading wrote days the question does not state; read again.',
    retried_calendar:
      'The first reading guessed the days of a calendar the data or the project defines (a fiscal year); read again.',
    retried_matched_values:
      'Read again after seeing the values the first reading’s condition matched.',
    retried_compile:
      'The first reading could not be made into a query, so the question was read again.',
    retried_run: 'The first query did not run, so the question was read again.',
    retried_picked_none:
      "The first reading's reference point had no rows, so the question was read again.",
    retried_unlinked:
      "The first reading's figure and breakdown were on tables the data does not link, so the question was read again.",
    retried_empty: "The first result's figures were all empty, so the question was read again.",
    retried_doubted:
      'The first result looked like a different calculation from the question, so the question was read again.',
    retried_constant_figure:
      'One figure of the first result was the same in every group (another varied), so it was read again.',
    retried_items_empty:
      'The first result left out rows where one of the values added or subtracted is empty, so the question was read again.',
    retried_figure_blank:
      'One figure of the first result was empty in every row, so the question was read again.',
    retried_rate_zero:
      'One of the rates compared in the first result was 0 in every row, so the question was read again.',
    retried_figure_twice:
      'Two figures of the first result had different names and the same calculation, so the question was read again.',
    retried_name_unheld:
      'The first result was filtered by a value the data does not hold, so no row matched and the question was read again.',
    retried_partial:
      'The first reading left the whole question unanswered for one figure it could not compute, so it was read again to answer the rest.',
    retried_missing_found:
      'The first reading refused for want of what the catalog or this conversation holds, so the question was read again.',
    retried_unshown:
      'The first result did not show what the question asked to be shown, so the question was read again.',
    retried_sent_back:
      'The first reading left out part of the question or of your answers, so the question was read again.',
    figure_left_out: "'{{figure}}' was not calculated. It needs: {{needs}}",
    constant_figure_kept: '{{measure}} is {{value}} in every group.',
    blank_figure_kept: '{{measures}}: no value in any row.',
    log_base_e:
      "The document's formula does not write the base of its log. This answer used the natural log (base e).",
    log_base:
      "The document's formula does not write the base of its log. This answer used the log to base {{base}}.",
    catalog_linked:
      'Only the tables this question is about were sent in full (the others by name only).',
    asked_unshown: 'The result does not show {{outputs}} as the question asked.',
    catalog_trimmed:
      'The knowledge is large, so part of the catalog sent with the question (sample values, synonyms and the like) was cut.',
    prefix_read:
      "'{{prefix}}…' was read as a value cut short: values beginning with '{{prefix}}' were looked for.",
    prefix_read_one:
      "'{{prefix}}…' was read as a value cut short: values beginning with '{{prefix}}' were looked for. One value matched: '{{value}}'.",
    truncated:
      'The result was cut at {{limit}} rows. Narrow the question by a condition or a period to see the rest.',
    literal_unlike_values:
      "A condition's value is written unlike the column's stored values, so no row may have matched: {{columns}}. Whether 0 is the data's answer needs the value written as the data writes it.",
    truncated_newest:
      'The result was cut at {{limit}} rows: the newest {{limit}} are shown. Ask with a period to see earlier ones.',
    rows_counted: 'There are {{total}} rows in all; {{limit}} of them are shown.',
    rows_uncounted:
      'The rows were not counted: there are more than {{limit}}, and {{limit}} is not their total.',
    selection_uncounted:
      'A row selection was applied. The overall row count has not been checked separately.',
  },
} satisfies Messages<typeof ko>;
