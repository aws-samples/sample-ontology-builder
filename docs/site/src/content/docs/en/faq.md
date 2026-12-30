---
title: "FAQ"
description: "Short answers about deploying Knoria, its data, analysis, answers, documents, MCP and security"
---

## Overview

Short answers to common questions, grouped by topic. Each answer points to the page that explains the subject in full. Costs are estimates: list prices, not measurements.

---

## Deployment

### What does an install cost while nobody uses it?

The fixed cost before any use is estimated as follows:

| Component | Estimate |
|---|---|
| Neptune Serverless (it keeps a minimum capacity of 1 NCU) and the WAF | About $140 to $160 a month |
| Ontop, when deployed with `--with-ontop` | About $100 a month more |
| OpenSearch Serverless, when chosen as the search backend | About $0.59 an hour while in use. Its capacity scales to zero when it is not used |

No fixed cost is estimated for the other two search backends: S3 Vectors and LanceDB on S3 Express One Zone have no hourly charge and are paid by what is stored and used. See the [Quick Deploy Guide](./deployment.md).

### Which regions can I deploy to?

The region menu of `deploy.sh` lists 15 regions:

| Area | Regions |
|---|---|
| Asia Pacific | `ap-northeast-2`, `ap-northeast-1`, `ap-south-1`, `ap-southeast-1`, `ap-southeast-2` |
| Americas | `us-east-1`, `us-east-2`, `us-west-2`, `ca-central-1`, `sa-east-1` |
| Europe | `eu-central-1`, `eu-west-1`, `eu-west-2`, `eu-west-3`, `eu-north-1` |

When the list was read (2026-10-28), each of them met three conditions: it offered the services that the preflight checks (the preflight is the check, run before a deploy, that the account and the region are ready), had the Claude inference profiles active and offered Neptune Serverless. You can type another region name: the preflight checks the same things for it and names what is missing.

### Why is something deployed to us-east-1?

Two things are in `us-east-1` whatever region you choose:

- The stack `Knoria-<id>-Edge`, the WAF web ACL of the app's CloudFront distribution. CloudFront takes a web ACL only from `us-east-1`.
- Calls to the embeddings model `amazon.nova-2-multimodal-embeddings-v1:0`. The deployed stack pins the region this model is called in to `us-east-1`, so the text that is embedded for search is sent to Amazon Bedrock in that region.

Because of the stack, CDK is bootstrapped in both regions. Everything else is in the app's region.

### Which quotas do I need?

| Quota | Code | Needed |
|---|---|---|
| CodeBuild, concurrent builds on ARM/Large | `L-596BEAB4` | 1 or more |
| CodeBuild, concurrent builds on ARM/Small | `L-5ED1D25B` | 1 or more |
| Lambda, concurrent executions | `L-B99A9384` | 200 or more |

