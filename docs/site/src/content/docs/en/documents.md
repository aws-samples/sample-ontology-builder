---
title: "Document Analysis"
description: "How Knoria reads files, folders and web sites into cited, versioned document knowledge"
---

## Overview

Knoria reads documents alongside the data warehouse, as the second kind of source of a project's knowledge (the project's ontology). Document analysis finds the entities (named things such as products, teams and systems), the relations between them, the definitions and the rules in a document, and attaches to each a quote from the document as evidence. The result is stored by version and read by the document viewer, [search](./search.md), the [knowledge graph](./graph.md) and [answers](./answering.md).

Each document is read in segments (pages, slides, sheet ranges, text sections or stretches of a recording). An LLM on Amazon Bedrock (the model, from here on) reads the segments, and the entities, relations, definitions and rules it reports are kept only when their quoted evidence is found in the segment's text.

Documents enter a project from **Add documents** on the Documents page:

| Choice | What it takes | Details |
|---|---|---|
| **File** | Individual files, one document each | [Supported formats and limits](#supported-formats-and-limits) |
| **Folder** | A folder, kept as one collection (the documents imported together, managed as one unit) that gets a new version at each import | [Folder imports](#folder-imports) |
| **Website** | The pages under one start URL, kept as a collection | [Web sites](#web-sites) |

Adding, analyzing again and deleting documents requires the editor role with access to the whole project data (see [Security](./security.md#sign-in-and-project-roles)).

![The Add documents dialog with its three choices: File, Folder and Website](../assets/add-documents.png)

---

## Supported Formats and Limits

The file extension decides the type; the media type sent by the browser is not trusted. A single upload (a file added with the **File** choice) with an unsupported extension is refused (HTTP 422). In a folder import, an unsupported file is skipped and listed with its reason, and a `.json` file is read only to find a manifest (a list file that carries metadata for the folder's files).

| Kind | Extensions | File | Folder |
|---|---|---|---|
| PDF | `.pdf` | Yes | Yes |
| Image | `.png` `.jpg` `.jpeg` | Yes | Yes |
| Image | `.tif` `.tiff` `.webp` | Yes | No |
| Word, PowerPoint, Excel | `.docx` `.pptx` `.xlsx` | Yes | Yes |
| Legacy Office | `.doc` `.ppt` `.xls` | Yes | Yes |
| Text | `.md` `.txt` `.html` `.htm` | Yes | Yes |
| Audio and video | `.mp3` `.wav` `.m4a` `.flac` `.mp4` `.webm` `.mov` | Yes | No |
| Table | `.csv` | No | Yes |
| API specification | `.yaml` `.yml` (OpenAPI or Swagger only) | No | Yes |

:::note
The file picker of the upload dialog lists 19 of the 24 single-upload extensions. Files ending in `.tif`, `.tiff`, `.webp`, `.flac` or `.webm` are accepted when dropped onto the dialog. A `.mov` file uploads but cannot be transcribed: convert it to MP4 first.
:::

| Item | Limit |
|---|---|
| Single upload size | 200 MiB (`KNORIA_DOCUMENT_MAX_BYTES`); a larger file is deleted and refused (HTTP 413) |
| Segments per document | 300, for every format (error `document.too_many_pages`) |
| Segment size | A text section is at most 6,000 characters, cut at paragraph boundaries; a page image at most 30,000,000 pixels |
| Office file | 10,000 archive entries, 128 MiB uncompressed |
| Spreadsheet | 100 sheets, 50,000 rows and 500,000 cells per workbook, counting the empty cells up to each sheet's last row and column; no sheet past row 50,000 or column 256 |
| Folder import | 5,000 files, 500 MiB per file |
| Web site import | 5,000 pages |

---

## Processing Flow

Every analysis, of a single upload or of a collection's document, waits its turn in one queue and then goes through the same steps. The queue is divided into lanes, and a lane analyzes one document at a time. A Step Functions state machine runs the steps in order, and each step is one run of the `AnalysisWorker` Lambda (the worker, from here on).

```
Upload completed, Analyze again, folder import or web import
  ↓
DocumentQueue (SQS FIFO, one message group per lane)
  ↓
DocumentQueueTurns (one document per lane at a time)
  ├─ take the lane's next message → claim the turn
  ├─ run DocumentAnalysis and wait for it
  └─ record the end → delete the message → start the next turn
       ↓
DocumentAnalysis
  ├─ DocumentTranscribe   recordings only: start the job, ask again every 20 s
  ├─ DocumentPrepare      split into segments, render page images
  ├─ ReadPages            pages without text: OCR line boxes + model transcription
  ├─ DocumentBatches      cut the segments into extraction batches
  ├─ AnalyzePages         each page read as a whole, pictures included
  ├─ ExtractBatches       entities, relations and statements with quotes
  └─ DocumentPublish      resolve → summarize → index → publish
       ↓
Linking (after publish)   document entities ↔ knowledge items
```

`ReadPages`, `AnalyzePages` and `ExtractBatches` do not process all their pages or batches in one go: they work through them in rounds called waves. Each wave reserves its width (how many model calls it may make at once) anew and takes twice that many items, so a long document widens from its next wave when other lanes are idle and narrows when they fill.

| Item | Value |
|---|---|
| Lanes (documents analyzed at once) | `KNORIA_DOCUMENT_LANES`, 1 to 30, default 1 |
| Model calls at once, all lanes together | 30 |
| Width a document always has | 30 divided by the number of lanes, rounded down, at least 1 |
| Timeouts | `DocumentAnalysis` 2 hours; a queue turn 150 minutes |
| Queue retention | 14 days |
| Dead-letter queue | `DocumentQueueDeadLetters`: a message taken from the queue 5 times without its turn ending is moved here (alarmed) |

The document list shows where a document is:

| Label in the app | Pipeline position |
|---|---|
| Waiting · N in line | In `DocumentQueue`, N tickets from the one being served |
| Splitting the source | `DocumentPrepare`, `ReadPages` |
| Reading the content | `DocumentBatches`, `AnalyzePages`, `ExtractBatches` |
| Linking to the data | `DocumentPublish`: entities resolved against the data |
| Synthesizing the document | `DocumentPublish`: whole-document summary |
| Preparing semantic search | `DocumentPublish`: search index |
| Adding to the knowledge | `DocumentPublish`: analysis and graph written |

---

## Reading by Format

### PDF

Each page is one segment. The lines of the text layer (the text a PDF holds as characters) are kept with their boxes (the rectangle a line occupies on the page). Every page is also rendered to a PNG at 180 dpi, which the viewer shows and the model reads when it reads the page as an image. A page whose text layer has fewer than 40 characters is read from its image (see [Images and OCR](#images-and-ocr)).

### Word, PowerPoint and Excel

Modern Office files are read from their own XML. A file whose XML declares a `DOCTYPE` or an entity is refused.

| Format | Segment | What is kept |
|---|---|---|
| `.docx` | Text section | Body paragraphs and tables in order (heading styles become headings, up to level 3), headers, footers, footnotes, endnotes, text boxes and chart text. Embedded pictures become image segments. |
| `.pptx` | Slide | Title, text frames, tables, speaker notes, chart and diagram text. Pictures become image segments. |
| `.xlsx` | Up to 60 rows of a sheet | Cell address, value, formula with its cached value (formulas are not recalculated), number format, comments, merged ranges, and chart text with the cells it draws. Sheet pictures become image segments. |

Office files are also rendered to PDF by the renderer (LibreOffice, which converts Office files; see [The renderer's isolation](#the-renderers-isolation)), so the viewer shows real pages and pictures are read in place. An `.xlsx` file is rendered only when it contains drawings or charts. The rendering supplements the native text (the text read directly from the file) and never replaces it: native segments that have text stay, and a quote of native text is placed on a rendered page when it is found on its slide's page or, in a file without slides, on exactly one page.

### Legacy Office

`.doc`, `.ppt` and `.xls` files need the renderer. It converts the file to the modern format, which is read as above, and to PDF. When conversion fails, the document fails with a message that says so.

### Images and OCR

An image file is one page per frame, with its EXIF orientation applied. Image pages and PDF pages whose text layer has fewer than 40 characters are read in `ReadPages` by two components with separate roles:

| Component | Role |
|---|---|
| `DocumentOcr` Lambda | Finds the lines of text on the page and returns their boxes. It is RapidOCR with PP-OCRv5 models on ONNX Runtime. Its reading of the text is passed to the model as a reference only. |
| Vision model | The same model that reads the document, called with the page image: one call per page, with the OCR lines. It copies the text as written and tables as Markdown tables, marks text it cannot read as `[illegible]` and text it is unsure of as `[uncertain: ...]`, and ignores instructions inside the image. |

The model's lines are paired with the OCR boxes in reading order, so a quote can be highlighted on the page. Evidence from such a page has origin `ocr`, or `vision` when no boxes were found. An image sent to the model is at most 3,200 pixels on its long edge and 3.5 MB, and is stepped down to 2,400 and 1,600 pixels when needed.

### Markdown, HTML and Text

Text files are cut into sections at headings of level 1 to 3 (never inside a code fence). HTML is converted to Markdown first. Markdown is normalized to what a reader would see once it is published on a documentation site: front matter (the block of metadata such as title and description at the top of a file) is removed (its title and description open the text), admonitions and shortcodes keep their content under a label, Liquid tags and HTML comments are dropped, and code is left exactly as written. Pictures a Markdown file refers to are listed for the model but not fetched.

### Audio and Video

A recording is transcribed by Amazon Transcribe before it is read like any other document.

| Item | Value |
|---|---|
| Formats transcribed | MP3, WAV, M4A, FLAC, MP4, WebM |
| Language | From the project's knowledge languages (`ko-KR`, `en-US`, `ja-JP`); with several, the service identifies the language among them |
| Speakers | Labeled, up to 10 |
| Segment | Up to 180 seconds or 2,400 characters, lines written as `[mm:ss S1] words` |
| Transcript | Kept per file version, so analyzing again does not transcribe again |
| Project switch | **Transcribe audio and video** in the **Edit project** dialog: on by default, changed by the project owner only. When off, recordings are not analyzed |

The job runs in the same account and Region as the worker, on a copy of the recording that is deleted with the job once the transcript is stored. The worker's permissions cover only jobs named `knoria-*`.

---

## Page Analysis

Page analysis is the step (`AnalyzePages`) in which, before extraction, the model reads a page as a whole, pictures included, and records what the page is and which figures and tables it holds. It covers every segment that has both a page image and text. The model records the page with the `record_page` tool:

| Field | Content |
|---|---|
| `kind`, `document_type`, `purpose`, `summary` | Whether the page is `content`, `blank` or `decorative`, and what it is and says |
| `figures` | Each chart, table, diagram, photo or screenshot: title, description, facts read off it, and its box |
| `transcriptions` | Text read from pictures on the page |
| `key_information`, `uncertainties` | What matters, and what could not be read with confidence |

When part of the page is too small or rotated to read, the model can call `read_region` to look at a crop:

| Item | Limit |
|---|---|
| Calls per page | 3 |
| Question | 1 to 600 characters |
| Region | `left`, `top`, `width`, `height` as fractions of the page, inside the page; `rotation` of 0, 90, 180 or 270 degrees |
| Crop sent to the model | Up to 2,400 pixels per edge |
| Answer | Up to 4,000 output tokens |

The tool takes only a region of the current page image, so a document cannot make it open a URL or a file path. Each call is stored with its question, answer, box and status (`read`, `refused` or `failed`).

What the model read from pictures is appended to the segment's text as generated spans with origin `vision`, so a quote can cite a figure. The original text is stored unchanged beside it. A page longer than 18,000 characters is read in parts of 16,000 characters, with the image sent once.

![The Documents page with a document open: its text on the left, its definitions and rules on the right, and the quoted evidence highlighted](../assets/documents.png)

---

## Extraction

Extraction is the step (`ExtractBatches`) in which the model finds the entities, relations and statements (the definitions, rules, ways a figure is computed and facts a document states) in the segments and records each with a quote as evidence. Page segments are read in batches of up to 8 segments or 6,000 characters. A text segment without a page image is its own batch, read and extracted in one call. Segments that code can read exactly are not sent to the model, and there are three kinds: a sheet range that is a complete code table (a code column and a label column, identified once per version from the header row by the model, with no formulas and no column without a recognized role), a collection page that is only front matter, and web pages of tiers C and D (for the tiers, see [Web sites](#web-sites)). The model is given the knowledge's concepts, relation types, database relations, terms and known names (the names and codes the database holds), and must answer with the `record_extraction` tool:

| Output | Content |
|---|---|
| Entities | Name, aliases, the concept it belongs to (a concept of the knowledge or a proposed new concept), attributes, and at least one mention (a quote of a place where the entity appears) |
| Relations | Subject, object, a relation type of the knowledge or a proposed new one, and a quote |
| Statements | The kind (`definition`, `rule`, `metric` or `fact`), the term, the text, the entities involved, and a quote |

Every quote is located in the segment's text by code: an exact match first, then a match that ignores spacing and table cell rules. The stored quote is the text actually found, with its offsets, its page box and its origin: `native` (text read directly from the file), `ocr` (text copied from an image and paired with OCR boxes), `vision` (other text the model read from an image) or `rendered` (text read from what the renderer converted). A claim (each entity, relation or statement the model reports) is dropped when its quote is not in the text, an entity has no mention, a concept or relation type is unknown and not proposed, or a relation points at a missing entity. Dropped claims are listed on the **Summary** tab under "Claims dropped because their evidence is not in the source". If the answer hits the output ceiling, the batch is halved and read again.

Entities are then tied to the data without a model, by key, code or defined term:

| Label in the app | Meaning |
|---|---|
| Confirmed in the data | The document's value matches a value in the data |
| Read by the model, confirmed in the data | The model read a known name, and that value is in the data |
| Defined concept | Found through a term defined in the project |
| Only in the document | No match in the data, or several candidates and none chosen; the entity gets an identifier scoped to this document |
| Not linked | No link is recorded on the entity |

Comparison with the existing knowledge happens at three points:

- The knowledge version is fixed when the analysis is requested, and the detail page shows it ("Analysis v2 (on knowledge v5, ...)").
- Concepts and relation types the knowledge does not have are kept as proposals on the **Proposals** tab. They enter the knowledge only once reviewed and applied (see [Knowledge](./knowledge.md)).
- A published document's definitions and metrics are registered as candidates and compared with the knowledge's metrics of the same word. Only a confirmed difference becomes a decision. This comparison is made only when `KNORIA_KNOWLEDGE_REVIEW_MODE` is `observe` or `review` (the default is `legacy`).

---

## Whole-document Summary and Citation Checks

During publish the model writes the whole-document summary (the overview, from here on) with the `record_overview` tool: document type, purpose, up to 30 topics and up to 30 findings, each finding with a quote and up to 6 more as evidence. Long documents are summarized in parts, and the part summaries are merged. A part holds up to 60,000 characters of segment summaries and statements, and a segment that has neither contributes up to 18,000 characters of its text; 8 parts are summarized at once. A text document of one segment gets its overview in the same call that reads it.

Code checks the overview before it is stored:

| Check | Result when it fails |
|---|---|
| Every quote of a finding is found in its segment | The finding is dropped |
| Every number in a finding appears in its quoted text (spreadsheet cell references such as `B12` are not counted) | The finding is dropped |
| Every number in the purpose appears in the document | The purpose is dropped |

Each dropped finding is recorded as an issue. A document with any issue (unread parts, model uncertainties, failed batches, dropped findings) is published as "Some parts need verification"; otherwise it is "Document reading complete".

The whole-document summary and the page readings are also prepared in the project's other knowledge languages. For search, each segment's text is indexed in chunks of 2,000 characters with a 200 character overlap, and the summary becomes the document's card (the search record that says what the document is about), one record per language (see [Search](./search.md)).

---

## Versions and Failure Handling

Each analysis is a version, and its files are kept by version in the documents bucket:

```
projects/{project}/documents/{document}/
  ├─ original/{file name}
  ├─ content/v0002/segments/00000.json, pages/00000.png, outline.json
  ├─ analysis/v0002.json        the analysis
  ├─ analysis/v0002.ttl         the same as a graph
  ├─ analysis/v0002.links.json  links to knowledge items
  ├─ knowledge-input/v0002.json the knowledge version it was read with
  └─ transcripts/{file version tag}.json
```

To read a document again, open it and select **Analyze again**. You can say what to look for this time (up to 2,000 characters), then select **Start analysis**. The published version stays in use until the new one is published; the search records of earlier versions are then deleted. A document that belongs to a collection is analyzed again by importing a new version of the collection.

| Situation | What happens |
|---|---|
| A model call is throttled or unavailable | The step is retried up to 4 times, from 30 seconds, doubling, with jitter |
| A run is cut short | Pages already read by the same reader (file, model, prompt, OCR and renderer versions) are not read again |
| A page analysis fails | The page is left to its batch, whose extraction reads it |
| A batch fails | First analysis: the batch is recorded as extracting nothing, and the document is published from the rest and marked for verification. Re-analysis: the previous analysis stays in force, with a message asking to analyze again |
| The search index step fails | The document is published without its index and marked for verification |
| Any other step fails | The error and its stage are recorded; if it was a re-analysis, the previous publication is restored |
| A late result from an older attempt | Refused: only the current attempt can publish |
| A turn cannot begin | It is given back to the queue; taken more than 3 times, the document fails and leaves the queue |

**Delete** removes the original, segments, page images, analyses, search vectors and the graph. It is refused while the document is being analyzed, when a [source context](./sources.md#source-context) (documents attached to a data source to describe its data) uses it, and for collection documents (exclude those in the collection's import instead). A rule that the document stated about another document's definition stops with it: the figure is no longer calculated by that rule. Until the worker has read that definition again, a question is given its words and not a calculation. The same holds for a page that a later import of its collection replaces or leaves out.

---

## Folder Imports

A folder is imported as a collection: its paths and original files are kept, and each import is a version of it.

1. Select **Add documents**, then **Folder**. Choose the folder and enter the **Collection name**.
2. Select **Inspect collection**. Each file is uploaded on its own, then the worker inspects what each file is.
3. Review the counts (New, Changed, Identical, Excluded) and the items to check, then select **Confirm and analyze**.
4. When the phase is "Analysis complete · ready to use", open the collection's tabs: **Knowledge graph**, **Overview**, **Documents**, **Search content**, **Decisions** and **Structured data**.

| Rule | Detail |
|---|---|
| Skipped files | Hidden paths (a part starting with `.` or `__MACOSX`), archives (never opened), files over 500 MiB, unsupported formats, empty text files, YAML that is not an API specification or cannot be read |
| Manifest | A CSV or JSON file in which at least 90% of one column's values name files of the folder. Its other columns become those documents' metadata (up to 40 keys per document) |
| Markdown front matter | Read as metadata; `title` names the document |
| API specification | YAML with `openapi` or `swagger`. Each entry under each top-level key is read as one section; references are not followed |
| Unchanged files | A document is identified by collection, path and content fingerprint, so an identical file is not analyzed again in a new version |
| Missing files | Documents absent from a new import are kept unless you select them for exclusion |
| Retired documents | Search vectors of documents that left the collection are deleted when the import is published |

CSV files are tables first. Every CSV is stored in pages of 5,000 rows (up to 1,000,000 rows and 256 columns) and is calculated, not read as text: the **Structured data** tab and the `read_collection_table` tool (used over MCP and by agent chat) return original rows or `count`, `average`, `sum`, `min` and `max`, optionally grouped by a column. Blank values are excluded, not treated as zero. A CSV of up to 1 MiB is also read as a document, with every value cited by its row and column; a larger one is kept for calculation only.

**Import a new version** repeats the steps for the same collection. **Retry failed documents** queues only the documents not analyzed yet, and **Cancel this import** stops the documents still waiting.

---

## Web Sites

A web site is fetched into a folder of Markdown files, one per page, and imported like a folder.

1. Select **Add documents**, then **Website**. Enter the **Start URL** and select **Find pages**.
2. Knoria lists the pages from the site's sitemaps without fetching page bodies and shows **Sections to import** with page counts, change dates and an estimate of tokens, time and cost.
3. Choose sections (with none chosen, all are imported), set the **Caps**, tick **I checked the estimate and the caps**, and select **Start import**.

| Item | Behavior |
|---|---|
| Scope | Same origin as the start URL (the same scheme, host and port), under the start URL's folder or the chosen sections |
| Discovery | Sitemaps named in `robots.txt`, `/sitemap.xml` and `sitemap.xml` under the start folder; sitemap indexes are followed. When no sitemap lists a page in scope, the import follows links from the start URL to depth 6 |
| `robots.txt` | The rules for the product token `knoria` (the name that addresses this crawler) are followed, or the rules for all crawlers when there are none: longest match wins, `Allow` wins ties. An unreachable or failing `robots.txt` is taken to disallow the whole site, and nothing is fetched; a missing one (4xx) is taken to allow everything |
| Pace | `KNORIA_WEB_SOURCE_PER_SECOND` requests per second (default 3), 4 pages fetched at once, pages up to 10 MiB, retries on 429, 500, 502, 503 and 504 that honor `Retry-After` |
| Request guard | HTTP(S) only, no credentials in the URL, the site's own host only. Every resolved address is checked (private, loopback, link-local and metadata addresses are refused), the connection goes to the checked address, and each redirect is checked again (at most 5) |
| Caps | Pages (default and maximum 5,000), tokens read by a model (default 5,000,000), amount in USD (default 200) |

Pages are read from the HTML the server returns; no browser runs their scripts, and pages whose content needs scripts are listed in the import report. Exact duplicates become one document, with the other URLs kept as its aliases, and blocks repeated on at least half of the pages (and on at least 3), such as a cookie notice or a footer, are removed.

Each page gets a tier from its structure, which decides who reads it:

| Tier | Pages | Read by |
|---|---|---|
| A | Mostly defined terms (glossary-like) | Model |
| B | Everything else (the default) | Model |
| C | Dated sections (release notes) or question sections (FAQ) | Code |
| D | API references drawn from a specification, code-heavy or table-heavy pages | Code |
| E | Sign-in pages, empty pages, link indexes | Not imported |

Tiers A and B use `KNORIA_LLM_MODEL_ID`, or a per-tier model from `KNORIA_DOCUMENT_TIER_MODELS` (empty by default). Tiers C and D are turned into statements by code; a small model (`KNORIA_DOCUMENT_ABOUT_MODEL`) only writes what each such page is about, in the project's base language.

After the pages are fetched, the reading is estimated per tier. If it is over the token or dollar cap, the web site shows "Over its caps" and nothing is imported; **Raise the caps and import** continues from the pages already fetched. The dollar cap also holds while pages are read: when model spend reaches it, the remaining documents stop, and **Raise the caps and read the rest** continues.

**Fetch changed pages again** asks only for the pages already fetched, using `ETag` and `Last-Modified`. A page that is unchanged (not modified, same bytes, or the same reading from other bytes) is not read again; new pages in scope are reported, not imported. **Write the site summary** builds a summary per section and for the site from the pages' analyses, without reading a page again.

---

## Links to Knowledge Items

After a document is published, linking decides which items of the project's knowledge each of its entities corresponds to. For each entity (up to 400) the worker finds up to 5 candidates in the knowledge index (the search index of knowledge items, searched by words and by meaning): concepts, terms, tables, columns and metrics. For each candidate the model answers `same` (one and the same thing), `kind_of` (an instance or a narrower kind of the candidate) or `related` (not the same thing, but connected) with a confidence. `same` and `kind_of` at 0.85 or above are accepted; the rest are proposed. If two candidates are accepted as `same` for one entity, both become proposals. The step is skipped when there is no active knowledge version. The links are stored with the analysis and drawn in the graph: see [Knowledge Graph](./graph.md).

---

## The Renderer's Isolation

The renderer is LibreOffice, which converts Office files to PDF and to the modern formats. Office files are untrusted input, so it runs in its own Lambda (`DocumentRenderer`) with no route to the Internet.

| Layer | Detail |
|---|---|
| Network | Private isolated subnets with no route to the Internet; S3 is reached through the VPC's gateway endpoint |
| Access | The renderer's IAM role has no permission to read documents. The worker passes presigned S3 links, valid for 10 minutes, for the source and the outputs |
| Process | LibreOffice runs headless (without a display) in a child process with a clean environment (the function's environment variables are not passed to it), a 240 second limit, and limits on CPU time, memory and output size. The output must start with `%PDF-`; input and output are each at most 128 MiB |
| Document | Opened hidden and read-only, macros never run, links are not updated |
| Capacity | ARM64, 4,096 MB, 5 minute timeout, 4 at once |

A seccomp filter that denies network sockets is attempted in the child process. Lambda refuses it, so on Lambda the subnet is the network isolation. For the wider picture see [Security](./security.md).

---

## Models and Settings

| Use | Model or service |
|---|---|
| Page transcription, page analysis, sheet headers, extraction, overview, entity links | `KNORIA_LLM_MODEL_ID` |
| Summary of web pages read by code | `KNORIA_DOCUMENT_ABOUT_MODEL` |
| Speech to text | Amazon Transcribe |
| Line boxes and Office rendering | RapidOCR (PP-OCRv5) in `DocumentOcr`; LibreOffice in `DocumentRenderer` |
| Search vectors | `KNORIA_DOCUMENT_EMBEDDING_MODEL` (see [Search](./search.md)) |

Settings are `KNORIA_*` environment variables. Settings that name an LLM accept Claude models only (the embedding model setting is not one of them). The stack passes only the settings marked so in the At deploy column below; a setting marked Not passed keeps its default unless it is added to the function environment (see [Deployment](./deployment.md)).

| Setting | Default | At deploy | Meaning |
|---|---|---|---|
| `KNORIA_LLM_MODEL_ID` | `global.anthropic.claude-sonnet-5-5` | Fixed by the stack | Model that reads documents |
| `KNORIA_DOCUMENT_LANES` | 1 | From the deploy settings | Documents analyzed at once (1 to 30) |
| `KNORIA_KNOWLEDGE_REVIEW_MODE` | `legacy` | From the deploy settings | `observe` or `review` registers document definitions and metrics as candidates |
| `KNORIA_DOCUMENT_REEXTRACT_GENERATION` | empty | From the deploy settings | Changing it re-extracts unchanged collection files on their next import |
| `KNORIA_DOCUMENT_MAX_BYTES` | 200 MiB | Not passed | Largest single upload |
| `KNORIA_DOCUMENT_TIER_MODELS` | `{}` | Not passed | Model per web page tier, as JSON |
| `KNORIA_DOCUMENT_ABOUT_MODEL` | `global.anthropic.claude-haiku-5-5` | Not passed | Model that writes what a web page read by code (tiers C and D) is about. Empty: the first lines of the page are its summary |
| `KNORIA_WEB_SOURCE_PER_SECOND` | 3.0 | Not passed | Requests per second to a web site |
