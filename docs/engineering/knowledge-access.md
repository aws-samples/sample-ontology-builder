# Selecting knowledge for a question

The QuerySpec writer receives a selection from the knowledge the caller can read. The compiler and execution firewall still validate the result against the scoped catalog. Reducing the writer's input changes neither the underlying project snapshot nor the caller's permissions.

## Names, search and table selection

1. Match the question's wording to approved names, aliases and terms supplied in this conversation. A name shared by many items is weak evidence for reading a new table.
2. When knowledge search is enabled, use the permitted index results alongside BM25 table rankings. A search hit provides a candidate. Source permissions still apply. The deployment's `KNORIA_SEARCH_BACKEND` setting selects `s3vectors` (the infrastructure default), `lancedb` or `opensearch`.
3. When table selection calls the model, show compact cards with the name, description, role, service and region. The writer can distinguish similarly named tables in separate services. Short table numbers resolve only within that request. The QuerySpec prompt similarly uses scoped aliases for generated identifiers and restores the original IDs in the returned spec.
4. Add the relationships needed to connect the selected tables, relevant regional copies and tables required by row rules. A definition that the question names brings the tables and columns its calculation reads, even when the document's words name none of them. Source identity and approved relationships still govern compilation. A missing table or ambiguous service can require clarification.

`KNORIA_KNOWLEDGE_SELECTION=all` applies selection at every project size. `large` enables it above the catalog threshold. The default linking mode, `KNORIA_KNOWLEDGE_LINKING=wide`, includes the top BM25 tables and any model-selected tables with their columns. In `lean` mode the main tables retain their detail. Connecting tables can be represented by their keys and relevant columns. If model table selection fails, the regular BM25 and name-based paths remain available. A retry can widen the selection.

## Service scope and context

A service explicitly named by the person narrows candidate table roles while allowing shared joins and approved denominators. Without that choice, comparable roles in several services can require a clarification. Present service options with their supporting table references. Choosing a service does not also approve a proposed metric filter or formula.

When an agent reformulates a request, pass the person's original wording so the writer can recover explicit dates, numbers and names. If guides for different products describe different procedures, a clarification can establish which guide applies. The shared evidence must still be visible to the requesting user.

## A reading sent back

A spec that a check sends back is edited, not written again ([amended.py](../../packages/core/query/amended.py)). The writer is shown the call it made, without the fields that say nothing, with what is wrong and the words that its next call is laid over that one. A field it leaves out stays as it was, a list it changes is written whole, and `null` or `[]` empties a field. Everything after that reads the whole spec, so no check, note or stored answer differs. Two things are not kept. Why a call does not answer (`clarify`, `lacks` and the like) is said by each call that does not, and a period in days and one by its kind take each other's place. A call that was no spec at all is written whole.

## Measuring selection

`scripts/knowledge_access_gold.py` extracts the tables and columns used by a reference SQL query. `scripts/knowledge_access_recall.py --pick` measures their presence in the final rendered prompt and reports token use. Partitioned families verified by analysis can use a representative member. Also measure final answer accuracy. A prompt containing every required column can still lack the context to clarify the intended service or definition.

### Prompt cache

The default `ExecutionPolicy.cache=baseline` keeps a cache point after the table list, which every question of a project reads. The selected details and the question vary, so the QuerySpec and Direct requests have a second point after the question's own message (`cache_blocks.said_once`). Only a request sent back for another writing reads that part again. Writing a prefix costs 1.25 times its input and reading it costs a tenth, so the second point pays for itself when 100 first requests are read again more than 28 times. Over 324 turns of business questions, they were read again 48 times for the QuerySpec and 45 times for Direct SQL. The SPARQL request, at 8 times, has no second point. The point lowers cost and does not change response time: a request of 47,000 more tokens took the same 1.6 seconds to read whether they were cached or not. When assessing caching, compare repeated reads against the cost of writing new prefixes using the same project and permissions.
