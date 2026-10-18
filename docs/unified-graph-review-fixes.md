# Follow-up to the two unified-graph/storage reviews

The changes address the direct counterexamples against `5a89e6a1` and the additional
storage, rollback, performance and IAM observations.

| Area | Change and regression evidence |
| --- | --- |
| Attribute privacy | DB-context attributes need literal source support to be visible to source-only readers; the `991 million` counterexample returns no attribute. |
| Cached permissions | All graph queries live under the project permission key and consume abort signals. Document grants have an atomic access epoch, included in the realtime authority fingerprint, including reconnection. |
| Permission cost | A request captures document access once and evaluates documents without I/O. Whole-data readers do not fetch grants. The 1,000-document regression bounds role/scope calls. |
| Later database | Stored entities run through the current deterministic resolver, without extraction calls. Typed candidate hints avoid opening unrelated source artifacts. |
| Declaration identity | Claim ID, collection, path and physical field distinguish declarations sharing a paragraph. Billing and shipping bindings remain separate. |
| Code scope | Version, product, period and issuer columns contribute to scope. Conflicting descriptions remain separate claims instead of last-row overwrite. |
| Frozen connections | A manifest pins mappings and immutable link artifacts. Later approvals do not enter it; current withdrawal, deletion and permission checks still apply. |
| Snapshot/read cost | Snapshots and projections are cached by version/reference/access scope. Immutable manifest inputs are reused, with content fingerprints checked when loaded. Node reads use both source and link membership indexes. |
| Search | Project terms, code labels and aliases are included with their access dependencies. |
| Empty views and pagination | Empty filters retain controls; selected evidence is independent of the neighbor page, with further neighbors available. |
| Publication events | The browser watches graph changes. Committed graph heads emit knowledge events, so an early document-ready event does not strand the view. |
| Failed index follow-ups | Observation, vector retirement and ready notifications run even if graph indexing fails, on initial publication and retry. |
| Storage failures | A bad source specification does not hide healthy sources. Deletion inventory needs no S3 reads and preserves the importing fence. |
| Rollback/defaults | Manifest writes default off. Raw inventory and enabled writers block incompatible rollback targets before mutation; graph jobs/heads require a compatible eraser. |
| Rollback fixtures | Inline CSV, manifest CSV and FileConfig run independently of shell flags. Graphs and grants are produced through their actual services; the prior eraser must remove graph partitions. |
| Mixed answer sections | Different reference basis kinds must use separate sections; the host rejects a mixed section. |
| Structure coverage | Only completely accounted-for structured segments skip model extraction; extra prose and unsupported structure remain in the model input. |
| Browser link cost | Link-pair membership uses a set instead of repeated linear scans. |

The existing DB graph presentation is retained.

## IAM and rollout

The previously proposed MCP permissions remain limited to reading project-graph
artifacts and writing immutable manifest/snapshot artifacts. Snapshot fingerprints
are now checked. Realtime adds only the `revision` attribute to its projected
project-permission reads, to detect document-grant changes; no document body or
grant reason is available to that role.

These are infrastructure code changes for deployment review, not deployed IAM
changes. Follow the reader-first sequence in `source-table-storage-rollout.md`.
Compatibility-test success does not approve rolling back to a release with a known
security defect.

On 2026-10-18 the user explicitly approved the MCP role's `PutObject` access to
`projects/*/project-graph/manifests/*` and `projects/*/project-graph/snapshots/*`,
and `GetObject` access to `projects/*/project-graph/*`. The user also approved this
release or later as the rollback baseline after deployment. This records approval;
it does not claim that IAM or the deployment baseline has already changed.

## Remaining P2 follow-up

- The parent knowledge view includes the selected `focus` or context node in its
  navigable nodes. Integration tests open a list entity with 120 attributes whose
  own node is outside the first neighbor page, then inspect its evidence and next page.
- Search includes stored translated labels, descriptions and aliases for concepts,
  tables, columns, metrics and terms, under the same provenance permissions.
- The rollback source reader explicitly uses the fixture bucket and disables new
  manifest creation; a caller's bucket/writer environment does not select its store.

## Measurement limits

Request-count regressions instrument repository access and exercise the real
storage adapters where applicable. They do not claim production latency from an
in-memory benchmark. Existing corpus quality judgments and production load
measurements remain separate from these correctness regressions.
