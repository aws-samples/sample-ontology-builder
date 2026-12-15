---
title: "Search"
description: "Search that finds a project's document passages and knowledge items by words and by meaning: what is indexed, how it is found, and the three backends that run the same search (Amazon S3 Vectors, LanceDB, OpenSearch Serverless)"
---

## Overview

Search finds the passages of a project's documents and the items of its knowledge (the project's ontology), by words and by meaning. People search documents in the **Search content** tab of a document collection (a folder or a web site imported as one set of documents), agents search them through MCP and the agent chat, and question answering uses the knowledge search to find what a question needs.

For this search Knoria keeps two search indexes: the document index, which holds document passages, and the knowledge index, which holds knowledge items. Each entry of an index is called a record. Both indexes are copies that can be rebuilt: the records of the document index from the analysis files in the documents bucket, the records of the knowledge index from the active knowledge version.

| Index | Records | Written | Read by |
|---|---|---|---|
| `documents-v1` | Passages (chunks) of each analyzed document, and one card per document and language that says what the document is about | By the worker (the Lambda function that runs background work such as analysis and indexing), before a document analysis version is published | The **Search content** tab of a document collection, the MCP tool `search_documents` in `semantic` mode, the agent chat |
| `knowledge-v1` | Knowledge items (metrics, terms, concepts, individuals, relations, tables, columns) and confirmed answers | By the worker, when a question or a definition draft finds the index behind the active knowledge version and when an editor confirms an answer | Question answering, definition drafts, document entity linking |

A search asks the index for two orders under one filter: by words (BM25 over text fields) and by meaning (nearest vectors by cosine). Knoria joins the orders by rank (reciprocal rank fusion): a hit (a record a search found) scores the sum of `1 / (60 + rank)` over the orders that found it, where rank is its position in that order. BM25 scores and cosine similarities are never added, because their scales differ.

Where the indexes are stored and searched is called the search backend. There are three, Amazon S3 Vectors, LanceDB and OpenSearch Serverless, and one is chosen at install. All three provide the same capabilities, so the document search and the knowledge search are the same on each.

:::note
The search box on the project knowledge screen (**Search knowledge**) has a similar name but is not the knowledge search this page describes, and it does not use these indexes. It reads the word index stored with the project graph. See [Knowledge graph](./graph.md).
:::

---

## Search Backends

An install has one search backend, which serves the document search and the knowledge search of every project in it. The backend is chosen at deploy: `deploy.sh` takes it from `--search-backend`. Without the flag the script asks at a terminal and preselects the backend the install already has, or `s3vectors` for a new install. The choice reaches the deployment as the `KNORIA_SEARCH_BACKEND` setting, which defaults to `s3vectors`. See [Deployment](./deployment.md) for the other options.

```bash
./deploy.sh --search-backend lancedb
```

