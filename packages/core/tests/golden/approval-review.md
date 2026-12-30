# Initial approval review

The corpus is a contract for what the plan tells its reader, not an independent SQL
accuracy score. Every expectation is literal data: codes, params, words, the three note
tiers, the explain tree and its words. No seed, live corpus or customer data is read.

## Source and selection

The source is the approved harvest of synthetic plan-test fixtures: 1,552 captured
compile_plan calls over 967 serialized fixture variations, based on 7411657a. Selection
keeps a case for each refusal site/code, note site/code and explain-node shape, preferring
worlds already used. It also keeps the note tiers distinct. The initial site-only estimate
in the handoff used 30 worlds; covering every observed code as well uses 48.
Eleven calendar variants reuse one of those worlds to cover the other relative phrases.

The frozen set has 153 cases: 105 refusals (99 codes,
46 raising sites) and 48 compiled plans. It records
59 top-level note codes, nested phrases too, 15 harvested note-producing
functions, and 19 explain node kinds. These counts describe the selected tests, not
all possible compiler paths.

PlanSpec restores the five relative-period inputs that QuerySpec alone cannot read.
The only two omitted calls intentionally expect PlanBug for an unconsumed time_sense
(test_plan_sense). They are diagnostic invariant tests, not refusals to show a person.
Unexpected exceptions are never converted into approved refusals by the builder or test.

## Truth review

Each refusal code below was read against its spec and fixture, with code/params and words
compared together. Shape and index refusals were checked against the actual fields and
list lengths. Table/column/metric refusals were checked against the fixture's members,
types and status. Join refusals distinguish no route, two eligible routes, an entity tie
and incompatible measured day forms. Sticky-value and code-set refusals use the fixture's
measurements/attachments, not assumptions about the words used as codes.

Every top-level note code below was sampled, including its nested phrases. The explain
samples cover scans and filters, inherited rules, separate aggregates and their meeting,
time spines and read-back, inner aggregation, first/last points, windows and funnels.
The predicates, named figures, dates and grouping keys were compared with the input and
the corresponding structured plan. Important examples:

- 2a32f7b3df79c966: one part buckets logins by login_on, the other payments by paid_on.
  The old note falsely named both figures as bucketed by paid_on. b21e3231 restricts the
  note to the Aggregate's actual figure indices. Two axis directions fail before the fix.
- ef005faf0d6dfe9a and 745df58ea728ddd8: recent months need n; a named range needs both
  month/day pairs. c32d4933 supplies those params before their words are read. The
  2026-09-27 clock gives 2026-06-27..2026-09-26 for three months, and 2026-07-01..03 for
  the named range, as the calendar definition tests specify.
- ee6a9cf637d5f2aa: the condition is on the correct table but key_verified is false.
  5bf3a381 adds the dated-partition and verified-entity-key prerequisites to the refusal;
  instructions only about condition placement did not explain this valid rejection.
- 0fcad75affb12e7c: the date-only funnel step admits the same day, which its note says;
  each step still names its own source and time in the tree.
- 9fe5c865040bf14f: the inner groups are the paying subjects/platforms; the outer result
  aggregates those groups, and the ignored outer table is explicitly noted.
- d7247ec4ad2c12b5: the inherited snapshot rule uses its newest day, while the previous
  figure reads the month before the asked period and trims what is shown.
- b256c7339606a074: the lag note keeps the measured bounds, sample dates and row count;
  its sign and widened read interval are recorded, not re-inferred by the test.

The two renderer fixes were also compared on all 48 successful candidate plans against
7411657a's renderer: 48 identical SQL strings, no calculation changed.

## Every unusual parameter

The review searched all refusal/note params recursively for empty strings, a dash, None,
object/memory-address representations and the denominator suffix. Eleven occurrences:

- Empty hint: 43ab09a29bfd531d, 675b9dd3f06cdf8d, ffd501eae0991c62. An optional suggestion
  is absent; the main refusal supplies the cause. No cause was invented to fill it.
- Empty later phrase: 2c6c1f3557be1d20, 4c40992ad2214ebd, d93ce5d565156158,
  f49d063d67be835e. These membership checks ask existence, not a shifted time interval.
