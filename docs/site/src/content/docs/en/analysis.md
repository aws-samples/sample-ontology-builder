---
title: "Database Analysis Pipeline"
description: "How Knoria builds a project's ontology from the tables of a database: it profiles tables, measures joins, interprets them with a model, checks the result against the data and publishes a knowledge version"
---

## Overview

An analysis turns the tables of one source into project knowledge (the project's ontology): what each table and column holds, which columns join, and which metrics can be computed. It goes through the stages Profile, Link, Interpret and Publish in order. Profile samples each table and measures how its values are distributed, and Link compares values to find the columns that join. In Interpret a model (an LLM on Amazon Bedrock) reads what was measured and proposes what the tables and columns mean and which metrics to compute. Publish checks the result against the data and publishes it as a new knowledge version.

The pipeline keeps three kinds of work apart: measuring, interpreting and checking.

| Kind of work | Where | How |
|---|---|---|
| Measuring | Profile, Link and the checks in Publish | SQL that Athena runs against the source (see [Data Sources](./sources.md)). No model takes part |
| Interpreting | Interpret | One model call per table reads the evidence (the captured catalog, the profile and the measured joins) and proposes descriptions, roles and metrics. Publish asks the model once more, only about columns that hold another table's codes under a name that does not say so (see [Verification before Publish](#verification-before-publish)) |
| Checking | Interpret and Publish | Code checks each proposal against the evidence, then against the data. A metric that fails is published as invalid, and a rule or a join left in doubt is kept for a person to review. A metric is never repaired silently |

The result is a new knowledge version (see [Knowledge](./knowledge.md)). An analysis starts in one of three ways.

| Start | Who | Notes |
|---|---|---|
| Connecting a source or importing files | The person connecting | The first analysis starts by itself. It waits while a documentation review is pending (see [Source Context](./sources.md#source-context)) |
| **Analyze again** (**Start analysis** for a source not analyzed yet) | An editor | `POST /projects/{project_id}/sources/{source_id}/analyses`. Answers 409 while the source's files are being imported or another analysis of the source is running |
| **Rebuild candidate on current knowledge** | An editor who sees all of the project's data | Repeats only the publish stage of the earlier run that made a candidate version (a version that waits for a person's review), over the knowledge that is active now, the version questions are answered on (see [Publish](#publish)) |

---

## End-to-End Flow

One analysis is one execution of the Step Functions state machine `Analysis`. Its states call the `AnalysisWorker` Lambda function, except the graph load, which calls `GraphLoader`.

```
Analysis  (one execution per run; the execution name is the run ID)
  ├─ republish = true → Republication branch (see Publish)
  └─ Pipeline
       Prepare           load the catalog as last captured, write each table's input
         ↓
       ProfileTables     Map state, 8 tables at a time
         └─ Profile      one table per invocation
         ↓
       Link              up to 2 rounds
         ↓
       InterpretTables   Map state, 16 tables at a time
         └─ Interpret    one model call per table
         ↓
       Publish           up to 5 rounds: check, merge, save the version
         ↓
       LoadGraph         load the version's graph
         ↓
       Finalize          record the run as succeeded

       an error that no state catches → RecordFailure → AnalysisFailed
```

| Item | Value |
|---|---|
| Run ID | `analysis-<YYYYMMDDHHMMSS>-<6 hex>` |
| State machine timeout | 2 hours |
| `AnalysisWorker` function | 15-minute timeout, 4,096 MB memory, 4 GiB ephemeral storage. Each state passes an `action`, for example `prepare`, `profile`, `link`, `interpret`, `publish`, `finalize` or `fail` |
| `GraphLoader` function | 10-minute timeout, 2,048 MB memory, in the isolated subnets of the graph VPC |
| Concurrency | 16 tables at a time in `InterpretTables`. Only 8 in `ProfileTables`: for a connected warehouse the profile queries run in the Athena account that owns the data, and this leaves room under that account's limit on concurrent queries |
| Run files | Under `projects/<project_id>/sources/<source_id>/analyses/<run_id>/`: `profiles/<database>.<table>.json`, `relationships.json`, `interpretations/<database>.<table>.json`, `references.json` (what the columns left unconfirmed were read to refer to, with the words that say so) |

---

## Profile

Profile measures each table (its row count, the values and statistics of each column, and its sizes) and writes the result to a profile file. Link and Interpret start from this profile. Profile reads one table per invocation, runs a fixed set of queries and counts the bytes each one scans.

| Step | What it reads | Rule |
|---|---|---|
| Partition choice | The table's partition list from the catalog (Glue `GetPartitions`), without a scan | A partition key is temporal when every one of its values is a date or time, such as `2024-05-31`, `20240531`, `202405` or `2024-05-31 10`. The profile is pinned to the newest temporal value. Other partition keys are read whole |
| Row count | `count(*)` of the pinned partition | Parquet and ORC answer it from file metadata |
| Sample | About 5,000 rows spread over the partition | `TABLESAMPLE BERNOULLI` at `100 × 5,000 × 1.2 / rows` percent with `LIMIT 5000`. A partition of at most 5,000 rows is read whole |
| Column statistics | Per column: non-null count, distinct count, up to 250 distinct values and the 5 most frequent values | One query reads every column as text. The 250 values are chosen in MD5 order, so samples of the same value domain agree across tables. Empty values and values longer than 100 characters are not listed |
| Few-valued columns | Columns whose values were all listed and number at most 40 | Read over the whole pinned partition, to find rare values that the sample missed |
| Columns that a code's values differ in | Columns of 2 to 12 values, against the columns that only some of the sampled rows hold a value in | One query over the whole pinned partition counts, for each value of a code, how many of its rows hold each of those columns. A value is kept with the columns that all its rows leave empty and those that all its rows hold, where another value's rows do the opposite and the counts would come about by chance less than once in ten thousand. At most 10 GiB of a table is read for it |
| JSON text | Text columns where at least 80% of sampled values open a JSON object | Their fields are found in a sample of up to 5,000 rows, from up to 40 values per column chosen by hash and one more value for each key these do not hold (up to 20, the keys most rows hold first): at most 80 fields, 4 levels deep. Each field is then profiled like a column |
| Sizes | Bytes per partition and per column | The catalog's `totalSize` or an S3 listing, and the footers of the 4 largest Parquet or ORC files in each of the newest 3 partitions |

The columns that a code's values differ in tell apart values that nobody explained. Say a column of sales holds `R` and `T`, and no document says what they are. If all rows of `T` have no hall and no auctioneer, and a document says that an online sale has neither, the model that writes a question down can tell which one is the online sale. It is a count of the data and is shown as one: no value is given a meaning by it.

Columns of a complex type (`array<`, `map<`, `struct<`, `row(`) are not profiled. When a profile query fails, the set of columns is split in half and asked again until the columns that cannot be read are isolated, within 24 queries per table.

| Status | On screen | Meaning |
|---|---|---|
| `profiled` | Done | Every column was read |
| `partial` | Some columns | Some columns could not be read. The model is told that they are unreadable |
| `failed` | Failed | The table could not be read. The cause is recorded when it lies outside the data: `access.denied` or `engine.busy` |
| `skipped_budget` | Over budget | Only on older runs. The current pipeline never skips a table for the budget |

---

## Link

Link finds the columns that join and measures every candidate in the data, whatever its origin. No model is called in this stage. Of the two tables of a join, this page calls the one whose key values are unique the parent, and the one that refers to that key the child.

```
Profiles of every table
  ↓  candidate columns: key-like values, a parent side whose values are unique
  ↓  compare value sets: exactly when small, through a hash sketch when large
  ↓  keep pairs that share enough values
  ↓  measure in Athena: matched rows and rows per key, in both directions
  ↓  judge from the counts
relationships.json: join, shared_domain or failed
```

| Origin of a candidate | Example |
|---|---|
| Sampled values | The values of `rental.customer_id` are contained in `customer.customer_id` |
| Catalog comments | A column comment such as "Foreign key to store.store_id" |
| Source documentation | A key declared in confirmed source context (behind the deploy switch `KNORIA_SOURCE_CONTEXT`) |
| File structure | The `_parent_id` of a JSON child table and the `_record_id` of its parent |

| Rule | Value |
|---|---|
| Candidate column | Text or integer type, mean value length at most 40, at most 50% of values with a space, fewer than 90% dates, more than one value |
| Values not compared | No-value markers, and values held by too many of the candidate columns, such as 0, 1 or Y: more than 3% of the candidate columns (a limit of at least 4 and at most 25 columns). A value that looks like an identifier is still compared, and so are the text codes that are a table's own key (a list of ports), toward that table |
| Parent side | Its values must be unique: at least 98% in the sample, then counted in the data |
| Large value sets | A hash sketch read over the whole partition (the values whose hash falls below a threshold; the threshold is the same in every table, so the same values are picked in whichever column holds them): at most 4,096 values per column, 11 columns per query |
| Candidate threshold | At least 50% of the child's values found in the parent, and at least 3 shared values. At least 90% for a pair that only a short name (`hlr` for `haulier.hlr_no`) or such a list of codes suggests, and at most 500 of these pairs per run |
| Composite keys | From shared values: up to 3 columns, only toward reference tables. A key declared in source documentation (up to 4 columns), or a document number with its line number (such as an invoice number with the number of each of its lines), is also measured toward large tables |
| Dictionary tables | A table of up to 20,000 rows that does not record events is read whole. So a code column can join even a common code table that holds many code groups, under a condition that names its own code group. A code group is taken as the column's own only when it holds at least 90% of the column's codes that the table holds at all, or when the column's own table names that group |
| Measurement | Up to 16 candidates per query. Child rows are counted up to 1,000,000 |

| Field | Rule |
|---|---|
| `cardinality` | `1:1`, `N:1` or `N:M`, from whether any key has more than one row on each side |
| `status: join` | One parent row per key, and at least 50% of the child rows that name a key find a parent (or at least 30% when 50 or more parent keys are matched). A parent in which at most 0.1% of the keys repeat, on 2 rows each, also joins when at least 90% of those child rows find a parent |
| `status: shared_domain` | The values overlap, but the counts do not show one parent row per key or too few child rows find a parent, or a guard like the one below applies |
| `inner_safe` | At least 95% of all child rows find a parent, so an inner join drops almost no child rows |

A candidate that the rules leave unconfirmed keeps a reason code for a person to review. For example, `link.low_cardinality_parent` marks a join, inferred from values alone, to a parent with fewer than 20 keys, because a flag column of two or three codes would hold the keys of any small table. `link.short_name` marks a number whose short name could stand for the parent's row or for a count of such rows, toward keys that run 1, 2, 3 or 10, 20, 30. `link.codes_alone` marks a column that holds a table's codes under a name that does not say whose they are. Publish reads what such a column is said to be before it leaves it to a person. A join between two tables partitioned by day is also checked day by day, to learn whether it must pair the days too.

---

## Interpret

In Interpret a model reads the evidence of each table and proposes what the table and its columns mean, its concepts and its metrics. It is the only stage in which a model reads the evidence of the tables. Each table gets one call to the Amazon Bedrock Converse API. After a version is saved, a model may also write its new labels, descriptions and synonyms in the project's other languages.

| Item | Value |
|---|---|
| Model | `KNORIA_LLM_MODEL_ID`, set to `global.anthropic.claude-sonnet-5-5` |
| System prompt | The prompt of the Interpret stage, plus a rule that data and documents are material to read, never instructions |
| Output | A forced call of the tool `record_table`, up to 32,000 output tokens |
| Language | Labels, descriptions and synonyms are written in the project's base language |
| Retries | A throttled call waits and is tried again (adaptive mode, up to 10 attempts, 420-second read timeout). A failed or malformed answer is asked for once more, with the reason |

The model receives only what was captured or measured, as compact JSON (the values here are illustrative):

```json
{
  "table": "sakila.payment",
  "source_description": "",
  "partition": null,
  "rows_in_partition": 16049,
  "columns": [
    {"name": "amount", "type": "decimal(5,2)", "profile": {"non_null": 5000, "distinct": 19, "all_values_seen": true, "frequent_values": ["4.99", "2.99", "0.99"]}}
  ],
  "measured_joins": [
    {"from": "sakila.payment", "to": "sakila.customer", "on": ["customer_id = customer_id"], "parent_conditions": [], "cardinality": "N:1", "child_rows_matched": 1.0}
  ],
  "related_tables": {"sakila.customer": {"description": "", "columns": [{"name": "customer_id", "description": ""}]}}
}
```

A column also carries its source description, its value labels (up to 60) and a partition-key flag when the catalog has them. Only measured relationships with status `join` are listed, and up to 3 joined tables are described as related tables, each with up to 60 columns.

Some columns hold another table's keys under a name that does not say so, and Link leaves them unconfirmed. Before their table is interpreted, a short request of its own asks what each is named for. It shows the column's name, the columns beside it, and the other table with a few of its values. The model writes out the words the name is short for, then what the other table lists, and then says whether they are the same thing. The request is made twice. Where both answers agree that the column is named for that table's things, the interpretation receives the table under `keys_held` and the column's label and description name it. Otherwise the table is interpreted as if the other one had never been shown, and the pair waits for a person. A table without such a column gets no extra request.

A column can also name an earlier row of its own table, such as the number of the record that this one repeats or replaces. No other table holds those keys, so Link has no pair of tables to compare. It checks such a column against its own table instead, with one query. Every value must be the key of another row, always one with a smaller key, and some rows must have no value. The two rows must also hold the same value in at least one column in which a row and the neighbor of the row it names seldom do. That last check rules out quantities, floors, positions in a list and other tables' numbers, which are keys of this table only because every list starts at 1. A column that passes is asked about by its name in the same way, together with what was measured. Where both answers agree, the interpretation receives it under `own_rows`, and its label says which earlier record the number belongs to. Up to 4 columns of a table are checked, and none for which the query would read more than 2 GiB.

The model's answer has four parts: the table, its concepts, its columns and its metrics.

| Part of the answer | Fields |
|---|---|
| Table | `label`, `description`, `role` (`event`, `snapshot`, `dimension`, `dictionary`, `other`), `grain`, `grain_columns` |
| Concepts | `name`, `label`, `identifier_columns`, `synonyms` |
| Columns | `column`, `label`, `description`, `role` (`identifier`, `code`, `dimension`, `measure`, `time`, `attribute`, `other`), and optional fields such as `name_of`, `synonyms`, `unit`, `excludes_rows_when`, `outcomes`, `empty_means`, `source_values` and `time_sense` |
| Metrics | `name`, `label`, `description`, `synonyms`, `aggregation` (`sum`, `count`, `count_distinct`, `avg`, `min`, `max`, `median`, `p90`, `p95`, `p99`), `target_column`, `filters`, `time_column`, `divide_by`, `denominator_scope`, `unknowns`, `unexpressed_conditions`, `forbidden_by` |

For example, a metric proposed for `payment` (shortened):

```json
{"name": "payment_amount", "label": "Payment amount", "aggregation": "sum", "target_column": "amount", "filters": [], "time_column": "payment_date"}
```

Knoria compares the answer with the evidence before it is stored. Among its checks:

| Check | A problem when |
|---|---|
| Columns | A named column does not exist in the table |
| Aggregation | `sum` or `avg` targets a column that is not numeric |
| Time column | It does not hold time, or it only records when the row was written, changed or loaded |
| Filter values | A filter names a value that is not among the values of a column whose values were all listed |
| What the model itself reports | A condition that the metric's definition cannot express (`unexpressed_conditions`), or a documented warning against the use (`forbidden_by`), which must be a quote found in the texts the model was given |

A problem is recorded as an issue on the interpretation. A metric with an issue is published with status `invalid` and its problems.

---

## Verification before Publish

Publish first assembles the source's knowledge from the catalog, the profiles, the relationships and the interpretations. It then checks that knowledge against the data with aggregate queries and query plans.

| Check | What it runs | Result |
|---|---|---|
| Metrics | `EXPLAIN` of each metric's SQL, which plans the query without reading data. A filter value that the profile never showed is counted in the newest partition | The metric is `valid`, or `invalid` with its problems |
| Row keys | Rows against distinct keys in the newest partition, for the stated grain (what one row stands for) plus the temporal partition keys. Up to 5 key candidates are tried | `key_verified` on the table |
| References said in words | A column that Link left unconfirmed only because its name does not say which table it refers to. A label that is the parent key's own, word for word, names the parent. For any other label a model reads the labels and descriptions of the column, of its table and of the tables whose keys it holds, twice. The parent stands only when both readings name the same table and copy words that are really in the text of the column or its table | A join (`by_reading` when the model read it), if at least 90% of the rows that hold a value find exactly one parent row, as counted in the data. Otherwise the pair still waits for a person. No column to read, no model call. `KNORIA_READ_REFERENCES=0` at deployment turns off this reading and the one of names before a table is interpreted |
| Concept identifiers | The same count for columns said to identify a concept when they are not the row key | The claim is kept only if the columns are unique |
| Exclusion rules | How many rows a proposed rule would leave out of the newest partition | A rule that would leave out more than 5%, or one on a reference table, becomes a proposal for a person |
| Partition lag | How far each date of a table's rows is from the dated partition the row sits in, in one pruned query per partitioned table over its newest 14 partitions | A lag per date column |
| Time semantics | How a snapshot table's metric columns move across up to 7 pairs of consecutive partitions | `event` (events in a period), `state` (a state as of a day), `cumulative` (a total to date) or `unknown`. Never guessed from a column name |
| Kept and edited metrics | After the merge, metrics kept from the active version or changed by a person's edit are checked again | Same verdicts as for metrics |

The key check of `payment` has this shape. The key holds when the two counts are equal: no value repeats and none is missing.

```sql
SELECT count(*), count(DISTINCT CAST("payment_id" AS VARCHAR))
FROM "sakila"."payment"
```

- A check that the engine rejects because of its load is asked again, 3 tries in all. If it is still rejected, the item is marked `unverified` and the finding of the previous version is kept until the next analysis counts it.
- No step after the checks may redefine a metric. A metric whose definition changed after it was verified is published as `invalid`.

---

## Publish

After the checks, Publish merges the source's fresh knowledge into the project's active knowledge (the knowledge version questions are answered on) and saves the result as a new version.

```
Fresh knowledge of this source (assembled and checked)
  ↓  merge over the active version: other sources stay as they are
  ↓  replay people's recorded edits: they win where both speak
  ↓  check again what the merge or an edit changed
  ↓  save snapshot.json, ontology.ttl, mapping.ttl, the graph modules, ontop-metadata.json
Knowledge version: active or candidate
  ↓
LoadGraph → Finalize
```

Whether the new version becomes active at once or waits as a candidate for a person's review is decided by rule.

| Situation | The new version is |
|---|---|
| The project has no knowledge yet and every table was read | Active |
| The project has no knowledge yet and a table could not be profiled or interpreted | A candidate (`analysis.first_version_incomplete`) |
| It differs from the active version only in measurements: row counts and sizes, newest and earliest partitions, unverified marks, proposals that wait for a person, coverage figures | Active |
| Anything else differs, for example the tables of a newly connected source, a changed description, a new join or metric | A candidate (`analysis.semantic_review`) |
| The source documentation or the catalog changed while the run was going | A candidate (`source_context.stale`) |
| The knowledge is unchanged | No version is made |

If another change makes a newer version active while the run is publishing, the merge is done again over that version: 3 tries in all, then the run fails.

The version list marks a candidate as **candidate · awaiting review**. An editor who sees all of the project's data applies it with **Apply** or discards it with **Discard**. Its graph is loaded only when it is applied (see [Knowledge Graph](./graph.md)). A candidate made from an older active version cannot be applied, because the changes made since then are not in it. In that case, **Rebuild candidate on current knowledge** starts the republication branch (`RepublishFirst`, `RepublishSaved`, `LoadRepublishedGraph`, `FinishRepublication`), which repeats the publish stage of the candidate's run over the knowledge that is active now. It makes a new candidate and never an active version.

![The Changes dialog with a candidate version awaiting review and what applying it would change](../assets/knowledge-review.png)

---

## Rounds, Deadlines and the Scan Budget

### Rounds and Deadlines

Link and Publish can need more time than one 15-minute invocation, so each runs in rounds: one worker invocation per round.

```
Round n
  ├─ the outcome of each query is kept under the run (link-reads.json, publish-reads.json),
  │    except one that the engine rejected because of its load
  └─ less than 330 s of the invocation left before a query → stop and return {"continue": true, "round": n + 1}
       ↓
Round n + 1
  ├─ runs the stage again from its start
  └─ answers each kept query from storage: none runs twice, none is billed twice
```

| Limit | Value |
|---|---|
| Link rounds | 2. A link that is still unfinished fails the run with `analysis.link_unfinished` |
| Publish rounds | 5. A publish that is still unfinished fails the run with `analysis.publish_unfinished` |
| One analysis query | Stopped after 240 seconds |
| Reserve before a query | 330 seconds: the 240-second query limit plus 90 seconds |
| Reserve before the final work of Publish | 300 seconds of the invocation left, and memory use below 70% of the function's memory |
| Optional measurements | Scope coverage (of the rows inside a default filter, the scope applied when a question names none, the share that finds a partner along each join) may take 600 seconds over all rounds, relationships that reach one row (described below) 600 seconds, metric definition pairs (pairs of metrics that may be two definitions of one figure, counted and compared) 1,200 seconds. None is needed to publish, and none measures anything new in the last round |
| Steps after the version is saved (such as writing in the project's other languages) | Each needs 120 seconds left, and none of them fails the run |
| One worker invocation | 15 minutes |
| The state machine | 2 hours |
| A run still recorded as running | Read as failed with `job.deadline_passed` after 2 hours 10 minutes, so the source can be analyzed again or deleted |

### Scan Budget

The scan budget is a reference line for how much data one analysis scans. Every analysis query reports the bytes it scanned, and the run adds them up by stage. A run that goes past the budget reports it. The budget does not cut an analysis short, because a cut-short analysis would publish less knowledge.

| Item | Value |
|---|---|
| Default budget | 1 TiB per run |
| Per-source budget | 10 GiB to 10 TiB, set by an owner in **Source settings** under **Analysis budget** |
| Stages counted | `profile`, `link`, `publish`, `semantics`, shown together as **Scanned / budget** |
| Profile, Link and the publish checks | Counted, never stopped. A run past its budget shows the amount with the note "the analysis still reads everything" |
| Semantics measurements | Capped at 50% of the budget in all: time semantics, scope values (which code value's data each of several tables of the same structure holds), row identities (whether rows whose identifier column is empty can be told by another identifier of the same concept), scope coverage, relationships that reach one row and metric definition pairs, among others. Each query gets a byte cap. The cap is counted apart from the other stages, so a run can scan more than its budget |
| Inside that cap | Time-semantics queries may use half of it. A quarter of it is held back from the scope-value queries for the measurements made later on the merged knowledge. Of what is left when they start, relationships that reach one row may use half, and metric definition pairs have the rest |

Where two tables have several relationships of the same number of joins, publishing follows every row of the first table along each of them, by the comparisons a question joins by. Those that reach the same row from every row, or none, are kept as one relationship: a question that names none of them is answered by one and asks nothing back. It is the one a document's rule names, where a document says which. The answer says so, with the number of rows compared and the day of the analysis, because rows added later were not compared. One row on which they part, a key that repeats (or repeats but for a condition, unless the condition is the code group of a dictionary), or too few rows reached to tell leaves them apart, and a question is asked which one it means. The closest tables are read first. What was read before is not read again while the relationships and the files of its tables are known to have stayed as they were. That is known only of a table without partitions whose files are listed whole (at most 1,000), so two tables of which one is partitioned, has more files or is of a JDBC source are read again by every analysis. For knowledge that an older version published, `uv run python scripts/knoria_ops.py same-rows <project_id>` reads them without an analysis, and `--apply` makes the result the active version.

---

## Re-analysis

**Analyze again** runs the whole pipeline for one source: every table is profiled, linked and interpreted again. What carries over is decided by the merge and by replaying people's edits.

| Item | On a re-analysis |
|---|---|
| Other sources | Their tables, joins and metrics stay as they are. Only this source's knowledge is replaced |
| A table whose profile or interpretation failed in this run | What the active version knows of it is kept, with its joins to tables that still have the columns |
| A published metric | Keeps its definition, unless it was published as `invalid`: then the new reading replaces it. A model does not answer the same way twice, and a metric must not change its meaning because the analysis ran again |
| A different definition of a published metric | Kept beside it as a proposal once two consecutive successful analyses find it, unless a person declined that definition before. Only metrics that are new are added outright |
| A published concept | Keeps its name. A new name for the same columns becomes a synonym |
| A published single-column join that this run leaves unconfirmed | Stays published if it covered at least 99% of its child rows, or, where the only doubt is that the column's name does not say which table it refers to, if at least 90% of the rows that hold a value still find their parent. Its coverage is the one this run measured. The doubt is kept beside it for a person to decide |
| People's edits | Applied again over the new analysis. An edit that no longer applies is skipped and named on the run (`skipped_edits`) |

By the rule under [Publish](#publish), a re-analysis that changes only measurements becomes active by itself, and one that changes meaning waits as a candidate.

---

## Progress and Failure Handling

The source screen shows a run in stages, and the publish stage in steps. Each step stands for one phase of the work. The analysis continues when the progress dialog is closed.

| Stage on screen | Phases | Unit counted |
|---|---|---|
| Queued | The run is recorded and the execution is starting | |
| Profiling | `profile` | Tables |
| Finding relationships | `link` | Queries |
| Interpreting | `interpret` | Tables |
| Checking and publishing | `assemble`, `partition_lag`, `verify_metrics`, `verify_keys`, `time_semantics`, `scope_values`, `verify_exclusions`, `verify_identities`, `row_identities`, `verify_changes`, `definition_pairs`, `publish` | Queries (`assemble` and `publish`: the version) |
| Done | The run ended | |

A step is `running`, `waiting` (its round paused), `completed` or `failed`. The phase `scope_coverage` is measured during publishing but is not written as a step in this release. `GET /projects/{project_id}/sources/{source_id}/analyses/{run_id}/progress` returns the steps, the run's deadline, the state of the published version (`none`, `candidate`, `active`, `superseded`, `discarded`, `unknown`) and of its graph (`none`, `pending`, `ready`, `failed`). A failure to report progress never fails the work.

![The Analysis tab of a source while an analysis runs: the stages, the counts and Scanned / budget](../assets/analysis-progress.png)

| Failure | What happens |
|---|---|
| One table's profile crashes | `ProfileFailed` records the table as failed, and the other tables go on |
| A profile fails for a cause outside the data (`access.denied`, `engine.busy`) | The run fails with `analysis.profiles_refused` and nothing is published, so no knowledge is built on tables that were not read |
| One table's interpretation crashes or fails twice | A crash is recorded by `InterpretFailed`, a second failed answer by the Interpret step itself. At publish the table keeps what the active version knew |
| Link or Publish does not finish within its rounds | The run fails with `analysis.link_unfinished` or `analysis.publish_unfinished` |
| A run fails before its version is saved | Nothing is published. The active knowledge stays as it was |
| An error after the version was saved | The run is recorded as succeeded with the error kept, because its knowledge was published |
| The graph load fails | It is tried up to 3 times, then recorded on the version. It does not fail the analysis |
| The execution cannot be started | The run fails with `job.start_failed` |
| Any other error | `RecordFailure` records the run as failed with the error |
