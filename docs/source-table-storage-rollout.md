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

Deploy compatibility reader `7942c72d` across API, workers, steward and operator
tools with `KNORIA_SOURCE_MANIFEST_WRITES` absent or `0`.

Readers accept existing inline records and `source-tables-v1` records. Writes of
existing inline sources stay inline. An already external source stays external even
when the setting is off, including updates and new tables after a rollback.

Save this deployment as the rollback target for the next step.

## Second deployment: enable new writes

The follow-up writer configuration defaults `KNORIA_SOURCE_MANIFEST_WRITES` to `1`
for the deployed API and worker. Set it to `0` to defer activation. Updates and new file/CSV
sources then use immutable manifests. Existing sources do not need re-upload or
reanalysis: their next write publishes the compact representation.

Admission measures the stored head, not the hydrated runtime model. Completion,
failure and retry updates use the same serializer.

After external records exist, rollback must target `7942c72d` or a newer compatible
deployment. A release preceding compatible readers cannot interpret the new
records. Turning the setting off stops converting additional inline sources; it does
not expand external sources back into oversized DynamoDB items.

## Validation

- A frozen MX source contained 231 tables and 3,129 columns; its runtime JSON was
  354,101 bytes. An offline conversion produced a 1,088-byte head with a placeholder
  bucket name, and decoded to the identical runtime model.
- The final item size also includes DynamoDB attribute names and revision metadata.
- Tests cover large sources, upload de-duplication, identical round trips, status
  changes through the compatibility reader, stale writers and corrupt/missing refs.
- Conversion alone performs no data queries, document analysis or LLM calls.
