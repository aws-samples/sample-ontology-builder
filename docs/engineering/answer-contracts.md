# Answer columns, order and limits

A response contains the displayed columns and rows in their final order. A consumer that needs to distinguish a measure from a label can read the optional `Answer.column_schema`. `OntopRun.column_schema` carries the same shape for comparison runs.

```json
{
  "version": 1,
  "columns": [
    {"role": "dimension"},
    {"role": "dimension_label", "of": 0},
    {"role": "measure"}
  ]
}
```

| Role | Meaning |
| --- | --- |
| `dimension` | A grouping value or an output identifying the row. |
| `dimension_label` | The display name for the dimension at the zero-based `of` position. |
| `dimension_kind` | The type of entity represented by that dimension. |
| `measure` | A calculated value that the producing plan identifies as a measure. |
| `unknown` | The producer has insufficient evidence to identify the role. |

The schema has one entry per displayed column. `column_types` describes the data type and `column_readings` controls presentation such as percentages. Roles express the output structure. A numeric measure can still use an incorrect formula.

## Producing and reading a schema

QuerySpec obtains the role from the final logical output. Ontop obtains it from the supported SPARQL projection and translator head. Direct SQL and unsupported Ontop expressions use `unknown`. Supported Ontop shapes include simple grouped aggregates, and multiplication or division of a supported aggregate by a finite numeric constant. A zero divisor, an arbitrary function or arithmetic combining distinct aggregates falls outside this inference.

When a result is projected, `project_schema` updates the positions. Removing a referenced dimension leaves its companion column's role `unknown`. A fallback engine produces its own schema. An old answer without metadata remains readable, and malformed metadata is dropped without changing the cells.

The full JSON and REST response can carry these roles under the same access checks as the answer. Model-facing MCP and agent tool responses omit the schema to keep their result budgets available for answer data. The raw programmatic resource retains it. The independent checker in `scripts/check_answer_roles.py` reads the full response, follows `of`, and returns `UNVERIFIED` if it cannot identify a unique requested output. It never infers the role from a matching expected value.

## Ordering before the display cap

An explicit `ORDER BY`, `LIMIT` or `OFFSET` belongs to the question's selection. A default order must run over the warehouse population before the display cap. Sorting a local preview cannot recover discarded rows.

For a supported simple grouped result exposing all its grouping keys, the ordinary default is the first aggregate descending, then the group keys ascending, with NULLs last. Ontop verifies the projection and head mapping. Direct verifies the final SQL scope. A date-valued category can use this same rule. An explicit `time_grain` in QuerySpec or a supported `time_axis` declared by a fallback writer identifies a chronological axis and permits the latest-window contract. A Direct query that writes its own top-level `ORDER BY` keeps that order, so a `time_axis` declared beside it requests no window and needs no proof. Unsupported expressions and ambiguous keys preserve the authored selection. Direct does not acquire a public measure role through its private ordering analysis.

Non-aggregate listings preserve any proven explicit selection. A tie-breaker can be added only when its key is justified for that result. A source key that would divide a requested group, a hidden sort measure, or a column name that merely sounds like an ID cannot supply that proof. A default window and its SQL select the rows first. The renderer carries the exact chosen rows into the public answer.

## Streaming results

The UI places a completed introduction that arrived before the first result above the result. Explanations and progress received afterward appear below it, keeping a card that is already on screen in place. An answer made of several calculations shows a numbered place for each of them, in the question's order, from the moment the turn's `question_ids` name the parts. A place says what its part asks and whether it is being calculated, calculated another way because the first path did not answer (`tried`), or checked. The settled result fills that place, whichever arrives first. A withheld, stopped or cancelled part has no place, and a single calculation has none either. On a historical read, the client uses the persisted ordering information available for that turn. A recalculation for an available data period exposes the period actually used with the resulting answer.
