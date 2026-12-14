---
title: "Features"
description: "A tour of what Knoria does, from the three sources of the ontology to the answers on it, with a link to the page that describes each part"
---

## Overview

Knoria builds an ontology of a project's data from three kinds of sources (databases, documents and concept definitions) and answers questions on it. The ontology ties the business concepts and the relations between them to the tables, columns, joins, metrics and terms of the data. This page walks through the features in this order: projects and roles, the three kinds of sources, the ontology built from them, the questions asked on it, and the agents and MCP. Each section says what the feature does, lists its main points and links to the page that has the details.

![A project in Knoria: a conversation with answers](../assets/main-screen.png)

Every screenshot in this documentation is drawn from made-up data: an online shop that does not exist.

| Group | Feature | Details |
|-------|---------|---------|
| Projects | Projects and roles | [Security](./security.md) |
| Databases | Connecting data | [Data Sources](./sources.md) |
| Databases | Database analysis | [Database Analysis Pipeline](./analysis.md) |
| Documents | Document analysis | [Document Analysis](./documents.md) |
| Concept definitions | A concept defined in one sentence | [Concept Definitions](./definitions.md) |
| Ontology | Knowledge and the knowledge graph | [Knowledge Model and Versions](./knowledge.md), [Knowledge Graph](./graph.md) |
| Ontology | Reviewing knowledge changes | [Knowledge Model and Versions](./knowledge.md) |
| Ontology | Search | [Search](./search.md) |
| Ontology | Languages | [Knowledge Model and Versions](./knowledge.md) |
| Questions | Asking questions | [Question Answering](./answering.md), [QuerySpec Compiler](./queryspec.md) |
| Questions | Evaluation | [Evaluation](./evaluation.md) |
| Agents and MCP | Agents | [Agents](./agent.md) |
| Agents and MCP | MCP | [MCP](./mcp.md) |
| Agents and MCP | Real-time notifications | [Real-time Notifications](./realtime.md) |

Of the groups in the table, databases, documents and concept definitions are the three kinds of sources. The project page lists them under **Sources** too. What Knoria builds from them is the project's ontology, which the product calls its knowledge.

---

## Projects and Roles

A project is the unit everything belongs to: its data sources, its documents, its knowledge versions, its questions and its reference questions (questions registered to evaluate the answers).

- A project is created with a name, a description and its knowledge languages (the languages the names and descriptions of its knowledge are written in). The person who creates it is its owner
- There are three roles, viewer, editor and owner, and they are per project. A viewer reads, asks questions and proposes knowledge changes. An editor also changes sources and knowledge, applies changes and runs evaluations. An owner also deletes the project or a source, lists the members and sets a viewer's data scope
- An owner can keep a viewer to part of the data, and that part is the viewer's data scope: some tables, without some columns, or only some rows. The scope cuts the knowledge the model is shown and is checked on every SQL statement. Except for sources read through an Athena connector and S3 Tables, the AWS session that runs the query is also held to those tables by an STS session policy
- This release has no screen or API that adds another member to a project, so the only member the product records is the owner who created the project

> Details: [Security](./security.md)

![The project list](../assets/projects.png)

---

## Databases

The tables of a database are the first kind of source. A project connects them, and an analysis turns them into knowledge.

### Connecting Data

A data source is a set of tables that a project reads. A connected warehouse is read where it is: every query runs in Athena in the account that owns the data, through an IAM role that the account controls.

- The **Connect data** dialog offers the AWS Glue Data Catalog, S3 Tables, a relational database (PostgreSQL, MySQL, SQL Server or Redshift, through an Athena connector), other Athena connectors, and a file upload
- A catalog in another AWS account is read through an assumed role with a per-project External ID
- Uploaded CSV and JSON files become Parquet tables in a Glue database that Knoria owns
- Documents that describe the data (schema workbooks, glossaries) can be attached as source context, and the analysis then interprets the tables with their descriptions. Only the descriptions a person has reviewed are used

> Details: [Data Sources](./sources.md)

![The Connect data dialog](../assets/connect-source.png)

### Database Analysis

An analysis turns the tables of one source into project knowledge. It measures with SQL, interprets with a model, and checks each proposal against the data before it publishes.

```
Prepare → Profile → Link → Interpret → Publish → LoadGraph → Finalize
```

- **Profile** reads a sample of about 5,000 rows and per-column statistics for each table
- **Link** finds the columns that join and measures every candidate in the data. No model takes part
- **Interpret** makes one model call per table, which proposes descriptions, roles and metrics from the measured evidence
- **Publish** checks metrics, keys and rules against the data, then merges the result into the project's knowledge as a new version
- A version that changes only measurements, such as row counts or the newest partition, becomes the active version (the one questions are answered on) by itself. One that changes meaning, such as a description, a join or a metric, waits as a candidate for a person to apply or discard

