---
title: "Knowledge Graph"
description: "The project's ontology as a graph: what the graph holds, how each knowledge version and document gets into it, and what reads it"
---

## Overview

Knoria builds an ontology of each project's data from three kinds of sources: databases, documents and concept definitions. The product calls it the project's knowledge. The knowledge graph is that ontology written as a graph: business concepts and the relations between them, tied to the tables, columns, code lists, terms and metrics of the data. Each analyzed document adds a graph of its own, which holds the entities and statements found in the document, each with its quote, linked to the items of the ontology.

Knoria writes the graph when a knowledge version is published and when a document is analyzed, and keeps it in Amazon Neptune. The graph is a derived view: every named graph in it can be rebuilt from files that publishing wrote to S3. The source of truth stays the knowledge snapshot described in [Knowledge Model and Versions](./knowledge.md), and SQL is always compiled from that snapshot, not from the graph.

| In the graph | Not in the graph |
|--------------|------------------|
| The ontology of each published knowledge version: concepts and their relations, tables, columns, code lists, terms, metrics | Warehouse rows. No row of a source table is copied into Neptune |
| The R2RML mapping of each published version: how a row would become triples (subject, predicate, object: the unit a graph is made of) | Candidate and discarded knowledge versions |
| One graph per analyzed document version: entities, statements with their quotes, links to knowledge items | Document files and their full text |

The mapping graph holds templates such as `urn:knoria:{project_id}:row/{table}/{key}`, never the rows themselves. An instance IRI (the identifier of one particular thing in the data, such as one customer) appears as a node only where a document names a key value, a code or a term value that resolves to it.

At answer time only document graphs are read, for two things: the document evidence behind an answer, and the rules that documents state about the tables selected for a question. The graph reader (the Lambda function that makes these reads) names the document graphs its statement queries read, and its link query matches `kn:linkedTo` triples, which only document graphs hold. The ontology and mapping graphs of a version are loaded beside them (a document's link points at an IRI that the ontology graph defines), but no part of the product reads their triples back. The graph loader (the Lambda function that writes the graph to Neptune) only asks Neptune which named graphs exist, when it loads modules (the pieces a version's graphs are split into) and when it drops or counts a project's graphs.

```
publish v{NNNN}                          analyze a document (v{NNNN})
  ├─ ontology.ttl, mapping.ttl             └─ analysis/v{NNNN}.ttl
  └─ graph-modules.json                          ↓
        ↓                                        ↓
graph loader Lambda (inside the graph VPC, the only writer)
        ↓
Neptune named graphs
        ↓
graph reader Lambda (read-only role) → document evidence and document rules for a question
```

---

## Named Graphs and IRIs

The knowledge graph is not one large graph but a set of named graphs: each published version's ontology and mapping, and each analysis version of a document, has a graph of its own, so one graph can be read, replaced or dropped by its name. Every graph name starts with the project's namespace, `urn:knoria:{project_id}:`. Each name is also listed in DynamoDB before the graph is written (`PK PROJECT#{project_id}`, `SK NAMED_GRAPH#{name}`), so deleting a project or a document can drop its graphs by name.

| Named graph | Content |
|-------------|---------|
| `urn:knoria:{project_id}:graph/ontology/v{NNNN}` | The ontology of one published knowledge version |
| `urn:knoria:{project_id}:graph/mapping/v{NNNN}` | The R2RML mapping of the same version |
| `urn:knoria:{project_id}:graph/module/{kind}/{digest}` | One content-addressed module that version graphs are assembled from (`kind` is `ontology` or `mapping`) |
| `urn:knoria:{project_id}:graph/document/{document_id}/v{NNNN}` | One analysis version of one document |

Loading a version never removes another version's graph. Each item inside the graphs is named by an IRI (its identifier), in these forms:

