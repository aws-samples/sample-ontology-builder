# Identifier migration and verification

A table identifier belongs to a project, source and physical location. A matching table name in two sources can represent different data. Independent entity tables keep their own identity scopes. A child reference can inherit a parent's scope only when the source, verified single or composite key, ordered column pairs, compatible IRI encoding and measured relationship all agree. Conflicting relationships require a decision. Matching strings or high coverage alone cannot establish shared identity.

## Preview and prepare

Deploy a reader for the new knowledge and mapping formats before creating migration candidates. A preview uses current metadata and writes a local report. `prepare` reserves the candidate and records the actual manifest. Use that manifest in every later step. Store reports in a private workspace because they can contain customer identifiers and SQL.

```sh
uv run python scripts/identifier_migrate.py preview "$PROJECT_ID" --by "$OPERATOR" --out "$PREVIEW_FILE"
uv run python scripts/identifier_migrate.py prepare "$PROJECT_ID" --by "$OPERATOR" --out "$CANDIDATE_FILE"
```

Validate the candidate snapshot, ontology, mapping, native metadata and mapping-format artifacts. A running source analysis or a changed source can invalidate the comparison. Even a subsequently discarded candidate can impose a minimum reader version on rollback because its record remains in storage.

## Verify actual source reads

A benchmark case supplies one SQL query or one QuerySpec. The verifier derives coverage from the tables the query actually reads. It reads the baseline, candidate and baseline again to detect changes during comparison. Leading zeros in identifiers and differences in large integers remain significant. Truncation, missing coverage and unexpected differences prevent promotion. An intentional difference needs its expected digest and reason.

```sh
uv run python scripts/identifier_migrate.py verify "$PROJECT_ID" --by "$OPERATOR" \
  --manifest "$MANIFEST" --cases "$CASES_FILE" --max-scan-bytes "$MAX_SCAN_BYTES" \
  --out "$VERIFICATION_FILE"
```

For table-level checks, `scan-plan` reads the current Glue descriptors, columns, partitions and S3 inventory for the supported `AwsDataCatalog`. A dated input uses the latest qualifying physical partition with its full key. A categorical partition can use a nonempty representative. Unsupported inputs, unknown sizes and oversize scans are reported as blocked. `LIMIT 1` restricts the returned row count, while inventory and the scan budget bound what may be read.

```sh
uv run python scripts/identifier_migrate.py scan-plan "$PROJECT_ID" --by "$OPERATOR" --out "$SCAN_PLAN"
uv run python scripts/identifier_migrate.py verify "$PROJECT_ID" --by "$OPERATOR" \
  --manifest "$MANIFEST" --scan-plan "$SCAN_PLAN" --budget-file "$BUDGET_FILE" \
  --max-scan-bytes "$MAX_SCAN_BYTES" --workers 4 --out "$VERIFICATION_FILE"
```

Use one budget file across projects sharing a scan allowance. A pending charge from an interrupted or unconfirmed request requires reconciliation before more work is reserved. The verifier checks the inventory again, resolves each version's table independently and compares column names, order, types and row counts. Arbitrary values from `LIMIT 1` are unsuitable for comparison. A preexisting failure can be recorded only under the verifier's explicit equivalence checks. A new read or schema failure blocks promotion.

## Promote and roll back

To review ambiguous references in a prepared version, list their possible scopes with `references`. Each decision records the source, key columns, expected revision, current basis, reviewer and reason. `unlinked` retains the ambiguity. Use the basis from the same candidate so a changed key or target invalidates the old decision.

```sh
uv run python scripts/identifier_migrate.py references "$PROJECT_ID" --version "$CANDIDATE_VERSION" \
  --by "$OPERATOR" --out "$REFERENCES_FILE"
uv run python scripts/identifier_migrate.py decide-references "$PROJECT_ID" --version "$CANDIDATE_VERSION" \
  --by "$OPERATOR" --decisions "$DECISIONS_FILE" --out "$RECORDED_DECISIONS"
```

Review the actual manifest and verification result, then pass the verification key returned by the verifier. Promotion is bound to the active version, source revision, reference inventory and verification expiry. A forced ordinary version promotion cannot bypass these checks.

```sh
uv run python scripts/identifier_migrate.py promote "$PROJECT_ID" --by "$OPERATOR" \
  --manifest "$MANIFEST" --verification "$VERIFICATION_KEY" --reason "$REVIEW_REASON" \
  --out "$PROMOTION_FILE"
```

Keep a rollback version capable of reading the migration artifacts. Restoration can publish a fresh version when derived references need cleanup. Ordinary restore and rollback checks still verify that the older release can read the mapping format. For changes that do not migrate identifiers, see [Knowledge publication and review](knowledge.md).
