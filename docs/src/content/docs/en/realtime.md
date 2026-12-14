---
title: "Real-time Notifications"
description: "How open screens learn that stored state changed: the WebSocket connection, its permissions, the notification kinds and the analysis progress API"
---

## Overview

Open screens of the web app are notified when stored state changes: an analysis step, a document, a question, a knowledge version. For this the web app keeps one WebSocket connection (deploy switch `KNORIA_REALTIME=1`). A notification says only that something changed. The screen then reads the current state from the REST API.

| Travels on the socket | Does not go through the socket |
|-----------------------|--------------------|
| `changed`: an event ID, a project ID, a kind, a resource ID and a related ID | Starting work, reading results and every data body: the REST API |
| `subscribed`, `pong`, `access_changed`, `resync`, `error` | Agent tools and questions from other apps: [MCP](./mcp.md), stateless JSON with no event stream |
| | Answer text, steps and paragraphs: the SSE streams of the [Agents](./agent.md) |

With the switch off, the screens poll the REST API: they read it again at intervals. Nothing depends on the socket: a closed connection never fails or restarts a job.

---

## Flow

This is how a written record reaches the subscribed pages. The fanout function is the Lambda function that sends one change to every connection subscribed to its project, and the router function is the Lambda function that handles connecting, subscribing and pings.

```
A worker or the API writes a record (data table, DynamoDB)
  ↓  DynamoDB Streams (new image)
Fanout function
  ├─ maps the record key to a kind, or drops it (an allowlist; no record body leaves the function)
  ├─ finds the connections subscribed to the project
  └─ checks each connection's access again
  ↓  API Gateway WebSocket API (stage live)
Subscribed page: {"type": "changed", "id", "project_id", "kind", "resource_id", "related_id"}
  ↓
REST read of the affected query only

Browser → WebSocket API → Router function ($connect, $disconnect, $default)
            connect with a ticket, subscribe, ping
```

---

## Connecting and Recovering

1. The page (the web app open in one browser tab) calls `POST /realtime/ticket` with its sign-in token and receives `url`, `ticket` and `expires_at`. A ticket is a value used once to open the connection.
2. It opens the WebSocket with two subprotocols: `knoria.progress.v1` and the ticket. No token is put in the URL.
3. It sends `{"action": "subscribe", "revision": n, "subscriptions": [{"project_id", "topics": [{"kind", "resource_id"}]}]}`.
4. The server stores the subscription, checks access again and answers `subscribed` with the same revision, the rejected topics and a grant fingerprint (a hash of the access rights) per project.
5. After that acknowledgement the page reads the current state through the REST API. A read that started before the subscription is cancelled.
6. For each `changed` message the page refreshes only the affected queries.

| Item | Value |
|------|-------|
| Ticket | One use, within 60 s. Stored as a SHA-256 digest (a hash value) |
| Session | Ends at the earlier of 1 hour after the ticket was issued and the expiry of the sign-in token. The page renews 30 s before the end with a new ticket |
| Subscription | Up to 8 projects, 32 topics per project, one subscription per project |
| Largest message the page may send | 8,192 bytes |
| Ping | The page sends `{"action": "ping"}` every 25 s. The server checks access again and answers `pong` |
| Acknowledgement wait | 10 s. If no acknowledgement arrives by then, the page reconnects |
| Reconnect delay | 0.5 s doubling up to 30 s, each delay varied a little at random (jitter) |
| Duplicate filter | A notification whose event ID was already seen is not applied again. The page remembers the last 2,048 IDs |

The web app shares one connection per tab. It subscribes once per kind and project and picks the affected screen items on delivery. Notifications that arrive close together are applied together after 120 ms.

Recovery never repeats the request that started a job. While the connection is live, a running job is still read every 60 s, and a screen with no running job is not polled. While the connection is recovering, the screen polls as it does with the switch off. A rejected subscription is not polled, except for two reads that may be allowed without it: a source whose files are being imported and an uploaded file being prepared. On reconnect, on return to the tab and when the network comes back, the page subscribes and reads again.

The server tries a send up to 3 times (after 0.05 s and 0.2 s), then drops the connection. The page notices at its next ping at the latest and reconnects.

---

## Permissions

Access is checked on subscribe, right after the subscription is stored, on every ping and on every delivery.

| Rule | Kinds |
|------|-------|
| Membership of the project (viewer or above) | All |
| Delivered only to the person the record belongs to | `question`, `agent_turn`, `knowledge_chat`, `evaluation_import` |
| Access to all data of the project | `analysis`, `analysis_progress`, `source`, `document`, `document_collection`, `evaluation`, `evaluation_import`, `source_context`, `upload` |
| Editor or above | `source_context`, `evaluation_import`, `upload` |