The preflight, run with `bash deploy.sh --preflight`, checks all three. See [Required Permissions](./permissions.md#service-quotas-to-request).

### The deployment failed. What should I do?

1. Read the end of the build log that `deploy.sh` prints. The whole log is in the log group `/aws/codebuild/knoria-<id>-codebuild-deploy`.
2. Look the message up in [Troubleshooting](./deployment.md#troubleshooting).
3. Fix the cause and run `deploy.sh` again with the same region and install ID. Stacks that already exist are updated, not created again.

:::note
If an earlier attempt left an Athena workgroup or a Cognito domain of the same install ID without its stacks, the preflight reports it. Run `destroy.sh --install-id <id>` first, and delete a leftover workgroup yourself: the destroy build has no step for it.
:::

### Can I run several installs in one account?

Yes, even in one region. Each install has an install ID (2 to 12 lowercase letters and digits, a letter first), and its stacks, worker role, sign-in domain, workgroups, AgentCore runtimes and Glue databases carry it in their names. The default ID is the region's short code, such as `apne2`. `destroy.sh` deletes one install and leaves the others. See [Region and Install ID](./deployment.md#region-and-install-id).

### How do I update or remove an install?

Run `deploy.sh` again with the same region and install ID to update it. Run `destroy.sh` to delete it with all its data, or `destroy.sh --keep-data` to delete only the app.

:::danger
Deleting an install is irreversible and keeps no backup. See [Cleanup](./deployment.md#cleanup) before you run it.
:::

---

## Data

### Does Knoria copy my warehouse data?

Not when the warehouse is connected in place. It depends on the kind of source:

| Source kind | Where the data is |
|---|---|
| `athena_glue`: a Glue Data Catalog, S3 Tables or a relational database | It stays where it is. Knoria queries it through Athena with read-only SQL |
| `csv_upload`, `file_upload`: files you upload | In the install's data lake bucket |
| `warehouse_copy`: a warehouse that an operator copied once into the install's account | In the install's copies bucket. The **Connect data** dialog cannot make one |

From a source that is read in place, Knoria keeps what the analysis and the answers produce: the captured catalog, column profiles with some of the columns' values, the rows of dictionary tables (tables of up to 20,000 rows that do not record events, read whole by the Link stage of the analysis, which finds the joins between tables), the knowledge, and stored answers with their rows. See [Data Sources](./sources.md).

### What does the analysis read from my data?

- **The catalog**: the source's databases, tables and columns with their types.
- **A profile of each table**: queries over its newest partition, the main one over a random sample of about 5,000 rows. Per column it keeps the non-null count, the distinct count and some values with their counts, and a column of few values is read over the whole partition.
- **Link and publish checks**: further queries that measure how the tables join and check keys and metrics before a version is published.

A model then interprets each table from its catalog entry and its profile. Each analysis run has a scan budget: the budget and the bounds of each step are listed in [Data Sources](./sources.md). A query run to answer a question has a scan limit of its own and is stopped when it reaches the limit ([Question Answering](./answering.md)).

### Which models see my data?

| What is sent | Where it goes |
|---|---|
| Schema, samples, questions, document content (text and page images) | Claude models on Amazon Bedrock: `global.anthropic.claude-sonnet-5-5` (default), `global.anthropic.claude-opus-5-5`, `global.anthropic.claude-haiku-5-5` |
| Document text, knowledge items, questions and search words, to compare them by meaning | The embeddings model `amazon.nova-2-multimodal-embeddings-v1:0`, called in `us-east-1` |
| Speech in uploaded recordings | Amazon Transcribe, in the app's region |
| Page images, for OCR | A function of the install itself. No outside service |

For the generative models the settings accept only Claude model IDs, so no other family of generative models receives customer data. See [Security](./security.md).

### Where is everything stored?

In the AWS account and region of the install:

| What | Where |
|---|---|
| Projects, members, sources, questions with their answers, and other records | DynamoDB tables in `Knoria-<id>-Data`, with point-in-time recovery |
| Captured catalogs, analysis results (column profiles and the rows of dictionary tables), knowledge, the body of a large answer, and the file of an answer's full result | The artifacts bucket |
| Uploaded tables | The data lake bucket (the uploads and their Parquet form) |
| Copied warehouses | The copies bucket |
| Documents | The documents bucket |
| Search index | The chosen search backend. It is a copy that can be rebuilt |
| Knowledge graph | Neptune Serverless in `Knoria-<id>-Graph` |
| Sign-ins | The Cognito user pool |

The four buckets of this list and the access logs bucket block public access, are encrypted at rest and refuse requests without TLS. The search index's own bucket, where its backend has one (an S3 vector bucket or a directory bucket), has none of these settings specified. The tables and buckets of this list and the user pool are retained when their stack is deleted, which is why `destroy.sh` deletes them in steps of its own.

---

## Analysis and Knowledge

### What happens when I connect a source?

Knoria captures the source's catalog and saves the source, and the first analysis starts on its own.

```
Connect a source → catalog captured → source saved → first analysis starts
  → Prepare → Profile (each table) → Link → Interpret (each table) → Publish → LoadGraph → Finalize
```

If you attached source context (documents that describe the data), the first analysis waits until its review is done. The analysis makes a new knowledge version. When it is the project's first knowledge and every table was read, the version becomes the active version (the one questions are answered on) at once and is loaded into the graph. When the project already has knowledge, or a table could not be read, the new version waits as a candidate for review, and it becomes active and is loaded into the graph when an editor applies it. See [Database Analysis Pipeline](./analysis.md).

### Can I correct what the analysis got wrong?

Yes. Editors and owners of a project change the knowledge. A person's correction wins over the analysis where both say something about the same item. See [Knowledge Model and Versions](./knowledge.md).

### What happens to my corrections when a source is analyzed again?

They are applied again over the new analysis. An edit that no longer applies, because its table or metric is gone, is skipped and named, and the run records the skipped edits.

---

## Answers

### Why did Knoria ask back instead of answering?

Because the answer depends on something only you can decide. The clarification names what is open:

| Shown as | Meaning |
|---|---|
| **Unknown word** | The knowledge holds no meaning for a word of the question |
| **Value left open** | The question leaves a value open, such as which of several candidates is meant |

Pick an option, or answer **In my own words**. For an unknown word, tick **Keep what "…" means in the knowledge** to propose the meaning for everyone: once it is reviewed and applied, the questions of everyone who may read it use it (see [What a Model Writes](./security.md#what-a-model-writes)). Left unticked, only this question does. See [Question Answering](./answering.md).

### Why does an answer say "SQL the model wrote"?

It means that the earlier paths could not answer the question, so the model wrote the SQL itself. Knoria tries its checked path first and passes the question on to the next path only when that path cannot answer:

| Order | Path | Who writes the SQL |
|---|---|---|
| 1 | **Checked path · QuerySpec** | The model fills a QuerySpec, and the compiler writes the SQL |
| 2 | **Ontop (SPARQL)**, only where the Ontop stack is deployed | The model writes SPARQL, and Ontop writes the SQL |
| 3 | **SQL the model wrote** | The model, over the same knowledge and rules |

An answer from a later path (2 or 3) lists the **Earlier paths**: tried first, did not answer, and why. Every path's SQL runs through the same SQL firewall (the check that a query is read-only and reads only what is allowed) and the same access checks. See [Question Answering](./answering.md) and [QuerySpec Compiler](./queryspec.md).

### Can it run SQL that I or my agent wrote?

Not as a question. No tool of the MCP server takes SQL: `ask` takes a question in natural language. A person's SQL is taken in two other places: the **Sample data** tab of a source, for members who see all of the data (one read-only query over one table, at most 100 rows), and the reference SQL of a reference question ([Evaluation](./evaluation.md)).

Whatever writes the SQL, it runs only after the SQL firewall checks it: one query, read-only, over tables the knowledge holds, all of one source, and nothing that the person who asked for it is kept from.

### Can I pick the model?

Yes, for each question, among the three Claude models of the install. `global.anthropic.claude-sonnet-5-5` is the default. Through MCP, `get_question_options` lists the models and `ask` takes a `model_id`. Another model family cannot be configured: a model ID that is not a Claude model is refused.

---

## Documents and Search

### Which file formats can I upload?

PDF, Office, text, image, audio and video files can be uploaded, and a folder import also takes CSV files and API specifications. A single upload and a folder import each read their own list of extensions, shown below. The file extension decides the type.

| Kind | Extensions | Single upload | Folder import |
|---|---|---|---|
| PDF | `.pdf` | Yes | Yes |
| Office | `.docx`, `.pptx`, `.xlsx`, `.doc`, `.ppt`, `.xls` | Yes | Yes |
| Text | `.md`, `.txt`, `.html`, `.htm` | Yes | Yes |
| Images | `.png`, `.jpg`, `.jpeg` | Yes | Yes |
| Images | `.tif`, `.tiff`, `.webp` | Yes | No |
| Audio and video | `.mp3`, `.wav`, `.m4a`, `.flac`, `.mp4`, `.webm`, `.mov` | Yes | No |
| Tables | `.csv` | No | Yes |
| API specifications | `.yaml`, `.yml` (OpenAPI or Swagger only) | No | Yes |

A single upload is at most 200 MiB. One folder import lists at most 5,000 files of at most 500 MiB each: hidden files and unsupported types are skipped with a reason, and archives such as `.zip` are never opened, so unpack one and upload the folder. Recordings are transcribed first, and a `.mov` file cannot be transcribed: convert it to MP4. See [Document Analysis](./documents.md).

### Which search backend should I choose?

The three backends offer the same search, so choose by cost and by how much there is to run.

| Backend | Cost and operation |
|---|---|
| `s3vectors` (default) | S3 Vectors: managed, paid by use, nothing to run |
| `lancedb` | LanceDB on S3 Express One Zone: no hourly charge, paid for storage and use |
| `opensearch` | OpenSearch Serverless: about $0.59 an hour while in use (an estimate) |

Each backend holds a copy of the same documents and knowledge items, rebuilt from what the documents bucket and the knowledge versions hold. Choose the backend at the first deploy: a deploy that changes it does not move the index, and documents already analyzed are not found by search until they are indexed again. `deploy.sh` preselects the backend an install already has and warns when the one picked at its prompt would change it. See [Search](./search.md).

### Does search work in Korean, Japanese and English?

Yes, in all three. A project's knowledge is written in one or more of Korean, English and Japanese. With the default backend:

- Words are matched by full-text search (BM25). The analyzer, which splits text into words, is the Korean one for document text, and the Korean, the standard and the English analyzers together for knowledge items.
- For Japanese, a copy of each record's text indexed with a Japanese analyzer is kept, and that copy is searched when the query is written in Japanese.
- Meaning is matched by each record's embedding (cosine similarity).
- The resulting orders are ranked together.

See [Search](./search.md).

---

## MCP

### How do I connect my agent?

1. Get the install's MCP URL: `bash deploy.sh --info` prints it. It is the app's URL followed by `/api/mcp`.
2. Add it to your agent as a remote MCP server. The agent registers itself (dynamic client registration) and sends you to a browser to sign in.
3. Sign in to Knoria in the browser, choose the project access, then choose **Allow and connect**. Knoria then issues the agent's tokens itself.

A browser-based client must have its origin listed in the `--mcp-allowed-origins` option of `deploy.sh`. The remote endpoint is on by default, and the deploy switch `KNORIA_REMOTE_MCP=0` turns it off. See [MCP](./mcp.md).

### Which tools does the MCP server offer?

It offers 21 tools:

| Group | Tools |
|---|---|
| Projects and conversations | `list_projects`, `list_conversations`, `get_question_options` |
| Knowledge | `list_knowledge_versions`, `list_metrics`, `get_metric`, `describe_knowledge`, `get_source_context` |
| Project graph | `explore_project_knowledge`, `get_related_knowledge` |
| Documents | `list_documents`, `search_documents`, `get_document_knowledge`, `get_document_evidence` |
| Document collections | `list_document_collections`, `get_document_collection`, `read_collection_table` |
| Questions | `ask`, `get_question`, `reply`, `cancel_question` |

`ask` starts a question as a stored job. Read its progress and its answer with `get_question`: calling `ask` again starts a second question. No tool takes SQL.

---

## Security

### How do people sign in?

With the user name (or email address) and password of an account that an administrator created. The accounts are in the Amazon Cognito user pool of the install:

| Item | Setting |
|---|---|
| Accounts | Created by an administrator. There is no self sign-up, and the app itself creates no users |
| Invitation | Cognito emails the app's address, the user name and a temporary password that must be changed at the first sign-in. It expires after 7 days |
| Sign-in name | The user name or the email address |
| Password | At least 8 characters with a lowercase letter, an uppercase letter, a digit and a symbol |

The deploy build creates the first sign-in from `--admin-email`. An administrator creates further users outside the app, in the same user pool: `bash deploy.sh --info` prints its ID. See [Security](./security.md).

### What can a viewer with a limited data scope see?

Only what the data scope set by an owner allows. A project has three roles: owners manage the project, editors change sources and knowledge, viewers read. An owner can keep a viewer to part of the data: a list of tables the viewer may read, columns the viewer may not read, and row rules (a rule that lets through only rows with the allowed values). Editors and owners always see all of the data.

| For a scoped viewer | Behavior |
|---|---|
| Knowledge | Shown as the scope allows, without what is defined by a document the viewer was not granted. Descriptions that an editor applied from a source's documentation are shown |
| Documents | None until an owner grants them. Reading a table does not give the documents about it |
| Source catalogs, profiles and pending changes | Refused, because they name, sample and describe every table |
| Questions | SQL that reads a table or a column outside the scope is refused before it runs. A table under a row rule is read as the rows the rule keeps |
| A project the person is not a member of | The same "not found" answer as for a project that does not exist |

This release has no screen or API that adds another member to a project, so the only member the product records is the owner who created the project. The full rules, including documents, are in [Security](./security.md).
