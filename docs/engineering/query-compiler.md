# QuerySpec compiler

A QuerySpec describes the population, dimensions, measures and conditions of an answer. The compiler binds those references to a project’s knowledge snapshot, checks that the operations have a defined meaning, and renders read-only Trino SQL. The returned plan also records its reads, output roles and interpretation notes.

## From a question to a query

| Stage | Responsibility |
| --- | --- |
| Resolve | Bind tables, fields, metrics, sources, relationship paths, units and periods. Return a diagnostic when a choice is ambiguous. |
| Plan | Build an immutable logical plan. Each node retains the source field in the spec so a diagnostic can identify the failed operation. |
| Check | Validate grain, rules, comparison scopes, date windows and joins across nodes. Each requested operation must be accounted for. |
| Rewrite | Share compatible scans, push predicates into the correct scope and restrict physical partitions to the read range. |
| Lower and render | Generate the SQL, column order, public explanation and notes from the plan. The execution firewall checks the actual SQL against the visible catalog. |

The planner lives in `packages/core/query/plan`. Record listings use their declared record source. An aggregate over multiple facts computes each measure at its own grain before joining results on their common dimensions. For example, joining order lines directly to multiple payments per order could count a payment once per line. A plan that sums payments must preserve the grain of the payment records through the join.

## Predicates, populations and arithmetic

- A measure's own conditions restrict the rows contributing to that measure. A question-wide condition restricts the population for all its measures. Moving a condition across this boundary can change another column even when the row labels stay the same.
- For an average of a row expression, an explicit `denominator_scope: all_rows` divides the sum of its available values by all eligible input records. The default average counts only defined values. Both return NULL when every contribution is missing. A per-entity result needs one input record per entity.
- A row whose value is missing is left out of a sum, an average, a minimum, a maximum or a percentile. Where a document or the question says that the figure is unknown while any of its values is missing, the measure carries `when_missing: unknown`: its value is NULL in every group that holds such a row among the rows it counts, and so is a ratio, a difference or a sum made of it (`measure.when_missing`). A group with no row at all keeps its usual value. A count of rows reads no value of theirs, so none is missing and the count is what it is without the field. A count of a column's values or of its distinct values, a ratio metric, a ratio whose denominator is another table's figure and a measure with `denominator_scope` or `repeats` do not take it, and a share or a running total of such a figure is refused, because one unknown group leaves the total of the groups unknown as well. Written beside a reference to a definition (`measure.definition`), it moves to the definition's own figure. Where that figure is made of others it is refused, because the spec does not say whose missing values it asks about.
- A measure that refers to a definition by its id may also say which rows it is counted on, in its own `filters`, `rows_in`, `used_terms`, `excluded_terms`, `window` or `period_shift`. Every aggregate the definition is made of counts those rows, beside the conditions the definition gives it: the rework rate of tyre repairs divides the reworked tyre repairs by the tyre repairs. Where one of the aggregates does not reach the table of such a condition, the question is refused, never narrowed on one side only. A definition with a window or a shifted period of its own takes no other. Any other field beside the id would compute another number than the definition's. The writer is told of it once, and a reference written the same way again is left to a later path (`plan.unplanned`). The expanded measure keeps what its reference said (`measure.narrowed`), so a follow-up reads the reference with its rows, and a definition corrected since is counted on the same ones.
- What is said beside a reference is first read against the definition (`query/restated_rows.py`), because the same words can ask for the definition or for the definition on fewer rows. Holding both sides of the rework rate to the reworked repairs would leave 1 whatever the data hold.
  - The rows an aggregate counts are those its conditions keep and those its number chooses. The average of 1 where a repair was reworked and 0 elsewhere is read as the count of the reworked over the count of all (`query/row_numbers.py`). The same 1 or 0 multiplied by the hours adds up the hours of the reworked. The SQL stays as the document's calculation is written.
  - A term that is a word of the definition's name ("rework" in "the rework rate") is read by what the calculation counts. Where some aggregates count rows of the term alone and others do not, it is the definition's own and is left out. Where all of them do, it changes nothing and stays. Where none does, the calculation lacks what a person defined, and the document may mean it by another column. The term narrows the calculation, as any condition does, if its aggregates count the same rows or if one that counts all the rows there are is labelled with the term ("customers", no test account, of "refunds per customer" over "number of customers"). A condition on that aggregate could be what the document means by the word. A label that only repeats the definition's name says nothing of the rows. Nor does the label of a rate written as one average, which is one number over two sets of rows. The term never narrows a calculation that uses the term itself, as an aggregate's label or as the name of its only aggregate, for rows chosen by other columns, because both conditions together would give a number that is neither the document's nor the person's. A term that does not narrow is sent back (`held.name_unsettled`), unless a condition written in the spec already holds every aggregate to the term's rows. The names are those the definition and the term go by in any language, compared as names are compared elsewhere (`document_definitions.named`).
  - The question may say such a term outside of the name as well. Where another measure is labelled with it or held to it ("the rework rate, and the average hours of a rework"), it is said of that measure, and the definition still reads it as a word of its name. Where none is, or where the question does not name the definition (a follow-up), it is read as any condition is, except that a term the calculation does not say is sent back here too. Where the definition is the only measure, a term said outside of its name is a condition of the question.
  - A condition on a column that tells the definition's aggregates apart is compared by the rows it keeps, over every kind of row the catalog says there may be. Where the definition is a ratio of one count (or one sum) over two sets of rows and the condition leaves of the one exactly the other, it is left out (`held.restated`). What is said with it still narrows both sides.
  - Any other condition narrows every aggregate (`held.narrowed`). Where the data then hold no row that only one figure of a ratio counts, the answer says that its 1 (or 100) comes from that (`held.same_rows`), for a ratio of two counts and for one written as an average.
  - The writer is told once, and the same reading written again is refused, where the condition is one that only some of the aggregates have and the definition is no such ratio, where the catalog cannot tell the rows apart (`!=` keeps a row of no value, a value may not be listed, a pattern may have been written for the very value the definition names, and a text column searched by a pattern and compared in order may hold such texts on either side of the value) or where the number left would be the same for any data (`held.rows_unsettled`, `held.rows_constant`). The last covers the average of a column held to one number (`= 1`), where the catalog lists no value of it. The column may be a flag, and the condition the definition's own.
  - A question-wide condition is read in the same way, except that one on a column whose values the catalog does not know narrows as it is written. One that is the definition's own is held to the question's other measures instead. It is sent back where that would change one of them: a measure divided by another metric, a figure derived across the groups, or groups counted over by an outer query. A question-wide term left out of the definition as a word of its name is held to the measures whose label says it. Where neither a label nor a written condition says whether another measure is of the term, it is sent back (`held.beside_unsettled`).
