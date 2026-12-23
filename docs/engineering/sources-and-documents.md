# Data sources, documents and evidence

A database catalog describes physical tables. Source context records what the data owner says those tables mean. A document collection contains citable material and can answer questions even before the project has a database. Each has its own version, permissions and publication workflow.

## Database and file sources

Database connections and imported files enter the same profile, relationship measurement and publication stages after catalog capture. Preserve source identities, physical types, row keys, date boundaries and the approved project scope throughout this flow. See [architecture and analysis](architecture.md) and the [source guide](../site/src/content/docs/en/sources.md).

An upload goes through preparation, schema review and import. CSV and JSON inputs create typed tables backed by Parquet. JSON preparation supports object records and nested arrays, preserves paths and generates keys for parent and child rows. Proposed parent links still undergo ordinary relationship measurement. The importer rejects conversions that would silently change a selected numeric value. Failure in a file's child tables rolls back the outputs of that file. Successful files in the same request remain available.

Treat prepared uploads as temporary. JSON preparation has explicit input, record, nesting, output and metadata limits. Prepared objects expire after seven days, and a retry must start within six days of preparation. Imported tables read their own Parquet outputs. File deletion cleans the manifest, generated tables and object versions under the recorded prefixes. Preserve references after a failed cleanup so the operation can resume. The [file source API](../../packages/apps/api/src/knoria_api/file_sources.py) and its [tests](../../packages/apps/api/tests/test_file_sources.py) cover these boundaries.

`KNORIA_FILE_UPLOADS` controls admission of the newer upload format. Deploy compatible readers before enabling it. The JSON preparation worker receives project, upload and operation IDs. Keep source rows out of workflow payloads and logs.

## Source context

Editors can attach field dictionaries, schema sheets and definitions to a source. The parser preserves sheet, cell, source segment and exact text offsets. Structured paths distinguish nested fields and arrays from a literal key containing a period. Matching compares the declaration to the actual catalog. Ambiguous names or multiple meanings require review. A key declaration supplies evidence for measuring a relationship.

The workflow prepares a draft, records review choices and publishes a new context revision. The immutable artifacts pin the file hash, analysis version and parser version. DynamoDB stores work status and pointers. S3 stores review bodies under `projects/{project}/source-context/drafts/` and confirmed revisions under `projects/{project}/sources/{source}/context/`. Each analysis pins its context and catalog when accepted. Starting another analysis or viewing a historical answer must preserve that lineage. The feature switch is `KNORIA_SOURCE_CONTEXT`. Install compatible readers before admitting new revisions.

The published material can explain service and tenant boundaries, known date coverage, identifiers and definitions. Apply the same project, source and column visibility to questions, MCP and evidence lookups. The [parser and matching code](../../packages/core/source_context) and [source context API](../../packages/apps/api/src/knoria_api/source_context.py) are the implementation entry points.

## Document lifecycle

1. Allocate an upload, complete the upload, and start analysis. Collection imports track their own manifest and per-file outcome. Limits apply per file and per collection. The UI supports up to 5,000 files, skips archives and hidden files, and reports unsupported or oversized inputs.
2. Extract versioned segments with source locations. PDF pages retain text positions and images. Office files preserve structural information such as headings, slide notes, spreadsheet cells, formulas and cached values. OCR or rendering handles visual content where needed. Markdown normalization preserves code and produces the text used for quoting. Keep the original file.
3. Extract concepts, relations, statements and citations. Code verifies quotes against the source segment and preserves all citations needed for a claim that spans rows or pages. Partial reads, unreadable regions and incomplete indexing surface in the analysis quality metadata.
4. Publish the successful analysis and its evidence graph together with the document's current pointers. A new attempt uses a new content version. Compare its version and start time before writing so a late worker cannot replace a newer attempt. On failure restore the previously published metadata and retain the failure detail. A historical publication keeps its own content and graph.
5. Read evidence from the published revision with the caller's current access. A quotation identifies a source revision, segment and offset, and can also carry page, cell, time or image location. Literal and semantic search have different coverage. Inspect completeness, pagination and skipped segments before claiming an item is absent.

A rule often stands pages away from the figure it governs. After publication, once the document's definitions are registered and its linking started, the document's model reads which of the things the document defines each of its rules bears on. The worker reads it in an invocation of its own and keeps it beside the analysis ([statement_bearings.py](../../packages/application/documents/statement_bearings.py)). What was read stays: only the rules a call did not answer, or that no time was left for, are asked about again when the definitions are next registered. A question is given a short document's statements whole. Of a longer one it is given what it names or comes nearest to in words, each with the rules that bear on it and the words it is built on ([given_rules.py](../../packages/core/documents/given_rules.py)). The reading groups the document's own statements. It approves nothing, and a document whose rules were not read is used as before. `KNORIA_DOCUMENT_BEARINGS=0` turns the reading off; registering a document's definitions again reads what is left of one published earlier.

The [document pipeline](../../packages/application/documents/document_pipeline.py), [collection workflow](../../packages/application/documents/collections.py) and [document API](../../packages/apps/api/src/knoria_api/documents.py) implement this flow. The [English document guide](../site/src/content/docs/en/documents.md) describes supported formats, directory imports, OCR, extraction limits, table calculations, web sources and reader permissions.

### Collections and revisions

A collection lane handles one document at a time. Document pages can be processed concurrently. The lane count is configurable through `KNORIA_DOCUMENT_LANES`. Work is identified by import, file and analysis revision. Retries and cancellation recheck the current owner before promotion. Replace or delete stale vectors using their recorded revisions and preserve newer ones.

Structured collection tables use an indexed manifest and bounded page reads. Reports retain original column names and source row locations. Missing numeric cells stay missing. A source-only graph uses a revision of its own and may have no canonical knowledge version. Document-scoped evidence can become visible as individual documents or web pages finish. Linking a document entity to a database identity requires independent evidence for the mapping and a current permission check.

### Operational checks

Deployment uses `KNORIA_DOCUMENT_RENDERER_FUNCTION_NAME` for the isolated converter. Local development can use `KNORIA_DOCUMENT_RENDERER_IMAGE`. The embedding model, region and vector index must agree on dimensions. Publish graph and index artifacts only for the successful revision. Refer to the [collection API tests](../../packages/apps/api/tests/test_document_collections.py) and [document API tests](../../packages/apps/api/tests/test_documents.py) when changing publication, replacement or deletion.
