# Architecture and source analysis

Knoria answers questions against the knowledge and source data a project member can read. A published knowledge version records the tables, measured relationships, metrics and definitions available to the question engine. Document evidence has its own revision and can be read before a database is connected.

## Package boundaries

| Package | Responsibility | Internal dependencies |
| --- | --- | --- |
| `packages/core` | Domain models, analysis rules, query planning and compilation, document processing and source context | Core |
| `packages/application` | Project, question, document, analysis and review workflows. Defines ports for external services and owns application-level refusals | Application and core |
| `packages/adapters` | Implements persistence, warehouse access, model clients and execution ports | Adapters, application and core |
| `packages/mcp_contract` | Shared tool schemas, resource formats and response limits for local and remote MCP clients and the built-in agent | Packaged for the runtimes that consume the contract |
| `packages/apps` | Entry points for the web, API, answerer, worker, steward, MCP, evaluator, rendering and OCR services | Assemble the libraries and service clients required by each runtime |
| `packages/infra` | CDK stacks, deployment bundles, permissions and infrastructure tests | TypeScript infrastructure |

The question runner lives in the application layer so the HTTP interface, answerer and workers share the same orchestration. Domain operations receive readers or functions for external work. Application code expresses failures independently of the HTTP response. Each app translates a refusal for its own interface. Keep SDK calls, credentials and service-specific retry behavior in the adapter or runtime that owns them.

The Python libraries import as `core`, `application`, `adapters` and `mcp_contract`. Application entry points keep their `knoria_*` import names. Each Lambda bundle declares the workspace libraries it uses. Check changes to the import graph against the [boundary tests](../../packages/application/tests/test_import_boundaries.py) and packaging changes against the [Lambda construct](../../packages/infra/constructs/python-function.ts).

## From attached source to published knowledge

1. Capture the source catalog and read tables within the configured query and scan budgets. File imports enter the same analysis flow after typed tables become available.
2. Profile each table. The profile supplies column types, values, observed dates and distributions. Sampling and the date or partition measured matter when interpreting any claim about coverage.
3. Discover candidate relationships from names, source declarations and observed values. Measure key overlap, raw equality, cardinality, unlinked children and duplicate parent keys. A relationship can be directed, conditional on parent values or valid only for measured dates. Keep the child-to-parent direction and any conditions when interpreting its coverage.
4. Interpret tables using the captured catalog, profiles and measured relationships. A model proposes meanings, roles and metrics. Code validates references and tests the proposed metrics. Unusable metrics retain their status so callers can distinguish them from valid ones.
5. Publish the snapshot through the version and review workflow. Reanalysis can produce a candidate alongside the active knowledge. Existing answers retain their knowledge version and provenance. Verify access against the current viewer when reading a stored answer.

The analysis engine is in [core analysis](../../packages/core/analysis) and the workflow is in [application analysis](../../packages/application/analysis). The [analysis guide](../site/src/content/docs/en/analysis.md) documents current stages, limits, measurements and publication behavior.

## Concept definitions and inference

A definition gives a named concept a subject and an expression. Its parts can constrain a column, require related rows, refer to another concept, or use a relation to an individual or concept. A relation can have a parameter and unit. Each use retains its value in the relation's unit. A change to the default can therefore be reviewed without silently changing existing uses.

A model proposes the reading. The service resolves references against the catalog, retains unresolved words and asks for missing values where required. The query compiler uses the approved definition and the references declared by the specification. Inference can identify contradictions or suggest that one definition is a narrower kind of another. A proposed relationship goes through review before it becomes a confirmed assertion. The RDF/OWL export expresses the supported open-world constructs. Conditions requiring data completeness, such as absence within a time window, need query or constraint evaluation against the relevant data.

When changing a definition, check the terms that depend on it, the applicable default filters and the effect of replacing the draft. The [definition guide](../site/src/content/docs/en/definitions.md) describes the supported constructors and exports. The [inference implementation](../../packages/core/knowledge/concept_inference.py) and [ontology serializer](../../packages/core/knowledge/definitions_owl.py) define the executable behavior.

## Runtime entry points

The API authenticates requests, constructs a scoped view of knowledge and submits work. Data questions use the question worker and its execution limits. The answerer manages agent turns and observable results. The steward coordinates analysis and publication. MCP exposes selected application capabilities through the same authorization and public result filters.

See [agent turns](agents.md), [sources and documents](sources-and-documents.md), [notifications and streaming](realtime.md) and [MCP integration](mcp.md).
