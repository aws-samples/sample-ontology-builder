# Concept definitions as ontology

A concept a person defines in a sentence ("좋은 상권은 스타벅스 근처의 역세권이다") is knowledge
in its own right, not a filter waiting for data. This design makes such a definition a
formal statement — a class described by necessary and sufficient conditions, its relations
to other classes and to named things, and the values those relations hold — from which the
knowledge can infer what is a kind of what and what contradicts what, and from which the
question engine compiles whatever part the data can say.

Principles kept from the rest of Knoria: people confirm, the model drafts, the engine
judges; a definition is reviewed and published as any change; nothing is guessed silently.

## 1. What today's structure cannot say

`DefinitionStructure` (table, conditions, related_rows, uses, unmapped) is a list of row
conditions plus words left over. It answers "which rows", but it flattens four different
kinds of words into one, so a person is asked to "define" a word that is no concept:

| Words in the sentence | Kind | Formal reading |
|---|---|---|
| 좋은 상권, 역세권, 소비상권 | class (concept) | `owl:Class` |
| 스타벅스, 강남역 | individual (a named thing) | `owl:NamedIndividual` |
| 근처, 포함, 담당 | relation | `owl:ObjectProperty` |
| 대여 요금, 상영 시간 | attribute | data property (a column) |
| 500m, 90일, 3번 | parameter of a relation, a count or a window | literal with a unit |

"근처" is a relation whose threshold the sentence left unstated: asking the person to
define it as a concept is the wrong question; asking "how near?" is the right one.

## 2. The definition: a class expression