- Negative value filters such as `!=` and `not in` retain NULL values under the complement semantics of QuerySpec. An explicit `is null` selects missing values. Column-to-column comparisons, numeric expressions and grouped conditions retain their own defined NULL behavior.
- A row-level exclusion applies to its table. An entity exclusion follows verified relationships to referring records. Apply row rules before windows, ranks, gaps and membership tests. A NULL membership key cannot establish either presence or absence in the related data.
- A sum or row count can be added across disjoint groups. Distinct counts require proof that group membership is disjoint at the counted key. An average, ratio or percentile must use its underlying observations when reaggregated.
- A conditional measure evaluates each row's condition before aggregation. A grouped comparison evaluates the group result. Nested plans retain the inner measure's grain. Values of zero, missing measurements, missing periods and groups outside the read range each have different meanings.
- For row exclusion on fallback SQL, follow columns through aliases, CTEs, subqueries and corresponding positions of UNION branches. Window outputs used for ordering or selection also contribute dependencies. If different aggregates require incompatible exclusions, the scoped executor refuses the query. `COUNT(*)` depends on every eligible input row.

## Dates, grouping and selection

A measure uses its own event or state date. Date partition pruning is a physical optimization and must preserve the meaning of that date. Snapshot measures distinguish a state on one day from events across a period. A related daily snapshot must correspond to the date of the measured row when the plan relies on that relationship.

An unqualified previous month is the complete calendar month before the latest measured month of the report's facts. For example, when payments end on October 28, a December question about last month's revenue uses September 1 through 30. An explicit reference date takes precedence. If the visible report has no usable measurement, the question's calendar reference day is used.

