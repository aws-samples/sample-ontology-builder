**Retrieval audit fixture**

Synthetic flight/airport knowledge, based on the existing review prompt fixture.
Korean labels and explicitly paired English/Japanese forms describe the same objects.
The small state code domain is synthetic. No customer records or questions are included.

The four cases contain manually authored required metrics, columns, role joins and
column-scoped code values. They test whether the final fitted catalog retains that
information; they do not claim answer accuracy.

`model_tables` are hand-authored synthetic picks, explicitly marked
`model_tables_origin: synthetic_fixture`. No live model was called for these picks.

The audit forces the linked-detail path to compare retrieval methods on this small
fixture. It separately records that normal production would not need linking at this
size. Production table selection, prompts and clarification behavior are unchanged.

Run from the repository root:

```sh
.venv/bin/python scripts/retrieval_audit.py \
  --snapshot scripts/tests/fixtures/retrieval_quality/snapshot.json \
  --cases scripts/tests/fixtures/retrieval_quality/cases.json \
  --most 1 --out /tmp/retrieval-audit.json
```
