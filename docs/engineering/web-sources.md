# Importing a website as a document source

A project editor adds a public start URL, reviews the sections and estimated cost, and selects what to import. An imported page retains its text, structure and citations. A site summary brings together findings from these pages and links back to the supporting evidence.

## Discovery and reading

The worker checks the URL and its addresses, reads `robots.txt` and available sitemaps, and checks host and path scope when following links. It extracts the main HTML content as Markdown with headings, lists, code and tables. A separate menu records navigation. Canonical URLs, aliases and content hashes help identify duplicates.

| Tier | Indicators | Reader |
| --- | --- | --- |
| A | Definitions, policies and rules | The document model extracts definitions, conditions, values and relationships. |
| B | General guidance and tutorials | The document model reads each section. |
| C | Repeated sections, dated release notes or FAQ entries | The structured reader turns headings and list items into cited statements. |
| D | Tables, code-heavy references and OpenAPI descriptions | The structured reader preserves table headers and operation descriptions with their source lines. |
| E | Empty pages, indexes and sign-in forms | These remain outside the imported document set. |

`core/web/tiers.py` classifies pages from their structure, including the proportions of links, code, tables, question headings and dated sections. A tier is used for reading when it comes from the server's web import. `KNORIA_DOCUMENT_TIER_MODELS` can override the model per model-read tier. For structured pages, `KNORIA_DOCUMENT_ABOUT_MODEL` can write a short search description in the project language. The extracted statements retain their original citations. Existing documents can be inspected with `scripts/knoria_ops.py about-backfill` before running it with `--apply`.

## Estimates, limits and changed pages

Before content is available, the estimator assumes 4,800 characters per page and four characters per token. Once content is fetched it estimates by actual text length, page tier, section count, fixed prompt size, cache assumptions and configured model prices. The standard full-reading output ratios of 3.3 for Sonnet and 6.6 for Haiku were calibrated on thirty pages from each of three tiers. The summary scenario uses 0.33. These are planning inputs. Execution records supply observed usage.

A web import accepts up to 5,000 pages. The user confirms the sections and page, token and cost caps before starting. When fetched pages exceed the token or estimated cost allowance, the source enters `over_cap`. Raising the cap resumes assembly from the pages already saved.

Refresh uses ETag and Last-Modified where available. A page with unchanged extracted content reuses its previous reading. Newly discovered pages are reported separately for the editor to consider. Site summaries use the saved page analyses and section summaries, preserving links to their sources.

## API and storage

The route prefix is `/projects/{project_id}/web-sources`. Operations that change a web source require an editor with full-project data access. Read operations require the corresponding viewer access.

| Method and path | Purpose |
| --- | --- |
| `POST` on the route prefix | Create a source and start its preview. |
| `GET /{source_id}` | Read the source, preview and collected measurements. |
| `POST /{source_id}/start` | Confirm the selected sections and caps. |
| `POST /{source_id}/caps` | Resume with revised caps. |
| `POST /{source_id}/refresh` | Check previously imported pages for changes. |
| `POST /{source_id}/summary` or `GET /{source_id}/summary` | Generate or read the site summary. |

The `WEB_SOURCE#` record holds the source and current run state. The project’s web-source artifact prefix contains the preview, report, crawl frontier and collected pages. The worker moves through preview, crawl and assembly, then uses the normal collection import. For a supported API widget, it can fetch the corresponding OpenAPI specification through the same allowed host.

## Inspecting a source

```sh
uv run python scripts/knoria_ops.py web-probe "$START_URL" --out "$PROBE_DIRECTORY"
```

The probe writes the discovered pages, content, tier assignments and estimates into the selected directory. `scripts/web_reading_bench.py --probe "$PROBE_DIRECTORY" --out "$RESULTS_DIRECTORY"` compares readings of the same pages by tier, including quoted support and the reproducibility of definitions. Use `--score` to grade saved outputs without making new model requests.
