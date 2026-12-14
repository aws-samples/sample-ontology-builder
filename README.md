<p align="center">
  <img src="docs/src/content/docs/assets/logo.svg" alt="Knoria" width="120">
</p>
<h1 align="center">Knoria</h1>

<p align="center">
  <strong>Builds an ontology from databases, documents and concept definitions, and answers questions on it through a verified query plan with evidence</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-Amazon_Software_License-green.svg" alt="License: Amazon Software License">
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white" alt="Python 3.14">
  <img src="https://img.shields.io/badge/TypeScript-6.0-3178C6?logo=typescript&logoColor=white" alt="TypeScript 6.0">
  <img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black" alt="React 19">
  <img src="https://img.shields.io/badge/FastAPI-0.141-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Rust-2024_edition-000000?logo=rust&logoColor=white" alt="Rust 2024 edition">
  <img src="https://img.shields.io/badge/AWS_CDK-2.x-FF9900?logo=amazonaws&logoColor=white" alt="AWS CDK 2.x">
  <img src="https://img.shields.io/badge/Amazon_Bedrock-Claude-FF9900?logo=amazonaws&logoColor=white" alt="Amazon Bedrock">
</p>

<p align="center">
  <a href="https://aws-samples.github.io/sample-ontology-builder/en/">English</a> | <a href="https://aws-samples.github.io/sample-ontology-builder/ko/">한국어</a> | <a href="https://aws-samples.github.io/sample-ontology-builder/ja/">日本語</a>
</p>

<p align="center">
  <a href="#overview">Overview</a> |
  <a href="#features">Features</a> |
  <a href="#architecture">Architecture</a> |
  <a href="#getting-started">Getting Started</a> |
  <a href="#deployment">Deployment</a> |
  <a href="#models-and-agents">Models and Agents</a> |
  <a href="#mcp-tools">MCP Tools</a> |
  <a href="#security">Security</a> |
  <a href="https://aws-samples.github.io/sample-ontology-builder/">Documentation</a>
</p>

---

## Overview

> [!IMPORTANT]
> Knoria is designed as a public sample for building an ontology from your own data and testing it with real business questions. As development continues, the code and its behavior may change.

Knoria builds an **ontology** of a project's data and answers natural-language questions on it. The ontology holds the business concepts and the relations between them, the tables and columns where they live, how tables join, what each metric computes, what the project's own terms mean, and which rows a count leaves out.

<p align="center">
  <img src="docs/src/content/docs/assets/landing.png" alt="The Knoria landing before sign-in" width="900">
</p>

The ontology is built from three kinds of sources.

| Source | What Knoria takes from it |
| --- | --- |
| **Databases** | Tables profiled on the data, joins measured on the data, and the columns, values, metrics and concepts that an LLM interprets and code checks against the data |
| **Documents** | Entities, relations, definitions and rules, each with a citation of where the source says it, linked to the concepts, terms, tables, columns and metrics of the ontology |
| **Concept definitions** | A business concept that a person writes in one sentence. An LLM turns the sentence into conditions on the tables, required rows and relations, the person confirms the draft, and it is applied through the same review as any other change |

<p align="center">
  <img src="docs/src/content/docs/assets/overview-flow-en.png" alt="Knoria builds the ontology (project knowledge: versions and review, knowledge graph, search) from databases, documents and concept definitions, and answers questions from web chat, agents and MCP through the answer paths QuerySpec, Ontop (optional) and model-written SQL" width="900">
</p>

Each version of the ontology is stored as a snapshot and written in standard forms: OWL and SKOS for concepts, relations, tables, columns, terms and metrics, and R2RML for the mapping from tables to that vocabulary. It is loaded into a knowledge graph on Amazon Neptune, where SHACL shapes check it. A change that a person makes is shown with what it reaches before it is applied, and earlier versions stay available to restore. In the product and in the rest of the documentation, a project's ontology is called its **knowledge**.

Questions are answered on that ontology. The model does not write SQL first. It writes a structured query spec (QuerySpec), and a compiler turns the spec into a logical plan that passes its invariants (conditions every plan must satisfy) and then into SQL. When that path does not answer (the calculation is a shape the spec cannot express, the compiler refuses the spec, or the result fails a check), the question moves on to the next path: SPARQL that Ontop translates to SQL (only in an install that deploys the Ontop stack), then SQL written by the model. A refusal that is final, such as knowledge that lacks what the question needs, ends the question there. Whichever path wrote it, every statement passes the same SQL firewall before it runs: it must be one read statement, read only the tables of one source in the knowledge, and read nothing outside what the asker may read.

Knoria is made of a Python application, a React web app, a Rust search service and AWS CDK infrastructure. The web app and the remote MCP server use the same knowledge and the same question engine.

