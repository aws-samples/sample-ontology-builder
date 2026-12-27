---
title: "Knowledge Model and Versions"
description: "What project knowledge (the project's ontology) holds, how each version is stored and published, and how people change it"
---

## Overview

Knoria builds an ontology of each project's data from three kinds of sources: databases, documents and concept definitions. The product calls it the project's knowledge. The knowledge holds what Knoria has learned about one project's data: what each table and column is, how tables join, what each metric computes, and what the project's own words mean. Every question is answered against one knowledge version, and the answer shows which one (**Knowledge v{N}**).

Knowledge is stored as numbered, immutable versions. One version is one snapshot written as JSON, with the same content published as an ontology in RDF (OWL and SKOS, with an R2RML mapping; see [Knowledge Graph](./graph.md)). One version per project is active, and questions are answered on the active version. Nothing edits a version in place: an analysis, a change a person applies, a translation round (one pass of the job that writes the knowledge's words in its other languages) and a restore each publish a new version.

```
analysis run, applied change sets, translation round, or restore of an earlier version
  ↓
prepare and check → claim v{N} → write the version's files → move the active pointer
```

| Item | Value |
|------|-------|
| Source of truth | `snapshot.json`. The RDF files and the graph in Neptune are derived from it (see [Knowledge Graph](./graph.md)) |
| Storage | S3 under `projects/{project_id}/knowledge/v{NNNN}/`. Version records and the active pointer (which names the active version) are in DynamoDB |
| Ways to change it | An analysis or a translation round (`applied: "automatic"`), or a person's approval (`applied: "approved"`) |
| Unknown fields | A field written by a newer release is kept as stored, so a release that is rolled back loses nothing |

How an analysis produces a snapshot is described in [Analysis](./analysis.md). This page covers the knowledge model, the versions and the changes people make.

---

## What a Knowledge Version Holds

| Part | Snapshot fields | Content |
|------|-----------------|---------|
| Tables | `tables` | Physical name, label, description, `role` (`event`, `snapshot`, `dimension`, `dictionary`, `other`), what one row stands for (`grain` and `grain_columns`), the row key and whether it was counted unique (`key_columns`, `key_verified`), partition keys, newest partition, measured sizes |
| Columns | `tables[].columns` | Type, label, description, `role` (`identifier`, `code`, `dimension`, `measure`, `time`, `attribute`, `other`), synonyms, unit, sample `values` and a label for each value (`value_labels`), the share of the sampled rows that hold no value (`empty_share`), for each value of a code the columns that its rows always leave empty and those they never do (`value_fills`), a row exclusion rule (`excludes_rows_when`: rows that hold this value are left out of every figure from the table, as with a flag for test users) |
| Joins | `joins` | Child and parent table, column `pairs`, `cardinality` (`N:1` or `1:1`), measured `coverage` (share of child rows that found their parent), `inner_safe` (at least 95% of child rows find a parent), `parent_unique` (the parent's key repeats nowhere in the whole parent table) |
| Metrics | `metrics` | One aggregation over one table. See [Metrics](#metrics) |
| Concepts and relations | `concepts`, `concept_relations`, `relation_types`, `individuals` | Business concepts with the columns that identify them (`identifiers`), the tables and columns where they appear (`bindings`), broader concepts (`broader`), relation types, the relations between concepts, and named individuals (particular things that definitions speak of by name) |
| Terms | `terms` | The project's own words: `term`, `meaning`, what it points at (`refers`: a table, a column, some of its values), synonyms, and an optional structured definition (`structure`) |
| Code domains and code sets | `code_domains`, `code_sets` | Dictionary tables read as code lists (each code and its name), and named sets of codes that belong together |
| Value meanings | `value_observations`, `value_decisions`, `value_resolutions`, `no_value_marker` on a column | What a special value means (`valid_code`, `missing`, `not_collected`, `not_applicable`, `unknown`) and the value written in place of NULL |
| Source context | `source_context` | The approved revisions of the source context (documents that describe the data, attached to a source) that the version was built with (the feature is behind the deploy switch `KNORIA_SOURCE_CONTEXT`) |
| Edits | `edits` | The changes people applied, in order. Each later analysis replays the corrections among them, so a correction outlives a re-analysis |

In the web app, table roles are shown, in the order of the values above, as **Events**, **Daily state**, **Reference data**, **Code dictionary** and **Other**, and column roles as **Identifier**, **Code**, **Category**, **Measure**, **Time**, **Attribute** and **Other**.

![The Tables tab of a source: the columns of a table grouped by role](../assets/knowledge-detail.png)

The excerpt below shows a snapshot for the Sakila DVD rental sample. It is abridged: bookkeeping fields such as `source_id`, `created_at` and `analysis_runs` are left out.

```json
{
  "project_id": "PROJECT_ID",
  "base_language": "en",
  "version": 12,
  "tables": [
    {
      "id": "sakila.rental",
      "database": "sakila",
      "name": "rental",
      "label": "Rentals",
      "role": "event",
      "grain": "one row per rental",
      "grain_columns": ["rental_id"],
      "key_columns": ["rental_id"],
      "key_verified": true,
      "columns": [
        { "name": "rental_id", "type": "int", "role": "identifier" },
        { "name": "rental_date", "type": "timestamp", "role": "time" },
        { "name": "customer_id", "type": "int", "role": "identifier" }
      ]
    }
  ],
  "joins": [
    {
      "id": "sakila.rental->sakila.customer:customer_id",
      "child_table": "sakila.rental",
      "parent_table": "sakila.customer",
      "pairs": [["customer_id", "customer_id"]],
      "cardinality": "N:1",
      "inner_safe": true,
      "coverage": 1.0,
      "parent_unique": true
    }
  ],
  "metrics": [
    {
      "id": "sakila.rental.rental_count",
      "name": "rental_count",
      "label": "Rentals",
      "table": "sakila.rental",
      "aggregation": "count",
      "target_column": null,
      "filters": [],
      "time_column": "rental_date",
      "status": "valid"
    }
  ],
  "terms": [
    {
      "term": "premium film",
      "meaning": "A film whose rental rate is 4.99",
      "refers": [{ "table": "sakila.film", "column": "rental_rate", "values": ["4.99"] }]
    }
  ]
}
```

:::note
The example uses readable table ids (`database.table`). A snapshot with `identifier_format: "scoped-v1"` gives each table an opaque id (`table_` followed by 32 hex digits) and keeps the physical names in `database` and `name`.
:::

---

## Metrics

A metric is one aggregation over one table: in the example above, the number of rentals, a count of the rows of the rental table. Its id is the table id followed by the metric name.

| Field | Meaning |
|-------|---------|
| `aggregation` | `sum`, `count`, `count_distinct`, `avg`, `min`, `max`, `median`, `p90`, `p95`, `p99` |
| `target_column` | The column aggregated, `null` for a count of rows. Without a target only `count` is allowed. `sum` and `avg` need a numeric column |
| `filters` | Conditions that always apply to the metric, each `column`, `op`, `value` on a column of its table. Operators: `=`, `!=`, `in`, `not in`, `>`, `>=`, `<`, `<=`, `between`, `like`, `not like`, `is null`, `is not null` |
| `time_column` | The business time column that a period in a question is applied to, `null` when the analysis could not tell |
| `divide_by` | The id of another metric of the same table: this metric is a ratio over it. The denominator must exist, be on the same table and not be a ratio itself |
| `time_semantics` | What the number represents in time, as measured: `event` (events in a period), `state` (the state of each day), `cumulative` (a total up to that day), or `unknown` when it could not be told |
| `status`, `problems`, `unverified` | The validity verdict, below |

### Validity

Validity is the verdict on whether a metric can be run. Before a version is published, each metric's SQL goes through the query engine's `EXPLAIN`, which plans the query without reading data. A filter value that the profile sample of the analysis never showed is counted in the newest partition.

| Verdict | Stored as | When |
|---------|-----------|------|
| Valid | `status: "valid"`, no `problems` | The engine can plan the SQL, and every filter value that had to be counted was found |
| Invalid | `status: "invalid"`, `problems` listed | A definite problem: the plan fails, a filter value is absent or of the wrong type, the denominator is missing |
| No verdict | `unverified` holds the engine's reason | The engine did not accept the check query because of a transient failure. The status is the previous version's verdict for the same SQL, or `invalid` when there is none. The next analysis checks again |

`valid` means the metric can be run. It does not say the definition is the one the business means: that is a person's judgment, supported by [evaluation](./evaluation.md). Only valid metrics are offered when a question is read.

When a person edits metrics, the changed ones (at most 12 in one apply) are verified the same way before the version is published. A definite problem refuses the apply with `knowledge.edit_invalid`.

---

## Versions

One knowledge version holds the whole knowledge as of one moment, and its content does not change once it is published. This section describes the files a version is stored as, how a version is published, what a candidate waiting for review is, and how to go back to an earlier version.

### Files of a Version

Every version writes its files under `projects/{project_id}/knowledge/v{NNNN}/`.

| File | Content |
|------|---------|
| `snapshot.json` | The snapshot. The query compiler reads this file |
| `ontology.ttl` | The ontology in RDF: concepts, tables, columns, terms and metrics |
| `mapping.ttl` | The R2RML mapping from tables to RDF |
| `graph-modules.json` | The manifest of graph modules (the pieces the graphs are split into), read by the graph loader, which loads the graph into Neptune |
| `ontop-metadata.json`, `mapping-format.json` | What Ontop (the optional engine that translates SPARQL into SQL) needs to translate without a database connection, and the mapping format number |
| `evidence.json` | The evidence ledger: for each definition, whether a document or a person supports it |
| `reference-normalization.json` | Written only when publishing removed stale derived references (see the last section of this page) |

### Publishing

Publishing turns a snapshot into a new version. A publish names the version its change started from as `replaces`, and it goes ahead only while that version is still the active one, so two publishes at the same time cannot write over each other.

```
publish (snapshot, origin, applied, replaces)
  ├─ the active version must still be `replaces`      (else the publish is refused as a conflict)
  ├─ prepare: normalize references, derive concepts, validate
  ├─ same content as the active version               → no new version is made
  ├─ claim v{N}                                       (a second publish of the same number stops here)
  ├─ write the files
  └─ candidate → the pointer stays; otherwise the pointer moves from `replaces` to v{N}
```

A version record carries where it came from.

| Field | Values |
|-------|--------|
| `status` | `published`, `candidate`, `discarded` |
| `applied` | `automatic` or `approved` |
| `origin` | An analysis run id, `change:{id}` (one per applied change set), `restore:{n}`, `translate:{languages}`, `identifier-migration:{id}`. Other operations write their own, such as `source.removed:{source_id}` when a source is deleted |
| `base_version` | The version it was made from |
| `graph_loaded`, `graph_error`, `graph_quality` | The result of loading the version's graph into Neptune, and the summary of its quality check |
| `decisions` | Who applied or discarded a candidate, when and with what reason |

A release refuses to read or overwrite a version whose `schema_version` is newer than it understands, so a rollback leaves newer knowledge as it is.

### Candidates

A candidate is a version that waits for a person's review. It is a complete version, but the active pointer does not point to it, so questions keep being answered on the active version until the candidate is applied. An automatic publish (one made without a person's approval) is kept as a candidate when it would change anything other than measurements in the active knowledge, when the analysis was started for review only, when a first analysis could not read every table, or, for a source with a source context, when that context or the source's catalog changed while the analysis ran. Measurements are fields such as row counts, partition ranges, byte sizes and open proposals.

On the **Knowledge graph** screen, the version list marks a candidate as **candidate · awaiting review**, and its **Changes** dialog has the buttons **Apply** and **Discard**. Both need an editor who reads the whole data. Applying records a reason, reads the impact review first (the preview of what the change would alter, described below) and moves the pointer only if the candidate was made from the version that is active now. If other versions were published while it waited, **Rebuild candidate on current knowledge** starts a job that builds a new candidate over the active version, with people's edits replayed. The job repeats the data checks, and the new candidate is reviewed and applied separately.

### Going Back

**Go back to v{N}** publishes an earlier published version again as the newest (`origin: "restore:{n}"`), so going back is itself a version and can be undone the same way. It needs an editor who reads the whole data, and it is refused when that version names tables of a source that has since been deleted.

![The version list of the Knowledge graph screen: a candidate awaiting review, the current version and the earlier versions](../assets/knowledge-version-list.png)

![The Changes dialog of an earlier version, v11, with its changes and the Go back to v11 button](../assets/knowledge-versions.png)

---

## How People Change Knowledge

A person does not edit a version directly either. An edit or a proposal first goes into a change set, and when it is applied after an impact review, it is published as a new version.

```
Edit on the Knowledge graph screen, or a proposal
  ↓
Change set (pending)     POST /projects/{project_id}/knowledge/changes
  ↓
Impact review            POST /projects/{project_id}/knowledge/impact
  ├─ what the change reaches (tables, columns, joins, metrics, terms, concepts)
  ├─ earlier questions compiled again on the changed knowledge
  ├─ results compared for the questions whose SQL differs
  └─ impact_token
  ↓
Apply                    POST /projects/{project_id}/knowledge/changes/{change_id}/apply
  ├─ base_version and impact_token must still match
  ├─ changed metrics are verified
  └─ a new version is published (origin "change:{id}", applied "approved")
```

### Change Sets

A change set groups the changes that are reviewed and applied together. It holds typed changes (the API accepts 1 to 100 in one set), a title, its author and its `status` (`pending`, `applied`, `discarded`). All of its changes apply in order or none do. There are 36 kinds of change.

| Target | Kinds |
|--------|-------|
| Tables and columns | `table.update`, `column.update` |
| Row rules | `exclusion.set`, `exclusion.reject`, `row_identity.add`, `row_identity.remove` |
| Metrics | `metric.add`, `metric.update`, `metric.remove`, `proposal.accept`, `proposal.reject`, `definition.decide`, `definition.undecide` |
| Terms | `term.add`, `term.update`, `term.remove` |
| Joins | `join.add` (needs `KNORIA_JOIN_WRITES=1`), `join.remove` |
| Concepts and relations | `concept.add`, `concept.update`, `concept.remove`, `concept.merge`, `concept.bind`, `concept.unbind`, `relation_type.add`, `relation_type.remove`, `relation.realize`, `relation.unrealize`, `individual.add`, `individual.remove` |
| Code sets | `code_set.attach`, `code_set.detach` |
| Words in another language | `form.set` |
| Table families (groups of tables alike in structure) | `family.partitioned` (a deployed install refuses it) |
| Business meanings (a person's decision that several items name one business meaning) | `meaning.link`, `meaning.unlink` (need `KNORIA_MEANING_WRITES=1`) |

On the **Knowledge graph** screen, an edit goes into a draft with **Add to changes**. An editor opens **Review and apply** and applies with **Apply (v{N})**. A viewer uses **Review and propose** and **Send proposal**, which leaves a pending change set under **Changes waiting to be applied** for an editor. Roles are described in [Security](./security.md).

**Define a concept** drafts a definition from one sentence, for example "Dormant customers are customers with no rentals in the last 90 days". Nothing is stored until the person confirms the draft, which then becomes a `term.add` change. How the sentence is read, what a definition holds and how questions use it are described in [Concept Definitions](./definitions.md).

### Impact Review

The impact review shows, before a change is applied, what applying it would alter: the knowledge items the change reaches, and whether past questions would be answered differently. Every apply reads the impact review first.

| Part | What it shows | Limit |
|------|---------------|-------|
| **What it reaches** | Each table, column, join, code list, concept, relation, relation type, metric and term the change adds, removes, changes or affects (**New**, **Gone**, **Changed**, **Affected**) | 80 entries shown, the total is counted |
| Past questions read again | The saved query plan (the QuerySpec) of each earlier question is compiled on the knowledge before and after: same, may answer differently, can no longer answer, newly answered | Of the newest 300 questions, those answered through a QuerySpec, one per wording |
| **Results compared** | For questions whose SQL differs, both queries are run and the results compared | 6 questions, within 20 seconds |
| `impact_token` | A digest of the project, the base version, the changes and the sources' revision (the same inputs give the same value, and any difference gives another). It shows that the review is still current. It is not an authorization | |

Questions marked **Confirmed** or **Reference question** are compared first. The review recompiles saved plans without calling a model.

![The impact review of a candidate version: what it changes and affects, the past questions read again and the results compared](../assets/knowledge-review.png)

### Apply

An apply sends the `base_version` and the `impact_token` of the review it read. The API refuses it when either has moved.

| Refusal | Meaning |
|---------|---------|
| `knowledge.base_moved` | The knowledge changed after the review. Read the impact again on the current version |
| `knowledge.impact_stale` | The changes or the sources are not the ones reviewed |
| `knowledge.review_conflict` | Two change sets applied together write the same item differently |
| `change.busy` | Another apply holds the change set (a claim lasts up to 5 minutes) |
| `knowledge.edit_invalid` | A changed metric failed verification |

Several pending change sets can be applied together (`POST .../knowledge/changes/apply`, up to 100 ids, oldest first) as one version. Applied changes are appended to the snapshot's `edits`, and each later analysis replays the corrections among them over what it finds (a term is kept as it is and needs no replay).

---

## Proposals That Wait for a Person

Nothing that changes a published definition is applied without a person. Such a change waits as a proposal, and where it waits and how it is decided depend on where it came from.

| From | What waits | Where | Decision |
|------|------------|-------|----------|
| Re-analysis | A different definition of a published metric, after two consecutive successful analyses find it | `proposed` on the metric | `proposal.accept` or `proposal.reject`. A declined definition is not proposed again |
| Re-analysis | A row exclusion rule that the analysis proposed and the checks did not apply, or a measured "no value" marker (a value written in place of NULL) | `proposed_exclusion`, `proposed_no_value_marker` on the column | `exclusion.set` or `exclusion.reject`, `column.update` |
| Re-analysis | A change of meaning to the active knowledge | A candidate version | **Apply** or **Discard** |
| Documents | Definitions (terms, concepts, relation types) that a person selects in the review of a folder import, or adopts in the **Knowledge review** workspace, described below (see [Documents](./documents.md)) | From a folder import, a pending change set whose origin starts with `collection:`, shown as **From a document**. From the **Knowledge review** workspace, change sets kept with the decision until it is applied | Apply needs an editor who reads the whole data |
| A conversation | A term a person taught in a conversation (described below) | A pending change set with origin `conversation:{conversation_id}` holding one `term.add`, shown as **From a conversation** | Apply or discard |
| **Knoria AI** | Changes that the knowledge chat proposed and a person sent with **Send for review** (see [Agents](./agent.md)) | A pending change set with origin `chat:{chat_id}`, shown as **Proposal** | Apply or discard |

A re-analysis replaces what is known about its own source and keeps the rest. A metric of a table that still exists keeps its published definition, and only new metrics are added outright.

A term is taught in two ways: by ticking **Keep what "{term}" means in the knowledge** when replying to a question Knoria asked back (`remember: true` on the reply), or by **Yes, propose as knowledge** on a meaning an answer assumed (`POST .../questions/{question_id}/remember`). Until an editor applies it, the term is used for the questions of the person who taught it. After that, everyone's questions use it, except for members kept to part of the data who may not read every document that the model may have read (see [What a Model Writes](./security.md#what-a-model-writes)).

When an editor discards a document proposal, **Hide this proposal while its premises stay the same** (with a reason) keeps it from being proposed again while the document and the related knowledge stay the same. Hidden proposals can be reopened.

---

## Review and Evaluation before Applying

Two readings stand between a proposed change and the active knowledge: the impact review and the reference evaluation. A reference question is a question saved in the project with the checks its answer must pass. The impact review is shown wherever a change is reviewed. When a reference evaluation was run for the same changes, the impact review shows it under **Reference evaluation for these changes**.

| Reading | Question it answers | How |
|---------|---------------------|-----|
| Impact review | Does the change alter what saved questions compute? | Recompiles saved query plans and compares results. No model is called |
| **Reference evaluation for these changes** | Do the project's reference questions still pass? | Answers the selected reference questions again from their natural-language wording, before and after the change, which calls the model |

A reference evaluation is optional. When one was run for exactly the reviewed changes (the same `impact_token`), its result binds the apply: the apply must name that run, the run must have finished, a case that regressed (went from passing to failing) or changed its answer must be reviewed in the evaluation first, and cases that did not pass must be acknowledged. An apply that does not meet these conditions is refused (`evaluation.stale`, `evaluation.running`, `evaluation.review_required`, `evaluation.unverified`). The codes are listed in [Evaluation](./evaluation.md).

A held question is one an editor confirmed or one a reference question was saved from. Applying a candidate version or a knowledge review decision is refused with `knowledge.held_answers` when a held question would break, or when its changed query is not shown to return the same result (the results differ or could not be compared), unless the editor acknowledges it.

:::note
The **Knowledge review** workspace is where people decide, case by case, on the definitions that documents, analyses and chat proposals produce. It reads a registry of observations, candidates (candidate definitions, not candidate versions) and review cases. A decision on a case is `adopt`, `reject`, `separate`, `defer` or `reopen`. Adopting prepares change sets, which are applied on the same impact review. The other decisions are recorded at once. The deploy switch `KNORIA_KNOWLEDGE_REVIEW_MODE` (`legacy`, `observe`, `review`; default `legacy`) controls what is registered automatically: with `observe` or `review`, definitions from analyzed documents and from analyses are registered. With `legacy` they are not. With `review`, the definitions of a folder import and a chat proposal that the registry can review are decided there, and no pending change set is made for them.
:::

---

## Languages

A project lists its knowledge languages, the base language first. The supported languages are Korean (`ko`), English (`en`) and Japanese (`ja`). An analysis writes each item's words (such as its label and description) once, in the base language (`base_language` on the snapshot). These are the base words. The words in another language are called forms: the same item's words in that language, kept under `i18n`.

| Item | Words that have forms |
|------|-----------------------|
| Table, relation type | Label, description |
| Column, metric, concept, term | Label, description, synonyms (at most 8) |
| Concept relation | Label |

Each form records its `origin` (`generated` by the model or `edited` by a person) and a `basis`, the digest of the base words it was written for. The digest is how a later change to the base words is detected.

- Missing forms are written by a translation job after an analysis publishes, a change is applied, a version is restored, a candidate version is applied, or a language is added. It works in batches of 40 items (one model call each) for at most 8 rounds, and each round that writes forms publishes a version with origin `translate:{languages}`.
- A person writes a form with a `form.set` change (**Other languages** in the item's editor). Generation never writes over an edited form.
- When the base words change, a generated form is dropped and written again. An edited form is kept and marked `needs_review`, shown as **Base wording changed: check again**.

Identifiers, code values and the text a document quotes are never translated. A metric's computation, a table's columns and a concept's bindings exist once, in every language.

---

## Reference Integrity at Publish Time

The items of the knowledge refer to each other: a ratio metric names the metric it is divided by, and a relation type names the two concepts it connects. Reference integrity means that every such reference points at an item the knowledge holds, and it is checked at every publish.

Every publish, and every preview of an apply (such as the impact review), runs the same preparation: references are normalized, where each concept appears and how concepts relate is derived again from the tables, keys and joins, language forms are settled, and then the references and the IRI names of the result (the identifiers that name each item in the knowledge graph) are checked.

Normalization removes derived records that no longer match the metrics and writes what it removed to `reference-normalization.json`. Examples are a definition pair whose metric is gone (a definition pair records two metrics that count the same thing on different tables, side by side, for a person to decide between), and a proposed or declined definition that names a metric no longer present. Validation then refuses a snapshot in which a reference still points at something missing. The API returns the refusal as HTTP 422 with a code.

| Code | Refused when |
|------|--------------|
| `knowledge.missing_concept` | A relation type names a domain or range concept the knowledge does not hold |
| `knowledge.missing_term` | A defined concept (a term with a structured definition) uses, or is a kind of, a concept that does not exist, or a named individual belongs to one |
| `knowledge.missing_denominator` | A ratio metric's `divide_by` names no metric |
| `knowledge.invalid_derived_reference` | Derived references disagree with the current metrics even after normalization |
| `knowledge.rdf_identifier_collision` | Two tables, joins, metrics, terms, relations or code domains would get the same IRI |

Earlier versions are not rewritten. When one is read, a ratio whose denominator is missing is shown with a `knowledge.missing_denominator` problem instead.
