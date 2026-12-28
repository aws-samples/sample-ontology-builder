---
title: "QuerySpec Compiler"
description: "How a structured query spec written by the model becomes checked Trino SQL: the contract, the plan compiler, its invariants and refusals"
---

## Overview

The QuerySpec compiler is the code that turns a **QuerySpec**, the model's reading of a question, into SQL. It serves the first answer path Knoria tries for a question (an answer path is a way a question becomes SQL). On this path the model does not write SQL. It only fills in the QuerySpec: a closed structure that says what the question asks for (figures, breakdowns, conditions, a period) in the names of the project knowledge (the project's ontology). Code then decides the tables, the joins, the dates and the SQL. Where this path sits among the other answer paths is described in [Question Answering](./answering.md). This page describes the path itself.

| Decided by the model | Decided by code |
|----------------------|-----------------|
| Which metric or column the question counts | The chain of joins between the tables |
| What the figures are broken down by | The date column a period is on |
| Which rows are kept, and over which period | The days of a relative period such as "last week" |
| The question's own words for a period, a number or a scope, quoted | The exclusion rules applied (rules that leave rows with a certain value out of every figure), the partitions read, and the days read from a snapshot table (a table that holds the state of each date) |
| | Ordering, row limits, output types and the SQL text |

The split has three consequences:

- **One spec, one SQL.** Compiling is deterministic: the same spec (the QuerySpec the model filled) always compiles to the same SQL. Aliases are issued in the order of the plan (the query plan the compiler builds from the spec), so they do not vary either. A spec has a stable identity, `spec_hash`: the first 16 hex digits of the SHA-256 of its canonical JSON.
- **No guess.** What the knowledge does not bind to one thing is refused with a code from a closed set. Two join chains between the same tables are `path.ambiguous`, not a choice the compiler makes, unless an analysis read that they take every row to the same row.
- **No value becomes SQL text.** Every name and value enters a sqlglot expression tree as a node (sqlglot is a library that handles SQL as a tree), and the tree is rendered to text only once, at the end. So a quote in a value or a keyword in a name cannot change what the query means.