| | `s3vectors` (default) | `lancedb` | `opensearch` |
|---|---|---|---|
| Store | One Amazon S3 vector bucket | LanceDB tables in an S3 Express One Zone directory bucket, with a DynamoDB table as the commit lock | One OpenSearch Serverless collection (`VECTORSEARCH`, NextGen collection group, 0 to 4 OCU each for indexing and search) |
| Reached through | The S3 Vectors API, from each role | The search service Lambda (see [The LanceDB search service](#the-lancedb-search-service)) | The collection's data API over HTTPS, signed with SigV4 |
| Layout | One index per kind (documents, knowledge) and project, such as `documents-v1-<project_id>` | One table per kind and project, such as `documents_v1__<project_id>` | One index per kind, records filtered by `project_id` |
| Created by | The worker, on its first write for a project | The search service, on the first put for a project | The worker, on its first write, with the field mapping |
| Words | S3 Vectors' own full-text search, one analyzer per copy of a text field | A full-text index over a `keywords` column that the search service tokenizes itself | `multi_match` over `standard`, `nori` and `kuromoji` fields |
| Meaning | Cosine distance, `float32`, 1,024 dimensions | Cosine distance over the stored vectors (no vector index is built) | `knn_vector` with cosine similarity, 1,024 dimensions |
| Values one filter may compare | 80 | 10,000 | 10,000 |
| `current` field on document index records (marks a record of the published version) | Yes | No | No |
| Marker of the backend that indexed a document, kept on the document's own record (`search_index`) | `s3vectors-1` | `lancedb-1` | `opensearch-1` |
| Extra install setting | None | `KNORIA_SEARCH_AZ_ID`, the Availability Zone ID of the directory bucket. `deploy.sh` finds one for the region, or reads it from `--env-file` | None |

:::note
Choose the backend at the first deploy. A deploy that changes it does not move the index: documents already analyzed keep the earlier marker and, until they are indexed again, are not searched and are listed in the search result's `unavailable_documents`. Each project's knowledge is embedded again by its next question.
:::

The IAM role of each process is granted only what that process does. The capabilities in the table are described in [What every backend provides](#what-every-backend-provides).

| Role | Capabilities | `s3vectors` actions | `opensearch` data access |
|---|---|---|---|
| Worker | put, delete, search, visible | `QueryVectors`, `GetVectors`, `GetIndex`, `CreateIndex`, `PutVectors`, `DeleteVectors` | Read, describe, create and update index, write document |
| API | search, delete (a document a person deletes) | `QueryVectors`, `GetVectors`, `DeleteVectors` | Read, describe, write document |
| MCP server, answerer (the web chat's agent) | search | `QueryVectors`, `GetVectors` | Read, describe |

With `lancedb`, all four roles hold `lambda:InvokeFunction` on the search service, and the service accepts every call from each of them. The split between writers and readers is then kept only by the capabilities each process is built with.

---

## What Every Backend Provides

Every backend provides the same four capabilities. A process receives only the ones it needs, and calling one it was not given is an error.

| Capability | Meaning |
|---|---|
| `put` | Writes records. A record is a `key`, its `fields` and an optional `vector`. Putting a key again replaces the record |
| `delete` | Deletes records by key |
| `search` | Returns the orders asked for, best first: `words`, `meaning` and `exact` |
| `visible` | Says whether a search finds every key now. The document index waits on it before a version is published |

A query carries a filter, the text and the text fields to search by words, a vector, and a size (the number of hits to return per order). The filter has five forms over string and integer values: equality (a field equals a given value), membership (a field is one of the listed values), all (every condition holds), any (at least one condition holds) and negation (a condition does not hold). A record without a field passes a negation on that field on every backend.

| Limit | Value |
|---|---|
| Hits per order | Up to 200, default 20 |
| Values one filter may compare | 10,000 (80 on S3 Vectors) |
| Record key | Up to 512 bytes |
| Vector | 1,024 finite numbers (no NaN or infinity) |

An index or table that was never written has no hits, not an error. A backend that fails is reported as a failure, never as an empty result. The `exact` order (values matched as written in keyword fields) is part of each backend, but the document search and the knowledge search do not ask for it.

---

## Embeddings

Embedding turns a text into a vector of numbers, and texts with similar meanings get vectors that are close to each other. Meaning search compares these vectors. The records of both indexes and the queries are all embedded by one model.

| Item | Value |
|---|---|
| Model | `amazon.nova-2-multimodal-embeddings-v1:0` on Amazon Bedrock |
| Dimensions | 1,024 |
| Region | `us-east-1` |
| Input | Text of 1 to 8,192 characters. Truncation is off (`truncationMode: "NONE"`), and an answer that reports truncation is refused |
| Purpose | `GENERIC_INDEX` for stored records, `TEXT_RETRIEVAL` for queries |
| Timeouts | Indexing in the worker: 60 s read, up to 3 retries. A query while a person or a question waits: 2 s connect and 5 s read, up to 2 attempts |
| Query vector cache | 128 texts per process, and 32 entries for 300 s in the document search |

:::caution
The text to embed (the text of the records put into both indexes, and the queries) is sent to Amazon Bedrock in `us-east-1` whatever region Knoria is installed in. The deployed stack fixes the model and region in the environment (`KNORIA_DOCUMENT_EMBEDDING_MODEL`, `KNORIA_DOCUMENT_EMBEDDING_REGION`) and its embedding policy grants `bedrock:InvokeModel` for that model in that region only.
:::

---

## Indexing Documents

Indexing a document cuts the text of its segments (the units an analyzed document is divided into, such as pages, slides and sheet ranges) into chunks, embeds them and puts them into the document index. The worker does it for each document analysis version in the `index` step of the document pipeline, shown in the UI as **Preparing semantic search**. See [Documents](./documents.md) for the steps before it.

| Item | Value |
|---|---|
| Chunk size | 2,000 characters of a segment's text |
| Overlap | 200 characters (a chunk starts every 1,800) |
| Context header | Up to 4,000 characters |
| Records per document version | Up to 10,000, cards included |
| Records embedded and put at once | 256 |
| Wait for the records to be found | Up to 120 s, polled every 2 s |

Each chunk has a context header, which says which document and which part of it the chunk comes from and what it is about. The header is searched by words and embedded together with the chunk (`context + "\n" + text`), but it is never quoted as evidence.

```
<folder> · <document name> · <segment title> · <document summary, first 400 characters>
<what the page analysis read: summary, key information, figure titles, descriptions and facts>   up to 2,000
<names of the entities and the statements found inside this chunk>                             up to 1,500
```

The folder is present only for a document that came from a collection. Besides the chunks, each version gets one card per language: the document name, its summary in that language and the names of its 12 most mentioned entities. A card is a record with `segment` set to `-1` and no source hash, and it is found by meaning only. A chunk record looks like this:

```json
{
  "key": "project-1a2b3c4d5e6f#document-20260105093000123456-9f2c1a#2#14",
  "fields": {
    "project_id": "project-1a2b3c4d5e6f",
    "document_id": "document-20260105093000123456-9f2c1a",
    "document_version": "document-20260105093000123456-9f2c1a#2",
    "analysis_version": 2,
    "segment": 6,
    "start": 1800,
    "end": 3800,
    "source_sha256": "9c1e...",
    "text": "A rental returned after its due date is charged a late fee for each day past the rental duration ...",
    "context": "store-operations-guide.pdf · Late fees · How the Sakila stores rent, bill and collect ...",
    "current": true
  }
}
```

The record's vector of 1,024 numbers is not shown. A record of a collection document also carries `collection_id`. The `current` field exists only on S3 Vectors. The same entries are kept in S3 beside the analysis, so another index can be loaded without embedding again. The ledger kept with them records how many records the version has, and a later deletion of the version's records goes by it:

```
projects/<project_id>/documents/<document_id>/content/v0002/search/
├─ vectors.json     ledger: record count, model, dimensions, retired flag (written before any vector)
├─ 00000.json       shard: up to 64 entries with their text, context and vector
├─ 00001.json
└─ manifest.json    format "document-search-1", model, dimensions, shard and chunk counts
```

A new version becomes the searchable one in this order:

```
index        chunks and cards embedded, put, and waited for until a search finds them
  ↓
promote      S3 Vectors only: the version's records are put again from the shards with current = true
  ↓
publish      the document's own record gets analysis_version, search_indexed = true, search_index = <marker>
  ↓
retire       records of earlier versions are deleted by their ledgers
```

- If indexing fails, the version is still published, without search: its quality is `partial` with an issue, and `search_indexed` stays false.
- If the promote step fails, the publish fails and the analysis is recorded as failed; it runs again only when a person starts it. An indexed version is never published while no search finds it.
- If the retire step fails, the old records stay until the next publish or the deletion of the document. No search returns them, because every hit is checked against the published version.
- Deleting a document deletes the records of all its versions before its files. Erasing a project deletes its records from both indexes.
- When a collection publish drops a document, its records are deleted and its marker becomes `retired`. A later import that includes it again indexes it again from the stored analysis.

---

## Document Query Flow

The document search takes a query and returns the document passages that match it by words or by meaning, each with its quote. The API route is `GET /projects/{project_id}/documents/search/meaning`. The **Search content** tab calls it with `collection_id`, and its **Continue search** button asks for the next page with `next_cursor`. A `document_id` limits the search to one document.

![The Search content tab of a collection: a question, the passages found with the file each comes from, and Continue search](../assets/search-content.png)

```
Access check       the asker is at least a viewer and sees the whole project (checked again after the search)
  ↓
Searchable set     documents that are analyzed, have search_indexed, and carry this install's marker
  ↓                (the others are listed in unavailable_documents)
Query vector       Nova embedding of the query, purpose TEXT_RETRIEVAL
  ↓
Passage query      filter: project, published versions, segment is not -1
  ├─ words         BM25 over text and context
  └─ meaning       nearest vectors by cosine
  ↓
Fuse by rank       words + meaning, then each document's best passage before any document's next
  ↓
Card query         filter: project, published versions, segment is -1; meaning only
  ↓
Fuse by rank       the passage order + the documents in the order of their cards
  ↓
Citation check     each hit's segment is read from S3; its SHA-256 must equal the record's source_sha256
  ↓
Version check      every returned document is still analyzed at the same analysis_version
  ↓
Result             matches, next_cursor, unavailable_documents, incomplete (another page follows, or some documents were not searched)
```

- **Published versions.** On LanceDB and OpenSearch the filter lists each searchable document's `document_version`. On S3 Vectors, where a filter compares at most 80 values, it is `current = true` plus the `document_id` or `collection_id` asked for. On every backend each hit is then checked against the document's published version.
- **Cards.** A card stands for its document's best passage. A document found only by its card is not added. If the card query fails, the passage order is used as it is.
- **Sizes.** The passage query asks for `min(200, (offset + limit) × 3)` hits per order, the card query for `min(200, (offset + limit) × 4)`.
- **Evidence.** One result per document and segment. The quote is the indexed span of the segment as it is now, cut at 600 characters. `read_as` is the first 1,200 characters of the context header. A hit whose segment no longer matches its hash is dropped, and its document is listed in `unavailable_documents`.
- **Refusals.** `403` for a member whose scope is not the whole project (see [Security](./security.md#member-scopes-and-the-two-walls)), `404` for a `document_id` outside the project, `409` when a document changed during the search or the cursor no longer matches.

| Parameter | Value |
|---|---|
| `query` | 1 to 2,000 characters |
| `limit` | 1 to 20, default 10 |
| `cursor` | Up to 2,000 characters, taken from the `next_cursor` of the previous response. It is bound to the query, the scope and the state of the documents searched, and is refused once any of them changes |

```json
{
  "mode": "hybrid",
  "matches": [
    {
      "document_id": "document-20260105093000123456-9f2c1a",
      "name": "store-operations-guide.pdf",
      "analysis_version": 2,
      "score": 0.032787,
      "title": "Late fees",
      "source": null,
      "locations": [],
      "evidence": {
        "segment": 6, "start": 1800, "end": 2400, "origin": "native", "box": null,
        "quote": "A rental returned after its due date is charged a late fee for each day past the rental duration ..."
      },
      "read_as": "store-operations-guide.pdf · Late fees · How the Sakila stores rent, bill and collect ..."
    }
  ],
  "next_cursor": "",
  "incomplete": false,
  "unavailable_documents": []
}
```

---

## Multilingual Text

Meaning search is the same on every backend. Word search depends on how each backend cuts text into words.

| Backend | Korean | Japanese | Other text |
|---|---|---|---|
| `s3vectors` | Document `text` and `context` use the `ko` analyzer. Knowledge `labels` and `text` are searched as three copies together, each with its own analyzer: `ko`, standard and `en` | Every text field has a `ja` copy (such as `text__ja`). It is searched only when the query is written in Japanese: it has kana, or kanji and no Hangul | The same analyzers. The query text is cut at 1,024 characters |
| `lancedb` | Hangul runs are cut by the morphological analyzer Lindera with the ko-dic dictionary, without endings and particles. Each word also gives its character pairs, so a name matches the same name with a particle | Kana and kanji runs are cut by Lindera with IPADIC, without particles and auxiliary verbs | Other runs are cut by ICU word breaks. An identifier joined by `-`, `_` or `.` is kept whole beside its parts. Every word is lowercased |
| `opensearch` | `nori` subfield | `kuromoji` subfield | `standard` analyzer on the field. The three are scored together (`most_fields`) |

Two things hold on every backend. A document has one card per language its summary is prepared in, so a question in one language finds a document written in another by what it is about. A knowledge record carries the names and synonyms of its item in every prepared language (`ko`, `en`, `ja`).

---

## Knowledge Search for Questions

When a question is asked, Knoria selects the part of the knowledge the question needs before the model writes its plan for the answer. Knoria calls this linking the question to the knowledge. The knowledge index is one of the ways items are found: it finds an item even when the question uses other words than the names registered in the knowledge, or another language. See [Answering questions](./answering.md) for what happens next. Three switches control the selection, and a deploy can set them.

| Switch | Values | Default | Effect |
|---|---|---|---|
| `KNORIA_KNOWLEDGE_SEARCH` | `0`, `1` | `1` | Turns the knowledge search on. When off, questions are linked without the index, and confirmed answers are not indexed |
| `KNORIA_KNOWLEDGE_SELECTION` | `all`, `large` | `all` | `all`: for every question, only a selection of the knowledge goes into the prompt. `large`: only for a question whose prompt with the whole catalog (all of the knowledge) is past 200,000 estimated tokens |
| `KNORIA_KNOWLEDGE_LINKING` | `wide`, `lean` | `wide` | `wide`: every column of each selected table. `lean`: when the model picked tables, the picked and named tables in full, and the other tables by their keys and the columns asked for |

**Records.** Knoria makes one record per metric (only a valid one), term, concept, individual, relation, table and column of the active version. The embedded text is the kind, the names joined by ` / `, and the item's text, cut at 4,000 characters. The key ends with a hash of the content, so a changed item is a new record. Indexing embeds only new keys, deletes the keys that are gone, and writes a ledger to `projects/<project_id>/knowledge/search-ledger.json` in the artifacts bucket (model, backend, version, keys).

**When it is indexed.** A question or a definition draft that finds the ledger behind the active version asks the worker to index, once per version, and searches what is there. A project with no ledger yet is linked without the index.

```
Question
  ↓
Selection applies?       all: always.  large: only past 200,000 estimated tokens (else the whole catalog is sent)
  ↓
Step "Finding relevant knowledge"
  ├─ Approved names      items the question names by an approved name (a name registered in the knowledge); their tables come first
  ├─ Knowledge index     words + meaning over knowledge-v1: 60 hits per order, 3 s budget
  ├─ Table BM25          the top 8 tables of the in-process table index
  └─ Model pick          asked only past the 200,000-token target
  ↓
Tables needed beside them    the shortest join paths between the selected tables, and what their rules read
  ↓
Prompt                   the selected tables; the answer is still compiled and checked on the asker's whole view
```

- **Quotas.** The fused hits are kept per kind: 8 metrics, 6 terms, 4 concepts, 6 tables, 10 columns. Only the strongest metric or term hit adds the tables it needs. The other items are kept in the prompt where their tables are already selected.
- **What the asker may see.** The filter leaves out records that need a table or column hidden from the asker, when the hidden list fits the backend's filter size. Every hit is then checked against the asker's view, so a longer list is still enforced. See [Security](./security.md#member-scopes-and-the-two-walls).
- **Failures.** If the query embedding fails, words alone are searched. If the search fails or takes longer than 3 seconds, the question is linked without it.
- **A miss.** When an answer fails because the selected tables lack what the question needs, the question is linked once more: with the tables the failure names, or with twice as many tables (16) and the model pick. Other failures keep the first answer.

Three other readers use `knowledge-v1`. Definition drafts and document entity linking look up existing items for a word, and keep a hit found by meaning alone only at cosine 0.55 or more. Confirmed answers are stored as records of kind `example`, one per project language, written when an editor confirms an answer. They are left out of every item search and are read only when a new question looks for similar confirmed answers. See [Knowledge](./knowledge.md).

---

## The LanceDB Search Service

With `lancedb`, the index is served by one Lambda function, the search service, which every searching role invokes.

| Item | Value |
|---|---|
| Runtime | Container image on `provided.al2023`, ARM64 |
| Memory and timeout | 2,048 MB, 2 minutes |
| Libraries | `lancedb` 0.27.2, `lindera` 2.3.4 with ko-dic and IPADIC embedded, `icu_segmenter` 2.4.0 |
| Store | `s3+ddb://<directory bucket>?ddbTableName=<lock table>` |
| Commit lock | DynamoDB table `SearchLock` with the keys `base_uri` and `version` |
| Role | `s3express:CreateSession` on the bucket, read and write on the lock table |
| Read consistency | Every read sees the latest commit |

| Call | Request | Answer |
|---|---|---|
| `put` | `records`, each a `key`, `fields` and `vector` | `{"written": n}` |
| `delete` | `keys` | `{"deleted": n}` |
| `visible` | `keys`, `filter` | `{"visible": true}` |
| `search` | `query` with `filter`, `text`, `exact`, `exact_fields`, `vector`, `size` | `{"words": [...], "meaning": [...], "exact": [...]}` |

Every request is one JSON object with a `call` and an `index`, such as `{"call": "delete", "index": "documents-v1", "keys": [...]}`.

- A put replaces the record of the same key. The service cuts the record's text fields into words (see [Multilingual text](#multilingual-text)) and stores them in `keywords`. The full-text index is created with a table's first records.
- New rows are searched before the full-text index includes them. The table is compacted and its index brought up to date when 2,000 rows wait for the index or 64 small files have gathered.
- The filter arrives as structure, never as SQL: `{"op": "eq", "field": "project_id", "value": "project-1a2b3c4d5e6f"}`, with `op` one of `eq`, `in`, `all`, `any` and `not`. The service checks every field against the index's columns and builds the predicate itself. A record with an unknown field is refused.
- A refused request answers `{"error": "...", "refused": true}`. A failure of the store fails the call, and the calling process reports the search as unavailable.
- The calling process sends 50 records per put and 500 keys per delete, with a 5 s read timeout for a search and 120 s for a write.

---

## Search through MCP

An agent outside the web app searches a project's documents with the MCP tool `search_documents`. The tool has two modes. See [MCP server](./mcp.md) for how clients connect.

| Mode | How it searches | Scope | Result |
|---|---|---|---|
| `literal` (default) | Reads the segments of each document and matches the query as written, ignoring case | The project, or one `document_id`. Documents without a search index are searched too | `search_mode: "literal_source_text"`, an excerpt from 160 characters before the match to 320 after it, `complete`, `next_cursor` |
| `semantic` | The hybrid search (words and meaning) of [Document query flow](#document-query-flow) | The project, one `document_id`, or one `collection_id` | `mode: "hybrid"`, and on each hit `analysis_version`, `source_revision`, `publication_revision`, `claims_withheld` and `uri` |

| Limit | Value |
|---|---|
| `query` | 1 to 200 characters |
| `limit` | 1 to 20, default 10 |
| `cursor` | Up to 2,000 characters |
| Literal scan per call | 40 segments, 12 segment reads of up to 5 segments, 12 seconds. When a limit is reached, the call returns with `next_cursor` |

A `collection_id` requires `mode="semantic"`. In semantic mode the tool reads each hit's document again, which checks the caller's access, and refuses the result if a document changed during the search. Both modes mark the result with `untrusted_content: true`, because the excerpts are document text.

The agent chat (behind `KNORIA_AGENT_CHAT`) calls the same tool, shown in its steps as **Search document text**. See [Agents](./agent.md).