- Dash candidates: b83d4c135116fb6b, c165b2561d98582a. There is no eligible entity tie,
  rather than one secretly chosen by the compiler.
- Empty problems: f3416f0a88ec9f46. The fixture sets a metric invalid without a detailed
  reason; the refusal truthfully says unverified. The trailing colon is wording debt.
- Denominator suffix: cf6aac5c6fad4dff. The internal denominator label ends in '/'. Its
  shipped_on date differs from the numerator's ordered_on; the note is the denominator's.
  This label is awkward but not a claim that the numerator uses that date. It is kept
  literally, so a future wording improvement is reviewed rather than normalized away.

No None, memory address or object repr was found in the stored refusal/note params.
The three fixes above are separate commits, made before these expectations were frozen.

## Updating

Run `uv run python packages/core/tests/golden/approval.py` to compare without writing.
Review each changed case, its inputs and the actual calculation before using `--write`.
`--output` also requires `--write`. The normal test never records new expectations.

## Refusal-code samples

| Code | Reviewed case |
| --- | --- |
| across.sources | e2ac15359ddcb9cb |
| across.unreachable | a8d1b8a35001f909 |
| answer.nothing | c5c2f7f9437fe7b6 |
| answer.unanswerable | 5bf582347a319918 |
| between.column | f2f3ae73cd02efdd |
| between.metric | e58fc8f88dc5a21e |
| column.unknown | 6b3e5b573e31952c |
| compare.index | c2d9fdc260b8a611 |
| compare.unlike | aba8c6d309253a79 |
| compare.value | e41f18e58b673fb1 |
| condition.entries_mixed | e45294c433ed7807 |
| condition.entries_where | ee6a9cf637d5f2aa |
| condition.reading_unneeded | c508c08172bcd573 |
| condition.sticky_reading | d83312ffe3648d16 |
| date.form_unknown | ffde597804cb3ae5 |
| derive.fields | 90f5b8bd89141b66 |
| derive.no_time | 54008218f57e1aec |
| derive.not_additive | f7203341f846d2f4 |
| derive.of | bc9682c303628bbc |
| derive.periods | dd9101f4ec6a7c60 |
| derive.snapshot_days | 352fdaf3c5834426 |
| derive.two | 38c821fba7de1fbe |
| derive.within | cc693346585c1aff |
| derive.within_whole | aa06ae1f2e3ba282 |
| dimension.bins | 13f8918f6852101d |
| fill.no_time | e3b5cb19e87db704 |
| filter.between | 38915a02e96d77d0 |
| filter.code_set_column | 8e0c7187edacae31 |
| filter.code_set_day | cb2231ab5e9c8330 |
| filter.code_set_op | 3aa8211996437f46 |
| filter.code_set_unknown | bcb0760ce00ae918 |
| filter.empty_list | bad7efaab5980d12 |
| filter.no_value | 596d617f6ccd3dff |
| filter.one_value | a4a6c0ff2c5bb89c |
| filter.value_type | 38fdf4865bba3ca7 |
| filter.value_unchecked | 53c27a5b9685bae2 |
| funnel.fields | 8d1d6cf1e2c018df |
| funnel.filter_table | e4e8e4e2a933c97a |
| funnel.step_filter | 59789168c0617288 |
| funnel.step_time | 84f2ee8707512dba |
| gap.between | fe50aa56c7e6eb66 |
| gap.column | f1c15d45ac8c81b6 |
| gap.metric | b69b9929daa57292 |
| join.day_form | 30402a4eb4a34618 |
| measure.by | f7b3d4e86f390cb5 |
| measure.duplicate | 555de557a0f3c414 |
| measure.incomplete | 675b9dd3f06cdf8d |
| measure.needs_column | d0a48d1ebd44648b |
| measure.not_number | ec83d98f8f20c34f |
| measure.reading_unneeded | 3ef5fc9d77b770fc |
| measure.sticky_reading | 47477e9ba3ef5611 |
| metric.denominator_missing | be0f46c4db4b0a4c |
| metric.invalid | f3416f0a88ec9f46 |
| metric.rule_only | cce544f9f8a2efc2 |
| metric.unknown | ff664acf6f9059a0 |
| over.aggregation | f1590e9fe42b0349 |
| over.measures | cb09fd3ec5bb3fa1 |
| over.period | ddd58707590302cb |
| path.ambiguous | ffd501eae0991c62 |
| path.none | fe1dcb9bad1b57cd |
| period.column_elsewhere | 3efb61d881278763 |
| period.column_not_time | c3223edb4bdf4df1 |
| period.column_unused | a9c4cbdea50e2164 |
| period.key_condition | 9137d2ab2cbf0617 |
| period.no_such_day | 882a74defdeb2f9b |
| period.no_such_range | 779b7d714806dd4a |
| period.no_time | ff7af21a30ffc313 |
| period.order | 52533551609fd943 |
| period.quote_not_asked | 21fda9ebe33fb835 |
| period.quote_without_year | 665f1c50c9dbceb6 |
| period.relative_fields | 103274d7254eb196 |
| period.relative_unresolved | 9b7a636c619e4fcc |
| plan.unplanned | 0bf7f61154b81742 |
| point.filter_table | acef00867a446290 |
| point.subject | c165b2561d98582a |
| point.tie | 9854b836003363ab |
| rows_in.dimension_fields | 0053715a85c2eaec |
| rows_in.filter_table | a540ea25959d6d80 |
| rows_in.not_yet | b0f8710763d9d8c0 |
| rows_in.of | e7b3d411a11a8aa2 |
| rows_in.opposite | cd5ae17e2217c2c4 |
| rows_in.range | 0d4e3db54e58dda1 |
| rows_in.subject | b83d4c135116fb6b |
| rows_in.tie | 642f8cfddeae45d9 |
| shift.period | 78fdccf80e67d900 |
| shift.time_dimension | e531bbb86285cfa5 |
| spec.contradiction | 90e2dcd84dc6d748 |
| spec.over_dimension | 6cb5a08a71b0d3b4 |
| spec.over_measure | 43ab09a29bfd531d |
| spec.parts_answerable | cb3e4f6466199b18 |
| table.unknown | 986db68a9b6b738d |
| time.ambiguous | 5c3da752d37fa711 |
| time.not_time | d12933485d71ecf9 |
| time.own_grouped | 8c43a2ca293ad1cc |
| top.no_measure | c36ba6497dede500 |
| top_per_group.index | ecce1a5a8d51fead |
| window.anchor_self | 588bfd5139c2be6e |
| window.empty | 9c1628145a4680f6 |
| window.unreachable | 6bdd79e248a5c578 |