> Details: [Database Analysis Pipeline](./analysis.md)

![The progress of an analysis](../assets/analysis-progress.png)

---

## Documents

Documents are the second kind of source. Knoria reads them alongside the data warehouse: a model reads each document segment by segment (a segment is a page, a slide, a sheet range or a like piece), and what it reports is kept only when its quoted evidence is found in the segment's text.

- **Add documents** takes single files, a folder, or the pages under one start URL of a web site. A folder is kept as one document collection, and each import of it makes one version of the collection
- PDF, Word, PowerPoint and Excel files, Markdown, text, HTML and images are read. Audio and video recordings are transcribed with Amazon Transcribe
- Entities (the named things a document mentions), relations, definitions and rules are extracted, each with the quote that supports it
- Document entities are linked to the concepts, terms, tables, columns and metrics of the knowledge
- For a person who may read all of the data, an answer shows what the documents say about its calculation

> Details: [Document Analysis](./documents.md)

![The Documents page with a document open: its definitions and rules, with the quoted evidence highlighted](../assets/documents.png)

---

## Concept Definitions

Concept definitions are the third kind of source. A person writes a business concept in one sentence, such as "Dormant customers are customers with no rentals in the last 90 days", which no analysis can read from a column because it is a decision of the business.

- **Define a concept** interprets the sentence against the tables with one model call and draws the draft as a picture: the table, the conditions on its columns, the rows that must or must not exist in another table, its relations, and the words no column expresses
- Nothing is stored until the person confirms the draft. It then becomes a knowledge change that is reviewed and applied like any other
- Code, with no model, infers how definitions relate: which is a kind of which, which two say the same, and which contradicts itself
- A question that uses a defined concept is counted by its definition. Code adds the conditions, and a part the data cannot decide refuses the question
- The definitions can be downloaded as ontology: OWL classes and SHACL rules

> Details: [Concept Definitions](./definitions.md)

![The Define a concept window: a sentence laid out as a picture against the data](../assets/define-concept.png)

---

## Ontology

What the three kinds of sources produce is the project's ontology. The product and this documentation call it knowledge.

### Knowledge and the Knowledge Graph

Project knowledge is what Knoria has learned about one project's data: what each table and column is, how tables join, what each metric computes, and what the project's own words mean.

- Knowledge is stored as numbered, immutable versions. One version is active, and every answer shows the version it was computed on
- A table has a role (events, daily state, reference data, code dictionary) and so has a column (time, identifier, code, category, measure, attribute)
- The knowledge graph is this knowledge written as a graph. Each published version is written as an ontology (OWL and SKOS, with an R2RML mapping) and kept beside one graph per analyzed document, so that document entities link to concepts, terms, tables, columns and metrics. The graphs are loaded into Amazon Neptune
- The graph is a derived view, and the source of truth is each version's knowledge snapshot. SQL is always compiled from that snapshot, not from the graph
- An earlier version can be restored

> Details: [Knowledge Model and Versions](./knowledge.md) and [Knowledge Graph](./graph.md)

![The Tables tab of a source: the columns of a table grouped by role](../assets/knowledge-detail.png)

### Reviewing Knowledge Changes

An edit to knowledge never applies on its own. It goes into a change set (edits that are reviewed and applied together), and an impact review shows what the change would alter before anyone applies it.

- On the **Knowledge graph** screen an edit goes into a draft with **Add to changes**. An editor applies the draft with **Review and apply**, and a viewer sends it as a proposal with **Review and propose**
- The impact review lists what the change adds, removes, changes or affects. It compiles the saved plans of earlier questions on the knowledge before and after, and for questions whose SQL differs it runs both queries and compares the results
- A concept definition passes the same review before it takes effect
- Applying publishes a new knowledge version. An apply is refused when the knowledge moved after its review was read
- A term taught in a conversation becomes a pending change set that an editor decides in the same review

