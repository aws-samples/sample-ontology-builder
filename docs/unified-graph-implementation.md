# Unified project graph: implementation and review record

The project graph combines stored source knowledge, explicit structure and the
published database snapshot. It does not modify the executable snapshot or promote
document definitions into SQL policies.

## Product behavior

- The original concept map remains the entry point: concept rings, table squares,
  document attachments, zoom, inspector, version history and database model view.
  Documents no longer select a different graph screen.
- Source filters and business/data/API views use that same map. Full lists and
  search are paged across the project. Source-only projects use it without an
  approved database snapshot.
- Detail reads pin the source publication and return its original evidence.
  Applied source mappings and source-context declarations connect to database
  objects without turning those explanations into executable identifiers.
- Document publication updates the derived graph. “Refresh sources” rebuilds the
  index of existing analyses in bounded batches; it does not run extraction again.
  Database changes relink stored source inputs when read against the new snapshot.

## Boundaries and storage

The versioned read model keeps original source IDs, typed observations, scoped
relationships and their proofs. Confirmed identity groups can be withdrawn without
deleting original nodes. Candidate similarity alone does not merge nodes.

Structure parsing preserves literal codes and separates service/version/method/path.
Workbook declarations reuse their Material evidence. Completely covered code rows
and simple API declarations skip extraction; extra columns, incomplete rows and
unsupported API structures remain in model input. The preparation manifest records
the parser version and the exact typed/model segment sets.

Permission filtering precedes grouping, labels, ranking and search. Explicit
document/collection grants supplement the existing whole-data policy. Restricted
database facts do not become visible through a document grant. Deletion, rejection
and grant changes are rechecked on pinned reads and answer publication.

Immutable artifacts hold detailed projections, batched search data and snapshots.
Compressed overviews and independently fenced heads use 32 actual DynamoDB
partition keys. Original-state transaction guards and lease generations stop
superseded workers from publishing. Project erasure includes every graph partition.

MCP and the conversational agent use this same graph contract. The host resolves
answer references and labels source, project-definition and calculation sections
separately. Scoped source answers also retain a restrictive legacy-reader record.

File-source manifests are a separate change. Follow
[the reader-first rollout](source-table-storage-rollout.md); graph deployment does
not remove that ordering requirement.

## Verification and measurement limits

Focused tests cover source-only reads, historical source text, current revocation,
typed structures, literal/scope separation, unchanged mapping reuse, stale workers,
sharded erasure and mixed answer sections. Browser checks cover the existing DB map
with document attachments and a source-only map with paged inspection.

The rollback exercise read 37 record categories through the compatible source-reader
revision, including original source pages and restricted answer records. The fixed
v6 comparison generated the same SQL for all 122 metrics as the production baseline.
The three selected real-model complete/stream/clarify smoke paths passed; this is
not a substitute for the full deployment smoke gate.

The frozen mixed corpus contains seven documents, 231 tables and a v11 snapshot.
The website corpus contains 2,854 documents. Shadow rebuilds preserved original
document/analysis data and produced zero extraction calls, analysis jobs or new
review cases. These tests wrote only a separate local index.

Local shadow read measurements, before overview compression:

| Corpus | First graph | Search | First response |
| --- | ---: | ---: | ---: |
| Mixed documents and database | 5.8 s | 3.5 s | 432 KB |
| Website | 1.4 s | 3.3 s | 126 KB |

These include local projection work and some original artifact reads, but use
in-memory record repositories. They are **not production latency or DynamoDB load
measurements**. The 1,000-page synthetic test additionally asserts at most 60 first
nodes, no detailed source-file reads for that view, bounded responses, batched
search and no review creation. No production corpus was switched by these checks.

## Remaining release acceptance

`scripts/project_graph_review_sample.py` prepares a blind sample from frozen
originals. The prepared sample has 105 pairs spanning all seven mixed-corpus
documents. Its judgments are still empty: a domain reviewer and an independent
reviewer must label it before reporting false-link counts or recovery percentages.
No human-approved accuracy or 90% recovery result is claimed.

Production read latency, concurrent import load, and that human-labeled quality
sample remain release measurements. Operational rollout should compare the
derived index before switching each existing project, retain the original
knowledge and decisions, and use the compatible-reader rollback floor.