## Note-code samples

| Code | Reviewed case |
| --- | --- |
| across.dates | 3bed3150f12b0dd1 |
| across.met | d950a998f2c1027d |
| across.met_along | 2a32f7b3df79c966 |
| compare.kept | d950a998f2c1027d |
| condition.entries | 99e483dac18864b2 |
| condition.holders | e2075924204e9cc3 |
| date.form_unmeasured | d7247ec4ad2c12b5 |
| during.each | 68c8fd2045745387 |
| during.once | ded9c827c4950658 |
| empty.after_newest | 0925fee2ef524b9f |
| empty.before_earliest | 2a32f7b3df79c966 |
| filter.null_kept | f49d063d67be835e |
| filter.value_unnamed | 48d94051c1e252d4 |
| funnel.same_day | 0fcad75affb12e7c |
| funnel.steps | 0fcad75affb12e7c |
| groups.elsewhere | c3978f617b36f9e1 |
| groups.other_identifier | 5e0b3cbdc29423bf |
| measure.between | 101a23117cf2a52a |
| measure.bucket_on | 2a32f7b3df79c966 |
| measure.gap | 0770e7442b4bdbeb |
| measure.gap_no_subject | 0770e7442b4bdbeb |
| measure.period_on | cf6aac5c6fad4dff |
| measure.window | 4425b9e2c4a23680 |
| membership.has | 2c6c1f3557be1d20 |
| membership.lacks | f49d063d67be835e |
| over.population | 9fe5c865040bf14f |
| over.table_ignored | 9fe5c865040bf14f |
| over.twice | 9fe5c865040bf14f |
| period.covered_until | 0770e7442b4bdbeb |
| period.lag_unmeasured | 0770e7442b4bdbeb |
| period.late_rows | b256c7339606a074 |
| period.latest | 4c40992ad2214ebd |
| period.no_data | 0925fee2ef524b9f |
| period.no_data_before | 392a6b7eeee8af19 |
| period.on | 0770e7442b4bdbeb |
| period.range | 0770e7442b4bdbeb |
| period.read_back | d7247ec4ad2c12b5 |
| period.relative | 0925fee2ef524b9f |
| period.snapshot_last | 336874509737785a |
| period.spine_from_rows | 2a32f7b3df79c966 |
| period.whole | 2a32f7b3df79c966 |
| presence.has | 1e193491e77d2202 |
| presence.lacks | 99e483dac18864b2 |
| rows.excluded | 0770e7442b4bdbeb |
| rows.inherited | 0770e7442b4bdbeb |
| rows.inherited_day | d7247ec4ad2c12b5 |
| rows.inherited_row_day | adeac73283f2a31a |
| rows_in.ever | d93ce5d565156158 |
| rows_in.latest | 4c40992ad2214ebd |
| rows_in.no_subject | c3978f617b36f9e1 |
| rows_in.partial | 1e193491e77d2202 |
| rows_in.range_partial | 99e483dac18864b2 |
| rows_in.undated | 2c6c1f3557be1d20 |
| rows_in.within | c3978f617b36f9e1 |
| scan.all_partitions | 0770e7442b4bdbeb |
| scan.lag | b256c7339606a074 |
| shift.previous | 3bed3150f12b0dd1 |
| table.alike | ca073408a4be8212 |
| top.per_group | 3bed3150f12b0dd1 |
| window.rows_partial | 60db2f5222e36f54 |