| Item | IRI under `urn:knoria:{project_id}:` |
|------|--------------------------------------|
| Table, column | `table/{table}`, `column/{table}/{column}` |
| Join | `join/{join_id}` |
| Concept, relation type, concept relation | `concept/{name}`, `relation-type/{name}`, `relation/{id}` |
| Term, metric | `term/{term}`, `metric/{metric_id}` |
| Code list, code | `codes/{domain}`, `codes/{domain}/{code}` |
| Concept instance (a template that a key value fills in) | `entity/{concept}/{key}` |
| Row (a template of the same kind, in the mapping graph only) | `row/{table}/{key}` |
| Document, statement, segment | `document/{document_id}`, `document/{document_id}/statement/{id}`, `document/{document_id}/segment/{index}` |

In an IRI path segment made from an id, a dot becomes `__` and other characters outside ASCII letters, digits, `-`, `_` and `~` are percent-encoded, so the table `sakila.rental` is `table/sakila__rental`. A snapshot in the `scoped-v1` identifier format (which gives each table an opaque id) writes these segments as `v1/` followed by the hex of the UTF-8 bytes instead, and its concept instances as `entity-v1/{scope}/{concept}/{key}`. Publishing refuses a snapshot in which two names would encode to the same IRI (`knowledge.rdf_identifier_collision`).

---

## Vocabularies

The graphs are written in RDF, the W3C standard that states each fact as a triple. A vocabulary is a set of class and property names used in those triples. Knoria uses the standard vocabularies where they apply, and its own vocabulary (the last row of the table) only for what they do not cover.

| Vocabulary | Used for |
|------------|----------|
| RDF, RDFS | Table classes (`rdfs:Class`), column properties (`rdf:Property`), labels and comments |
| OWL | Concepts as `owl:Class`, relations as `owl:ObjectProperty` with `rdfs:domain` and `rdfs:range` |
| SKOS | Labels in each language (`skos:prefLabel`, `skos:altLabel`), definitions, `skos:broader`, code lists as `skos:ConceptScheme`, accepted document links as `skos:exactMatch` and `skos:broadMatch` |
| R2RML | The whole mapping graph |
| PROV | `prov:generatedAtTime` on a document |
| SHACL | The quality shapes, in the namespace `urn:knoria:shapes#` |
| `kn:` (`urn:knoria:vocab#`) | What the standards do not cover: `kn:tableRole`, `kn:grain`, `kn:columnRole`, `kn:aggregation`, `kn:filter`, `kn:timeColumn`, `kn:appearsIn`, `kn:viaJoin`, `kn:coverage`, and the document terms `kn:Statement`, `kn:evidence`, `kn:quote`, `kn:linkedTo` |

### Ontology Graph

