# File-source storage rollout

File sources keep a small DynamoDB head. Immutable S3 objects hold table
specifications and each complete set of import states. Runtime callers still receive
the same fully populated `Source` model; table IDs, columns, types and import inputs
do not change.

The source head is independent of table count. Specifications de-duplicate upload
information and are reused across status updates. State changes write a new object.
Only a successful source revision check publishes those references; a losing writer
cannot replace the current states. Missing, changed, foreign or incomplete manifests
fail explicitly rather than producing an empty source.

## First deployment: compatible readers

Deploy the reviewed release across API, workers, steward and operator tools with
`KNORIA_SOURCE_MANIFEST_WRITES` absent or `0`. The source reader was introduced in
`7942c72d`; that historical reader-only commit is not the approved rollback target
for this release.

Readers accept existing inline records and `source-tables-v1` records. Writes of
existing inline sources stay inline. An already external source stays external even
when the setting is off, including updates and new tables after a rollback.

Save this reviewed deployment as the rollback target for the next step.

## Second deployment: enable new writes

The deployed default remains `KNORIA_SOURCE_MANIFEST_WRITES=0`. After compatible
readers are deployed everywhere and older Lambda work/AgentCore sessions have
finished or been replaced, explicitly set it to `1`. Updates and new file/CSV
sources then use immutable manifests. Existing sources do not need re-upload or
reanalysis: their next write publishes the compact representation.

Admission measures the stored head, not the hydrated runtime model. Completion,
failure and retry updates use the same serializer.

The user approved raising the operational rollback floor on 2026-10-18: after this
release is deployed, use this release or a later reviewed compatible release.
Do not use `b7b0fec2`, `e7864ccf`, or the historical reader-only commit as that
deployment's rollback baseline. Register the deployed commit as the rollback
baseline when deployment completes.

Turning the setting off stops converting additional inline sources; it does not
expand external sources back into oversized DynamoDB items.

`rollback_to` checks raw source inventory before discarding candidates or deploying.
Missing S3 specifications cannot bypass this check. It also refuses an incompatible
target while manifest writers are enabled, even before the first external source.
Graph heads or unfinished graph jobs additionally require a target whose eraser
handles the `PROJECT_GRAPH#` partitions. Source-reader compatibility alone does not
establish graph-erasure compatibility or approve a release with known defects.

## Validation

- A frozen MX source contained 231 tables and 3,129 columns; its runtime JSON was
  354,101 bytes. An offline conversion produced a 1,088-byte head with a placeholder
  bucket name, and decoded to the identical runtime model.
- The final item size also includes DynamoDB attribute names and revision metadata.
- Tests cover large sources, upload de-duplication, identical round trips, status
  changes through the compatibility reader, stale writers and corrupt/missing refs.
- Conversion alone performs no data queries, document analysis or LLM calls.
- `rollback_check` always writes inline CSV, external CSV and external FileConfig
  fixtures using the test bucket, independent of shell settings/file-upload flags.
- Erasure inventory reads source metadata without S3. A failed specification is
  shown as unavailable for that source; healthy sources remain readable, and a
  metadata-only failure record cannot overwrite the source.
