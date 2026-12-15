# Evaluating answers

Use reference questions to check a knowledge change or a release against the results a reader should receive. Give each case a reference SQL query, the intended interpretation, and a reference date if the question uses a relative period. An independent reference written by the data owner gives the strongest basis for reporting execution accuracy.

## Run a reference set

The operator CLI reads JSON Lines. Generate a reference sheet from the question list, ask the data owner to supply the reference SQL, and run it against the project.

```bash
uv run python scripts/knoria_ops.py gold-sheet questions.json --out gold.jsonl
uv run python scripts/knoria_ops.py evaluate PROJECT_ID gold.jsonl --out results.json
```

| Case field | Meaning |
| --- | --- |
| `id`, `question` | A stable case ID and the original question. |
| `gold_sql` | One read-only SELECT. Cases without reference SQL are listed as `no_gold` and excluded from the scored denominator. |
| `gold_by` | Who wrote the reference. Use `customer` for the customer's data team. |
| `as_of` | The calendar date on which to interpret the question. |
| `notes` | The reference author's assumptions, such as exclusions or the definition of revenue. |

Keep customer questions, warehouse identifiers, reference SQL and result files in a private location. The repository ignores `docs/local/` for local evaluations.

## Read the report

The report records the QuerySpec, Ontop and Direct results separately. The cascade columns show what the application would serve and which engine supplied it. A correct fallback contributes to overall accuracy. Report QuerySpec accuracy separately when measuring the compiler path. Include the denominator, the reference author and the number of unanswered cases.

Compare values and duplicate counts across matched columns. Apply ordering when the reference requires it. An extra label or a different SQL spelling can produce the same answer. Inspect mismatches involving ties, rounding or different data snapshots before attributing them to a calculation error.

## Reproduce a result

Keep the question, clarification replies, reference date, knowledge version and data scope with the run. Record the engine and model settings too. Replaying a saved specification checks compilation against that input. Running the user conversation again also exercises interpretation, clarification and path selection. Record the two measurements separately.

A replay preserves each source's identity and the versions available for the original question, including availability checks made before SQL generation. Tables with the same name on distinct sources must resolve to the original source.

## Validate a knowledge change

The evaluation workbench groups related failures, proposes a change and validates it against examples kept out of proposal generation, previously passing questions and affected cases. Review gains and regressions under the same data, scope, question revisions and scoring rules before applying a candidate. The [evaluation guide](../site/src/content/docs/en/evaluation.md) describes the checks, permissions and review workflow.