The ontology graph states what one knowledge version holds: its concepts and their relations, tables, columns, code lists, terms and metrics. Every text is tagged with its language: the base words (those written in the knowledge's base language) with that language, each translated form with its own. An abridged, illustrative excerpt:

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:concept/customer> a owl:Class, skos:Concept ;
    skos:prefLabel "Customer"@en, "고객"@ko ;
    kn:identifiedBy <urn:knoria:PROJECT_ID:column/sakila__customer/customer_id> .

<urn:knoria:PROJECT_ID:table/sakila__rental> a rdfs:Class ;
    rdfs:label "Rentals"@en ;
    kn:tableRole "event" ;
    kn:physicalTable "sakila.rental" .

<urn:knoria:PROJECT_ID:metric/sakila__rental__rental_count> a kn:Metric, skos:Concept ;
    skos:prefLabel "Rentals"@en ;
    kn:onTable <urn:knoria:PROJECT_ID:table/sakila__rental> ;
    kn:aggregation "count" ;
    kn:timeColumn <urn:knoria:PROJECT_ID:column/sakila__rental/rental_date> ;
    kn:status "valid" .
```

A concept that is a kind of a broader one carries both `rdfs:subClassOf` and `skos:broader`. A term is a `skos:Concept` and a `kn:Term` that points at its tables and columns with `kn:refersTo`.

### Mapping Graph

The mapping graph holds the rules for reading a table's rows as triples: a table becomes a class, its columns and joins become properties. The rules are standard R2RML (the W3C language for mapping relational data to RDF) and nothing else, so an OBDA (ontology-based data access) engine, which turns a query over the ontology into SQL, can read the graph unchanged. In this product that engine is Ontop, described below. A table is mapped as a class only when its row key was counted unique (`key_verified`): R2RML is read under set semantics, where two rows that share an IRI become one. A parent table without such a key is still reached through a join that measured the parent's key unique, as that join's target and not as a class. Each mapped table reads a rows view and not the table itself: the table without the rows that its exclusion rules leave out (rules that keep rows such as those of test users out of every figure), in a schema named after the knowledge version. The illustrative excerpt omits the one `rr:predicateObjectMap` that each column gets:

```turtle
@prefix rr: <http://www.w3.org/ns/r2rml#> .

<urn:knoria:PROJECT_ID:map/sakila__rental> a rr:TriplesMap ;
    rr:logicalTable [ rr:tableName "\"knoria_rows_v0012\".\"sakila__rental\"" ] ;
    rr:subjectMap [
        rr:template "urn:knoria:PROJECT_ID:row/sakila__rental/{knoria_key_0}" ;
        rr:class <urn:knoria:PROJECT_ID:table/sakila__rental> ] ;
    rr:predicateObjectMap [
        rr:predicate <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ;
        rr:objectMap [
            rr:parentTriplesMap <urn:knoria:PROJECT_ID:map/sakila__customer> ;
            rr:joinCondition [ rr:child "\"customer_id\"" ; rr:parent "\"customer_id\"" ] ] ] .
```

The rows views (the relations under `knoria_rows_v{NNNN}`) are declared to Ontop only. They are not created in the warehouse: before SQL runs, each one is replaced by the query that selects the table's kept rows.

---

## Graph Modules and the Loader

Publishing splits each of the two graphs, ontology and mapping, into pieces called modules. A module whose content did not change is the same module in the next version, so a new version loads only what changed.

| Step | Detail |
|------|--------|
| Split | A named subject and the blank nodes that hang from it stay together as one component |
| Bucket | Components are placed into at most 32 buckets per graph by a hash of their subject name |
| Address | A bucket's sorted N-Triples are one module, named by the SHA-256 of its body: `projects/{project_id}/knowledge/graph-modules/{digest}.nt` |
| Reuse | A module whose digest the previous version already has is not written again |
| Manifest | `graph-modules.json` in the version folder lists the modules of `ontology` and `mapping` |

The `LoadGraph` step of the analysis state machine, and every other publish, invokes the graph loader for the new version.

```
graph loader (project_id, version)
  ├─ version is not `published`           → skipped (a candidate is loaded when it is applied)
  ├─ list the graph names in DynamoDB
  ├─ for each module not yet in Neptune: check its SHA-256, insert it into its module graph
  ├─ one update: CLEAR the version graphs, ADD each module graph to them
  │    (ontology and mapping become visible together)
  ├─ success → graph_loaded: true, then the quality check
  └─ failure → retried, then graph_error is recorded on the version
```

| Item | Value |
|------|-------|
| Module size limit | 30 MiB per module, 32 MiB per update request |
| Attempts | Up to 3 within one invocation, with backoff |
| Lambda | Timeout 10 minutes, memory 2048 MB, in the isolated subnets of the graph VPC |
| Document graph | Replaced in one request: `CLEAR SILENT GRAPH`, then `INSERT DATA` (32 MiB limit) |
| Versions without a manifest | Loaded from `ontology.ttl` and `mapping.ttl` directly |

A failed load never fails the publish: the version is active and answers questions from its snapshot, and its record shows `graph_error`.

---

## Document Graphs and Links

A document graph states what the analysis of one document found, and there is one per analysis version. It holds the document node, the document's entities (the things it names), relations between entities, and statements (`kn:Statement`) of kind `definition`, `rule`, `metric` or `fact`. An entity is typed by a knowledge concept or by a concept the document proposes, and a proposed concept has a document-scoped IRI (an IRI under the document's own). Every mention, relation and statement points at a segment (one of the pieces the document was split into) and carries the quoted words (`kn:evidence` with `kn:segment` and `kn:quote`). The graph is written as Turtle next to the analysis (`analysis/v{NNNN}.ttl` under the document's prefix) and loaded before that analysis version becomes the document's visible one.

An entity gets its IRI by fixed rules, without a model, so the same input always gives the same IRI:

| Resolved by | When | IRI |
|-------------|------|-----|
| `key`, `code` | The name, an alias or an attribute value is a key value the database holds for that concept, or a code's name in its code list | The concept instance IRI, `entity/{concept}/{key}` |
| `term` | A project term names it and points at that value | The same instance IRI |
| `document` | Nothing matched | An IRI scoped to that document |

Two or more matches are not chosen between: they are recorded as `kn:maybeSameAs` candidates. The exception is when exactly one of them is a key of the concept's own table (the table whose rows are the concept's instances), and that one is taken. A match that rests only on words the model wrote, and not on words quoted from the document, keeps the document-scoped IRI in the graph. After the linking below, an entity judged a kind of a concept, whose names find exactly one row in that concept's own table, takes that row's instance IRI.

A link ties a document entity to a knowledge item. After a document is published, a model judges each entity against its nearest knowledge items: whether the entity is that item (`same`), an instance or a narrower kind of it (`kind_of`), or only related to it (`related`).

| Item | Value |
|------|-------|
| Target kinds | Concept, term, table, column, metric |
| Judgement | `same`, `kind_of` or `related`, with a confidence |
| Accepted without a person | `same` or `kind_of` at confidence 0.85 or higher |
| Everything else | Stored as `proposed`. When more than one `same` link of an entity reaches that confidence, all of them are left as proposals |
| Batch | 20 entities per model call, 5 candidates per entity, at most 400 entities per document |
| Stored | `analysis/v{NNNN}.links.json`, then the document graph is written and loaded again |

An accepted link is written as its SKOS match (`skos:exactMatch` for `same`, `skos:broadMatch` for `kind_of`) plus one plain `kn:linkedTo` triple to the item's own IRI in the ontology graph (for a column, to its table as well). Every link, accepted or proposed, is also a `kn:link` node with `kn:target`, `kn:relation`, `kn:status`, `kn:confidence` and the reason. An abridged excerpt with illustrative ids:

```turtle
@prefix kn:   <urn:knoria:vocab#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:document/DOC_ID/statement/s1> a kn:Statement ;
    kn:kind "rule" ;
    rdfs:comment "A film is returned within its rental period."@en ;
    kn:about <urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> ;
    kn:inDocument <urn:knoria:PROJECT_ID:document/DOC_ID> ;
    kn:evidence [ kn:segment <urn:knoria:PROJECT_ID:document/DOC_ID/segment/3> ;
                  kn:quote "Films must be returned within the rental period." ] .

<urn:knoria:PROJECT_ID:document/DOC_ID/entity/e1> rdfs:label "rental period" ;
    skos:exactMatch <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration> ;
    kn:linkedTo <urn:knoria:PROJECT_ID:column/sakila__film/rental_duration>,
                <urn:knoria:PROJECT_ID:table/sakila__film> .
```

This is how a document graph and the ontology graph connect. Linking changes nothing in the knowledge itself. On the **Knowledge graph** screen and in the MCP exploration tools, an accepted link appears as a confirmed connection, and a `related` link at confidence 0.7 or higher as a candidate. See [Documents](./documents.md) for the analysis that produces the entities.

---

## What Reads the Graph

Two things are read from the graph at answer time: the document evidence behind an answer, and the document rules read before a question is answered. Both are read by the graph reader Lambda, the only component that queries Neptune at answer time. Its queries are fixed, only IRIs and words are filled in, and it accepts only graph names under the project's own `graph/document/` prefix.

| Read | What it returns | Limits |
|------|-----------------|--------|
| Document evidence behind an answer | Statements about the instances an answer's conditions picked (the one customer a condition names, for example), definitions of the metrics and terms it used, and statements about document entities linked to the tables, columns and metrics it read | At most 8 evidence items, 12 knowledge items asked, 24 document graphs for instances, 30 seconds overall |
| Document rules read before a question is answered | Statements of kind `rule`, `definition` or `metric` about entities linked to the tables selected for the question, the concepts those tables hold with their broader concepts, and the terms that refer to those tables | At most 8 statements, within 3 seconds |

Both reads run only for a person who may read all of the data: a document may describe any table, so a member kept to part of the data is not shown them. A read that fails or is late does not hold up the question, which goes on without it, and an answer whose evidence read was incomplete says so. The link read follows accepted links only. Its query is first sent without naming a graph, and rows from graphs other than the ones asked for are dropped (the item below is illustrative):

```sparql
PREFIX kn: <urn:knoria:vocab#>
SELECT DISTINCT ?g ?node ?named WHERE {
  VALUES ?item { <urn:knoria:PROJECT_ID:table/sakila__rental> }
  GRAPH ?g { ?named kn:linkedTo ?item . ?node kn:about ?named . }
} LIMIT 64
```

### Quality Check

The quality check verifies that the project's graph meets four conditions, such as every concept having a label and every statement having a quote. The conditions are written as SHACL shapes (SHACL is the W3C standard for stating the form a graph must have). After each version load, the graph loader validates the project's graph against the four shapes and stores a summary as `graph_quality` on the version record. The check works on the published files (the ontology rebuilt from the snapshot, and each analyzed document's Turtle from S3), not on a read back from Neptune. A failed check does not undo the load. The shapes can be downloaded in the web app under **Download as ontology** (**Quality shapes (SHACL)**).

| Shape | Checks |
|-------|--------|
| `ConceptLabels` | Every concept has a label in each of the project's languages |
| `ConceptHierarchy` | No concept is a kind of itself through its broader concepts |
| `LinkTargets` | What a document entity is linked to is a concept, table, column, term or metric the ontology holds |
| `StatementEvidence` | Every statement has a quote and names its document |

### What Does Not Read Neptune

| Component | Reads instead |
|-----------|---------------|
| SQL compilation (QuerySpec, model-written SQL) | `snapshot.json` |
| Ontop | `mapping.ttl`, `ontology.ttl` and `ontop-metadata.json` from S3 |
| The **Knowledge graph** screen and the MCP exploration tools | A project graph projected from the snapshot, document analyses and link files |

---

## Ontop

Ontop is an OBDA engine: it translates a query written in SPARQL, the query language for graphs, into SQL by following a mapping. Knoria uses it to serve a version's mapping as a virtual graph: SPARQL goes in, SQL comes out, and no triple of data is ever stored. It is the second answer path, tried after QuerySpec and before SQL written by the model (see [Answering](./answering.md)). Ontop is an optional stack, turned on with `KNORIA_ONTOP` at deploy time.

```
question → model writes SPARQL over the mapping's classes and properties
  → Translator Lambda → Ontop on ECS Fargate (reformulation only)
  → SQL → rows views expanded → the same firewall and executor as every other answer
```

The model sees a class per table and a property per column and per measured join, so a query has this shape (illustrative):

```sparql
SELECT ?customer (COUNT(?rental) AS ?rentals) WHERE {
  ?rental a <urn:knoria:PROJECT_ID:table/sakila__rental> ;
          <urn:knoria:PROJECT_ID:join/sakila__rental-%3Esakila__customer%3Acustomer_id> ?customer .
}
GROUP BY ?customer
```

| Item | Value |
|------|-------|
| Engine | Ontop 5.5.0 on ECS Fargate (ARM64, 2 vCPU, 8192 MiB), one task in an isolated subnet of the graph VPC |
| Processes | One Ontop process per project and knowledge version, started on demand. The stack allows 8 at once (`KNORIA_ONTOP_PROCESSES`), each with a 640 MB heap |
| Inputs | `mapping.ttl`, `ontology.ttl`, `ontop-metadata.json` of the version, copied from S3 |
| Database connection | None. The JDBC URL is a placeholder, and Ontop translates from the declared keys in `ontop-metadata.json` |
| Network | Port 8080, reachable only from the graph client security group (the one attached to the graph loader, the graph reader and the Translator Lambda), found through private DNS |
| Translator Lambda | The worker runs outside the graph VPC, so this function carries its SPARQL query to Ontop. Timeout 110 seconds. It returns SQL and never runs it |

When Ontop proves from the mapping alone that a query can have no rows, the answer is not given on this path and the question passes to the next one. An answered question can also be answered through Ontop for a side-by-side comparison (`POST .../questions/{question_id}/compare`).

---

## Exploring the Graph

In the web app, the **Knowledge graph** screen draws the active knowledge version, and an earlier or a candidate version can be opened in it as well. Its toolbar has **Search knowledge**, a **Display** switch between **Graph** and **3D model**, and count chips such as **Concepts**, **Tables** and **Metrics**. On the active version in **Graph** display it also shows what documents and web pages say: **Source** filters by **Documents**, **Web** or **DB**, **Perspective** switches between **Business concepts**, **Data structures** and **API**, and **All knowledge** lists everything. Selecting an item shows its **Connected knowledge** and **Source evidence**. Where entities in different documents have the same concept and the same name, it is not yet known whether they are the same thing: the pair is shown as **May be the same** until an editor chooses **Mark as same** or **Mark as different**. An editor can choose **Refresh knowledge** to update this view from the current state of the connected sources.

![The Knowledge graph screen in Graph display with the concept Repeat buyer selected: its connected knowledge and source evidence on the right](../assets/knowledge-graph.png)

Two read-only MCP tools give an agent the same view (see [MCP](./mcp.md)).

| Tool | Input | Returns |
|------|-------|---------|
| `explore_project_knowledge` | `project_id`, `query` or a `node` id, `manifest`, `offset`, `limit` (default 20) | Nodes, links and exact source evidence. Passing the `manifest` of the returned `basis` to later calls keeps them on the same state |
| `get_related_knowledge` | `project_id` and exactly one of `document_id`, `table`, `metric` | For a document: the data its words were tied to and other documents naming the same things. For a table or metric: the documents about it |

A source claim returned by these tools tells what its cited source says. It does not authorize using that as a SQL definition, filter, join or identifier.

---

## Infrastructure

The graph stack holds the graph VPC and the Neptune cluster. Unlike the optional Ontop stack, it is always deployed.

| Item | Value |
|------|-------|
| VPC | 2 availability zones, isolated subnets only, no NAT gateway |
| Endpoints | Gateway endpoints for S3 and DynamoDB |
| Neptune | Serverless, engine version `1.4.8.0`, instance class `db.serverless` |
| Capacity | 1 to 2.5 NCU (Neptune capacity units). Neptune Serverless does not scale to zero |
| Authentication | IAM. Clients sign SPARQL requests with SigV4 for the service `neptune-db` on port 8182 |
| Encryption | Storage encryption on |
| Protection | Deletion protection on, cluster and instance retained when the stack is deleted |
| Backups | 7 days of daily backups |
| Network access | The Neptune security group accepts TCP 8182 from the graph client security group only and allows no outbound traffic |

| Function | Role | Settings |
|----------|------|----------|
| Graph loader | The graph's only writer: `neptune-db:connect`, `ReadDataViaQuery`, `WriteDataViaQuery`, `DeleteDataViaQuery` | Timeout 10 minutes, memory 2048 MB |
| Graph reader | `neptune-db:connect` and `neptune-db:ReadDataViaQuery` only | Timeout 30 seconds, memory 512 MB |

Both run in the isolated subnets with the graph client security group. Deployment steps and the stack list are in [Deployment](./deployment.md).
