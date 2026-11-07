# Ontop result ordering — 2026-11-06

An unordered Ontop answer could return a different first category from QuerySpec.
Sorting rows after retrieval would not fix the first 1,001 rows of a larger result:
the SQL must order the complete result before the display cap selects rows.

The initial change was at the SQL projection boundary, after mapping expansion
and before the existing scoped runner applies its cap and firewall. The later
calendar-window extension also adds the private writer field described below.
Model effort, candidate selection, permissions, and the scan budget are unchanged.

## Ordering rules

- Existing native `ORDER BY` is repeated on the outer head projection. Sort keys
  are mapped through exposed native columns, aliases, ordinals, or supported
  expressions. Direction and NULL placement are preserved. The native query,
  including its own ordering, DISTINCT, grouping, and nested LIMIT/OFFSET, stays intact.
- For ordinary grouped SPARQL aggregates without an explicit order, the first
  projected measure is descending, followed by every projected group key ascending.
  NULLs are last. A numeric dimension is still a group key, not a measure, and a
  second measure is not used to break ties.
- Ordinary scalar listings use their projected keys ascending.
- A grouped result with a writer-declared `time_axis`, a matching proven native
  DATE/TIMESTAMP key, every group key projected, and no authored order or slice uses the latest-window contract in
  `common-result-ordering.md`. It selects the newest 1,001 rows before displaying
  them chronologically; the first overflow row is removed before publication.
  The SPARQL binding, head datatype, and native SQL lineage must all agree.
  The field requests a host window for this supported shape; complex time series
  leave it null and retain their authored computation and order. Simple date
  categories without a declaration use the ordinary default. A date datatype
  or catalog role never implies that the question asks for a time series.
- A default is applied to the actual head-projected values, including their
  conditional NULLs and numeric values whose RDF serialization had cast to text.
  For the ordinary default, the native top-level slice moves above this pointwise
  projection, after the default order. Nested slices do not move. A declared
  calendar axis with an authored slice receives neither a calendar window nor
  a replacement ordinary default.
- The original runner then adds or tightens the outer SQL cap. Nothing sorts a
  fetched, truncated Python result.

The SPARQL ordering decision is read once and shared by executed SQL and the
counterpart used to check rules hidden from the reader. Both still go through
the existing scope and SQL validation.

## Deliberate limits

An explicit order which cannot be safely expressed from exposed native values is
an unreadable head projection, not an excuse to guess an order. In particular,
an unexposed subquery or a volatile expression is not recomputed. An exposed
alias of such an expression can be ordered without recomputing it.

The ordinary default does not guess rules for aggregates with HAVING, nested
SPARQL selections, set operations, computed group keys, unknown RDF datatypes,
or scalar aggregates with no groups. The calendar default also excludes textual
date labels and authored LIMIT/OFFSET. Several date groups require an explicit
choice of one axis; none is selected by position. Existing explicit
ordering remains available for these queries.

Unsupported shapes and older translators without a head may still return a
complete small result through their existing native SQL path. If an unproved,
unordered result reaches the display cap, the path returns `result.order_unproved`
instead of publishing an arbitrary subset. Its scan usage is retained. It may
then fall through to the existing Direct path.

`OntopProjectionUnread` counts each attempt that cannot preserve the projection
or explicit ordering, including attempts whose later fallback succeeds. This is
a dimension-free Count metric in the installation's existing namespace; it
contains no SQL, question, project or caller identity. Observe its Sum after
deployment, alongside existing question and failure metrics. A missing metric
before the new producer is deployed is not evidence of zero refusals.

## Local evaluation contract

The separate local six-suite checker now compares unordered results by explicit
dimension keys, or by a duplicate-preserving bag when complete expected rows
exist. Rank questions retain ordering assertions. It rejects missing or duplicate
keyed rows and mismatched values rather than accepting any matching number.

The fiscal-year clarification case allows a clarification, while an answered
result must still satisfy its recorded numeric gold. Existing fixtures with only
one keyed expected value remain partial checks; full expected tables were not
inferred from model answers. Canonical files were backed up with hashes before
the edits. The local patch, regressions, and receipt regrade are recorded under
`docs/local/ontop-order-2026-11-06`.

## Initial verification

Core and application tests cover more than 1,001 groups, numeric group keys,
multiple group keys, ties, NULL measures, conditional head values, explicit
directions and ordinal keys, DISTINCT, native and nested slices, and volatile
expressions. Application tests use real mapping expansion, the SQL cap, and the
scope firewall with a hidden exclusion rule.

The Ontop/SPARQL regression selection passed 182 tests. The regular lint gate
passed, including strict mypy on 231 files, API types, TypeScript and formatting.
Offline request comparison reports no change in the five measured model paths.
No plan compiler module changed.

Those measurements predate the explicit calendar-window writer contract.
The later Direct/SPARQL request changes and their validation are documented in
`common-result-ordering.md`; the original no-request-change result does not
apply to that extension.

The saved category example's actual SPARQL identifies one measure and one group
key, both matching its existing SQL output aliases. Its old SQL had a 1,001-row
limit without an order. No native head was stored with that receipt, so this
structural check is not reported as a real warehouse execution of the new path.

The local checker has 17 regression cases. Regrading saved deployment receipts
changed 57/58 to 58/58 solely through the authorized fiscal-year clarification.
The earlier unordered category receipt also passes its named-category check.
This is a regrade of saved results, not a new model or warehouse evaluation.
