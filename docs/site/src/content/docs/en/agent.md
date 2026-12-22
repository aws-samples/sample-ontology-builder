---
title: "Agents"
description: "The answerer, the steward and the evaluator: what each of the three agents does, what each one may write, and how they run on Amazon Bedrock AgentCore Runtime"
---

## Overview

Knoria has three agents that work with a person in a chat: one answers questions, one helps improve the project's knowledge (the project's ontology), and one helps register reference questions (the questions used to evaluate whether answers are right).

- The **answerer** is the default web chat. A model reads the question, chooses tools of the same MCP server that agents outside the web app use (see [MCP](./mcp.md)), and hands every calculation to the question engine (the part that takes a data question, builds and checks the SQL, runs it and returns the answer).
- The **steward** is the knowledge chat, shown as **Knoria AI** in the web app. It reads the knowledge, the documents and the pending changes, checks what the person said against the data, and writes a proposal.
- The **evaluator** is the **Registration assistant** of the evaluation screen. It turns uploaded files or a conversation into drafts of reference questions.

No agent publishes knowledge, and no agent runs SQL of its own. A calculation goes through the question engine described in [Answering](./answering.md). A knowledge change takes effect only when a person applies it (see [Knowledge](./knowledge.md)), and a reference question is registered only when a person registers its draft (see [Evaluation](./evaluation.md)).

The agents run on Amazon Bedrock AgentCore Runtime. Each agent is a container with its own IAM role, and the web app receives each agent's response as a stream of server-sent events (SSE). A turn is one message from the person together with the agent's work on it, up to the end of its response.

---

## Composition

| Agent | Purpose | Model |
|-------|---------|-------|
| Answerer | Default web chat: agent turns and the answer stream | The model chosen for the question, one of the deployment's question models |
| Steward | Knowledge chat (**Knoria AI**) | `global.anthropic.claude-sonnet-5-5` |
| Evaluator | **Registration assistant** for reference questions | `global.anthropic.claude-sonnet-5-5` |

| Agent | Tools | What it writes |
|-------|-------|----------------|
| Answerer | 15 MCP tools and 3 tools of its own (host tools) | Agent turns, questions and conversations in DynamoDB, question bodies in S3. It starts the chat question worker (the Lambda function that answers data questions) and no other function (with the `lancedb` search backend its IAM role may also call the search service) |
| Steward | `look_up`, `find_documents`, `pending_changes`, `measure`, `propose`, `ask` | The chat record and its transcript. A proposal stays on the chat until a person acts on it |
| Evaluator | `read_source`, `list_drafts`, `get_draft`, `propose_cases` | Private drafts of one registration session (a set of uploaded files, a conversation and drafts) |

The steward and the evaluator use the same model, which is also the default question model. The models a person may pick for a question are `global.anthropic.claude-sonnet-5-5`, `global.anthropic.claude-opus-5-5` and `global.anthropic.claude-haiku-5-5`. Each runtime's IAM role may invoke only its own agent's models on Amazon Bedrock. The answerer's IAM role may also invoke the embedding model of the document search.

The steward and the evaluator are built with the Strands Agents SDK. The answerer runs its own loop (model calls and tool runs, repeated) over the Bedrock Converse API. In that loop the host (the part of the answerer that runs the loop), not the model, enforces limits, waiting, cancellation and permissions.

---

## Common Architecture

All three agents are called along the same path. The browser's request goes through CloudFront to that agent's runtime, and the container checks the user and the project before it streams events back.

```
Browser (signed in, Cognito access token)
  │  POST /{prefix}/runtimes/{runtime ARN}/invocations?qualifier=DEFAULT
  │  Authorization: Bearer <access token>     Accept: text/event-stream
  ↓
CloudFront behaviors /answerer/*, /steward/*, /evaluator/*
  └─ a CloudFront Function removes the prefix
  ↓
AgentCore Runtime (one per agent, selected by the ARN in the path)
  ├─ JWT authorizer: the Cognito user pool and the web app's client
  └─ passes the Authorization header to the container
  ↓
Container: POST /invocations
  ├─ verifies the token again and takes the user from it
  ├─ checks the project membership and role
  └─ streams events as SSE "data:" lines
```

