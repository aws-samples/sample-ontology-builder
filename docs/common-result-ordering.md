# Result order and display windows

A display cap is part of result selection. Sorting a fetched 1,001-row prefix
cannot recover rows already discarded by the warehouse. QuerySpec already chooses
its rows before the cap. The Direct and Ontop fallbacks now carry an equivalent
private selection contract when their query structure proves the required keys.

## What is preserved

Explicit ORDER BY, LIMIT and OFFSET remain authored selections. The host does not
reinterpret them as a request for its default or remove an inner population slice.
The firewall, scoped knowledge, exclusions, scan budget, model effort, and
QuerySpec planner remain unchanged.

Roles come from query structure and catalog types. Header wording, cell values,
the expected answer, and a numeric column's position are never evidence of a
measure or calendar key. This contract does not add public roles to Direct SQL.

## Defaults with a proof

For a simple grouped result that exposes every group key, the ordinary default is
the first aggregate output descending, then all group keys ascending, with NULLs
last. Direct establishes that shape from the final SQL scope. Ontop uses its
existing shared SPARQL projection analysis and head mapping.
Both writers leave the host this default for supported simple groups when the
question requests no ordering. This includes dates used as categories; a writer's
unsolicited date order would otherwise select different rows. Authored orders
remain preserved rather than being silently removed.

Date type alone does not establish a time axis. A birthday or signup date can be
a category: QuerySpec only uses a latest window when `time_grain` is explicit.
The Direct and SPARQL writer contracts therefore carry an optional `time_axis`
output alias/variable. This field requests the host's default window for a
supported simple group; it is not a description of every time series. `null`
requests no host time window. Simple date categories then use the ordinary
default, while complex time series keep their authored computation and order.
A declared axis must match an actual projected group key with proven temporal
lineage; it is never repaired by guessing a similar alias.

For a valid declared axis, selection is newest first, with the remaining group
keys ascending. The selected rows are displayed in chronological order. The same
`cut_first` SQL primitive used by QuerySpec puts the extra, oldest selected row
first. The application removes that one row and keeps the latest 1,000. This is
not an ascending query followed by LIMIT.

The type proof follows SQL subqueries and CTEs. Native DATE/TIMESTAMP values and
supported temporal operations retain their lineage. Direct SQL can also prove
an explicit temporal cast or literal-format date_parse from a known text column,
including a static substring of it. A raw string, formatting result, constant or
NULL alone is not a time axis. Ambiguous sources are not guessed. When several
date groups are present, the declaration selects one; the server does not choose
by column order. Ontop additionally requires a direct temporal SPARQL binding and
matching RDF datatype; computed SPARQL date labels are outside this proof.

An invalid declared axis fails before SQL execution even for a small result.
The remaining attempt can correct only the declaration, keeping the query
structure fixed. SPARQL structure comparison includes algebra node names:
dictionary equality alone would incorrectly consider SUM and COUNT equivalent.
This writer metadata does not add a field to the public answer or its role schema.

## The private execution contract

`ResultWindow` distinguishes ordinary, latest, and authored selections and records
whether overflow belongs at the beginning or the end,
the display limit, and a canonical hash of the final capped SQL. It is excluded
from stored/model/public JSON and JSON Schema. A dictionary received through JSON
does not become a runtime proof.

The consumer checks the SQL hash and row bound before trimming. A stale or malformed
descriptor fails closed instead of reverting to first-1,000 trimming. Hidden-rule
SQL and its visible counterpart use the same selection; the descriptor follows
the visible SQL that the application assembles.

A latest window cannot be counted by stripping only the outer limit: that would
count its inner 1,001-row selection instead of the full result. The fallback
consumer therefore does not use that count shortcut, and retains the existing
“latest rows shown” reading without claiming a fabricated total.

Authored means the SQL contains a selection, not that the server has proved the
user requested it. Its count shortcut is also disabled. At exactly the display
limit, a neutral note retains visibility of this boundary without claiming that
more rows exist or that the user approved that limit.

## When the shape is not proved

A complete small result can retain the previous behavior. An unordered result
larger than the display cap, or one exactly at a model-authored 1,000-row slice,
is not published as a complete or correctly selected answer.

