# Knowledge display performance — 2026-10-18

## Scope

Keep the existing graph, node selection, relation semantics, layout algorithm,
counts, source evidence and inspectors. The requested visual fixes restore the home
preview, align toolbar controls, remove nested select background patches, and center
the existing brand loader while the layout worker runs.

## Findings from the mixed project

The fixed v3 snapshot contains 233 tables and 1,072 metrics, of which 1,069 are valid.
Its source JSON is about 9.1 MB. A browser-only layout benchmark over that frozen
snapshot measured about 1 ms to build the concept graph, 10 ms to prepare it, and
398 ms for the existing 420-step worker layout. Reducing nodes or changing the
picture was therefore not the first remedy.

The existing full-knowledge transport sends base64 JSON over multiple responses.
Each response previously loaded, validated, annotated and serialized the whole
snapshot again. The “recent knowledge” read also repeatedly compared two full
snapshots. The unified graph had independent serial partition reads and fetched
the same document metadata twice within a request.

The local API used Uvicorn's `StatReload` over the repository. Its watched build
output contained approximately 80,000 Python files. The watcher consumed most of
one CPU core. Development-server measurements also included reloads and active
translation rounds: the project moved from v3 through v9 while measuring.
The translation UI starts a retry only on a button click; translation rounds publish
new versions as they finish. No evaluation or translation job was stopped.

## Implemented changes

- Lossless gzip negotiation for the full-knowledge page API. Existing clients
  continue to receive the original JSON/base64 format. The browser checks page
  continuity and the declared decompressed length; no snapshot fields are omitted.
- A bounded 32 MB, application-local byte cache with shared in-flight builds.
  Keys include project, user, source version and current data scope. Access is
  checked again before serving cached data.
- Reuse of recent-version comparison results under the same permissions and input
  versions.
- At most eight parallel graph partition queries, preserving strongly consistent
  reads, pagination and result ordering.
- Reuse of already-read document metadata within a request. Missing historical
  documents are still read, and current source/permission checks remain.
- Immutable snapshot locators and checked overview artifacts, so another process
  can reuse a completed view. Cache conditions include the manifest, source epoch,
  protection state, access scope, visible sources and view filters.
- Home pages with published DB knowledge no longer poll the unused legacy source
  graph for its statistics. The published graph preview takes precedence.
- Development reload watches only the actual Python source directories. Restart
  the local API to pick up the changed `mise.toml` command.

## Measurements and limits

For fixed v3, the negotiated response was about **2.3 MB in one response**, restoring
all 233 tables and 1,072 metrics. One local API measurement took about **1.6 s** for
the first compressed read and **0.17 s** for the cached read.

Using a separate API without auto-reload and a production web build, two fresh
browser contexts measured:

| Run | Home preview ready | Unified graph data and nodes available after opening |
| --- | ---: | ---: |
| First | 15.1 s | 4.5 s |
| Second | 2.4 s | 3.4 s |

These are local measurements against the deployed data, **not production p95s**.
Network/cache conditions varied substantially: separate cold graph-process trials
still took roughly 12–22 seconds, while warm trials were roughly 1.5–3.2 seconds.
The source version was changing during some trials. Do not present the warm numbers
as guaranteed cold-start latency or claim every screen opens instantly.

## Route to a stricter cold-start target

If first-use latency must consistently approach warm latency, create the overview
and encoded read artifacts as part of publication, then publish their pointers only
after they are complete. Keep access checks, deletions and revocations current at
read time. A bounded publication index would also let readers check graph revisions
without downloading every partition head. That is a separate storage/publication
change requiring concurrency and rollback review; it must not be approximated by
dropping graph nodes, hiding detail, or retaining data after access is withdrawn.

## Verification

Tests cover exact compressed/plain equivalence, legacy response fallback, bounded
cache storage, concurrent build sharing, changed scope and project revocation,
historical graph reads, source deletion, checked cached views, the restored home
preview, toolbar dimensions/colors, and centered layout loading. The existing
graph layout algorithm and SQL execution snapshot are unchanged.
