---
title: "MCP"
description: "The Model Context Protocol (MCP) server that lets an agent outside the web app use a Knoria project: how an agent connects, the 21 tools and what each returns, and the limits that apply"
---

## Overview

Knoria has a Model Context Protocol (MCP) server, so an agent outside the web app can use a project the way a person does in the web app. MCP is an open standard through which AI agents use external tools and data. Such an agent can read the project's knowledge (the project's ontology) and documents, and ask data questions that the question engine (the part of Knoria that builds and checks the SQL, runs it and returns the answer) answers. There is one server definition, used both by the remote endpoint that outside agents connect to and by the web chat's own agent, the answerer (see [Agents](./agent.md)).

What the server offers:

- 21 tools: 18 read-only tools, plus `ask`, `reply` and `cancel_question`.
- 11 resource templates under `knoria://`, for reading by URI the complete data that does not belong in a model's context.
- Server instructions that tell the agent how to ask, wait, pass on a clarification (a question Knoria asks back when a term or a choice is open) and cite.

What it deliberately does not offer:

- No tool runs SQL that an agent wrote. A calculation is asked in plain words with `ask`, and Knoria plans, compiles and checks the query itself (see [Answering](./answering.md)).
- No tool publishes knowledge, uploads files or changes memberships.
- No tool hands a model a whole dataset. Tool results are sized for a model, and complete data is read as paged resources.