Where the figures of a question are of different periods, each says its own by conditions, and `period_coverage.py` looks for the question's words for a period among the numbers and the lengths of time of those conditions. It finds that nothing in a spec can be the period, never that something is. These other days therefore pass as the period:

- A length of time is held by every number that counts it. A quarter holds `1월` (January) and `1분기` (Q1) as one quarter, and `3월` (March) and `3분기` (Q3) as three months. A whole year holds `1월` as one year, `4월` (April) as four quarters and `12월` (December) as twelve months. Yesterday, or a range that ends with it, holds 1, 2, 24 and 48.
- The numbers of the first and the last day of a range are held for any unit. A range from April to June holds `4분기` (Q4) as it holds `4월`.
- In the month that is asked, this year so far holds it, and so does the whole year: in October, `10월` is the ten months since January.
- "March" and "until March" are one to it.
- A time the calendar has no number for, such as a term or a round of applications, is held by its year alone.
- A number that a column beside the dates is kept by may be the period's when the period says it too (region 3 beside `3월`).
- A value that is a year and nothing else is a date, whatever the question calls it (an edition stored as `2025`).

They are left so because a writer's spec is right far more often than wrong. Of made-up specs, reading a year's quarters more narrowly caught 88 wrong ones more and sent 44 right ones back, and reading the months since January more narrowly caught 80 and sent 72 back.

A report's date range controls the rows displayed. A preceding period may be read to compute a comparison or rolling statistic. Empty buckets within covered data can be shown explicitly with `fill`. Counts and sums for those empty buckets are zero, while an undefined statistic such as an empty average is NULL. A bucket outside observed coverage does not gain a measurement from the calendar alone.

`fill` on a breakdown that is not by time shows every registered item, including one that no row was counted for (`roster.every`). The items are the rows of the table that registers them: the table whose single key the breakdown is by, the table that key names through a verified N:1 relationship, or, for a code that names no row of another table (the kind of a repair), the values the breakdown's own table holds. That table is read apart from the counted rows, with its own row rules and the question's conditions about the items. The question's period and conditions on the counted rows decide what is counted and do not remove an item. The groups and the items meet in a full outer join, so rows whose key names no registered item keep their group. A count or a sum of an item without rows is zero, and an average or a ratio is NULL. Shares, ranks, comparisons and top limits are calculated after this step, so the note says that every item was computed, not that every one is shown. An outer breakdown over an inner query uses the item of the inner breakdown it takes.

The compiler refuses this form where the writer can name the items another way, and the refusal says how:

- `fill.which_table`: two tables register the same key.
- `fill.unlisted`: the breakdown is by an identifier that no table registers by a single key. The rows that mention some of the items are no list of them all.
- `fill.no_time`: the breakdown is by a date without a time unit, or by numeric ranges (`bins`). The days there are belong to a calendar, which `time_grain` asks for.

It leaves the form to another path (`plan.unplanned`) where the rows of the items do not show which of them belong in the answer:

- Beside a time bucket or a breakdown of anything else, and for a table that is itself a dated snapshot.
- In a project with a default filter, whose scope keeps some of the items, and for tables read combined, each of which registers its own items.
- When one condition mixes the items with the counted rows, or is on a column of the counted rows that the items hold too (the customer of a repair, and of the shop it was done at). Two identifiers of one name, or two columns that name rows of one table, are taken as the same whatever values were sampled of them. Two codes of one name are taken as different only where they have no recorded value in common.
- When an outer question has a condition on what the inner query made of a column of the items (the year a shop opened in, its range of bays, whether it was visited). An item of another year is not one with a count of zero. A condition on what it made of the counted rows (the month of a repair) decides which are counted, as above.
- When the items are values of the counted rows themselves (the kinds of repair) and another column has a condition. A condition on the type of vehicle may leave only the kinds done to that type, one on the fee only decides which repairs are counted, and the spec does not say which is meant.
- For a figure kept within a group (`overall.within`), which a group without rows does not have. A figure over every row (`overall`) stands beside each item.

`plan.unplanned` for a question that asks a figure of every item is not sent back to the writer, and neither is one for `when_missing`. The writer could only leave out what was asked, so a later path answers the question as it stands.