| | |
| :---: | :---: |
| ![An answer with how it was made](docs/src/content/docs/assets/answer.png) | ![A candidate knowledge version and the impact of applying it](docs/src/content/docs/assets/knowledge-review.png) |
| An answer with how it was made: the reading of the question, the query criteria and the SQL | A candidate knowledge version reviewed before it is applied: what it changes and which earlier answers differ |
| ![A document with its definitions and rules](docs/src/content/docs/assets/documents.png) | ![An evaluation run over the reference questions](docs/src/content/docs/assets/evaluation.png) |
| Documents analyzed into cited entities, relations, definitions and rules | An evaluation run over the reference questions, with the verdict of each check |

> [!NOTE]
> Every screenshot is drawn from made-up data (an online shop that does not exist).

## Features

The first three groups are the sources of the ontology. The groups after them are the ontology itself and what Knoria does with it.

### Databases

- **[Data sources](https://aws-samples.github.io/sample-ontology-builder/en/sources/)**
  - Reads Athena and the Glue Data Catalog of another AWS account through an IAM role with a per-project External ID
  - Reads Glue, S3 Tables, JDBC and custom connector catalogs in the account Knoria is installed in. It discovers the Aurora, RDS and Redshift databases of that account and creates an Athena federated connector for each connection
  - Imports CSV and JSON files as tables
  - Takes schema workbooks and glossaries as source context, and uses only the descriptions a person has reviewed

- **[Database analysis](https://aws-samples.github.io/sample-ontology-builder/en/analysis/)**
  - Profiles each table, finds how tables join, and interprets columns, values, metrics and concepts with an LLM on Amazon Bedrock
  - Publishes the result as a knowledge version and loads it into the knowledge graph (Amazon Neptune)
  - Runs Link (up to 2 rounds) and Publish (up to 5 rounds) in rounds when a source is too large to finish in one 15-minute run

### Documents

- **[Document analysis](https://aws-samples.github.io/sample-ontology-builder/en/documents/)**
  - Reads PDF, Word, PowerPoint and Excel (legacy formats included), Markdown, text, HTML and images. Audio and video recordings are transcribed with Amazon Transcribe
  - Imports whole folders (up to 5,000 files, 500 MiB per file), which may also hold CSV tables and OpenAPI or Swagger specifications, and reads public web sites (up to 5,000 pages) as documents
  - Extracts entities, relations, definitions and rules, each with a citation of where the source says it

- **Supported document formats**

  | Type | Formats |
  | --- | --- |
  | Documents | PDF, DOCX, DOC, PPTX, PPT, XLSX, XLS |
  | Text | MD, TXT, HTML, HTM |
  | Images | PNG, JPG, JPEG, and as single uploads TIFF and WebP |
  | Audio and video (single uploads) | MP3, WAV, M4A, FLAC, MP4, WebM |
  | Folder imports only | CSV, and YAML that is an OpenAPI or Swagger specification |
  | Web | Public web sites, read page by page (up to 5,000 pages) |

  The upload dialog's file picker does not list TIFF, WebP, FLAC and WebM yet. Such a file is accepted when it is dropped onto the dialog ([Document analysis](https://aws-samples.github.io/sample-ontology-builder/en/documents/)).

### Concept Definitions

- **[Concept definitions](https://aws-samples.github.io/sample-ontology-builder/en/definitions/)**
  - A person writes a business concept in one sentence, for example "Dormant customers are customers with no rentals in the last 90 days". One model call turns the sentence into a structure over the tables that person may read: the table, conditions on its columns, rows that must or must not exist, relations, and the other defined concepts it is made of
  - Every word of the sentence is looked for in the knowledge first, and a part that no column expresses stays as words. Nothing is kept until the person confirms the draft, which is then reviewed and applied like any other change
  - When a question uses a defined concept, the model only names the concept and code attaches the confirmed definition: the sentence is not interpreted again. When the data cannot decide a part of the definition, the question is refused, never counted with the remaining parts alone
  - Code, with no model, infers from the structures of the definitions which defined concept is a kind of which, which two say the same, and which contradicts itself. Definitions download as OWL and SHACL

### Ontology

- **[Knowledge model and versions](https://aws-samples.github.io/sample-ontology-builder/en/knowledge/)**
  - Tables, columns, joins, metrics, concepts, terms and value meanings, versioned as snapshots
  - A change that a person makes is first shown with what it reaches and which earlier answers change, and is then applied as a change set
  - Knowledge is kept in Korean, English and Japanese: one meaning, with its wording per language

- **[Knowledge graph](https://aws-samples.github.io/sample-ontology-builder/en/graph/)**
  - The project's ontology written as a graph: business concepts and their relations are connected to the tables, columns, terms and metrics of the data, and the entities found in documents are linked to those items
  - Each published version is written in OWL and SKOS with its R2RML mapping and loaded into Neptune Serverless beside the document knowledge
  - An optional Ontop stack serves the same mapping as a virtual graph and translates SPARQL into SQL

- **[Search](https://aws-samples.github.io/sample-ontology-builder/en/search/)**
  - Finds the passages of documents and the items of knowledge by words and by meaning (Amazon Nova embeddings), and merges the two results by rank
  - The search index is chosen at install: S3 Vectors (default), LanceDB on S3 Express One Zone, or OpenSearch Serverless

### Questions

- **[Question answering](https://aws-samples.github.io/sample-ontology-builder/en/answering/)**
  - QuerySpec answers first. Unless its refusal is final, a question that path does not answer moves to Ontop (in an install that deploys the Ontop stack), then to SQL written by the model
  - An answer comes with its SQL, notes on how each figure was counted, the tables and rules it read and, for a person who may read all of the data, evidence from the documents. What only the person can decide is asked back
  - The question model is chosen from Claude Sonnet 5.5 (default), Opus 5.5 and Haiku 5.5

- **[QuerySpec compiler](https://aws-samples.github.io/sample-ontology-builder/en/queryspec/)**
  - Compiles the query spec that the model writes into SQL in six stages (`resolve -> plan -> check -> rewrite -> lower -> render`). Every spec becomes a plan that passed its invariants, or is refused with a refusal code

- **[Evaluation](https://aws-samples.github.io/sample-ontology-builder/en/evaluation/)**
  - A reference question is a question kept with the checks its answer must pass. The strictest check compares the rows of the answer with the rows of a reference SQL (execution accuracy)
  - Reference questions are registered from a file or in a conversation. A knowledge change can be run against them before it is applied. When such a run exists, the change is applied only after the run has finished and a person has confirmed the answers that regressed, changed or did not pass

### Agents, MCP and Operations

- **[Agents](https://aws-samples.github.io/sample-ontology-builder/en/agent/)** and **[MCP](https://aws-samples.github.io/sample-ontology-builder/en/mcp/)**
  - Three agents work with a person in a chat: the answerer answers questions, the steward helps improve the knowledge, and the evaluator helps register reference questions. All three run on Amazon Bedrock AgentCore Runtime
  - Other AI agents use Knoria through the remote MCP endpoint (Streamable HTTP at `/api/mcp`, with tokens Knoria issues), which offers 21 tools
  - The tools read knowledge and documents, ask a question, answer what it asked back and cancel it. No tool runs SQL written by a caller

- **[Security](https://aws-samples.github.io/sample-ontology-builder/en/security/)** and operations
  - Amazon Cognito sign-in, project roles (owner, editor, viewer), and a data scope of tables, columns and rows that an owner can set for a viewer
  - [Real-time notifications](https://aws-samples.github.io/sample-ontology-builder/en/realtime/) over WebSocket, a CloudWatch dashboard and alarms, AWS X-Ray traces
  - The web app is in Korean, English and Japanese

> [!NOTE]
> Some features are turned on by deploy switches. `deploy.sh` turns all of these switches on at every run unless its `--env-file` sets another value ([default settings](https://aws-samples.github.io/sample-ontology-builder/en/deployment/#default-settings)). The features are streaming answers, real-time notifications, file uploads, source context, stopping a question and splitting a question (`KNORIA_ANSWER_STREAM`, `KNORIA_REALTIME`, `KNORIA_FILE_UPLOADS`, `KNORIA_SOURCE_CONTEXT`, `KNORIA_STOP_QUESTIONS`, `KNORIA_SPLIT_QUESTIONS`), and the agent chat in every project (`KNORIA_AGENT_CHAT=1`). With the agent chat switch off, the agent chat is still on in a project where the person may read an analyzed document. For a person who sees all of the data, it is also on in a project whose document collection holds documents or whose active knowledge version exists and has no tables.

## Architecture

![Knoria architecture](docs/architecture/architecture.png)

> [!NOTE]
> The diagram shows an install in the Seoul Region (ap-northeast-2) with the LanceDB search backend.

### CDK Stack Structure

```
CDK app (5 stacks, Ontop is optional)
├── Knoria-<ID>-Edge    AWS WAF web ACL for CloudFront (always in us-east-1)
├── Knoria-<ID>-Data    DynamoDB tables, S3 buckets (artifacts, datalake, documents, copies),
│                       KMS keys of the remote MCP (token signing, login state), the search index
├── Knoria-<ID>-Graph   VPC with no route to the internet, Neptune Serverless
├── Knoria-<ID>-Ontop   (optional) Ontop on Fargate, Cloud Map, the SPARQL translator Lambda
└── Knoria-<ID>-App     CloudFront, the web app (S3), HTTP API, Lambda functions, Step Functions,
                        3 AgentCore runtimes, Cognito, WebSocket API, dashboard and alarms
```

`<ID>` is the install ID (by default the Region's short code, `apne2` for Seoul). Stack, role and bucket names all carry it, so one account and Region can hold several installs.

### Core Workflows

#### 1. Database Analysis

Connecting a data source starts an execution of the `Analysis` state machine. The analysis worker Lambda reads tables through Athena and Glue at each step and interprets their meaning with an LLM on Amazon Bedrock. When a source is too large for one worker invocation, Link and Publish run again in rounds. The graph loader Lambda loads the published knowledge version into Neptune.

```
Web -> CloudFront -> HTTP API (Lambda) -> Step Functions: Analysis
  +- Prepare
  +- Profile     a sample and statistics for each table (Athena, Glue)
  +- Link        how tables join, measured on the data
  +- Interpret   the meaning of columns, values and metrics (Bedrock)
  +- Publish     a new knowledge version (DynamoDB, S3)
  +- LoadGraph   graph loader Lambda -> Neptune
  '- Finalize
```

#### 2. Document Analysis

The browser uploads a file to S3 with a presigned URL, and the document queue (SQS FIFO) starts each analysis in turn. A Lambda with no route to the internet converts legacy Office files, and the OCR Lambda reads images that need their text. Extracted entities, relations, definitions and rules are stored with their citations, and an analysis version becomes visible only after its document graph is loaded.

```
Upload (S3) -> document queue (SQS) -> Step Functions: DocumentAnalysis
  +- Read the source     Office renderer Lambda, OCR Lambda, Transcribe
  +- Analyze pages       tables, figures, a second look at uncertain regions (Bedrock)
  +- Extract knowledge   entities, relations, definitions and rules with citations
  +- Summarize           each key point with its citation and a check of its figures
  +- Index for search    Nova embeddings -> search index
  '- Load the graph      Neptune -> the analysis version becomes visible
```

#### 3. Concept Definition

A person writes one sentence in the **Define a concept** window. The API picks the tables the sentence is about, turns the sentence into a structure over them with one model call, and looks each of its words up in the knowledge. The draft it returns is drawn as a picture for the person to confirm. A confirmed draft is a `term.add` change, reviewed and applied like any other change (workflow 5).

```
Web -> CloudFront -> HTTP API (Lambda): POST .../knowledge/definitions/draft
  +- Choose the tables   those the sentence's words rank first (at most 12)
  +- Read the sentence   one model call with a structured output (Bedrock)
  '- Look up each word   exact names in every language, then the knowledge search
  -> draft: name, table, conditions, required rows, relations, parts kept as words
  -> the person confirms -> change set -> impact review -> a new knowledge version
```

#### 4. Question Answering

The answerer behind the web chat and the remote MCP server take a question through the same MCP tools, and a question worker Lambda answers it. With streaming answers and the agent chat both off, the web chat asks through the HTTP API and the analysis worker answers. The worker tries the QuerySpec path first, and a question that path does not answer moves on to the next path. SQL runs on Athena only after it passes the firewall. The graph reader Lambda reads document evidence from Neptune.

```
Web chat -> CloudFront -> /answerer (AgentCore Runtime, streaming) -+
Another agent -> CloudFront -> /api/mcp (Lambda, Knoria tokens) ----+-> MCP tool: ask
  -> question worker Lambda
    +- QuerySpec   the model writes a spec -> resolve -> plan -> check -> rewrite -> lower -> render
    +- Ontop       the model writes SPARQL -> Ontop translates it to SQL (with the Ontop stack)
    '- Direct SQL  the model writes SQL
  -> SQL firewall -> Athena -> the answer, its SQL and its evidence are stored (DynamoDB, S3)
```

#### 5. Knowledge Change and Review

An edit to knowledge never applies on its own. It becomes a change set, and the impact review shows what the change reaches and compiles earlier questions again to show which answers would change. Applying the change set publishes a new knowledge version, and earlier versions stay available to restore.

```
An edit on the page, or a proposal from the steward agent
  -> change set (pending)
    -> impact review: what the change reaches, earlier questions compiled again
      -> apply -> a new knowledge version (DynamoDB, S3)
```

#### 6. Real-time Notifications

In an install with `KNORIA_REALTIME=1`, a change to stored state reaches the fanout Lambda through DynamoDB Streams. It checks each subscribed connection's access again and notifies those screens over WebSocket. A notification carries no data: the screen reads that one resource again over REST.

```
DynamoDB Streams -> fanout Lambda -> API Gateway WebSocket API -> subscribed screens -> REST read
```

### Key Design Decisions

| Decision | Rationale |
| --- | --- |
| The model writes a QuerySpec and the compiler writes the SQL | Every spec becomes a plan that passed its invariants, or is refused with a refusal code. Four of the invariants hold by construction: a plan that breaks one cannot be built ([QuerySpec compiler](https://aws-samples.github.io/sample-ontology-builder/en/queryspec/)) |
| Answer paths run in the order QuerySpec, Ontop, model-written SQL | The verified path answers first, and a question moves to the next path only when that path does not answer it ([Question answering](https://aws-samples.github.io/sample-ontology-builder/en/answering/)) |
| SQL from any path passes the firewall before it runs | SQL and SPARQL written by a model are not trusted. The firewall checks that a statement is one read statement, reads only the tables of one source in the knowledge, and stays inside the asker's scope |
| Text-generating calls go to Claude models only | A model ID that is not a Claude model is refused when it is configured. Text for search is embedded with Amazon Nova, and recordings are transcribed with Amazon Transcribe |
| A customer account is read only through a per-project IAM role with an External ID | A role that does not check the External ID is refused. A member's table scope is enforced once more on the AWS side, by an STS session policy on the session that runs the query ([Security](https://aws-samples.github.io/sample-ontology-builder/en/security/)) |
| The knowledge graph is kept in Neptune Serverless, in a VPC without NAT | No route to the internet, only S3 and DynamoDB gateway endpoints. IAM authentication, encryption at rest and deletion protection are on |
| The WAF is a separate stack in us-east-1 | CloudFront accepts a web ACL only from us-east-1 |
| The search index is chosen at install | S3 Vectors (default) is paid by use, LanceDB on S3 Express One Zone has no hourly charge, and OpenSearch Serverless is billed by the hour while in use (the estimated costs are in the [Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/)). All three provide the same search operations ([Search](https://aws-samples.github.io/sample-ontology-builder/en/search/)) |
| A new account is deployed by a CodeBuild project started from CloudShell | The build makes arm64 container images, and a first deploy is estimated to take 60 to 90 minutes, longer than an idle CloudShell session lasts. The CodeBuild build keeps running after the session ends ([Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/)) |

## Getting Started

### Prerequisites

- [mise](https://mise.jdx.dev): installs Node 24, Python 3.14, uv 0.12.0 and pnpm 10 as `mise.toml` pins them
- AWS credentials: only for work that calls a model or reads a real data source
- Docker: only to convert Office documents locally

### Installation

1. Install `mise`, trust this repository's `mise.toml`, and run `mise install`.
2. Copy `local.env.example` to `local.env`. The file is never committed.
3. For work that needs AWS, set the profile in `~/.config/knoria/aws.env` as `AWS_PROFILE=<profile>`.
4. Run `mise run install` to install the locked dependencies.
5. Run `mise run hooks` to install the commit hooks.

### Local Development

```bash
mise run dev
```

The web app (`http://localhost:4400`) and a development API (`http://localhost:8400`) start together. The development API keeps everything in memory and signs you in as a development user. Features that call a model or read a real data source need the AWS setup above. `mise run dev-live` is a separate task that runs the web app with a local API, steward and answerer against deployed data.

### Checks

| Command | What it runs |
| --- | --- |
| `mise run lint` | ruff, mypy, TypeScript types, formatting, and the API types check |
| `mise run test` | Python, web and infrastructure tests |
| `mise run test-search-service` | Rust search service tests |
| `mise run e2e` | Browser tests over the in-memory API |
| `mise run ci` | The whole merge gate (runs without AWS) |

Ordinary tests block the network and real AWS credentials. Evaluations that call a real model and the release tasks are described in `docs/RUNBOOK.md`.

> [!NOTE]
> The full local run reads a corpus of real questions that is never committed (`docs/local/golden/live-r7.json`). In a fresh clone the tests that read it fail, and CI skips them and says why.

### Release Tasks

Merges and deploys go through gated tasks. Their order and conditions are in `docs/RUNBOOK.md`.

| Command | What it does |
| --- | --- |
| `mise run release:merge <sha> <branch>` | Merges a reviewed commit through the hooks and the gate |
| `mise run release:deploy <sha>` | Deploys a commit that passed CI from a clean deploy tree |
| `mise run deploy-app` | Deploys only the App stack (a commit that passed the model smoke) |
| `mise run rollback-to <ref> <tree>` | Returns the App stack to `<ref>`. It first discards knowledge candidates that are waiting, so read the runbook before running it |

A change that widens IAM permissions or a trust relationship is recorded with its security diff in `docs/SECURITY-CHANGES.md` before it is deployed.

## Deployment

> [!WARNING]
> A deployed install costs money while idle. Neptune Serverless (at least 1 NCU) and the WAF come to about $140 to $160 a month, and the optional Ontop stack adds about $100. These are estimates at list prices, not measurements.

### Quick Deploy (CloudShell)

Open AWS CloudShell in the account where you want to install Knoria. The scripts require Bash 4 or later. If the repository is private, authenticate Git in CloudShell with a GitHub account that can read it. Replace `you@example.com` with the email address for the first administrator.

```bash
git clone --depth 1 --branch main https://github.com/aws-samples/sample-ontology-builder.git
cd sample-ontology-builder
bash deploy.sh --preflight
bash deploy.sh --source 'https://github.com/aws-samples/sample-ontology-builder.git#main' --admin-email you@example.com
```

```
CloudShell: deploy.sh --preflight
  -> read-only checks (services in the Region, permissions, Bedrock models, quotas, CDK bootstrap, install ID)
CloudShell: deploy.sh --source
  -> clone main from GitHub and upload the source archive to the account's S3 deploy bucket
  -> CodeBuild project (arm64)
       +- container images and the web app are built
       '- cdk deploy: Edge (us-east-1), Data, Graph, Ontop (optional), App
  -> Cognito emails the administrator an invitation
```

`--preflight` creates nothing: it only reads, and its one cost is four short model calls. It checks the Region's services, your permissions, Bedrock model access, quotas, the CDK bootstrap and the install ID. A deploy run does not run the preflight, so run it first. The search backend (`--search-backend`), Ontop (`--with-ontop`), the Region and install ID, every other option and the known first-run problems are in the [Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/). The permissions the deploy needs are in [Required Permissions](https://aws-samples.github.io/sample-ontology-builder/en/permissions/).

### Updating an Install

In your CloudShell checkout, run `git pull --ff-only origin main` and review the changes. Run the deployment command above with the same Region and install ID to update that install. [Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/#updating-an-install)

### Cleanup

```bash
bash destroy.sh
```

`destroy.sh` asks for the Region and install ID and removes that one install: its stacks, what the stacks keep on purpose (the DynamoDB tables, every version in the S3 buckets, the Neptune cluster, the Cognito user pool), the Glue databases made at run time and its log groups. The KMS keys of the Data stack are left, and so are other installs in the account and the CDK bootstrap ([Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/)).

> [!CAUTION]
> Deletion cannot be undone. The projects' knowledge, documents, question history and sign-in accounts are deleted with the install.

## Models and Agents

### Models

| Use | Model |
| --- | --- |
| Analysis, document reading and questions (default) | Claude Sonnet 5.5 (`global.anthropic.claude-sonnet-5-5`) |
| Models a person may pick for a question | Claude Sonnet 5.5, Opus 5.5, Haiku 5.5 |
| Writing what each web page that code reads is about (such as release notes, FAQ and API reference pages) | Claude Haiku 5.5 |
| Embeddings for search | Amazon Nova 2 multimodal embeddings (`amazon.nova-2-multimodal-embeddings-v1:0`, 1,024 dimensions, us-east-1) |
| Speech to text | Amazon Transcribe |

Claude models are called through global inference profiles on Amazon Bedrock. A default model, a question model or a document model that is not a Claude model is refused when it is configured.

### Agents

| Agent | Runtime path | Role |
| --- | --- | --- |
| Answerer | `/answerer` | The web chat. A model that chooses MCP tools, hands data questions to the question worker and streams the answer |
| Steward | `/steward` | The knowledge chat. Proposes changes to knowledge, which wait as a change set for a person to apply |
| Evaluator | `/evaluator` | Registers reference questions from a file or a conversation, as drafts a person reviews |

All three run on Amazon Bedrock AgentCore Runtime behind CloudFront. Details are in [Agents](https://aws-samples.github.io/sample-ontology-builder/en/agent/).

## MCP Tools

Arguments, results and how to connect are in [MCP](https://aws-samples.github.io/sample-ontology-builder/en/mcp/).

| Tool | What it does |
| --- | --- |
| `list_projects` | Projects the caller can reach, with the caller's role |
| `list_conversations` | The caller's own conversations in a project |
| `get_question_options` | The model list, the default model, whether a question can be stopped, the reference time zone |
| `list_knowledge_versions` | A project's knowledge versions |
| `describe_knowledge` | Concepts, relations, document relation types, tables, joins, and the columns of the tables named |
| `list_metrics`, `get_metric` | Metric search, and a metric's definition with its filters, calculation and dependencies |
| `get_source_context` | Approved source meanings, the service and the region of that service each table belongs to, and the range of data available |
| `explore_project_knowledge` | Explores document, web and database knowledge together and reads a node's neighbors and evidence |
| `get_related_knowledge` | The data and documents connected to one document, table or metric |
| `list_documents`, `search_documents` | The document list, and search by meaning and by the words of the source |
| `get_document_knowledge`, `get_document_evidence` | Rules and facts extracted from a document, and the text of a source page or span |
| `list_document_collections`, `get_document_collection`, `read_collection_table` | Imported folders and their analysis scope, a collection's documents, summaries and tables, and rows or aggregates of a CSV table |
| `ask`, `get_question`, `reply`, `cancel_question` | Submit a question, read its progress and result, answer what it asked back, stop one's own question |

## Backend API

The HTTP API is a FastAPI application on Lambda behind CloudFront (`/api/*`). The main groups:

| Path | What it covers |
| --- | --- |
| `/api/projects`, `/api/projects/{project_id}/members` | Projects, members, roles and member scopes |
| `/api/projects/{project_id}/sources`, `/connections` | Data sources, their catalogs and settings, managed connections |
| `/api/projects/{project_id}/sources/{source_id}/analyses` | Starting an analysis and reading its progress |
| `/api/projects/{project_id}/csv-uploads`, `/file-uploads`, `/source-context` | CSV and JSON imports, source context material and its review |
| `/api/projects/{project_id}/knowledge` | Knowledge pages and versions, changes, impact, decisions, evidence, definitions, the project graph |
| `/api/projects/{project_id}/documents`, `/document-collections`, `/web-sources` | Documents, folder imports and web sites |
| `/api/projects/{project_id}/chat`, `/conversations`, `/questions` | Conversations, questions, replies, progress and results |
| `/api/projects/{project_id}/evaluations` | Reference questions, imports, runs, results and improvements |
| `/api/me/mcp-connections` | The caller's MCP connections |
| `/api/mcp` | The remote MCP server (Streamable HTTP) |
| `/api/realtime/ticket` | A one-time ticket for the WebSocket connection |

## Security

To report a potential vulnerability, follow the [security reporting instructions](CONTRIBUTING.md#security-issue-notifications).

- **Sign-in and roles**: Amazon Cognito sign-in. Roles are per project (owner, editor, viewer), and an owner can limit a viewer to a set of tables, columns and rows. The person who creates a project is its owner, and this release has no screen or API route that adds another member.
- **Two walls around data**: the SQL firewall checks every statement in the application. For a member whose data scope names tables, the query runs in an AWS session whose STS session policy allows only those tables. The exceptions are Athena catalogs that a customer creates (JDBC, connectors) and S3 Tables, where the firewall alone keeps the data scope.
- **Customer accounts**: read only through an IAM role that the customer creates for one project and that checks the project's External ID.
- **Models**: text-generating calls go to Claude models on Amazon Bedrock only. Text for search is embedded with Amazon Nova, and recordings are transcribed with Amazon Transcribe.
- **MCP**: tokens are issued by Knoria, signed with AWS KMS and bound to one connection and its projects. No tool accepts SQL.
- **Network and storage**: an AWS WAF web ACL in front of CloudFront, Neptune in a VPC with no route to the internet, IAM authentication and encryption at rest.

The full security model, with where each rule is enforced, is in [Security](https://aws-samples.github.io/sample-ontology-builder/en/security/).

## Tech Stack

| Area | Technology |
| --- | --- |
| Languages and tools | Python 3.14, TypeScript 6.0, Rust (2024 edition), mise, uv workspace, pnpm workspace |
| Web | React 19, Vite 8, React Router 8, TanStack Query 5, i18next, three.js, d3-force |
| API and workers | FastAPI, Mangum, pydantic, sqlglot, rdflib, pyshacl |
| Agents | Amazon Bedrock AgentCore Runtime, Strands Agents, MCP Python SDK |
| Models | Claude Sonnet 5.5, Opus 5.5 and Haiku 5.5 on Amazon Bedrock (global inference profiles), Amazon Nova 2 multimodal embeddings |
| Data | DynamoDB, S3, Athena, Glue, Neptune Serverless, and one search index (S3 Vectors, LanceDB on S3 Express One Zone, or OpenSearch Serverless) |
| Infrastructure | AWS CDK 2, CloudFront, AWS WAF, API Gateway (HTTP, WebSocket), Lambda, Step Functions, SQS, Cognito, KMS, Secrets Manager, EventBridge, ECS Fargate (Ontop) |
| Documentation | Astro Starlight |

## Project Structure

```
knoria/
├── packages/
│   ├── core/                 Knowledge model, analysis, QuerySpec compiler, SQL firewall, document reading, prompts
│   ├── application/          Use cases and ports: questions, knowledge, analysis, documents, projects, search, MCP OAuth
│   ├── adapters/             Implementations of the ports: persistence, warehouse, models, execution
│   ├── mcp_contract/         MCP tools and resources (shared by the web chat, remote MCP and stdio)
│   ├── search_service/       LanceDB search service (Rust)
│   ├── apps/
│   │   ├── api/              HTTP API (FastAPI)
│   │   ├── web/              React web app
│   │   ├── worker/           Analysis, import, document and question workers, graph loader and reader, Ontop translator
│   │   ├── evaluation-worker/  Runs registered evaluations
│   │   ├── answerer/         Streaming answers to data questions (AgentCore Runtime)
│   │   ├── steward/          Knowledge steward agent (AgentCore Runtime)
│   │   ├── evaluator/        Evaluation registration agent (AgentCore Runtime)
│   │   ├── mcp/              Remote MCP server and the stdio CLI
│   │   ├── ocr/              OCR image
│   │   ├── document-renderer/  Office conversion image (LibreOffice)
│   │   └── ontop/            Ontop image
│   └── infra/                CDK stacks and constructs
├── scripts/                  Operations tool (knoria_ops), evaluation, release, CloudShell build, commit hooks
├── docs/
│   ├── src/content/docs/     Product documentation in English, Korean and Japanese (Astro Starlight)
│   ├── architecture/         Architecture diagram and its source
│   └── *.md                  Design notes and runbooks (Korean)
├── deploy.sh                 Install from CloudShell
├── destroy.sh                Remove an install from CloudShell
├── preflight.sh              Read-only checks before a deploy
├── mise.toml                 Tool versions and tasks
└── .gitlab-ci.yml            The merge gate
```

Design notes and runbooks written during development (in Korean) are indexed in [docs/README.md](docs/README.md).

## Documentation

| Page | Contents |
| --- | --- |
| [Features](https://aws-samples.github.io/sample-ontology-builder/en/features/) | A tour of the product: the three sources, the ontology, questions, agents and MCP |
| [Data Sources](https://aws-samples.github.io/sample-ontology-builder/en/sources/) | Connecting accounts, databases and files, and what Knoria reads |
| [Database Analysis](https://aws-samples.github.io/sample-ontology-builder/en/analysis/) | From a connected source to a published knowledge version |
| [Document Analysis](https://aws-samples.github.io/sample-ontology-builder/en/documents/) | Files, folders and web sites into cited document knowledge |
| [Concept Definitions](https://aws-samples.github.io/sample-ontology-builder/en/definitions/) | A concept defined in one sentence: the draft, its structure, how questions use it and its OWL and SHACL forms |
| [Knowledge Model and Versions](https://aws-samples.github.io/sample-ontology-builder/en/knowledge/) | What knowledge holds, how it is versioned and how people change it |
| [Knowledge Graph](https://aws-samples.github.io/sample-ontology-builder/en/graph/) | The project's ontology as a graph: what it holds, how it is loaded and what reads it |
| [Search](https://aws-samples.github.io/sample-ontology-builder/en/search/) | Finding document passages and knowledge items by words and by meaning: indexing, the three search backends and rank fusion |
| [Question Answering](https://aws-samples.github.io/sample-ontology-builder/en/answering/) | The answer paths, asking back, and what an answer carries |
| [QuerySpec Compiler](https://aws-samples.github.io/sample-ontology-builder/en/queryspec/) | The spec, the pipeline, the invariants and the refusals |
| [Agents](https://aws-samples.github.io/sample-ontology-builder/en/agent/) | The three agents that work with a person in a chat: the answerer, the steward and the evaluator |
| [MCP](https://aws-samples.github.io/sample-ontology-builder/en/mcp/) | Using Knoria from another agent |
| [Real-time Notifications](https://aws-samples.github.io/sample-ontology-builder/en/realtime/) | How screens learn that stored state changed |
| [Evaluation](https://aws-samples.github.io/sample-ontology-builder/en/evaluation/) | Reference questions, evaluation runs and the gate for a knowledge change |
| [Security](https://aws-samples.github.io/sample-ontology-builder/en/security/) | Sign-in, roles, scopes, customer account access |
| [Quick Deploy Guide](https://aws-samples.github.io/sample-ontology-builder/en/deployment/) | Installing in a new account, and removing an install |
| [Required Permissions](https://aws-samples.github.io/sample-ontology-builder/en/permissions/) | The permissions and quotas a deploy needs |
| [FAQ](https://aws-samples.github.io/sample-ontology-builder/en/faq/) | Common questions |

The same pages are available in [Korean](https://aws-samples.github.io/sample-ontology-builder/ko/) and [Japanese](https://aws-samples.github.io/sample-ontology-builder/ja/).

## License

This project is licensed under the [Amazon Software License](https://aws.amazon.com/asl/). The full text is in [LICENSE.md](LICENSE.md).

The licenses of the dependencies that ship in a deployed install are listed in [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md).