A grant fingerprint is a hash of the person's role and data scope and the project's document access revision (a number that changes whenever the project's document access changes). When it no longer matches, the server sends `access_changed` and removes the connection, and the page clears its cached reads and reconnects. A membership or project record change is delivered to the project's remaining connections as `resync`, and the page reads everything it shows of that project again. See [Security](./security.md#member-scopes-and-the-two-walls).

---

## Notification Kinds

| Kind | Sent when this is written | `related_id` |
|------|---------------------------|--------------|
| `analysis` | An analysis run | Source ID |
| `analysis_progress` | A phase step of a run (records per query are not sent) | |
| `source` | A source | |
| `source_context` | A source context draft, head or run | Source ID |
| `document` | A document, or a document of a collection | |
| `document_collection` | A collection or a collection import | Collection ID |
| `upload` | A file upload | |
| `question` | A question | Conversation ID |
| `agent_turn` | An agent turn | Conversation ID |
| `knowledge_chat` | A Knoria AI conversation | |
| `evaluation` | An evaluation run or result | |
| `evaluation_import` | A registration session of reference questions | |
| `knowledge` | A knowledge version, the project graph head, or a knowledge result stored only in S3 (the record of a translation job) | |
| `access` | A membership, the project record or the document access revision. Delivered as `resync` to connections whose grant fingerprint still matches | |

---

## Analysis Progress API

The source screen reads this API to show how far an analysis has come. `GET /projects/{project_id}/sources/{source_id}/analyses/{run_id}/progress` returns the bounded progress of one analysis run. It needs access to all data of the project. When the page receives an `analysis_progress` notification, it reads the API again.

| Field | Meaning |
|-------|---------|
| `status`, `stage` | `running`, `succeeded` or `failed`, and the run's stage |
| `observed` | `false` when the run recorded no steps. An unobserved run is never shown as a percentage |
| `steps` | Per phase: `unit` (`tables`, `queries` or `version`), `state` (`running`, `waiting`, `completed`, `failed`), `total`, `started`, `completed`, `failed`, `updated_at` |
| `deadline_at` | When the run times out |
| `knowledge_version`, `publication` | The knowledge version the run made and its state: `none`, `candidate`, `active`, `superseded`, `discarded`, `unknown` |
| `graph` | State of the project graph for that version: `none`, `pending`, `ready`, `failed` |
| `failed_tables`, `partial_tables`, `error` | Counts of tables that failed or were read in part, and the error text |

![The analysis progress of a source, with its stages and counts](../assets/analysis-progress.png)

| Phase | Label in the web app | Phase | Label in the web app |
|-------|----------------------|-------|----------------------|
| `profile` | Profiling | `scope_values` | Finding scope values |
| `link` | Finding relationships | `verify_exclusions` | Checking exclusion rules |
| `interpret` | Interpreting | `verify_identities` | Checking identifiers |
| `assemble` | Assembling knowledge | `row_identities` | Measuring row identities |
| `partition_lag` | Checking partition lag | `verify_changes` | Verifying edits |
| `verify_metrics` | Verifying metrics | `definition_pairs` | Comparing metric definitions |
| `verify_keys` | Verifying keys | `scope_coverage` | None (defined, not yet written) |
| `time_semantics` | Measuring time semantics | `publish` | Saving the version |

A phase is one part of the work of an analysis run, and sixteen are defined. This release writes fifteen of them: `scope_coverage` is defined and this API reads it, but the analysis does not write it as a step yet. A query is recorded only as a digest, and a failure to record progress never fails the analysis. The analysis itself is described in [Analysis](./analysis.md).

A question has a similar read: `GET /projects/{project_id}/questions/{question_id}/progress` returns its status and ordered events.

---

## Storage and Infrastructure

| Resource | Details |
|----------|---------|
| Connections table | DynamoDB, on demand, TTL on `expires_at`. Holds tickets and connections with their subscriptions |
| Router function | 512 MB, 25 s. Handles `$connect`, `$disconnect` and `$default` |
| Fanout function | 512 MB, 25 s. Reads the data table's stream |
| WebSocket API | Stage `live`, route selection `$request.body.action`, throttling 50 requests per second with a burst of 100 |
| Stream mapping (the setting that connects the data table's stream to the fanout function) | Starts at the latest record, batches of 100 within 1 s, only the failed records are reported (partial batch failures), a batch is split in two on error, 5 retries, records older than 5 minutes are skipped |
| Alarm | The fanout function reads the stream 60 s or more behind (iterator age) |

Each function has its own IAM role. On the data table the two functions may only get single items of a project partition, and only the key, deletion mark, member role, data scope and revision attributes. The API and the answerer may put tickets and nothing else in the connections table. The WebSocket URL is the stack output `RealtimeUrl`.

The answerer uses the same notifications on the server side: it watches the stored turn it streams, and falls back to polling when realtime is off.

---

## Turning It On and Rolling Back

The WebSocket API, both functions and the stream mapping are always deployed. `KNORIA_REALTIME` enables the stream mapping, the ticket route (503 when off), the answerer's watcher and the web app's connection (`realtime` in `config.json`).

| Situation | What to do |
|-----------|------------|
| Install with `deploy.sh` | Nothing. Every run writes `KNORIA_REALTIME=1` unless the `--env-file` sets another value |
| Turn it off, or back on | Put `KNORIA_REALTIME=0` or `1` in the file passed with `--env-file` and deploy again. A later run without that line writes `1` again (see [Deployment](./deployment.md#default-settings)) |

When the mapping is enabled it starts at the latest record, so earlier changes are not replayed. With realtime off, the screens poll.

:::note
Any `KNORIA_REALTIME` value other than `0` or `1` stops the deploy.
:::