> Details: [How People Change Knowledge](./knowledge.md#how-people-change-knowledge)

![A candidate knowledge version and the impact of applying it](../assets/knowledge-review.png)

### Search

Search finds the passages of a project's documents and the items of its knowledge, by words and by meaning. People and agents search the documents, and question answering uses the knowledge search to find the items a question needs. For this Knoria keeps two search indexes: the passages of analyzed documents, and the knowledge items with the confirmed answers.

- A search asks the index for two orders, by words (BM25) and by meaning (the nearest vectors of Amazon Nova embeddings), and joins them by rank
- The index runs on a backend chosen at install: S3 Vectors (the default), LanceDB on S3 Express One Zone, or OpenSearch Serverless
- Both indexes are copies that can be rebuilt from the analysis files and the active knowledge version

> Details: [Search](./search.md)

### Languages

- A project lists its knowledge languages, the base language first. Korean, English and Japanese are supported
- An analysis writes each item's words once, in the base language. The words in the other languages are forms of the same item: a model writes them, and a person can edit them under **Other languages**
- The words of an answer are written in the language that was asked for: `ko`, `en` or `ja`
- The web app is in Korean, English and Japanese

> Details: [Languages](./knowledge.md#languages)

---

## Questions

### Asking Questions

Knoria answers a natural-language question with SQL that code can check. A question tries up to three answer paths (ways of producing the SQL) in a fixed order, and every path's SQL passes the same SQL firewall (a check that the query is read-only and reads only the tables and columns the person may see) before it reaches the warehouse.

```
Question
  → QuerySpec   the model fills a structured spec, the compiler writes the SQL
  → Ontop       the model writes SPARQL, Ontop translates it to SQL (where the Ontop stack is deployed)
  → SQL         the model writes the SQL
  → SQL firewall → Athena → review → answer
```

- The first path does not let the model write SQL. The model only fills a QuerySpec, a fixed structure for what the question asks (figures, groupings, conditions, period), and the compiler decides the tables, the joins, the dates and the SQL from the knowledge, or refuses the QuerySpec with a code ([QuerySpec Compiler](./queryspec.md))
- An answer keeps its rows together with how they were made: the SQL, the notes that say how each figure was counted, the tables and rules that were read, the paths tried before the one that answered, and the knowledge version
- What only the person can decide is asked back: a word the knowledge does not know, a value left open, or which of several relationships to use
- The days of a relative period such as "last week" are found on the calendar by code. A period wholly outside the data is refused, never answered with a blank figure or 0. A relative period wholly after the newest data is the exception: when the answer is one figure, it is counted once more back from the data's newest day, and the answer says so
- The model is chosen for each question: Claude Sonnet 5.5 (default), Opus 5.5 or Haiku 5.5
- A question's queries are stopped at a scan limit, 20 GiB by default

> Details: [Question Answering](./answering.md)

![An answer with how it was made: the reading of the question, the query criteria and the SQL](../assets/answer.png)

![A question asked back with options](../assets/clarification.png)

### Evaluation

Knoria checks its answers against reference questions. A reference question is a question registered to evaluate the answers, and it is asked through the same path a person's question takes. Each carries checks, and the strictest one compares the rows of the answer with the rows of a reference SQL (execution accuracy).

- Reference questions are stored in the project, each with its checks. They are registered from files or in a conversation
- A run gives a verdict for each question and, when it compares, an outcome for each question: improved, regressed, changed values or unchanged
- A knowledge change can be run against the reference questions before it is applied

> Details: [Evaluation](./evaluation.md)

![An evaluation run over the reference questions](../assets/evaluation.png)

---

## Agents and MCP

### Agents

Knoria has three agents that work with a person in a chat: one answers questions, one helps improve the project's knowledge, and one helps register reference questions. They run on Amazon Bedrock AgentCore Runtime, each as a container with its own IAM role.

- The answerer is the default web chat. A model reads the question, chooses tools of the same MCP server that agents outside the web app use, and hands every calculation to the question engine (the answer paths described under Asking Questions above)
- The steward is the knowledge chat, shown as **Knoria AI**. It reads the knowledge, the documents and the pending changes, checks an idea against the data, and writes a proposal
- The evaluator is the **Registration assistant** of the evaluation screen. It turns uploaded files or a conversation into drafts of reference questions
- No agent publishes knowledge, and no agent runs SQL of its own. A knowledge change takes effect only when a person applies it

> Details: [Agents](./agent.md)

### MCP

Knoria has a Model Context Protocol (MCP) server, so an agent outside the web app can use a project the way a person does.

- 21 tools (18 read-only tools, plus `ask`, `reply` and `cancel_question`) and 11 resource templates under `knoria://`
- The remote endpoint is Streamable HTTP at `/api/mcp`, with an access token that Knoria issues after browser sign-in and consent
- No tool runs SQL that an agent wrote, and no tool publishes knowledge, uploads files or changes memberships
- Every call runs as the signed-in person. Project membership, role and data scope apply as they do in the web app

> Details: [MCP](./mcp.md)

![Connecting another app to Knoria](../assets/mcp-connections.png)

### Real-time Notifications

Open screens of the web app are notified when stored state changes: an analysis step, a document, a question, a knowledge version. For this the web app keeps one WebSocket connection (turned on by the deploy switch `KNORIA_REALTIME=1`).

- A notification says only that something changed. The screen then reads the current state from the REST API
- With the switch off, the screens poll the REST API
- Nothing depends on the socket: a closed connection never fails or restarts a job

> Details: [Real-time Notifications](./realtime.md)