## Explain node kinds

Aggregate, Combine, Derive, Filter, Funnel, Gaps, InnerRows, JoinN1, JoinPeriods, Keep, Limit, Meet, Project, Rank, Scan, Sort, TimeSpine, Trim, Window

## Re-recorded at the merge onto main

Frozen on 7411657a, two cases changed with units landed on main since, each reviewed:

- 352fdaf3c5834426: `derive.snapshot_days`'s hint now names both ways to ask (the last day
  alone, or the day as a breakdown for a share within each day), as 5a made it say.
- 89b16d19f3a0e697: figures each on a partition key with a breakdown are planned since
  unit (d) (`measure.partition_range`): the case is an answer now, not a refusal.

## Cases added for render's surviving mutants

Each case below was added to kill render.py mutants no test failed. Its expectation was
read against its synthetic world and spec before it was recorded. Only new cases; none of
the cases above was re-recorded.

- 8f11d0b41fe21b27 (during.each over a dated periods table): the periods are read from
  every partition of their table, and the during note alone says how they were read. Before
  the fix in the same commit, the answer also said scan.all_partitions for the periods
  table with an empty column ("기간을  기준으로"), though the question has no period: the
  periods' own reading was said as if it were the counted rows'. during.once already left
  it out.
- e165d49dfd1240eb (two tables met, one a snapshot read whole): a daily snapshot
  counted on two of its dates, met with a count of another table, over a period: the
  snapshot is read from every partition, and scan.all_partitions names its two dates only.
  Before the fix in the same commit it also named the other part's date (ordered_on), a
  date the snapshot does not hold.
