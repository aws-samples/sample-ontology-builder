# Agent turns and progress events

The built-in web agent chooses project tools. Numerical questions go to the question engine through `ask`. Document tasks read scoped evidence. The host owns authorization, limits, cancellation, result publication and recovery. The [agent guide](../site/src/content/docs/en/agent.md) describes the experience for a project member.

## Submission and recovery

`POST /projects/{id}/chat/turns` accepts a turn before the answerer starts `agent_run`. The caller can reconnect using the same turn ID or read `GET /chat/turns/{id}`. Lease ownership protects state transitions. The project, requester, selected model and response language belong to the accepted request. The API treats an empty conversation ID as a request for a new conversation and rejects incompatible reuse of an existing request ID.

The web sends `wake` in the session of a person's coming questions as they open the chat ([wake.py](../../packages/apps/answerer/src/knoria_answerer/wake.py), [useAgentWake.ts](../../packages/apps/web/src/lib/useAgentWake.ts)). It carries a project ID alone, needs membership and starts the question worker through the invoke permission the answerer already has. It is a help: nothing may depend on it having run.

For the opening message in a new conversation, the answerer can send the project and turn IDs to a question worker as the agent begins reading ([ahead.py](../../packages/application/questions/ahead.py), `KNORIA_PLAN_AHEAD`). The worker checks the live turn and the person's access and prepares at most one model request. It keeps the reply in memory and cannot execute SQL during preparation. The ordinary question must still be admitted and claimed. Only a single `ask` in the first response, with the original question unchanged, can use the early worker. It rechecks ownership, permissions, cancellation and the knowledge version. Only an identical first model request can use the reply. The usual worker can take over if the early worker never claims the question. Follow-ups take the usual route. Logs under `question.ahead` record request and reuse counts. Unused model work appears under `ahead` in cost metrics, including a separate count for requests without measured usage.

Persist the tool call before execution. A stable turn and tool-call ID identify the data question through retries. Checkpoint the result after execution. An internal data question points to its turn through `agent_turn_id`. Query splitting uses `parent_id`. Each stored question keeps its regular answer, SQL, clarification and result references. Recovery rechecks access, cancellation and sources. Pending review resumes from its checkpoint. A completed review can finish publication from `completion_ready`.

The host enforces model, tool, time, question and context limits. An admission 429 waits within the existing question's time budget and keeps its ID. A submission with an unknown outcome needs reconciliation before any new submission. A cancellation at `POST /chat/turns/{id}/cancel` is recorded before propagation to the turn's data questions and split parts. Orphan recovery releases slots after the claim window, including when conversation creation never finished.

## Model and data boundaries

The server supplies project, identity and model arguments to its tools. Tool output, documents and conversation history are untrusted data. The agent can propose a clarification. Answering it or requesting that a term be remembered requires the person's input. Every tool read checks the current scope. The turn's explanation is accessible only while the viewer covers the scope used to create it. Raw tool output and private checkpoints stay private.

The Bedrock request builder removes signed `reasoningContent` from the outgoing copy of history before changing tools, compacting or composing. It retains tool IDs and results, omits empty messages and preserves the private transcript for recovery. The smoke paths `agent_chat.history_compose` and `agent_chat.history_compacted` exercise successive provider requests.

## Events on the answerer stream

A connection starts with acceptance and turn state. It can receive `agent_turn`, `stage`, `working`, `progress`, `narration` and ready-result events before the final `answer` and `done`, or an `error`. Ignore unknown event types for forward compatibility. Persisted turn state is the reconnect point. [The stream implementation](../../packages/apps/answerer/src/knoria_answerer/agent_stream.py) and [progress tests](../../packages/apps/answerer/tests/test_agent_progress.py) cover event ordering and public filtering.

| Event or turn field | Consumer contract |
| --- | --- |
| `progress` | `turn_id`, `sequence`, `step`, `text`, `words`, `language`, timestamps and elapsed milliseconds describe the current activity. `history` includes up to 64 steps. Replace the current step when a new one arrives. A retracted composing preface can change the step at the same sequence. `first_result_ms` and `total_ms` describe server timing. |
| `agent_turn.turn.current_plans` | Replace the whole array with the latest authorized plans. Each includes its question ID, revision, attempt, stage, step, measure and group labels, default filters, relationships and interpreted period. A retry, different path, completion, cancellation or access change can withdraw a plan. |
| `calculation_ready` | A checked computation is available while document evidence is pending. The envelope contains `turn_id`, `part_id`, `call_id`, `preview_id`, `ready_at`, `elapsed_ms` and the filtered question. The question remains running. Replace `calculation_previews` from the latest turn snapshot and remove a superseded, expired or inaccessible preview. |
| `result_ready` | The public question contains the settled answer. The envelope gives its `turn_id`, `part_id`, `call_id`, split `index` and `of`, `ready_at` and `elapsed_ms`. Display keyed by part ID. Recheck ownership and public access immediately before sending. |
| `narration` | Deduplicate using `turn_id` and `sequence`. A completed line has `source`, `kind`, `text`, `words`, `language`, `at` and `final`. Host lines can describe a measured period, metric, default filter or row count. Only complete, publishable agent prefaces are retained. |

A settled result must have answered its data question and passed the current scope check. Incomplete planned figures, missing services, unanswered clarifications and results subject to recalculation stay out of early publication. Split parts can settle independently. Stop and failure prevent new ready-result events. A preview needs an active lease and current revision. It does not release the worker slot or finalize costs.

Steps follow observed workers and tool calls. They cover schema search, interpretation, date checks, query execution, result review, evidence retrieval, composition, answer coverage and bounded retries. Advance the elapsed display locally between events. Use server step codes for translation and the supplied text for unknown codes. The [step definitions](../../packages/application/questions/agent_steps.py) provide the complete list. The [streaming guide](realtime.md) explains publication of document paragraphs and live screen updates.