Direct gets one retry within its existing two-attempt budget to add a deterministic
top-level ORDER BY. The calculation and population must remain structurally
identical. Rewriting SELECT, joins, filters, grouping, LIMIT or OFFSET is rejected.
Ontop returns `result.order_unproved` to its existing fallback. Scan usage from
the discarded execution remains accounted for.

An explicit order on an unsupported shape stays the author's responsibility;
the host does not claim to prove every possible rank or tie-breaking expression.

## Validation boundaries

Tests cover selection before the cap, overflow direction, ties, NULLs, explicit
orders and slices, temporal lineage, hidden rules, and SQL-hash mismatches.
The Ontop assembled path exercises 999, 1,000, 1,001 and 1,100 groups with the real
projection, scope firewall and row-cap wrappers.

The Direct and SPARQL instruction changes require a rendered-request comparison and the
wide synthetic prompt A/B gate. Its new cap-repair branch also needs dedicated
positive and changed-calculation cases; normal first-call comparison alone does
not exercise it. These checks do not replace a later production latency or
refusal-rate observation, and no customer gold is changed to match the results.

The first synthetic wide comparison completed 132 Direct calls before the
explicit-axis correction. A subsequent comparison completed 264 calls
(22 questions, three runs on each side, Direct and SPARQL), costing $2.1235423.
Its existing counters showed no adverse changes, but an independent replay found
36 declarations rejected by the new structural contract. The old counters did
not validate that field, so this run is not a passing gate for the final change.
Both reports are retained. The corrected gate checks the actual producer's
axis contract and requires zero invalid declarations, in addition to the existing
per-question checks. A fresh 264-call comparison passed those checks, with no
adverse per-question change or table-choice move ($2.1818709).

The fixed semantic batch exercised 4,700 rows and seven questions in Korean,
English and Japanese. Independent Counter results and unchanged QuerySpec results
agree on the full group population and selected rows. Actual model SQL, or actual
SPARQL reformulated by the pinned local Ontop, runs through the production path
and local DuckDB port. No gold SQL replaces a model's query.

That batch was 30/42, not a pass: Direct passed 21/21 and SPARQL trends 9/9, but
SPARQL's 12 category answers authored date-ascending orders. These selected the
wrong groups despite preserving the full population. The writer's ordinary
default instruction was then made explicit; the host's preservation of authored
orders did not change.

Only SPARQL was remeasured after that eight-line instruction change. Its new
132-call wide comparison passed with zero invalid axes, adverse case changes or
table-choice moves ($1.1149831). Its 21 new semantic responses all passed
($0.08245105). The earlier Direct wide comparison and 21 semantic passes are
retained because its requests and execution code are unchanged. These are
per-path measurements, not one new combined 42-call run. The earlier 30/42
failure remains recorded ($0.15278285).

Semantic acceptance checks the exact group origin, declared axis, complete
original population and every published date/count row. Each response gets one
provider call with no corrective model call; the original stop reason and usage
are preserved. For these fixed DATE/day fixtures only, an ISO date and an exactly
midnight naive timestamp represent the same date; other times, timezones and
formats fail. Raw cells and representation counts remain in the records.

One launch stopped before any provider call because the measurement script
sorted schema properties while saving a request, changing its serialized wire
form. The stopped plan and its conservative reservation remain recorded. The
replacement verified all requests through disk roundtrip and the real adapter
before its one-shot launch. This was a measurement repair, with no product,
question or gold change.

Three earlier real-model repairs used a scripted first SQL with missing order:
a row listing, a HAVING aggregate, and an authored LIMIT 1000. All three preserved
the original calculation and returned the independently expected 1,000 rows
through a local DuckDB warehouse port. No external warehouse or customer data was
used. These used the earlier writer contract and are retained as historical
evidence. The first wide run cost $1.0053472; those repair checks cost $0.01534555.
The same three repair cases were then measured once with the final writer
requests and execution code. All three passed, preserving the calculation,
population and expected 1,000 rows ($0.01792120; three actual provider calls).
The faulty first SQL was scripted; only its repair was generated by the model.
The compact receipt is `evals/common-ordering-model-summary.json`; full inputs and
responses remain under `docs/local/ci-agent-ready-2026-11-08/common-ordering/`.
All measured data is synthetic. These tests do not estimate production latency
or prove support for every complex query shape.