| Item | Value |
|------|-------|
| Path | `/{prefix}/runtimes/{arn}/invocations?qualifier=DEFAULT`, where the prefix is `answerer`, `steward` or `evaluator` |
| CloudFront origin | `bedrock-agentcore.{region}.amazonaws.com`, origin read timeout 60 s |
| Authorizer | Access tokens of the deployment's Cognito user pool, issued to the web app's client. The runtime forwards the `Authorization` header to the container |
| Session | Header `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id`, one session per browser, agent and project |
| Heartbeat | `{"type": "working"}` after 15 s of silence, so CloudFront keeps the stream open |
| Failure | An `error` event with a `message` and an HTTP-style `status` (the steward's error for an invalid request has no `status`). The answerer adds a `code` |
| Container | ARM64 image, public network mode |

### How the User and the Project Are Fixed

The model never chooses who is asking or which project is read.

- **User.** Each container verifies the bearer token itself and uses the subject in it. A request without a valid token ends with a 401 `error` event.
- **Project.** The request names a `project_id`. The container checks the caller's membership and role in that project before any work. The answerer and the steward need a member (viewer or above). The evaluator needs an editor with access to all data.
- **Tool arguments.** The answerer removes `project_id`, `conversation_id`, `model_id`, `response_language`, `version`, `remember` and `manifest` from the tool schemas the model sees. The host fills them from the stored turn.
- **Knowledge version.** An agent turn is pinned to the knowledge version it started with. If the active version changes during the turn, the turn stops with a conflict instead of mixing versions.

### No Bearer Token Leaves the Container

The answerer does not send the user's bearer token out of the container when it runs a tool. Instead of calling the public API or the remote MCP endpoint over HTTP, it builds the MCP server in its own process and calls it through an in-memory transport (a call inside the process, with no network):

```
Model tool call
  ↓
MCP client (in process)
  ↓
MCP server
  ↓  in-memory ASGI transport, base URL http://knoria.internal, no Authorization header
Private API app
  ├─ only an allowlist of read, intake and cancel routes is mounted
  ├─ the principal is the user verified for this request
  └─ a request for another project is refused (403)
```

A data question is handed to the chat question worker as a project ID and a question ID. The steward's `measure` sends the analysis worker (the Lambda function that runs source analysis) the project, the user and the measurement request. Neither payload carries a token.

---

## The Answerer

![A conversation while an agent turn runs: the question, the calculation basis and the current step, Querying data](../assets/agent-turn.png)

### How the Chat Sends a Question

The web chat has three ways to ask. The first one that applies is used.

| Way | Used when | What the web does |
|------|-----------|-------------------|
| Agent turn | The project's question options (the settings the web app reads from the API for its question box) have `agent_chat` on | Stores a turn through the API, then streams it from the answerer |
| Answer stream | The agent turn does not apply and `KNORIA_ANSWER_STREAM=1` | Sends the question to the answerer and reads the engine's stages and answer as a stream |
| API and polling | Neither applies | Posts the question to the API and reads it until it ends |

`agent_chat` is decided per project and per person:

| Condition | Agent turn |
|-----------|------------|
| `KNORIA_AGENT_CHAT=1` | Always |
| The switch is off and the person sees all data | When an active knowledge version exists and has no tables, or a document collection (a folder or a website imported as one set of documents) holds documents, or at least one document is analyzed |
| The switch is off and the person has a limited data scope | When at least one analyzed document is readable under that person's document access |

:::note
`KNORIA_ANSWER_STREAM` and `KNORIA_AGENT_CHAT` are deploy switches (each accepts `0` or `1` and refuses any other value). `deploy.sh` writes both as `1` on every run unless its `--env-file` sets another value. See [Deployment](./deployment.md#default-settings).
:::

### An Agent Turn

```
Web chat
  │ 1. POST /projects/{project_id}/chat/turns        API stores the turn (202)
  │ 2. POST /answerer/.../invocations                {"action": "agent_run", "project_id", "turn_id"}
  ↓
Answerer
  ├─ claims the turn (a lease) and starts the loop
  │    model call → tool calls → results → model call → ...
  │      ├─ knowledge and document tools → in-process MCP server
  │      └─ ask → question stored under a fixed ID → chat question worker
  │                the host waits for the question, then gives the model its result
  ├─ saves the turn after each step (DynamoDB)
  └─ streams each change: agent_turn, narration, progress, result_ready, answer, done
```

The turn is accepted by the API, not by the runtime. The request carries a `request_id` (16 to 80 characters), the question or the reply to a clarification (a question Knoria asks back when a term or a choice is open), and optionally a conversation, a model and a response language. Sending the same `request_id` again returns the same turn, so a retried request does not ask twice. A person has one agent turn at a time: a second one is refused with 429 until the first ends.

The runtime accepts only the ID of a stored turn. It refuses with `agent.off` (409) when the agent turn does not apply to the project and the person.

#### Woken Before the First Question

A runtime session that has not been used for a while and an idle question worker each take several seconds to start. The web asks for both when a person opens the chat, comes back to it or begins to write, at most once in five minutes per project: `{"action": "wake", "project_id"}` in the session their questions use. The answerer checks that the person is a member and starts the question worker without waiting for it, at most once a minute per project. The worker makes its clients and reads the project's knowledge. No model is called, no data is queried and nothing about the project is returned. A wake that fails is ignored: the question starts what it needs itself. A runtime run locally is not woken.

### Tools

The model is offered 15 of the 21 MCP tools, with the schemas of the MCP server:

| Group | Tools |
|-------|-------|
| Knowledge | `list_metrics`, `get_metric`, `describe_knowledge`, `get_source_context` |
| Project graph | `explore_project_knowledge`, `get_related_knowledge` |
| Documents | `list_documents`, `search_documents`, `get_document_knowledge`, `get_document_evidence` |
| Collections | `list_document_collections`, `get_document_collection`, `read_collection_table` |
| Questions | `ask`, `get_question` |

Three more tools belong to the host and never reach the MCP server:

| Host tool | Effect |
|-----------|--------|
| `clarify` | Ends the turn with choice buttons for the person: a term whose meaning is open (`term`) or a choice of document, item or service (`choice`), with 2 to 6 options |
| `begin_answer` | Called alone when gathering is complete. The next model response writes the final answer |
| `compose_answer` | The final answer as sections, each citing reference IDs the host provided. A reference points to a document the turn read, a piece of the project's knowledge or an answered data question |

The MCP tools `reply` and `cancel_question` are not offered to the model. The host sends a reply only for a clarification the person actually answered, and cancellation is the person's **Stop answering** button.

### Turn Limits

The host enforces the limits, whatever the model asks for.

| Limit | Default |
|-------|---------|
| Model calls in a turn | 8 |
| Tool calls in a turn | 12 |
| Data questions (`ask`) in a turn | 3 |
| Run time of a turn | 900 s |
| Model context | 96,000 bytes |
| One tool result given to the model | 12,000 bytes |
| Wait for a free question slot | 120 s |

One model call is kept back for writing the final answer. Up to four `get_document_evidence` reads in one model response count as one tool call. A tool call past a limit is dropped. When the model calls run out, the turn answers with what it has gathered (the data answers, or the names of the documents it read). With nothing gathered, the turn fails and names the limit.

### How a Data Question Is Handed Over

A number from the operational data is never computed by the chat model. The model calls `ask` with the person's question, and the host does the rest:

1. The host derives the question ID from the turn ID and the tool call ID, and records it on the turn before submitting.
2. The intake route stores the question with the turn's conversation, model, response language and reference day (the day the question was asked), and starts the chat question worker (`ChatQuestionWorker`) asynchronously.
3. The worker entry point accepts only `{"action": "ask", "project_id", "question_id"}`. It answers the stored question through the path described in [Answering](./answering.md).
4. The host waits for the question to end and gives the model a result sized for it. The complete result stays in the question, which the web reads for the table and the chart.

Intake shares the per-person limit on running questions with every other entry point (see [MCP](./mcp.md#limits)). A 429 means intake has not started, so the host waits up to 120 s and tries again under the same ID. After a server error it reads the question by the recorded ID. It never submits the question under a new ID.

When the engine asks back (a term to define, a scope to choose), the turn ends there and shows the engine's own question and choices. The person's choice starts the next turn, and the host passes it to the engine as the reply. The model never writes a reply on the person's behalf.

### Streamed Events

Events of an agent turn:

| Event | Meaning |
|-------|---------|
| `accepted` | The stream is attached to the turn. Carries the turn as the question shown in the chat |
| `agent_turn` | A new revision of the turn, one for each save: status, draft text, published sections, question IDs, usage |
| `narration` | One short sentence about what is being checked, written by the model (`agent`) or by the host (`host`) |
| `progress` | The current step, one of 18 step codes such as `reading_documents`, `running_query` and `composing`, with timings and the step history |
| `calculation_ready` | A calculation passed its checks and can be previewed while the answer is still being written |
| `result_ready` | One data question of the turn is answered. Carries the question as this person may see it now |
| `answer` | The final answer and the stored question |
| `done` | The stream ends |
| `working` | Heartbeat |
| `error` | The stream cannot continue: `agent.off`, `agent.refused` or `answerer.unauthenticated` |

Events of the answer stream: `accepted`, `stage` (the engine's current stage and step), `text`, `answer`, `done`, `cancelled`, `working` and `error`. In this path the answerer only observes. Intake stores the question and starts the chat question worker, and the stream follows the stored progress. Closing the stream does not stop the question.

If the person's access narrows during a turn, the stream stops sending progress, narration and results for it and marks the turn as withheld.

### When a Connection Drops

The turn does not depend on the stream that started it.

| Situation | What happens |
|-----------|--------------|
| The browser disconnects | The run continues in the runtime. The web shows "The work continues. Reconnect to follow the answer." |
| The web reconnects | It invokes the runtime with the same `turn_id`. The stream attaches as an observer and sends the stored state first. The question is not asked again |
| The runner stops | The runner (the invocation that is running the turn) holds a lease of 120 s (a time-limited claim on the turn) and renews it when less than 60 s remain. A stream that connects after the lease has ended takes the turn over at once, and a stream already attached does so once the lease has lapsed for 60 s. Either continues from the saved state |
| The turn never starts | A turn that no runner claims within 90 s ends as failed, which frees the person's turn slot (one per person) |
| A data question was already submitted | The resumed run reads the question by its recorded ID |

With `KNORIA_REALTIME=1` the stream learns of a saved revision through a change notification. Without it, the stream polls the stored turn. See [Real-time Notifications](./realtime.md).

---

## The Steward

![The Knoria AI panel with a proposal to add a term, what applying it would change, and the Apply and Send for review buttons](../assets/knoria-ai-proposal.png)

The steward is the agent a person talks with about the knowledge itself. A person says what to add or fix, for example that two concepts found in different documents are the same. The steward reads what the knowledge already holds, checks what the person said against the data and writes a proposal. Nothing changes until a person confirms.

| Tool | What it does |
|------|--------------|
| `look_up` | Reads one item in full: a table, metric, term, concept, code list, code set, document or waiting change set (a group of knowledge changes that are applied together) |
| `find_documents` | Lists analyzed documents with their summary, the concepts they name and how many of their proposed changes are still waiting |
| `pending_changes` | Lists the change sets waiting for review, with their origin and author |
| `measure` | Runs a measurement through the query compiler: a published metric or an ad-hoc aggregate, optionally grouped and filtered. Returns up to 20 rows |
| `propose` | Records a proposal: new changes, waiting change sets to apply as they are, and waiting change sets it replaces |
| `ask` | Asks the person to decide: one to three questions (by the tool's description), each with two to four options. It is a different tool from the answerer's `ask`, which hands over a data question |

`measure` takes measures, dimensions, filters and a period, not SQL. The steward sends the request to the analysis worker, which compiles and runs it as it does for an answer, including the rules that leave rows out of a table's figures. A member with a limited data scope gets no documents and no pending changes from these tools.

A turn takes a message of up to 4,000 characters. A new conversation may be opened about a question, a document or a concept. The stream sends `chat`, `text`, `tool`, `check` (a measurement result), `working`, `done` and `error`.

### From Proposal to Knowledge

```
Steward calls propose
  ↓  the steward's runtime checks that the named change sets are still waiting
  ↓  and that the changes apply to the current knowledge
Proposal recorded on the chat message
  ├─ Send for review → a pending change set (origin chat:{chat_id})
  │                    the change sets it replaces are withdrawn
  └─ Apply           → one new knowledge version, after the impact review
```

Both buttons call the API, not the runtime. The person whose chat it is may send a proposal for review. Applying needs that person to be an editor, and the editor confirms the same impact review (the preview of what the change would alter) as for any change set.

With the deploy switch `KNORIA_KNOWLEDGE_REVIEW_MODE=review`, a proposal that only adds terms, concepts, metrics or relation types cannot be applied directly (409). An editor with access to all data sends it for review, and it is registered for the **Knowledge review** workspace instead of becoming a change set. How change sets and review cases are decided is described in [Knowledge](./knowledge.md).

---

## The Evaluator

![The Register from files or chat tab: the conversation with the Registration assistant on the left and four prepared drafts on the right, two of them selected](../assets/registration-assistant.png)

The evaluator prepares reference questions for [Evaluation](./evaluation.md) from the **Register from files or chat** tab. A session belongs to one editor who has access to all data.

| Tool | What it does |
|------|--------------|
| `read_source` | Reads an uploaded file of the session as located rows, up to 30 rows or 40,000 characters per call |
| `list_drafts` | Lists draft IDs, questions and missing information, 25 per page |
| `get_draft` | Reads one draft in full |
| `propose_cases` | Creates or updates up to 8 drafts per call. It never registers them |

| Limit | Value |
|-------|-------|
| Files in a session | 5, each up to 4 MiB, 8 MiB in total |
| File formats | `xlsx`, `csv`, `tsv`, `pdf`, `docx`, `txt`, `md` |
| Drafts in a session | 200 |
| Model calls in a turn | 12 |
| Time for a turn | 180 s |
| Message length | 16,000 characters |

The stream sends `started`, `progress`, `text`, `working`, `done` and `error`. When a turn reaches a limit, the drafts already saved are kept.

A draft becomes a reference question when an editor selects it under **Evaluation drafts** and registers the selection, which calls `POST /projects/{project_id}/evaluations/imports/{id}/register` on the API. The evaluator's runtime itself is not connected to the store of reference questions, and in S3 its IAM role reads and writes only the objects of registration sessions.

---

## Document Answers Streamed by Paragraph

An answer that the answerer writes from documents can appear paragraph by paragraph before the turn ends. The model first gathers evidence with ordinary tool calls. It then calls `begin_answer`, and the next response writes the answer as sections (one paragraph each) over the Bedrock ConverseStream API. The host checks and saves each section as it is completed, and a saved section is sent in the next `agent_turn` event as part of `published_sections`.

A section is shown before the turn ends (published early) only when nothing later in the turn could change it. All three conditions must hold:

| Condition | Reason |
|-----------|--------|
| The turn read document sources | Sections cite evidence the host already holds |
| No reference of the turn is a calculation (the result of a data question) | A section about a calculation may still be corrected against the result rows |
| The answer needs no coverage review (a review of whether the answer covers everything the question asked for) | A procedure question, or one mixing explanation and calculation, is reviewed as a whole and may be repaired |

In other turns the answer is shown after its checks.

Each published section has an `id`, an `index`, its `text`, its `references` and its `kinds`. The kind follows the references the section cites: `source` for what was read in documents, `project` for a definition in the project's knowledge and `calculation` for the result of a data question. One section cites references of one kind only. The web shows the kind as a label:

| Kind | Label in the web app |
|------|----------------------|
| `source` | Source-based · not approved |
| `project` | Project definition |
| `calculation` | Calculated result |

Rules that hold for every published section:

- Before a section is saved, the host checks the lease, cancellation, the deadline, the person's scope, the knowledge version and the sources again.
- A resumed run must reproduce the published sections exactly before it appends. A different prefix is refused.
- A failed or cancelled turn clears its published sections.
- The final answer must contain the same sections as the ones published.

The final writing response has an output limit of 12,288 tokens on the Claude 5.5 question models and 4,096 tokens on any other model.
