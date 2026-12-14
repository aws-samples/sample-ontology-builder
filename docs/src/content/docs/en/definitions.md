---
title: "Concept Definitions"
description: "How a person defines a business concept in one sentence, how the sentence is interpreted against the data, what definitions say of one another, how questions use them, and how they are published as OWL and SHACL"
---

## Overview

A concept definition is a business concept that a person writes in one sentence, for example "A premium film is a film whose rental rate is 4.99". Knoria interprets the sentence against the project's data, keeps the definition the person confirmed in the project's knowledge (the project's ontology), and applies it to the questions that use the concept. A concept definition is the third kind of source of that knowledge, after [databases](./sources.md) and [documents](./documents.md). The project page lists the three under **Sources**: **Databases**, **Documents** and **Concept definitions**.

An analysis cannot find such a concept, because it is a decision of the business and not a property of a column. So a person has to state it in a sentence. A definition is made by three parties, the model, the person and code, and what each does is kept apart.

| Who | Does what |
|---|---|
| The model | Drafts. One call interprets the sentence against the tables and returns a name and a structure (the parts the definition is made of, such as its table and conditions) |
| The person | Confirms. Nothing is stored before the person adds the draft to a knowledge change, and that change is reviewed and applied like any other |
| Code | Judges. It holds the draft to the catalog (the project's tables and columns), infers how definitions relate to one another, and adds the definition to a question that uses it. The model that reads a question never sees a definition's conditions |

```
one sentence
  ↓  POST /projects/{project_id}/knowledge/definitions/draft (one model call)
draft: name, table, conditions, required rows, relations, parts kept as words (what no column expresses)
  ↓  the person confirms with Add to changes
term.add in a change set → impact review → apply → a new knowledge version
  ↓
a defined concept: a term with a structure
  ├─ questions: code adds its parts to a QuerySpec (the structure the model reads a question into) that lists it
  └─ ontology: an OWL class and a SHACL shape, served on request
```

| Item | Value |
|---|---|
| Stored as | A term (one of the project's own words, kept in the knowledge) whose `structure` holds the definition |
| Routes | `POST /draft`, `POST /inferences` and `GET /export` under `/projects/{project_id}/knowledge/definitions` |
| Role | A viewer may call all three routes. Applying the change needs an editor |
| Sentence | 2 to 1,000 characters. A name, when the person gives one, is at most 120 characters |
| Tables the sentence is read against | At most 12 |
| Ontology forms | OWL 2 DL and SHACL |

---

## Defining a Concept

**Define a concept** opens from two places: the **Concept definitions** view of a project's **Sources**, where an editor sees it, and the concept list of the **Knowledge graph** screen. A project with no knowledge version yet can already define its first concept.

1. Write one sentence in **Definition sentence** and press **Lay it out**. The window offers three examples under **Try one like**:
   - A premium film is a film whose rental rate is 4.99
   - Dormant customers are customers with no rentals in the last 90 days
   - Adult premium films are premium films rated R
2. The draft is drawn as a picture: what the concept is a kind of, the concept, and each part the sentence was read into.
3. Check the **Name**, add other words for it (its synonyms), and answer what the window asks. **Named things and relations** lists the named things of the sentence (a particular thing called by its name, such as "Gangnam Station") and its relations (such as "near"). A word that is already in the knowledge is shown as linked, and a word that may be an existing item is offered. A relation whose value the sentence left out, such as "near" with no distance, is asked for in place.
4. **Add to changes** puts the definition into the draft of changes (the changes not applied yet). **Rewrite** goes back to the sentence. A concept the definition is made of that nothing defines yet can be defined next, in the same window.

Each part of the picture carries one of four marks.

| Mark | Part |
|---|---|
| **Applied to questions** | A condition on a column, or rows of another table that must or must not exist |
| **Uses a defined concept** | Another defined concept, unfolded beneath it |
| **Relation · not in the data yet** | A relation to a concept or a named thing. It is not computed until a person says how the data realizes it (see "Relations Realized by the Data" below) |
| **Not in the data** | Words that no column expresses, drawn dashed. A question about such a concept is answered as not decidable from the data |

From there the definition follows the ordinary path of a knowledge change: an editor applies the draft of changes after its impact review (the preview of what applying the change would alter), and a viewer sends the draft of changes as a proposal ([How People Change Knowledge](./knowledge.md#how-people-change-knowledge)). Until then the definition is listed as **Not reviewed yet**. A defined concept is changed by defining it again with **Redefine**, which replaces the definition of that name.

![The Define a concept window: a sentence laid out as a picture, with the parts applied to questions and the part that is not in the data](../assets/define-concept.png)

---

## Reading the Sentence

When **Lay it out** is pressed, Knoria reads the sentence into a draft. The route called for this is `POST /projects/{project_id}/knowledge/definitions/draft`. It takes the sentence (`text`) and, optionally, a `name`, and stores nothing.

```
sentence
  ↓  choose the tables (at most 12)
  ↓  one model call: reads against those tables and records its reading through the forced tool call record_definition
  ↓  hold the reading to the catalog
  ↓  look up each word in the knowledge: exact names first, then the knowledge search
draft
```

| Step | Rule |
|---|---|
| Tables | The 4 tables that the sentence's words rank first and the tables joined to them, and the tables on which a concept named in the sentence is identified (a table whose rows are that concept's instances, one row each). When the words rank none: every table of a catalog of at most 12 tables, otherwise the tables on which the project's concepts are identified |
| What the model sees | Only tables the person may read. For each, its label and columns (name, type, label, role, at most 20 sample values) and the joins between those tables |
| The name | The model reads it from the meaning of the sentence. A name the person typed wins. With neither, the person writes it in the window |
| Held to the catalog | A table or column the catalog does not have marks the draft as not mapped and is listed with the parts kept as words. It is never matched to another name by a guess |
| A part with no column | Kept in the sentence's own words (`unmapped`), as is a comparison of two columns of one row. The model never fills it in |
| A word of the sentence | A concept, a named thing or a relation. An exact match on a name, label, synonym or other-language form (case and spacing aside) links it at once. Otherwise the knowledge search offers up to 3 candidates within what the person may read, which the person takes or leaves. A word that matches nothing is new |
| A value left out | A relation that needs a value the sentence does not state is marked with the question to ask and its unit. The relation's default, when it has one, is offered |

When the model records no reading, the whole sentence is kept as words. When its record cannot be read, the route answers 502 and the person tries again.

The draft that comes back has these fields. The example was made on the Sakila DVD rental sample, with the model's reading written by hand.

```json
{
  "name": "Dormant customer",
  "meaning": "Dormant customers are customers with no rentals in the last 90 days",
  "structure": {
    "table": "sakila.customer",
    "conditions": [],
    "related_rows": [
      {
        "table": "sakila.rental",
        "conditions": [],
        "within_days": 90,
        "time_column": "rental_date",
        "absent": true
      }
    ],
    "unmapped": []
  },
  "refers": [],
  "parent": { "kind": "table", "id": "sakila.customer", "label": "customer" },
  "mapped": true,
  "undefined": [],
  "vocabulary": []
}
```

| Field | Meaning |
|---|---|
| `structure` | The definition as the knowledge keeps it (next section) |
| `refers` | The columns it holds to values (`=` or `in` on its own table). This is what a catalog shows of the term |
| `parent` | What it is a kind of: the concept identified on its table, otherwise the table |
| `mapped` | `true` only when every part was matched to the catalog and nothing is kept as words |
| `undefined` | Concepts it is made of that neither a column nor another definition says yet |
| `vocabulary` | Each word it is defined by, as the knowledge holds it: linked, offered or new |

---

## What a Definition Holds

A definition is the conjunction of its parts.

| Part | Field | Example | Content |
|---|---|---|---|
| Table | `table` | Films | The table whose rows the concept names |
| Condition | `conditions` | The rental rate is 4.99 | A column, an operator and a value as the catalog writes it. Operators: `=`, `!=`, `>`, `>=`, `<`, `<=`, `between`, `in`, `not in`, `like`, `not like`, `is null`, `is not null` |
| Required rows | `related_rows` | No rentals in the last 90 days | Rows of another table that must exist, or must not (`absent`), with their own conditions and a number of days counted on a time column (1 to 36,500) |
| Another defined concept | `uses` | Premium films that are rated R | Referred to by name, never copied, so a change to that concept changes this one |
| Relation | `relations` | Within 300 m of a station | A relation type, what it relates to (a concept, a defined concept or a named thing), and the value and bound (at most `<=`, at least `>=`, exactly `=`) this use holds |
| Confirmed kind | `broader` | A long premium film is a premium film | The defined concepts a person confirmed it is a kind of |
| Parts kept as words | `unmapped` | "popular" | The parts no column expresses, kept in the sentence's own words. The picture marks them **Not in the data** |

A named thing ("CafeNorth", "Gangnam Station") is an individual of the knowledge (`individuals`): one item that every definition naming it points to. A relation ("near") is a relation type (`relation_types`) that can carry a parameter with a unit and a default. Each use keeps its own value in the relation's unit (a sentence that says "2 km" of a relation measured in metres keeps 2,000), so a default changed later does not change what was already defined.

A definition is refused when the change is applied if a condition cannot be read, if it uses a concept, relation or named thing that does not exist, if it is made of itself through other definitions, if its parts contradict one another, or if a kind a person confirmed does not hold. A concept, relation or named thing that another definition uses cannot be removed.

---

## What Definitions Say of One Another

Knoria infers how defined concepts relate to one another: whether one is a kind of another, whether two are the same, and whether a definition contradicts itself. Code does this from the structures of the definitions alone, and no model takes part. It is a small structural classifier, not a full description-logic reasoner.

| Inference | When | Example |
|---|---|---|
| `kind_of` | A is a kind of B: every part of B is implied by a part of A | An epic film (180 minutes or more) is a kind of long film (120 minutes or more) |
| `same` | Two concepts are the same: each is a kind of the other | A long film and a feature film, both defined as 120 minutes or more |
| `contradiction` | A definition contradicts itself: two parts on one column leave no value, or rows are required and barred at once | 180 minutes or more and under 100 minutes |

A bound on a column of numbers is compared as an interval, and `=` and `in` as a set of values. Rows within 30 days imply rows within 90, and no rows within 120 days imply none within 90. The parts of a concept that a definition uses count as its own.

The window and the **Concept definitions** view show these under **Inferred**, read again each time the draft changes (`POST /projects/{project_id}/knowledge/definitions/inferences`). **Confirm** on a kind puts the concept into the draft of changes again with that kind in `broader`, so it passes the same review. An inference is never written into the knowledge without that. A definition that contradicts itself cannot be added to the draft of changes.

---

## How Questions Use a Definition

A question that uses a defined concept counts only the rows within that concept, or only the rows outside of it. The model that reads a question is shown a defined concept by its name and its table only. It says which defined concepts the question counts within (`used_terms`) or outside of (`excluded_terms`), for the whole question or for one figure, and code adds the definition. A word of the question never applies a definition by itself.

| Use | What code does | Note or refusal |
|---|---|---|
| Within the concept | Adds each condition and each rows requirement beside the question's own conditions. Nothing the question said is replaced. Days are counted back from the last day of the question's period, or from the day of the question when it names none | `defined.conditions`, `defined.rows`, `defined.no_rows`, `defined.rows_ever`, `defined.no_rows_ever` |
| Days after the data ends | When the days of a definition reach past the last day of the data, those days are counted as days with no rows, and the answer says so | `defined.data_ends` |
| No row meets it | A condition of the question that no row of the concept meets leaves an empty set, which is counted (a count of 0) and said. Other figures of the question are still answered | `defined.empty` |
| Outside the concept | Turns its one condition (`=`, `!=`, `in`, `not in`, `like`, `not like`, `is null`, `is not null`), its one rows requirement or its one relation the other way. A row with no value counts as outside | `defined.excluded`. Several parts at once, or a bound such as `>= 120`, are refused with `defined.no_complement` |
| A part the data cannot decide | Words no column expresses, a relation the data does not realize (one for which no person has set how to compute it from the data), a concept it is made of that is not defined, rows whose dates no column gives, parts on different tables: the question is refused with those parts and never counted by the rest | `defined.undecidable` |
| In a funnel | A definition cannot be applied yet to a funnel (a count of how many subjects reach each step). The question is refused, naming the concept | `defined.funnel` |
| A name the reading did not list | The question's words hold a defined concept's name, but the reading did not list that concept: the answer is counted without the definition and says so | `defined.unlisted` |
| A name to leave out that is no concept's | The reading left out a name that no defined concept goes by but that shares letters with one: refused, and the person asks again by the concept's name | `defined.unknown` |

A question that names a defined concept is answered only by the QuerySpec path (the first of the three answer paths, where the model fills in a structure called a QuerySpec and code writes the SQL), because the other two, the Ontop path and model-written SQL, read no definition. When the QuerySpec path cannot answer, the question ends with `defined.paths` and does not move on ([When a Question Moves to the Next Path](./answering.md#when-a-question-moves-to-the-next-path)).

### Relations Realized by the Data

A relation is words only until a person says how the data realizes it between two tables, that is, how it is computed from their rows. That is a `relation.realize` change, reviewed like a join and sent in a change set through the API (the web app has no control for it). One kind exists, `distance_within`: a row is in the relation with a row of the other table when the straight-line distance between their coordinates (the shortest distance over the earth's surface, not along roads) is within the value that the definition gives the relation, in metres. Both tables must belong to one source and have coordinates. A table has coordinates only when the analysis found exactly one latitude column and one longitude column in it. Addresses are not geocoded.

| Item | Rule |
|---|---|
| What the relation relates to | Rows of a table: a defined concept made of a table and conditions only, the identity table of a concept, or a named thing that the use states as a condition on that table. A named thing with no such condition is not bound to the data, and the definition is undecidable |
| Within a distance | The rows that have a target row at most that far (`defined.near`) |
| At least a distance | The rows that have no target row nearer than that (`defined.near_none`). "Exactly that far" is not computed |
| No distance stated | Knoria asks back for the distance, in metres, when the question is asked, and never fills it with a default. The person's reply is used for that question and noted (`defined.near_answered`) |
| Where it applies | On the whole question only, not on one figure or an inner query |
| Rows without a place | A row with no coordinates, or with a latitude or longitude out of range, is neither near nor far, and the answer says so |

The distance is computed in Athena: `ST_Distance` between two `to_spherical_geography` points, after a latitude and longitude box that keeps only the rows that can be within the distance.

---

## Definitions as Ontology

Defined concepts can be downloaded as an ontology written in OWL (the W3C standard for writing ontologies) and SHACL (the W3C standard for stating the form a graph must have). It is for people and for other tools, such as a reasoner or a validator, to read. Download it with **Download as ontology** in the **Concept definitions** view, or call `GET /projects/{project_id}/knowledge/definitions/export?form=`. What comes back is Turtle (`text/turtle`) of what the asker may read. A definition that reads anything hidden from the asker is left out whole.

| `form` | Label in the app | Content |
|---|---|---|
| `owl` (default) | **OWL** | The defined concepts as OWL 2 DL classes, with the named things they speak of |
| `shacl` | **SHACL rules** | The rows a definition requires or bars, as SHACL shapes |
| `ontology` | **Whole ontology** | The ontology of the knowledge: concepts and their hierarchy, tables, columns, terms and metrics as OWL and SKOS ([Knowledge Graph](./graph.md)) |
| `quality` | **Quality shapes (SHACL)** | The SHACL shapes the project's graph is checked against each time it is loaded |

The app offers the first two when there is at least one defined concept (a term with a structure), and the other two always. The first two are kept apart from the ontology that is published with each knowledge version, because that one is read by Ontop as OWL 2 QL, where an intersection or a datatype restriction cannot be written as an axiom. The IRIs (the identifiers of the items) are the same in both: a defined concept is its `term/…` node of the published ontology, a table its class, a column its property.

| In the definition | In OWL or SHACL |
|---|---|
| The table and every part that is a class expression | `owl:equivalentClass` to an `owl:intersectionOf` |
| A condition `=` | `owl:hasValue` on the column's property |
| A condition `in` | `owl:someValuesFrom` a data range of the values |
| A bound (`>`, `>=`, `<`, `<=`, `between`) | A datatype restriction with `xsd` facets |
| Another defined concept | Its class in the intersection |
| A relation to a named thing or a concept | `owl:hasValue` or `owl:someValuesFrom` on the relation's property, with the use's value as annotations (`kn:threshold`, `kn:comparison`, `kn:unit`) |
| A confirmed kind | `rdfs:subClassOf` |
| Parts kept as words, a condition of another operator, rows required or barred, a relation's value | An annotation (`kn:unsaid`, `kn:condition`, `kn:rows`). The concept is then `rdfs:subClassOf` its expression, a necessary condition, and not equivalent to it |
| Rows required or barred | A SHACL node shape that targets the class, with a SPARQL constraint over the join. Rows it cannot check (no join, dates no column gives, a condition SPARQL cannot express) are marked `kn:unchecked` or kept as `kn:rows` only |
| A named thing | `owl:NamedIndividual` |

The excerpts below are what the product's code writes for two of the examples on the Sakila sample, cut down to the definitions themselves.

```turtle
@prefix kn: <urn:knoria:vocab#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .

<urn:knoria:PROJECT_ID:term/Premium%20film> a owl:Class ;
    rdfs:label "Premium film"@en ;
    owl:equivalentClass [ a owl:Class ;
            owl:intersectionOf ( <urn:knoria:PROJECT_ID:table/sakila__film> [ a owl:Restriction ;
                        owl:hasValue 4.99 ;
                        owl:onProperty <urn:knoria:PROJECT_ID:column/sakila__film/rental_rate> ] ) ] ;
    skos:definition "A premium film is a film whose rental rate is 4.99"@en .

<urn:knoria:PROJECT_ID:term/Dormant%20customer> a owl:Class ;
    rdfs:label "Dormant customer"@en ;
    rdfs:subClassOf <urn:knoria:PROJECT_ID:table/sakila__customer> ;
    skos:definition "Dormant customers are customers with no rentals in the last 90 days"@en ;
    kn:rows "no rows of sakila.rental within 90 days" .
```

```turtle
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .

<urn:knoria:PROJECT_ID:shape/Dormant%20customer> a sh:NodeShape ;
    rdfs:label "Dormant customer"@en ;
    sh:sparql [ a sh:SPARQLConstraint ;
            sh:message "no rows of sakila.rental within 90 days" ;
            sh:select """SELECT $this WHERE {
  ?r <urn:knoria:PROJECT_ID:join/rental_customer> $this .
  ?r <urn:knoria:PROJECT_ID:column/sakila__rental/rental_date> ?t .
  FILTER (<http://www.w3.org/2001/XMLSchema#dateTime>(CONCAT(SUBSTR(STR(?t), 1, 10), "T00:00:00Z")) >= NOW() - "P90D"^^<http://www.w3.org/2001/XMLSchema#dayTimeDuration>)
}""" ] ;
    sh:targetClass <urn:knoria:PROJECT_ID:term/Dormant%20customer> .
```

---

## Other Ways a Term Is Added

The list of defined concepts holds every term of the knowledge, also those that did not come from **Define a concept**.

| Origin | How it becomes a term |
|---|---|
| **Define a concept** | The path on this page. The term has a structure |
| A conversation | A meaning a person taught when replying to a question Knoria asked back, or a meaning an answer assumed and the person confirmed, waits as a pending change set for an editor ([Proposals That Wait for a Person](./knowledge.md#proposals-that-wait-for-a-person)) |
| A document | A definition that a person selects in the review of a folder import, or adopts in the **Knowledge review** workspace, becomes a term through a change set ([Document Analysis](./documents.md)) |

All of them change the knowledge only through a reviewed change.