A definition becomes a small expression tree over a closed set of constructors. Each has
one OWL 2 DL reading (or, where OWL's open world cannot say it, one SHACL reading):

| Constructor | Example | OWL 2 / SHACL |
|---|---|---|
| `kind_of(C)` | 프리미엄 영화 ⊑ 영화 | `rdfs:subClassOf C` |
| `all_of[e…]` | 역세권 ∧ … | `owl:intersectionOf` |
| `any_of[e…]` | G나 PG 등급 | `owl:unionOf` |
| `value(a op v)` | 대여 요금 = 4.99, 상영 시간 ≥ 120 | `owl:hasValue` / datatype restriction (`xsd:minInclusive` …) |
| `related(r, X, p?)` | 스타벅스 근처(300m) | `owl:someValuesFrom` / `owl:hasValue` on `r` (with `p`: §4) |
| `uses(T)` | 프리미엄 영화 중 … | the IRI of defined concept `T` |
| `count(r, op, n, within?)` | 최근 30일 3번 이상 대여 | `owl:minQualifiedCardinality` (no window); with a window: SHACL |
| `none(r, within?)` | 90일 동안 대여 없음 | SHACL only (absence is closed-world) |
| `unsaid(words)` | words no construct says | kept as words, flagged |

`not` is left out on purpose: under OWL's open world a complement is rarely what a
person means ("not premium" means "known not premium"); the closed-world `none` covers
the common case.

The defined concept is published as `C ≡ expression` (`owl:equivalentClass`): a thing is
a 좋은 상권 exactly when it satisfies the expression. `kind_of` alone, without conditions, is
a primitive concept (`⊑` only).

Projects are recreated for this (no migration): `DefinitionStructure` is replaced by
`expression`; the row conditions the question engine reads today are compiled from it.

## 3. Reading the sentence (one model call, structured output)

The draft call (`definition_structure.structured(named=True)`) returns, in its tool schema:

- `name`: the concept's name, in the sentence's words.
- `kind_of`: the class it is a kind of (an existing concept, a table, or a defined concept).
- `expression`: the tree above, every reference to an id the catalog gives (concepts,
  relation types, columns, defined concepts, known individuals) or a new word.
- `vocabulary`: each word of the sentence the tree names, with its kind (class,
  individual, relation, attribute, parameter), the existing item it is when there is one,
  and, for a relation, count or window whose value the sentence left unstated, `vague:
  {asks, unit}` ("근처" → asks the distance, unit m).

The engine checks the tree against the catalog (unknown ids refused, never matched by a
guess, as `within` does today). The person confirms on the screen; nothing is kept before.

## 3a. Every word is first looked for in the knowledge

A word of the sentence is a new item only when the knowledge holds none it is. Each is
resolved, in order:

1. **Exact**: an item's name, label, other words or other-language forms equal to it
   (seeds.named, every language; case and spacing folded).
2. **Hybrid search**: the knowledge index (application/knowledge/knowledge_search:
   BM25 with nori/kuromoji over names and descriptions, fused with Nova vectors over
   meaning), restricted to the kinds the word may be (a class word: concepts and defined
   concepts; a named thing: individuals; a relation: relation types), within what the
   person may read (its visibility filter and post-check).
3. Otherwise new.

A search hit is offered, never taken: the window shows "이미 있는 '스타벅스'(브랜드)와 같은가요?"
with the hit's words; an exact match is linked at once (the person may unlink it). The
index gains two kinds for this, `individual` and `relation`, indexed like the others.
The catalog the sentence is read against is chosen the same way (exact names, then the
search's seeds for the whole sentence, then the concepts' tables), replacing the
word-ranking alone used today.

## 4. Relations are knowledge too

`RelationType` (today: name, label, domain, range, description) gains:

- `parameter`: `{name, unit, default?}` — 근처 has a distance in metres; its default, when a
  person sets one, is offered (never applied unasked) wherever 근처 is used.
- a sentence of its own ("두 장소 사이 거리가 d 이하"), defined like a concept.

A use of a parameterized relation holds its own value: `related(근처, 스타벅스, 300m)` and
`related(근처, 역, 500m)` are two restrictions on one relation. Published as
`p:near rdfs:subPropertyOf …` is avoided (one property per value multiplies); the value is
kept on a qualified restriction node (`kn:threshold 300; kn:unit "m"`), read by the engine
and by SHACL, and documented as an annotation for OWL tools.

A relation is defined before any data can realize it: realizing 근처 needs coordinates and
a distance, which is a separate step (§7, relations realized by the data).

## 5. Asking what was left unstated

For each `vague` word the definition window asks beneath the picture, in place:
"'근처'는 몇 m 이내인가요? [ 300 ] m" — prefilled with the relation's default or the last
value this project gave it, editable, unit fixed by the relation. Unanswered, the part is
kept as `unsaid` (said in answers), never filled by the model.

## 6. What the knowledge infers (the engine judges)

A structural classifier over normalized expressions — small, deterministic, tested; not a
full DL reasoner (an OWL export is there for one, §8):

- **Kind of** (subsumption): `A ⊑ B` when every conjunct of B is implied by a conjunct of A
  (`상영 시간 ≥ 130` implies `≥ 120`; `uses(B)` implies B; a narrower threshold implies a
  wider one for "within" relations). Shown as an inferred line ("성인 프리미엄 영화는
  프리미엄 영화의 한 종류 (추론)"), never written into the knowledge unconfirmed.
- **Contradiction**: conjuncts that no thing satisfies (`≥ 120 ∧ < 100`; `count ≥ 3 ∧
  none` on one relation and window). Refused at review with the parts named.
- **Same definition**: two names whose normalized expressions are equal — offered as
  synonyms (the alike/namesake path).
- **Cycles**: refused (as today, `edit._defined`).

## 7. Answering questions (what the data can say)

`core.query.defined_concepts.with_definitions` holds a question's spec to the definitions it
uses, in `read_meaning`, before the plan compiles it.

- **Which concepts.** Only those the spec lists: `used_terms` (within it) or
  `excluded_terms` (outside of it), on the whole question or on one figure (`Measure.*`, of
  the question's measures or its inner query's), by any name the concept goes by (spaces and
  case aside, a plural or a particle after it). The model is shown a defined concept by its
  name and table only (`intent.py`; the prompt rule `query/intent/defined-terms` is sent only
  to projects holding one), never its conditions, which it would otherwise write in its own
  reading. A name listed outside of that no concept goes by is refused (`defined.unread`).
  The question's words never apply a definition: a word may hold another's letters
  ("비프리미엄", "PU" in "purchased") and a language without spaces has no word to tell
  it by.
- **Within it**: its parts, its own and those of every concept it is made of, are added
  beside the question's conditions, never in place of one ("장편 영화 중 150분 이상"). A
  condition none of its things meets leaves an empty set, counted (a count 0, an average
  none) and said (`defined.empty`); a clashing equality is written as the range of its value
  (`between v and v`) so no check reads two values at once and the SQL still shows it.
- **Outside of it**: its one condition the other way (`!=`, `not in`, `not like`, null
  checks: a row of no value is outside of it), or its one rows requirement the other way.
  Several parts, or a bound (`>= 120`, which would leave rows of no value out), are refused
  (`defined.no_complement`).
- **Undecidable**: a part the data cannot decide (words no column says, a relation, a concept
  it is made of that is not defined, rows whose days no column tells, a condition the query
  cannot read) refuses the question with its parts (`defined.undecidable`), never counted by
  the rest; so does a funnel using one (`defined.funnel`). A clarification the model asks of
  such a concept is said undecidable instead.
- **Kept specs**: what the code placed is marked (`Condition.defined`, `RowsIn.defined`, not
  in the model's schema) and placed again from the knowledge read, so `impact.reread` sees a
  changed definition; one placed before and gone since is refused.
- **Later paths**: a question its spec lists a concept for, or whose words hold one's letters
  (`named`, wide on purpose), goes to no Ontop or model SQL path (`answer._held`,
  `defined.paths`): they read no definition.

- **Relations realized by the data** (2026-12-02, `core/query/defined_near.py`): a relation
  a person realized between two tables (`RelationType.realizations`, kind `distance_within`,
  set by the `relation.realize` change, reviewed like a join; both tables of one source, each
  with coordinates, `TableKnowledge.geo`, found by `analysis/geo.py` when a table holds one
  latitude/longitude pair) is computed: a use is the rows near the target's (`QuerySpec.near`,
  plan node `Nearby`, `plan/near.py`): EXISTS a target row within the use's distance,
  straight-line on the sphere (Athena's `ST_Distance` of `to_spherical_geography` points, a
  box on latitude and longitude first), near none (`NOT EXISTS`) for "at least so far" and
  for the complement; rows of no place are neither, and said so. The target is rows of a
  table, never an individual of its own: a defined concept's table and conditions, a
  concept's identity table, or a named thing said by the use's conditions on the target's
  table (`DefinitionRelation.conditions`, "brand = 이마트"). "Together with X and Y" is two
  uses ANDed. A use stating no distance is asked at question time (clarification kind
  `value`, unit m), never filled by a default; the answer is used for that question and kept
  with the spec. Only on the question's whole (not one figure, not an inner query); a
  relation not realized, or not realizable (no coordinates, two sources, a unit not of
  length, "exactly so far"), is undecidable with its reason.

## 8. Publishing

- `definitions_owl.definitions_graph` (apart from the OWL 2 QL ontology Ontop reads): a
  defined concept is an `owl:Class` equivalent to its expression only when every part is a
  class expression; one with words unsaid, rows, a condition OWL does not say or a relation's
  value (an annotation, `kn:threshold`) is `rdfs:subClassOf` it (a necessary condition).
  Every entity used is declared; individuals are `owl:NamedIndividual`.
- `shapes_graph` (SHACL) holds rows required or barred as a SPARQL constraint over the join,
  literals of the column's type, days counted on the query's time column by day; one it
  cannot check is said `kn:unchecked`, never checked as another.
- Both are of what the asker may see: a definition reading anything hidden from them (its
  table, columns, rows, a concept it is made of or related to) is hidden whole
  (`firewall._defined_seen`), and a named thing's kind of a hidden one is dropped.
- MCP `describe_knowledge` returns the expression and the inferred kinds.

## 9. Screen

The tree becomes the expression: classes as boxes (as today, unfolded however deep),
relations as labelled edges ("근처 · 300m"), individuals as pills, parameters editable in
place, vague words asked in place, inferred "kind of" drawn dashed. Words of each kind are
defined, linked or asked in the same window (no window on a window).

## 10. Phases

1. **Vocabulary and vague parameters**: the `expression` and `vocabulary` schema, the
   check against the catalog, asking unstated values in place; the tree drawn from the
   expression. Compile `value`, `uses`, `none`, `count` (existing `rows_in`).
2. **Relations and individuals**: `RelationType.parameter`, relation definitions,
   individuals as knowledge items (with the person's confirm of class vs individual:
   "스타벅스" the brand vs "스타벅스 매장").
3. **Inference**: the structural classifier — kind of, contradiction, same definition —
   in the definition window and the review.
4. **Publishing**: OWL + SHACL export, MCP.

Each phase is reviewed on the screen locally before it is merged.

## Decisions (2026-11-24)

- **Individuals are knowledge items** (`KnowledgeSnapshot.individuals`): one "스타벅스" every
  definition points to, with its own other words and languages, later bound to a value of
  the data (a brand code). Created in the definition window, never registered apart.
- **A relation holds a default; each use holds its own value**: the default prefills a
  use; changing it reaches new uses only; the definitions keeping the old value are named
  in the change's impact review, each changed only if a person says so.
- **An inferred kind is shown and offered**: drawn dashed with "반영", applied as a
  `kind_of` change through the ordinary review; inferred and confirmed kept apart.

## Phase 1 as built

The expression's conjunction is the definition's list of parts (`all_of` implicit), as
today; a part is a condition, rows required, a concept it uses, a **relation to a
concept or an individual with its value**, or words unsaid. `any_of` beyond a column's
values (`in`) is later. Each part names the vocabulary item it rests on.


## Decisions and review (2026-11-25)

Three reviews of the day's work (records in docs/local/reviews/, 2026-11-24 F01–F15,
R01–R09; 2026-11-25 E01–E13, U01–U15, N01–N11) were each fixed with its case as a test:

- **The spec's lists are the only use.** Reading uses from the question's words was tried
  three ways (substring, word-bounded regex) and was wrong each way in some language;
  the model lists them reliably (live, 11-25: every question).
- **An empty set by definition is an answer**, not a refusal: a multi-figure question keeps
  its other figures.
- **Edits keep definitions honest**: each condition kept as one reading (`normalized`),
  refused when unreadable (`structure_problems`); a redefinition refused where a concept
  made of it, or said a kind of it, no longer holds; no removal of a concept a definition
  is made of, is a kind of, or is related to; a default filter only of a definition its
  refers say whole; a kind the engine decides false refused.
- **Inferences read the draft**: `POST /knowledge/definitions/inferences` with the draft's
  definitions in place (`drafted`, `replacing`), skipping one it cannot read.