- c57e3e303ae3be7d (gaps as an inner query's figure): each player's average gap between
  payments, averaged again. measure.gap names the figure by its label ("간격"). Before the
  fix in the same commit it named it by its internal name ("gap"), for the label was looked
  up among the outer question's figures only.
- The rest were added in one commit (render re-measured on a fresh mutants/ dir after it).
  Each case's notes, words and explain were read against its synthetic world and spec.
  Groups (case names in cases order; ids are in the corpus):
  - A table's label in a note: 1, 24 and 25 characters (the label up to 24, else the name),
    and a list value said "a, b".
  - period.on: a table with a second own date by role (a time column written as text), by
    type (a date, a timestamp of another role).
  - period.snapshot: said for a snapshot's days summed over a range of its days; not for one
    day, not for a count of distinct members (harvested).
  - A figure's own condition keeping rows without a value; a figure of two conditions.
  - Windows: before and ending before the anchor ("전 30일~7일"), ending on it, one day after
    it (not over yet). The before-range world counts rows before each member's earliest
    order, which hold none: chosen for the words, not for a number.
  - Two tables met on two shared axes (both axes said, both breakdowns named); an average
    met NULL, not 0, where its part has no row.
  - Two partition keys: the newest partition said with both; a snapshot read whole names
    both keys. A dated table whose newest partition is not known (scan.no_newest).
  - Rows elsewhere: within the question's period from a table of two own dates (only the
    counted table's date is said); a breakdown on a verified key (groups.elsewhere alone);
    a subject keyed by two columns (rows_in.no_subject names both).
  - Inherited rules: two columns of one parent named together; through a dated table that is
    not a snapshot, no day is said (only a snapshot's rows are read on a day).
  - Calendars: read back with data covering it (period.read_back alone), data ending inside
    the period (empty.after_newest alone).
  - Gaps on a subject that is part of a verified key: measure.gap alone.
  - Inner rows: two inner figures and a comparison kept after them; no inner breakdown
    (over.twice says "전체마다", wording debt kept literally); an inner figure bucketed on its
    own date.
  - A during within the question's period, once and each.
  - A period on two dates each measured from its partition: both lags in the partitions read.
  - A share within an identifier written two ways (within the group and its kind).
  - Harvested from the plan's own tests (their calls, unchanged): a month later past the
    data, a rows_in read along partitions, a lagged date, a calendar of a snapshot not taken
    every day, an outer bucket of an inner value, a comparison with another figure, a funnel
    whose first step is by day, a calendar filled or not, a snapshot's distinct counts.

## Re-recorded for the reading guard (D27/D28)

- e165d49dfd1240eb, 93b3471fbd855a2e: a daily snapshot counted on its own date columns is
  read as of one day within the period (`snap.as_of`, D28), not whole: the explain reads
  the period's partitions, and no `scan.all_partitions` note is said. Recorded when the
  render fixes and the reading guard landed apart (each green alone, the pair red on main).

## Added for a population picked first (rows_in.period, rows_in.having, period.from_day)

Ten cases over the synthetic world of test_plan_population.py (members, a daily level
snapshot, a daily holdings snapshot of a row per item, gains and payments), read against
the definition rows:

- 28932f1fdb84f135: two rows_in of one day each (a level, a holding summed over two items)
  and the figure over the 14 days before that day. Said: the period from the stated day
  (`relative.from_day`), each rows_in's conditions (`rows_in.conditions`) and own days
  (`rows_in.own_period`), the holding's figure and comparison (`rows_in.having`); no
  `rows_in.within` (the question's period is not theirs). The explain names each
  population's table, conditions, days and figure.
- 374259176ae6a7e9: those without a figure of a period that runs past the data's newest
  day: `rows_in.period_partial` beside `rows_in.no_subject` (present=false, a nullable tie).
- Nine refusals, one per code: rows_in.having_days (a snapshot's state summed over two of
  its days), rows_in.period_no_data, rows_in.period_with, rows_in.period_no_time,
  rows_in.having_number, rows_in.having_column, rows_in.period_unquoted (its own days
  with no words of the question), period.from_day_range, period.from_day_named; each
  code's values were compared with its spec.

## Added for a daily snapshot's state read through a join (join.snapshot_day, D30)

Four cases over the synthetic world of test_plan_join_snapshot_day.py (a daily holdings
snapshot and a daily characters snapshot joined on the character, a level condition, the
characters' entity rule in three of them), read against the definition row:

- 676370c21a35a3c6: a week of holdings day by day, joined aligned by day: the explain's
  join says each row meets its own day's character (`days: row's own: base_dt = base_dt`);
  the inherited rule is said read on each row's day (`rows.inherited_row_day`); no
  newest-day note.
- afee9eff512c9611: the same week through a join not aligned: refused
  (`join.day_unmatched`), its values the characters' table and their newest day.
- bcd4bfa83debee84: no period, a join not aligned, no rule: the characters read on their
  newest day, said (`join.newest_day`) and shown in the explain (`days: newest ...`).
- a6937b4ddcc9a433: the same with the characters' rule: the rule's own note of the same
  table and day (`rows.inherited_day`) says it once; no `join.newest_day` beside it.

## Added for the top percents of an inner query's rows (over.top_share, D31)

Eleven cases over the synthetic world of test_plan_top_share.py (members with a test-member
rule, their gains and uses as rows of one change table), read against the definition row:

- 27b9afc17e14f6ca: each day's top 50% and 100% of members by what they gained and,
  apart, by what they used (two rankings, each of its own condition on the kind), their
  totals and numbers. Said: one `over.top_share` note a ranking, naming its measures, the
  group it is ranked within (each day), the figure, the percents, the cut rounded up and
  the ties' order; the explain's InnerRows says the percents and each ranking.
- 822ed9e76df98da9: of all the inner rows (no outer breakdown), 0.5%, 25% and 30%, beside
  a count of every row (unranked): the note says the ranking is over the whole (`전체`).
- Fifteen refusals: top_share.no_inner, top_share.missing, top_share.unranked,
  top_share.ranked_by four times (an inner breakdown, a figure no inner one is, a figure
  of a date, a numeric inner breakdown), top_share.percents three times (a percent of
  nothing, one twice, one over 100), top_share.bucketed three times (a month of the inner
  day, ranges of an inner figure, an inner figure as a day), top_share.outer_filter,
  top_share.along; each code's values were compared with its spec.
- The share columns are truths: the explain's measures read `over.s0 = true`.
- 6421c57c4a627937 (over.population): an inner query of two figures, each of a condition
  of its own (aos, a platform no one paid on), over the 1단계 payments: its rows are the
  payers either counts, said `over.population_any` ("…중 하나라도 있는…") where one figure
  says `over.population`; was plan.unplanned.

## Re-recorded for a period wholly before the data (period.no_data_before)

- 392a6b7eeee8af19: a sum over January of a table whose data begins 2026-02-10. The
  coverage rule read only the newest day; the head now says no data for the period
  (`period.no_data_before`, earliest 2026-02-10). A total keeps its blank-value note
  (`empty.before_earliest`) as a total after the newest day keeps both. Explain and SQL
  unchanged.

## Added for every one of the things of a breakdown (roster.every)

Five cases over the synthetic world of test_plan_roster.py (shops with a test-shop rule,
their repairs and visits), read against the definition row, and one re-recorded:

- 67aeb80f5530b6f5: a count, a sum and an average by shop with a condition on the shop and
  one on the repair. The explain reads the shops apart by their rule and the shop's
  condition alone, without the period or the repair's kind; the count and the sum are 0
  and the average NULL where no repair is counted. Said: one `roster.every`, naming the
  table and the breakdown.
- 2758cd0eca81eb49: figures of two tables met first, then the shops (`across.met` beside
  `roster.every`).
- 8693fc65681d51e0: over an inner query, by the shop the inner breakdown is by, its name
  beside it.
- e83f2ba2a19f7659: `fill` on a number's ranges is refused (`fill.no_time`).
- bb2d0804476be1c7: two tables registering one key are refused by name
  (`fill.which_table`).
- e3b5cb19e87db704 (re-recorded): `fill` on a status of a table with a dated partition was
  `fill.no_time`; a breakdown not by time may now ask it, and this table, read on a dated
  partition, is left to another path (`plan.unplanned`).

## Re-recorded for the words of roster.every and fill.no_time

- 67aeb80f5530b6f5, 2758cd0eca81eb49, 8693fc65681d51e0: `roster.every` says that every one
  was computed, those with no matching row too, no longer that every one is shown: the
  answer may be cut to its first ones, or keep some by a figure. Its code, its values, the
  explain and the figures are unchanged.
- e83f2ba2a19f7659: `fill.no_time` is said of a date by no time unit as well as of a
  number's ranges, and says what to write for each. Its code and values are unchanged.

## Added and re-recorded for a period on another table's date (period.parent)

Ten cases, read against the definition row, and one re-recorded. Nine are over the synthetic
world of test_plan_period_of_parent.py (orders with a payment date, their lines and fees with
no date of their own):

- 3efb61d881278763 (re-recorded): the amount of the orders of the users who signed up in
  July. It was refused (`period.column_elsewhere`), the sentence of a date the counted rows
  do not have. The orders are now counted by the sign-up date of the user each belongs to,
  every partition of theirs read (`scan.all_partitions`), and the period's note names the
  users' date (`period.on`). The order's own status rule and the guild's are kept.
- b55c1da6cff0ba21: the same period asked of the users by the date of their orders. A user
  has many orders, so no one of them dates the user, and the refusal stands
  (`period.column_elsewhere`): the sentence this record held in 3efb61d881278763.
- 012df0b1315d973e: line amounts by item, of the orders paid in June. The explain reads the
  order as a parent of the line and filters by its date.
- fb6bbca4a4202d02: the period is after the orders' newest day, while the lines go on. No
  data for the period is said of the orders (`period.no_data`, `empty.after_newest`), whose
  date it is.
- 2ce1ad9cd31e26c3: the orders cover June and the lines hold no day of it. The total of an
  item no line has is blank, and the note names the lines (`empty.before_earliest`).
- f4ca9959fe45cb60: orders beside the fees of their orders. The fees have no date, so they
  are counted by their order's, and the period is said once.
- 50ad9d00a97a04e2: lines cut by the day they were loaded. Every partition is read.
- 815496e3b749d1a8 and ad193d4edca1fe02: orders cut by day and not joined day by day, so
  read on their newest day. The partition's own date of a register kept whole, and any date
  of a table of events, would count that one day alone: `period.column_one_day`.
- 0f6d2cbbbc404927: orders and fees by month of payment. The fees have no date, so each is
  of the month its order was paid in, as where the fees are asked alone (D77).
- 72d2d4ceaaeaa7f8: `fill` over the months of the order's date. The calendar is of the
  counted rows' own date (`plan.unplanned`).

## Added for a question in steps and for conditions of figures of several tables (over.inner, cond.tree, dim.labels, roster.every)

Seven cases over the orders, their lines and their fees. An inner query that held a condition
tree, a CASE, labels or every registered item, or figures of two tables each with a condition
of its own, was refused (`plan.unplanned`), and so were a tree and labels beside figures of two
tables. No case recorded before changed.

- 8ade28e9eb41d11d: the latest line of every order, graded, and the grades counted. An order
  no line has is one of them (`roster.every`), and its grade says that nothing was shipped.
- a3b5d00d261afa65: the lines of an order in Seoul or of a book. The tree is said of the rows
  every inner figure counts, and the orders counted are those with an amount
  (`over.population`).
- 1d5418ece2382ec2: what a line adds only where it is a book. An order of no book is one of the
  orders, with 0.
- 1f5d858409ff2673: books and fees, each of its own condition. An order either keeps a row of is
  counted (`over.population_any`).
- 75e21eac01e2ad93: lines and fees by a label of the order's city, orders of no city left out.
  Each table's rows are read through its own way to the order.
- 802e2aeff52cee99: a median of every order's fee. The engine's percentile is one of the values,
  and the middle of an even number of orders is halfway between two, so another path answers it.
- 3ff39183b6c94a6c: a tree partly of the order and partly of its lines, of every order. It does
  not say which orders there are.

## Changed for the exact median (agg.median)

One case, 802e2aeff52cee99 above: a median of every order's fee. The middle of an even number
of orders is now half the sum of the two in the middle, so the question is answered here and
not left to another path (`plan.unplanned` before). An order with no fee is one of the orders,
and its 0 is among the values whose middle is taken (`roster.every`). No other case changed.

## Changed for a calendar of the rows beside a figure's own conditions (spine.beyond)

One case, 0bf7f61154b81742: an amount of the events of one kind and the number of events of any,
by month and by kind, of a table whose first day was never measured. It was refused
(`plan.unplanned`), because the calendar was said to be of the rows that a figure counts. It is
of the question's rows, whichever of them a figure's own conditions keep, so it is one calendar
for both figures. A month and kind of other events only has the amount 0. The explain holds the
condition within the sum, and the calendar is noted as the rows' own (`period.spine_from_rows`).