Two columns of one row are compared as stored when both are of one kind (`cond.columns`). A time and a day are compared by the day the time falls on, because a day stored as a date stands for its first instant: an item due on the 4th and returned that evening is in time. Days written in two ways, such as a date and a `YYYYMMDD` text, are compared by their days as well. The answer says when a time was read as its day (`condition.by_day`). Two times written in two ways, and columns of two kinds, are refused as `compare.unlike`.

The outer question over an inner query can hold a condition tree, labels and a CASE on the inner result's columns, including two of them compared: the loans whose first return came after the day they were due, or each customer labelled by what they spent. Every column named there is an inner position (`d0`, `m0`), whatever table is written beside it. Any other name is refused with the correct form in the hint (`spec.over_measure`, `spec.over_dimension`). The inner query itself takes plain conditions only.

The compiler applies rank, top, offset and display limits at their declared stage. Selecting a winner per category can use a previously calculated global rank. A request for a rank within each category partitions the ranking itself. A numeric CASE over an inner result can compare two rank columns and compute their absolute difference before the outer aggregation. Rounding for presentation can create ties in the visible numbers, so the ranking expression and the number of decimals shown have separate roles. See [Answer contracts](answer-contracts.md).

When a follow-up asks for a subset of a displayed top list, the previous order and limit select the input rows before the new filter is applied. If the user asks for a new top list among records meeting a revised condition, that condition applies before ranking.

## Explicit relationship paths

An explicit `via` names the relationships the writer used. A `path.invalid` failure may qualify for one rewrite when the failing field, source and destination are known, it is the only explicit reference to the destination, and exactly one eligible directed path exists before coverage-based filtering. The path must pass the normal relationship and reachability checks. A replay or a relationship confirmed by a person retains its existing checks.

The diagnostic supplies the affected field and current catalog references. The writer may correct the specified path or ask which role the person means. Acceptance checks that the new path equals the eligible path and that other executable fields stayed the same. Recompilation, the firewall and answer review still apply. Ambiguous roles can therefore lead to a clarification even when the graph has a structurally valid path.

## Current membership counts

For a question such as “Count last month’s distinct orders by each customer's current program,” the event period applies to orders and the membership lookup uses current program records. The supported shape follows facts to an entity, then through a bridge to a classification. It requires a verified single fact key and classification key, verified relationships within one source, and a distinct count grouped on that classification.

The plan first obtains every eligible fact, then deduplicates `(fact key, classification key)` pairs. Multiple memberships can put the same fact in different categories. Unclassified facts remain a separate group and the answer notes their count even when a top-N display hides the group. A request for membership at event time needs historical relationships. The current-membership writer preserves that request for a supported plan or a refusal.

| Installation setting | Function |
| --- | --- |
| `KNORIA_SPEC_ENGINE=llm` | Standard writer. |
| `KNORIA_SPEC_ENGINE=llm_membership` | Writer for explicit version 1 membership declarations including `time_basis` and `null_policy`. |
| `KNORIA_MEMBERSHIP_WRITES=0` or `1` | Deployment switch for writing and executing newly authored membership specs. The deployment tools accept these exact values. |

Deploy readers with writes off first. Check the live Lambda readers, active AgentCore version and any installed MCP reader before enabling the writer with `deploy-app`. The first activation creates the `membership-writes-v1` tag in the remote repository. Preserve this tag through partial deployments. After activation, rollback requires a version that can read version 1 even if writes are disabled again. A compatible reader with writes disabled can still read existing answers.

## Verification

The independent interpreter under `packages/core/tests/oracle` computes expected answers from rows and knowledge. Differential tests compare those values to compiled SQL. Metamorphic tests check properties such as additivity for a verified key, preservation under partition pruning, empty calendar buckets and the effect of exclusions on funnels.

```sh
KNORIA_ORACLE=1 uv run pytest packages/core/tests/oracle
uv run pytest packages/core/tests/test_definition_premises.py scripts/tests/test_gold_derive.py
```

The two reference-SQL writers in `scripts/gold_derive.py` share a frozen evaluation input. Its original UTF-8 text preserves identical requests when historical runs are replayed. The definition table records which metamorphic relations rely on each named premise. [Evaluation input](../../scripts/gold_inputs/compiler_semantics.ko.txt)
