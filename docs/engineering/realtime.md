# Notifications, answer streaming and screen refresh

The WebSocket reports changes to persisted resources. A page then retrieves the current public representation through REST. The answerer uses a separate event stream for a running conversation. The two transports have different recovery points.

## WebSocket subscriptions

1. Obtain a ticket with `POST /realtime/ticket` using the signed-in session. A ticket is single use, valid up to 60 seconds and stored as a digest. Send it as a WebSocket subprotocol alongside `knoria.progress.v1`. Keep access tokens out of URLs.
2. Subscribe with a client revision, project IDs and topics. A session permits up to eight projects and 32 topics per project. The router validates membership and topic access and returns `subscribed` with the revision, rejected topics and grant fingerprints.
3. Read the initial REST snapshot after the acknowledgement. A `changed` message carries an event ID, project, kind and resource references. Deduplicate it before refreshing the affected queries. A replacement subscription preserves topics that remain subscribed. Newly attached observers wait for their acknowledgement.
4. Handle `access_changed`, `resync`, disconnection and session expiry by revalidating access and reading a fresh snapshot. Sessions end at the earlier of one hour and the sign-in expiry. Restore from REST after reconnecting. Polling remains available when realtime is disabled or unreachable. A healthy ping confirms connection to the router. The periodic recovery read also covers a stalled fanout.

The fanout Lambda maps approved DynamoDB stream keys to public identifiers and checks each subscriber's current access. The router and fanout use separate roles. Permissions restrict member and project reads to the projected attributes. The API and answerer create tickets. Working state is kept in the temporary connection table. Deploy the data stream before its consumers, install compatible readers with `KNORIA_REALTIME=0`, then enable the feature. The [realtime guide](../site/src/content/docs/en/realtime.md) gives the full protocol, permitted topics and analysis-progress API. The [application implementation](../../packages/application/realtime.py) and [API tests](../../packages/apps/api/tests/test_realtime.py) define the ticket and subscription behavior.

## Document answer streaming

The document agent explores sources and uses `begin_answer` to enter final composition. The model adapter streams structured output. It only publishes complete, validated objects from `sections[]`. A paragraph retains its source references and order. Publication is permitted only when later checks cannot change that text. Turns requiring answer-coverage repair or a check against calculated result rows finish those checks first.

Before publishing a paragraph, recheck current ownership, cancellation, time budget, knowledge revision and source access. Save the accepted section under the live execution lease. A new connection reads the accumulated `published_sections` and ongoing updates from stored state. Keep the revision and section order when merging snapshots. A terminal answer must agree with the committed sections. On source withdrawal or loss of scope, follow the current public projection. A partial JSON object, private reasoning or unverified text cannot be published as a paragraph.

`first_token_ms` measures the first model delta. `first_text_ms` measures the first nonempty text delta. A structured JSON fragment can set this time before any complete paragraph is visible. Use browser display timing to measure what the reader actually experienced. [Document streaming tests](../../packages/apps/answerer/tests/test_document_streaming.py) exercise section boundaries, replay and authorization. See [agent turns](agents.md) for progress, provisional calculations and settled data results.

## Screen reads and invalidation

Cache the latest analysis separately from the full analysis history. A status card can request `analyses?limit=1`. A review requiring a historical run still reads history. Sort analysis summaries by start time and ID before fetching the latest body. Invalidate both latest and history on relevant changes.

Pass an abort signal through navigation-triggered requests and decompression. Preserve scope checks on each page, including when reusing compressed data. Independent list reads can overlap while retaining item order and per-item authorization. A subscription acknowledgement, a permission change and an explicit refresh each require their own current read. An observer already subscribed to an unchanged topic can reuse its existing snapshot when a sibling screen changes its subscriptions.