![An answer's details: how the question was read, the query criteria and the SQL](../assets/answer.png)

---

## The QuerySpec Contract

The contract fixes what the model may write in a QuerySpec, and in what form. The model fills a QuerySpec through one forced tool call, `record_query`. The tool's input schema is the JSON schema of the QuerySpec with every object closed (`additionalProperties: false`), and the input is validated with unknown fields forbidden, so a field that does not exist is refused. A field that takes a list or an object may come as its text with a bracket too many or too few. It is read as what the text says when there is one nearest way to write it that the schema takes, with at most three brackets added or left out. Any other input that fails validation is sent back once with the fields to correct. The request carries the catalog the model picks names from: tables and columns with their roles, valid metrics, joins by id, terms and code lists (see [What the Model Is Shown](./answering.md#what-the-model-is-shown)).

A `table`, a `metric` and each join in a `via` are ids of that catalog. In knowledge with scoped identifiers (ids issued per project and source) an id is not a name but a generated value (`table_` and 32 hex digits). There the request shows the model a short alias such as `@T12` in place of the id, and the alias the model writes is read back to the id before anything else reads the spec. The examples on this page write a name such as `sakila.payment` where an id goes, so that they can be read.

Which engine writes the spec is a deploy setting, `KNORIA_SPEC_ENGINE`. With the default engine, `llm`, the model writes the spec. The engine `llm_membership` also lets the model write a membership classification (subjects broken down by what they belong to) on a dimension, and requires `KNORIA_MEMBERSHIP_WRITES=1`. Every engine's spec goes through the same compiler, so no engine writes SQL.

### Top-Level Fields

| Fields | What they say |
|--------|---------------|
| `answerable`, `reason` | Whether the knowledge can answer the question, and why not or what was assumed |
| `measures` | The figures to compute (the measures). Each is a published metric (`metric`), an ad hoc aggregate over one column (stated in the question, not registered as a metric: `aggregation`, `table`, `column`), a figure derived from other measures (`derive`), or a label chosen by its group's figures (`labels`) |
| `dimensions` | What the figures are broken down by: a column, a time bucket (`time_grain`), numeric ranges (`bins`) or labels chosen by conditions. A line for each store or each customer is broken down by its key with the name beside it, because two of them can share a name |
| `filters` | Row conditions that must all hold. OR, NOT and comparisons of numbers computed on a row are written as a condition tree |
| `period`, `period_relative`, `time_sense` | The period. Stated days with the question's words for them (`quote`), or only the kind of a relative period such as "last week" (then `period` is `null`). `time_sense` says how the figure relates to the period: `period` (what happened during it), `day_state` (the state held on that day), `to_date` (the total up to that day) or `unstated` (the question does not say). It is one word for every figure: beside a `day_state` figure of a snapshot, one of what happened is read for its own days |
| `top`, `sort`, `offset`, `top_per_group`, `compare` | Which rows of the result are kept (a top n, a top n in each group, rows skipped) and the order the question asks for, by one figure or breakdown and then by others (`then`); and groups kept after aggregating, by comparing their aggregated figures with each other or with a number |
| `over` | An inner query computed first, for an aggregate of aggregated values (the median of each subject's total, for example). The outer query reads its dimensions as the columns `d0`, `d1` and its measures as `m0`, `m1`, with the table `over`. Its conditions, labels and cases can use and compare those columns |
| `funnel`, `during`, `windows`, `rows_in`, `top_share` | In that order: how many subjects reach each of some ordered steps, only the rows inside another table's periods (each from a start to an end), a relative window per row (its date within some days of an anchor date), whether the same subject has rows in another table (at all, in a period after this row's, or dated from `start_days` to `end_days` days after this row's own date), and only the top percents of an inner query's rows |
| `records_from` | The base table of a plain record list (dimensions and no measure, so that records are listed as they are): the table whose records it lists. `null` otherwise. The tool schema requires the field |
| `clarify`, `parts`, `chat`, `unsupported`, `refused_for`, `lacks` | What a spec says in place of a query, when it does not become one: a question back, the question split into independent calculations, a reply to words that are not about the data (a greeting, small talk), or a refusal with its kind. The kind is `data` (a value, table or join the question needs is not in the catalog) or `shape` (the values exist, but the spec's fields cannot express the calculation) |
| `stated`, `restricting`, `scopes`, `outputs`, `said`, `used_terms`, `excluded_terms`, `asked_as` | The question's own words (a period, a number, a scope, what to show) and the terms used, listed so that code can hold the spec and the result to them |
| `assumed_terms` | Each word of the question the spec reads by the model's own guess, with what it read it as (`refers`), whether someone has to set what counts before the word means anything (`needs_rule`) and what else in the catalog it could be (`could_be`). Code decides from them, from any definition the reading names, and from what the spec computes or keeps rows by for the word, whether the word is asked back or read and said (see [Asking Back](./answering.md#asking-back)) |
| `rules_unheld` | What a statement of the project's documents says of the figure asked that this spec does not hold, or holds only nearly, in the document's words. The tool asks for it only where such statements are given with the question. A spec that lists one is not run: another path answers. The SPARQL the Ontop path writes says the same of itself (see [When a Question Moves to the Next Path](./answering.md#when-a-question-moves-to-the-next-path)) |
| `near`, `combined`, `defaulted` | Set by code only. They are left out of the schema the model sees |

### Measures, Dimensions, Conditions and Periods

| Object | Main fields | Values |
|--------|-------------|--------|
| `Measure` | `metric` (a published metric), or `aggregation` with its `table` and `column`; `label`, the display name | Aggregations: `sum`, `count`, `count_distinct`, `avg`, `min`, `max`, `median`, `p90`, `p95`, `p99`, `first`, `last`, `list`. `column` is `null` for a row count. A `median` is exact: the middle value, or half the sum of the two in the middle. A percentile is the engine's estimate, which is one of the values. A variance or a standard deviation (`var_pop`, `var_samp`, `stddev_pop`, `stddev_samp`) is written by code only, for a definition a document gives, and is left out of the schema the model sees |
| `Measure.derive` | `op`, `of`, `other`, `within`, `periods`, `formula` | Operations: `difference`, `sum`, `ratio`, `change_rate`, `share`, `running_total`, `moving_average`, `previous`, `rank`, `dense_rank`, `percent_rank`, `cume_dist`, `ntile`, `formula`. The last one computes a figure from several others and from numbers (a rate times 100, two averages over 2). Only code writes it, for a definition a document gives, and it is left out of the schema the model sees |
| `Measure`, other | `filters`, `expression`, `divide_by`, `period_shift`, `decimals`, `when_missing` | In that order: the figure's own conditions, a number computed on each row (before the rows are added up it can round each row's number to a whole unit, down, up or to the nearest, or take its logarithm, its absolute value, e to it or a power of it), a ratio's denominator metric, the same figure one period back (`previous`, `year_ago`), the decimal places shown, and `unknown` where a document or the question says that the figure is unknown while a row it counts has no value (such a row is otherwise left out) |
| `Dimension` | `table`, `column`, `label`, `via`, `time_grain`, `bins`, `fill` | `time_grain` is `day`, `week`, `month` or `year`. `fill` is set to show the time buckets with no rows too, filled with 0. On a breakdown that is not by time it shows every registered item, one with no rows too: counts and sums 0, averages and ratios empty |
| `Condition` | `table`, `column`, `op`, `value`, `via` | Operators: `=`, `!=`, `in`, `not in`, `>`, `>=`, `<`, `<=`, `between`, `like`, `not like`, `is null`, `is not null` |
| `ConditionTree` | Exactly one of `all_of`, `any_of`, `none_of`, `compared`, `columns`, `figure` | `all_of` (every condition holds), `any_of` (at least one holds) and `none_of` (none holds) are groups of conditions, and groups nest. `compared` compares a number computed on each row with a given number or with another number computed on the row; `columns` compares two columns of the same row with each other, a time with a day by the day it falls on. `figure` compares a group's figure with a number or with another figure, and is only for the branches of a measure's labels |
| `Period` | `start`, `end` (inclusive), `quote`, `column` | `quote` is the question's own words and must state the year |
| `RelativePeriod` | `relative`, `n`, `month`, `day` | Kinds: `today`, `yesterday`, `this_week`, `last_week`, `this_month`, `last_month`, `this_year`, `last_year`, `last_n_days`, `last_n_months`, `named`, `named_range`, `month_last_week` |

### Limits

| Item | Limit |
|------|-------|
| Rows shown when no top n is asked | 1,000 |
| `top.n`, and `offset` | 1 to 1,000, and 0 to 1,000 |
| `top_per_group.n` | 1 to 100 |
| Join ids in one `via` | 32 |
| Condition tree | 32 nodes, and groups nested 4 deep. Past either limit the compiler refuses with `condition.too_many` or `condition.too_deep`: each limit has its own code, so that the model is told which one it exceeded |
| Number computed on a row (one expression) | 128 nodes |
| Roundings and functions one within another in an expression | 4 |
| Figure computed from others (one formula) | 64 nodes |
| Branches of a case (an expression that picks a different number by condition) or of labels | 16 |
| Funnel steps | 2 to 10 |

### Example: A Ranked Count over a Stated Period

The question is "Which five customers made the most payments in 2005?". Fields left at their defaults are omitted.

```json
{
  "answerable": true,
  "stated": [{ "kind": "period", "quote": "2005" }],
  "measures": [{ "aggregation": "count", "table": "sakila.payment", "column": null, "label": "Payments" }],
  "dimensions": [{ "table": "sakila.payment", "column": "customer_id", "label": "Customer" }],
  "records_from": null,
  "time_sense": "period",
  "period": {
    "start": "2005-01-01", "end": "2005-12-31", "quote": "2005",
    "column": { "table": "sakila.payment", "column": "payment_date" }
  },
  "top": { "n": 5 }
}
```

The spec names no SQL function, no alias and no ordering. The compiler writes SQL of this shape (line breaks added; the types follow the column types in the knowledge):

```sql
SELECT
  CAST(t0."customer_id" AS INTEGER) AS "d0",
  CAST(COUNT(*) AS BIGINT) AS "m0"
FROM "sakila"."payment" AS t0
WHERE t0."payment_date" >= CAST('2005-01-01 00:00:00' AS TIMESTAMP)
  AND t0."payment_date" < CAST('2006-01-01 00:00:00' AS TIMESTAMP)
GROUP BY 1
ORDER BY 2 DESC, 1 ASC
LIMIT 5
```

- The outputs are named `d0` (the dimension) and `m0` (the figure), and each is cast to the type its plan output declares.
- `payment_date` is a TIMESTAMP, so the period runs up to, and not including, the midnight after its last day. On a DATE column it is a `BETWEEN` of two dates.
- The ranked figure orders the rows and the whole breakdown breaks ties, so the same five rows come back on every run.
- With no `top`, the query reads 1,001 rows: one more than the 1,000 shown, so that the answer knows it was cut.
- The exact text depends on the knowledge: an exclusion rule on the table adds a condition, and when the dimension is a code column that the knowledge ties to a name column, the name column is added as `d0_name`.

### Example: A Relative Period and a Joined Breakdown

The question is "How many rentals were there each month this year, by film rating?".

```json
{
  "answerable": true,
  "measures": [{ "aggregation": "count", "table": "sakila.rental", "column": null, "label": "Rentals" }],
  "dimensions": [
    { "table": "sakila.rental", "column": "rental_date", "time_grain": "month", "label": "Month" },
    { "table": "sakila.film", "column": "rating", "label": "Rating" }
  ],
  "records_from": null,
  "period_relative": { "relative": "this_year" }
}
```

- The model writes only the kind `this_year`. Code finds its days (January 1 to today) before the spec is compiled.
- `rental` has several date columns. The figure is counted by `rental_date`, because that is the column the spec's time bucket (by month) is on.
- `film.rating` is reached from `rental` through `inventory`: the compiler uses that chain when the knowledge holds exactly one shortest chain of N:1 joins between the two tables. With two shortest chains the spec is refused as `path.ambiguous` and the answer asks which relationship to use, except where they are one relationship: an analysis followed every row of `rental` along both and each reached the same row of `film`, or none. The compiler then follows one of them and the answer says so. One row on which they part leaves them two. A spec can also name the chain itself, as join ids in `via`. When it names one for a column of a table, leaves it out for another column of the same table, and the named chain is not the shortest one, the two columns may be read from different rows. The model is then told once how each is read, and writes which it means. The model that writes a follow-up is told in the same way when the answer it edits read a table by one named chain and the follow-up adds a column of that table without naming one.
- Because the answer has a time bucket, the plan lays a calendar of months and shows only the months each rating has rows in. With `fill` set on the dimension, the months with no rows are shown too, filled with 0.

---

## The Pipeline

The compiler takes one spec and one knowledge snapshot (the whole content of one knowledge version) and makes SQL from them, or refuses with a refusal code. It calls no model and runs no query.

```
QuerySpec (settled, the days of a relative period already found)
  ↓
resolve    every name → a knowledge object                  → resolved spec
  ↓
plan       by shape                                         → logical plan
  ├─ membership   a membership classification
  ├─ funnel       ordered steps
  ├─ derived      figures made after aggregating, calendars, parts aggregated separately and matched
  └─ single       one counted table and its N:1 parents
  ↓
check      the invariants that cross nodes
  ↓
rewrite    shared scans, then check again
  ↓
lower      one function per node kind                       → sqlglot tree
  ↓
check      I11, I17 and I14 on the SQL
  ↓
render     notes from the nodes (I12), explain, SQL text    → result
```

The answer path prepares a spec in two ways before it hands it to the compiler. First, the spec is settled: an ad hoc aggregate that computes exactly a published metric becomes that metric, so both ways of writing a figure compile alike. Second, the days of a relative period are found on the calendar. A spec that reaches the compiler with `period_relative` still set is refused as `period.relative_unresolved`.

| Stage | Takes | Returns | What it guarantees |
|-------|-------|---------|--------------------|
| resolve | `QuerySpec`, the knowledge snapshot | The resolved spec | Every name in the spec is bound to an object of the knowledge (a table, a column, a metric, a join and so on). What the knowledge does not bind to one thing is a refusal, never a guess |
| plan | The resolved spec | A logical plan: a tree of nodes that cannot be changed once built | Pure functions: the same input always gives the same plan. Every node records the spec fields it was made from |
| check | The plan and the resolved spec | Nothing, or a stop with a refusal code | The invariants that cross nodes (the conditions a plan must always meet) hold before any SQL exists |
| rewrite | A checked plan | A plan that computes the same | One rule, sharing scans. A figure that looks back in time, such as the previous bucket's value, reads its table twice (the question's period and the buckets before it). The two reads become one scan when the periods touch, each is a single range that can be widened, and the two parts are the same plan once widened. The result is checked again, on every invariant of the first check but I3 |
| lower | The plan | One sqlglot tree, the tables it reads, the SELECT of the outputs | One function per node kind turns the node into SQL tree nodes. Aliases in the plan's order. Every output cast to its declared type |
| render | The plan, the resolved spec, the tree | Notes, the explained plan, the SQL text | Every node that changes what is counted has a note |

The result holds `sql` (what runs), `checked_sql` (the same query without the rules the person may not see: the text their scope is checked against and the text the answer shows), the notes (`head`, `notes`, `basis`), the tables read (`reads`), the role of each output column (`column_schema`) and the explained plan (`explain`, `explain_json`).

### What the Compiler Decides from the Knowledge

| Decision | Rule |
|----------|------|
| The date column a figure is counted by | The first of these that applies: the metric's own date, the date the spec's period names (`period.column`: a date of the counted rows, or of the row each of them belongs to, such as the payment date of an order line's order), the date of a time bucket on its table, a snapshot table's day, the table's one date. With none of them the spec is refused as `time.ambiguous` or `period.no_time` |
| The join chain | The unique shortest chain between the two tables. Two shortest chains are ambiguous even when their coverage (the share of child rows that find their parent) differs |
| Partitions read | A period on the partition key reads only that period's partitions. A period on another date column, of a table that is not a snapshot, reads the partitions its rows can be in: the range is widened by the lag the analysis measured (the distance between that date and the partition's date), or is every partition when no lag was measured. So is it for a period on the date of the row each counted row belongs to. With no period, a table of events whose days the conditions say (June's, those from 1 June on) reads the partitions those days can be in, chosen the same way. Otherwise the newest partition is read (every partition where the knowledge holds no newest one), unless a time bucket reads the whole series |
| A snapshot table's days | The newest day, the days within the period, or each day. A count reads one day per bucket and never adds its days up |
| Groups with no rows | A sum or a count is 0 where the data covers the group, and NULL where it does not (before the data's first bucket or past its newest day) |

---

## Logical Plan Nodes

The logical plan is a tree of nodes, each one step of what the query does, and it cannot be changed once built. Every node carries `source`, the spec fields it was made from.

| Group | Nodes | What they are (in node order) |
|-------|-------|---------------|
| Rows read | `Scan`, `RowMarks`, `JoinN1`, `JoinPeriods`, `Filter`, `InnerRows` | A table with the days it is read on; which of its rows is the one kept of each thing (the last version of each order); a join that gives each row its parent row (N:1 or 1:1 only); a join that sets each row beside the period rows its date falls in; a condition with its scope (`row`: a condition on rows, `rule`: a rule of the knowledge, `partition`: a partition range); the rows of an inner query |
| Rows of other tables | `SemiJoin`, `Pick`, `PointAt`, `InWindow`, `Elapsed`, `Nearby`, `Gaps` | Whether the same subject has rows in another table; an anchor date picked among another table's rows; the date used for each counted row, its own or a picked one; rows within so many days of the anchor date; the time between two dates; rows near another table's rows by their coordinates; the time since the same subject's previous row |
| Aggregation | `Aggregate` with `GrainKey`, `TimedAgg`, `TimelessAgg`; `Project` with `Output` | The figures by the breakdown; the outputs, each with a declared SQL type |
| Several parts | `Meet`, `Combine`, `Beside` | Parts aggregated separately and matched on the whole breakdown (drill-across); the question's period joined to the earlier buckets it looks back to (a lookback); a figure counted over more rows than a group's own (every row, for example), set beside each group's figures |
| Calendar | `TimeSpine`, `Window`, `Trim`, `Observed` | A calendar of every bucket for every group; figures read along time (the previous bucket, the change from it, a moving average, a running total); the calendar cut back to the question's buckets; only the buckets a group has rows in |
| After aggregation | `Derive`, `Labelled`, `Keep`, `Rank` | Figures made from figures; groups labelled by their figures; groups kept by a comparison; the first n rows within each group |
| Order and cut | `Sort` with `TotalOrder`, `Limit` | Sort keys that end in the whole breakdown, so that every row has one place; the first n rows after an offset |
| Other shapes | `Funnel` with `FunnelRows` and `FunnelStep`; `MembershipRows`, `MembershipTotals` | How many subjects reach each step of a funnel; a membership classification and its totals |

---

## Invariants

An invariant is a condition a plan must meet whatever the question. Four of them hold by construction: a plan that breaks one cannot be built.

| Invariant | Held by |
|-----------|---------|
| I2: a measure that takes a period has a time dimension (the date column the figure is counted by) | A `TimedAgg` node cannot be built without its time dimension |
| I4: a cut has one result | `Limit` reads a `Sort`, and a `Sort`'s keys are a `TotalOrder` that ends in the whole breakdown, so every row has one place |
| I7: a figure read along time reads a calendar | `Window` accepts a calendar plan only |
| I8: a scan names the days it reads | A `Scan` cannot be built without the days it reads, and a scan of a snapshot table names its own |

The others cross nodes, and the compiler checks them once the plan is built.

| Invariant | What must hold | Code when broken |
|-----------|----------------|------------------|
| I1 | Every field the spec sets is the source of some node: nothing the question said is dropped | `bug.unconsumed` |
| I2 | A period filter is on a time dimension of the measures above it | `bug.period_column` |
| I3 | The parts a `Combine` joins differ only in their periods; the parts a `Meet` joins hold the same breakdown, the same period (moved where a part asks for it) and the same conditions of the question | `bug.combine`, `bug.meet` |
| I5 | A figure that does not add up across groups is not added up again | `bug.additive` |
| I6 | Each table is reached by one chain of joins | `bug.path` |
| I8 | A snapshot table's count over several days reads one day per bucket | `bug.snapshot_days` |
| I9 | A text date in a form the compiler does not read is used for no period and no bucket | Refusal `date.form_unknown` |
| I10 | Rows read from another table carry every rule of that table | `bug.semi_rules` |
| I11 | `sql` and `checked_sql` differ only by the rules the person may not see, and the SQL reads exactly the tables the plan reads | `bug.scope`, `bug.reads` |
| I12 | A node that changes what is counted leaves a note | `bug.note` |
| I13 | A partitioned scan is pinned, ranged, or said to be read in full | `bug.partition` |
| I14 | Each output's SQL type is the one its `Project` declares | `bug.output_type` |
| I16 | After the aggregate the nodes stand in one order: figures along time and derived figures, then labels and comparisons, then the first n per group, then top and offset | `bug.order` |
| I17 | No SELECT requires one column to equal two values at once | `bug.contradiction` |

A broken invariant is the compiler's own mistake, never a refusal of the question. The one exception is I9, which refuses the question with `date.form_unknown`. What a query will scan is not a plan invariant. It is estimated from the SQL on the answer path (see [Scan Limits](./answering.md#scan-limits)).

---

## Refusals

A refusal is the compiler declining to turn a spec into SQL and saying why with a code. It happens in four cases:

- A name, a path or a date that the knowledge does not bind to one thing
- A combination of fields that the compiler does not compute
- One part of side-by-side figures that the data does not link. The spec is not refused as a whole: the other figures are still answered and a note names the ones left out (`across.figures_unmet`)
- A plan that breaks an invariant. On the answer path it is handled as a crash of the compiler

The refusal codes are a closed set: those of the plan compiler (`bug.*` are the compiler's own mistakes), of the answer path's checks of a spec, of its checks of the sense of time and of the review. A code that is not listed cannot be raised. Each code has a text a person reads, in Korean, English and Japanese.

| Code | Raised when | English text |
|------|-------------|--------------|
| `path.none` | No join of the knowledge leads from one table to the other | `There is no verified join from {{start}} to {{goal}}.` |
| `time.ambiguous` | A period on a table with several dates, and none is named | `{{table_label}} has several dates. In your question, specify which date to use for the period ({{candidates}}).` |
| `period.no_time` | A period on a table with no date | `{{measure}}: {{table}} has no date column, so a period cannot be applied.` |
| `period.quote_without_year` | The quote of a stated period names no year | `'{{quote}}' has no year, so the period could not be determined. Include the year or a reference such as 'March this year'.` |
| `derive.not_additive` | A share, a running total or a sum of a figure that does not add up | `{{measure}}: {{of}} cannot be added up across groups, so its {{what}} was not calculated.` |
| `across.sources` | Tables of different sources in one question | `Tables from different sources ({{tables}}) cannot be calculated together in one question.` |
| `date.form_unknown` | Invariant I9: a text date in a form the compiler does not read is used for a period or a bucket | `The date format of {{column}} is unknown, so it cannot be read as {{use}}.` |
| `plan.unplanned` | A combination of fields the compiler does not plan yet | `{{field}}: the new compiler does not yet support this form of calculation.` |

### What Happens on a Refusal

1. The code and its text are given to the model, and the question is read again. A question is read twice by default. A refusal that another spec could avoid only by leaving out what was asked goes to the next answer path at once. One is a period on the date of a table that is divided by day and joined on its newest day alone (`period.column_one_day`).
2. If the spec still does not compile, the QuerySpec path leaves a fall-through record (the record of why this path did not answer) of kind `compile` with the code, and the question moves to the next answer path. For `plan.unplanned` the record also keeps the place in the spec that is not planned (`shape`), never a value, so that the shapes not supported yet can be counted.
3. `path.ambiguous` and `path.invalid` are handled apart. First, the model may rewrite the one invalid `via` of a `path.invalid` once, when the knowledge holds exactly one path between the two tables; the server never supplies the replacement. After that, where there are relationships to offer, the answer asks which one to use. With none to offer, the question moves on with the kind `spec.route_unwritten`.
4. Any other exception is a crash of the compiler (`plan.crash`). It is logged as an error with a digest of the spec (a hash that stands for its content), the exception's type and the places in Knoria's code where it was raised. The JSON log line also carries the exception's own message (up to 1,000 characters) and the end of its trace (4,000 characters), so the line is not guaranteed to be free of names and values. The fall-through record is kept with the question, and the next answer path is tried.

Which endings of the QuerySpec path let the next path try, and which are final, is in [When a Question Moves to the Next Path](./answering.md#when-a-question-moves-to-the-next-path).

---

## Notes Derived from the Plan

An answer says how it was counted, and nothing is said by hand: a note comes from the node that made it so. I12 holds the other direction: a node that changes what is counted and has no note is the compiler's own mistake.

The notes come in three tiers. The `head` says the days the answer was counted over, how far the data covers them, and the clock a relative period was found by. The `notes` say what each node that changed the count did. The `basis` says how it was computed (the partitions, how a date was read), and is shown with what the answer read and in the explained plan.

A note is a code with values, never a sentence. There are 317 note codes, and the web app shows each one as a sentence in the reader's language.

| Node | Note | English text |
|------|------|--------------|
| `Filter` of scope `rule` | `rows.excluded` | `Rows where {{column}} = {{value}} are left out of every figure.` |
| `Filter` of scope `rule`, hidden | `rows.hidden_rule` | `Rows a rule excludes by data you may not see are left out as well.` |
| `Filter` pinning the newest partition | `period.latest` | `No period was given: this is the newest data ({{latest}}).` |
| A `!=`, `not in` or `not like` on a nullable column | `filter.null_kept` | `{{column}} {{op}} {{value}}: rows without a {{column}}, if any, are not that value, so they were kept. To leave them out, ask for rows with a {{column}} only.` |
| `JoinN1` through a parent whose key repeats | `join.parent_repeats` | `{{table}} has {{keys}} keys held by two rows each: a row naming one of them may be counted twice.` |

---

## SQL Dialect and Text

The SQL is built as sqlglot expressions and never as text.

| Aspect | Rule |
|--------|------|
| Dialect | Trino, the dialect of Athena. The tree is rendered to text only at the end, by `render` |
| Names | Table, column and output names are quoted. Table aliases are `t0`, `t1` and so on, issued per query in the plan's order |
| Values | A value is a literal node of its column's type. A fragment (a short piece of Trino SQL that the compiler holds, with `:name` placeholders) has its placeholders filled with nodes, not with text |
| Outputs | `d0`, `d1` for the breakdown and `m0`, `m1` for the figures, each cast to its declared type |
| Joins | An N:1 parent is a `LEFT JOIN` on the join's key pairs |
| NULL | `=`, `in`, `like` and comparisons leave a NULL row out. The complements `!=`, `not in` and `not like` keep it, and the answer says so |
| Text match | `like` compares in lower case, and one term between `%` signs is matched as a whole word. A term with a Hangul, kana or Han character is matched as contained: in those scripts a word is written joined to a particle or to the next word, so it has no boundary to match at |
| Periods | DATE: `BETWEEN` two dates. TIMESTAMP: from the first day's midnight up to, and not including, the midnight after the last day. Text dates are compared as they are written (ISO, such as 2005-01-31, or compact, such as 20050131); a text that also holds a time of day, or whose form the analysis did not measure, is read as a DATE first |
| Order and limit | In the plain shape of the first example, `GROUP BY` and `ORDER BY` name output positions, and `LIMIT` is the n asked, else 1,001 |

The compiler's SQL is not trusted because the compiler wrote it. Inside the compiler, I11 parses the rendered text with the SQL firewall (the check of whether a query may run) and compares the tables it reads with the plan's. On the answer path the SQL passes the same firewall as every other path's, and its scan is estimated before it runs: see [SQL Firewall and Member Scope](./answering.md#sql-firewall-and-member-scope) and [Security](./security.md).

---

## What the Compiler Does Not Express

- **Free SQL.** There is no field for it. For a calculation the fields cannot express, the model is told not to force it into fields that mean something else: it sets `unsupported` and `refused_for: "shape"`, and the question moves to the later paths.
- **Joins that multiply rows.** A parent is joined only through a join the knowledge records as N:1 or 1:1. A join whose parent key was measured to repeat is not followed, with one exception: a parent that is unique but for a few repeated keys is joined, and the answer says so (`join.parent_repeats`). Figures of several tables are aggregated separately and matched on the breakdown, instead of being joined row to row.
- **Joins the knowledge does not hold.** No join condition is invented (`path.none`), and tables of different sources are not combined in one question (`across.sources`).
- **Dates of unknown form.** A text date written in none of the forms the compiler reads (a partition of months, for example) is used for no period and no bucket (`date.form_unknown`). A text date whose form was not measured is read as either ISO or compact, and the `basis` note says so (`date.form_unmeasured`).
- **Re-adding what does not add up.** A share, a running total or a sum of a ratio or of another non-additive figure is refused (`derive.not_additive`).
- **Combinations not planned yet.** They are refused as `plan.unplanned`, naming the field. For example: a condition tree, a case or labels inside an inner query, a funnel, `during` or `top_share`; `during` together with `over`, `funnel` or `windows`; `top.rows`, a condition tree or `overall` across figures of several tables; a `time_sense` on a record list with no figure.
- **Other calendars for relative periods.** "Today" is read in one zone, `Asia/Seoul`, and a week starts on Monday.