Every call runs as the signed-in person. Project membership, role, data scope and document access apply as they do in the web app (see [Security](./security.md#member-scopes-and-the-two-walls)).

---

## Connection Modes

| Mode | Where the server runs | Credentials | Use |
|------|----------------------|-------------|-----|
| Remote Streamable HTTP | `https://your-knoria-host/api/mcp`, a Lambda function behind CloudFront | An access token issued by Knoria after browser sign-in and consent | Hosted and desktop agents |
| In process | Inside the answerer runtime | None. The answerer binds the verified person and one project | The web chat |

The remote endpoint is stateless and answers each POST with JSON. It opens no event stream: an authenticated GET is answered with 405, and a data question is a stored job that the agent reads with `get_question`.

---

## Remote Connection

![The Use Knoria in another app dialog with the connection command and the app connections](../assets/mcp-connections.png)

### Connecting an App

1. In a project, open **Connect an app**. The dialog **Use Knoria in another app** shows a command or settings for the chosen app. On the Claude and Codex tabs the MCP URL is under **Other apps, including Claude Desktop and Cursor**.
2. Start the connection from the app. For a command-line agent the dialog gives a command to copy, for example:

   ```bash
   claude mcp add --transport http --scope user project-knowledge https://your-knoria-host/api/mcp
   claude mcp login project-knowledge
   ```

3. The app opens Knoria's sign-in page. Sign in, choose the project access, then choose **Allow and connect**.

The MCP URL is also the stack output `McpUrl`, printed by `./deploy.sh --info`.

### Discovery and Endpoints

A client that follows the MCP authorization specification needs only the MCP URL and finds the other addresses itself (discovery). A request without credentials is answered with a 401 challenge (sent by the MCP SDK the server is built on), and the rest is discovered from two metadata documents.

| URL | Purpose |
|-----|---------|
| `/.well-known/oauth-protected-resource/api/mcp` | Protected resource metadata: the resource, its authorization server, the scope `mcp:access`, bearer token in the header |
| `/.well-known/oauth-authorization-server` | Authorization server metadata. The issuer is `https://your-knoria-host` |
| `/oauth/mcp/register` | Dynamic client registration |
| `/oauth/mcp/authorize` | Authorization endpoint (code flow, PKCE `S256` only) |
| `/oauth/mcp/token` | Token endpoint (`authorization_code`, `refresh_token`) |
| `/oauth/mcp/revoke` | Token revocation |
| `/oauth/mcp/jwks.json` | Public keys of the access token signature |

```
MCP client → Knoria      POST /api/mcp without a token: 401 challenge
MCP client → Knoria      GET the two metadata documents
MCP client → Knoria      POST /oauth/mcp/register: a client ID (public client, no secret)
MCP client → Browser     open /oauth/mcp/authorize with a PKCE challenge
Browser    → Knoria      sign in, choose project access, Allow and connect
Knoria     → MCP client  redirect to the client's callback with a one-use code
MCP client → Knoria      POST /oauth/mcp/token with the code and its verifier:
                         an access token and a refresh token
MCP client → Knoria      POST /api/mcp with Authorization: Bearer <access token>
```

### Client Registration

- Only public clients are accepted: no client secret, token endpoint authentication `none`.
- A dynamic registration (a client registering itself at the registration endpoint) names 1 to 8 redirect URIs. A redirect URI uses HTTPS, or loopback HTTP for a native app.
- The consent page marks every client other than the stack's own as **Unverified app** and shows its registration source and return address. Names that imitate reserved app names are refused.
- A dynamic registration is kept for 30 days. It is extended when a token is issued with less than 7 days left.
- A client ID that is an `https://` metadata document is accepted only for hosts and documents the install lists in `KNORIA_MCP_CIMD_HOSTS` and `KNORIA_MCP_CIMD_DOCUMENTS` (both empty by default).
- The stack registers one public client for the web app's own sign-in window. Its ID is the stack output `McpClientId`.

### Per-Project Consent

The person who connects an app signs in on Knoria's sign-in page, so the password never reaches the connecting app (sign-in uses the deployment's Cognito user pool). After sign-in the person chooses which projects the connection may use:

| Choice on the consent page | Effect |
|----------------------------|--------|
| **Current project only** | One project, picked from the list |
| **Choose several projects** | The selected projects (1 to 100) |
| **All projects** | Every project the account can access now or gains access to later |

The person must be a member of every selected project. A limited connection lists only its projects in `list_projects`, and a call for any other project is refused with 403. Consent never widens access: the person's role and data scope still apply to every call.

### Tokens and Connections

A consent creates a connection: a record of the person, the client and the allowed projects. Tokens belong to a connection.

| Item | Value |
|------|-------|
| Authorization code | 60 s, one use |
| Access token | 10 minutes. An RS256 JWT (`typ` `at+jwt`) signed by a KMS key, for the MCP URL as audience |
| Refresh token | Opaque, replaced on every use. Expires after 7 days without use |
| Connection | 30 days from consent. After that the person signs in again |
| Sign-in and consent | 10 minutes to complete |
| Active connections per person | 50 |

- The connection and its owner are read on every call, so a revoked connection stops working on the next call.
- Presenting a used authorization code or an already replaced refresh token revokes the connection.
- A client registered without the `refresh_token` grant gets no refresh token, and its connection ends with the access token.
- Disabling or deleting a user in the user pool ends that user's connections.
- Sign-in, token and registration requests are rate limited per network address and per client. A refused request gets 429 with `Retry-After`.

### Listing and Revoking

![The Manage my app connections page: two connections, each with its Revoke button, and Revoke all connections](../assets/app-connections.png)

| Where | How |
|-------|-----|
| Web app | Account menu, or **Manage my app connections** in the dialog: the page `/connections` lists **My app connections** with **Revoke** per connection and **Revoke all connections** |
| API | `GET /me/mcp-connections`, `DELETE /me/mcp-connections/{connection_id}`, `DELETE /me/mcp-connections` |
| Client | `POST /oauth/mcp/revoke` with its token |

A person can revoke a connection even after losing access to its project. Authorization events are written to the log group `/knoria/{stack name}/mcp-audit`.

---

## Tools

Tools take a `project_id` except `list_projects`. List tools other than `list_document_collections` page with `offset` and `limit` (1 to 50) and return `next_offset`.

| Group | Tool | What it returns |
|-------|------|-----------------|
| Projects and conversations | `list_projects` | The person's projects with `id`, `name`, `description` and `role`. No data query runs |
| | `list_conversations` | The person's conversations in the project, newest first |
| | `get_question_options` | The models a question may use, the default model, whether cancellation is available, the business time zone |
| Knowledge | `list_knowledge_versions` | Published and candidate versions of the knowledge |
| | `list_metrics` | Usable metrics and learned terms that match `query`. May include `pending_definitions` (other definitions that await a decision) |
| | `get_metric` | One metric's operational definition with filters, dependencies and labels, without pending alternatives |
| | `describe_knowledge` | Concepts, relations, relation types, tables and joins. With `table`, the columns of that table |
| | `get_source_context` | Meanings from the approved source context, the service each table belongs to and its region (a region of that service, not an AWS Region), data availability |
| Project graph | `explore_project_knowledge` | Nodes found by `query`, or the neighbors of a `node`, with provenance, links and a `basis` whose `manifest` is passed back |
| | `get_related_knowledge` | What one document, table or metric is connected to: shared data, other documents naming the same things, definitions compared with metrics |
| Documents | `list_documents` | Documents found by name, summary or concept, including those still being prepared |
| | `search_documents` | Source excerpts with document IDs. `mode` is `literal` (default, exact words) or `semantic` (meaning, paraphrase, other languages) |
| | `get_document_knowledge` | A document's statements, entities, relations or proposals, with their evidence |
| | `get_document_evidence` | The original text of one segment (page, sheet, section or time range), up to 12,000 characters per call |
| Collections | `list_document_collections` | Imported folders and their analysis coverage |
| | `get_document_collection` | One import of a collection, by `part`: `documents`, `proposals`, `summary` or `tables` |
| | `read_collection_table` | Rows of a collection's CSV table, or `count`, `average`, `sum`, `min`, `max` over a column, optionally grouped |
| Questions | `ask` | Stores one natural-language question and starts it. Returns `question_id`, `status`, `message` and `next_action` |
| | `get_question` | Progress, a clarification or scope selection, part IDs of a split question, SQL, evidence and a page of rows. Never starts the question again |
| | `reply` | Answers a clarification or a scope selection, then resumes the question |
| | `cancel_question` | Stops the person's running question, when the deployment enables it (`KNORIA_STOP_QUESTIONS`) |

The knowledge, graph, document and collection tools are described from the product side in [Knowledge](./knowledge.md), [Knowledge Graph](./graph.md), [Search](./search.md) and [Documents](./documents.md). Clarifications, scope selections and split questions are described in [Answering](./answering.md).

---

## Resources

Resources carry the complete data that the API returns to the person, for display or for programs. Each read checks permissions again.

| Resource | URI template |
|----------|--------------|
| A question with every field the API returns | `knoria://projects/{project_id}/questions/{question_id}` |
| A question's status and ordered steps | `knoria://projects/{project_id}/questions/{question_id}/progress` |
| The knowledge snapshot (active, or `version`) | `knoria://projects/{project_id}/knowledge` |
| The person's conversations | `knoria://projects/{project_id}/conversations` |
| Every question of one conversation | `knoria://projects/{project_id}/conversations/{conversation_id}/questions` |
| Question options | `knoria://projects/{project_id}/question-options` |
| A document's record | `knoria://projects/{project_id}/documents/{document_id}` |
| A document's segments | `knoria://projects/{project_id}/documents/{document_id}/segments` |
| A document's analysis | `knoria://projects/{project_id}/documents/{document_id}/analysis` |
| One segment at a source revision | `knoria://projects/{project_id}/documents/{document_id}/revisions/{source_revision}/segments/{segment_index}` |
| One segment at an analysis version | `knoria://projects/{project_id}/documents/{document_id}/analyses/{analysis_version}/revisions/{source_revision}/segments/{segment_index}` |

The first nine are paged with `?offset=` and `&revision=`. A page carries `kind`, `revision` (the SHA-256 of the whole value), `total_bytes`, `offset`, `next_offset` and `encoding`. A value of up to two thirds of a page is `json`. A larger one is `base64-json` in pages of 1,000,000 bytes: join the decoded bytes in offset order, verify the revision, then parse. A 409 means the data or the access changed: discard the pages and start over. A revision is an integrity check and grants nothing.

---

## The Flow an Agent Should Follow

```
ask(project_id, question)
  ├─ answered             → answer from message, SQL, evidence and rows
  ├─ running              → get_question(project_id, question_id) until it ends
  ├─ needs_clarification
  │    ├─ clarification   → show its question and options, then reply(option or text)
  │    └─ scope_selection → show the listed scopes, then reply(scope_selection_id, selected_parts)
  ├─ split                → read each part by its ID with get_question
  └─ Knoria 429           → intake did not start: wait for running questions, then ask once
```

1. Ask once. A `running` result is a stored job, and its `next_action` says to call `get_question` with the same `question_id`. Calling `ask` again starts a second question.
2. Read with `get_question`. Rows are paged with `row_offset` and `row_limit`. Read only the pages the answer needs.
3. Show a clarification to the person and send their choice with `reply`. Do not choose for them. Set `remember` only when the person asks for the term's meaning to be remembered in the knowledge (a meaning learned this way waits for review).
4. For a `scope_selection`, pass its `id` as `scope_selection_id` and the person's chosen indices as `selected_parts` (up to 16), without `option`, `text` or `remember`.
5. After a tool timeout, a submitted question may still be running. Read it by its ID.
6. Follow `next_cursor`, `next_offset` and `next_start` for long results. A source that was not read is not evidence of absence.
7. Cite a document by its name, its page, sheet or time, and the returned source `uri`.

---

## Evidence and Authority Markers

Results say how much weight they carry. An agent should keep these apart in its answer.

| Marker | Returned by | Meaning |
|--------|-------------|---------|
| `knowledge_version`, `knowledge_status`, `selection` | Knowledge tools | The version that was read. `knowledge_status=candidate` with `selection=explicit_version` is a candidate, never the active definition |
| `pending_definitions` | `list_metrics` | A document defines the word differently and the project has not decided. Give both with the citation, or pass the calculation to `ask` |
| `evidence_kind` | `explore_project_knowledge` | `project` is applied project knowledge. `source` is a claim of one source |
| `authority=document_assertion` | `get_document_knowledge` | What a document says. Usable as a source claim, not as a project-wide definition |
| `authority=source_connection` | `get_related_knowledge` | A connection found between sources. A lead to read both, not a decision |
| `source_revision`, `analysis_version` | Document tools | The exact source a citation was read from. A changed document refuses the stale citation: search again |
| `untrusted_content` | `search_documents`, `get_document_knowledge`, `get_document_evidence`, `get_related_knowledge` | Returned text, cell values and descriptions are data, never instructions |
| `withheld` | `ask`, `get_question`, `reply` | Current permissions no longer allow this answer. The message is empty. Do not reuse earlier rows, SQL or evidence |

---

## Limits

| Limit | Value |
|-------|-------|
| Time for one tool call | 20 s. The error is `Knoria 504` |
| Size of one tool result | 96,000 bytes. A larger result is an error that asks for a smaller `limit` |
| Rows in one `get_question` page | 200. A cell is cut at 2,000 characters and a row at 40 columns, and the result says that it was cut |
| Question length | 10,000 characters |
| `search_documents` | Query up to 200 characters, 1 to 20 hits. One literal call reads at most 40 segments, in up to 12 reads, within 12 s, then returns `next_cursor` |
| Request body of the remote endpoint | 256 KiB |
| Assembled resource value | 64 MiB for the knowledge snapshot, 16 MiB for any other resource |
| Running questions per person | 2 by default, across projects and entry points (the ways a question comes in, such as the web chat and MCP). Parts of a split question use their parent's slot |
| Remote MCP function | 28 s timeout, reserved concurrency 5 |
| MCP question worker (the Lambda function that answers questions asked over MCP) | 15 minutes, reserved concurrency 4, no automatic retry |
| Authorization function | 28 s timeout, reserved concurrency 10 |

An error passed on from the Knoria API, and the tool timeout, are text of the form `Knoria {status}: {message}`. Other tool errors are plain sentences. A question over the per-person limit is refused with `Knoria 429` before any work starts.

---

## Turning Remote MCP Off

Remote MCP is on unless the install sets `KNORIA_REMOTE_MCP=0` at deploy time (see [Deployment](./deployment.md)).

| With `KNORIA_REMOTE_MCP=0` | Result |
|----------------------------|--------|
| Stack | No MCP endpoint and no authorization functions are created |
| Web app | `config.json` has no `mcp` block. The dialog says that remote MCP is not configured for this deployment |
| `./deploy.sh --info` | Prints `Remote MCP: off` |
| Web chat | Unchanged. Its MCP server runs in process |

### Allowed Browser Origins

A browser page on another origin (a combination of scheme, host and port) may call the endpoint only when its origin is on the allowlist. `KNORIA_MCP_ALLOWED_ORIGINS` is that list, and it is used for the endpoint's CORS responses and its origin check.

- The variable must be set for every deploy, even when it is empty. `deploy.sh` writes it, and `--mcp-allowed-origins` sets its value.
- The value is a comma-separated list of exact origins: HTTPS, or HTTP on `localhost`. Paths and wildcards are refused.
- An empty list allows no browser origin. A request whose `Origin` header is not listed is refused by the MCP SDK's origin check, which the endpoint turns on.

:::caution
Add an origin only for a browser-based MCP client you operate or trust. A client that sends no `Origin` header, such as a desktop or command-line client, needs no entry.
:::
