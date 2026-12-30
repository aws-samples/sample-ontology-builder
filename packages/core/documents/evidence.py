"""What the documents say about an answer, read from the graph.

An answer names instances (the game its condition picked, by the same IRI the
documents' entities resolved to) and words (the metrics it computed, the terms it
used). The documents' graphs hold statements about those instances and definitions of
those words, each with its quote: across every document, they meet on the IRI. The
query is fixed; only the IRIs and words it asks about are filled in.
"""

import re
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple
from urllib.parse import unquote

from pydantic import BaseModel, Field
from rdflib import Literal

from core.documents.evidence_index import membership_key
from core.documents.model import Document
from core.knowledge.concepts import entity_iri
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec, condition_columns, required

MOST = 8
# What is said about an answer's instances in other words: a few, after the rest.
ASIDE = 3
# Graphs read for an answer's instances: the documents whose analysis names the most
# instances of their concepts (Document.concepts), no more than these.
CANDIDATES = 24
# Graphs one read asks of at once: a read of every document's graph in one query is
# evaluated graph by graph and outlasts its timeout on a project of hundreds.
CHUNK = 50
# The knowledge items one answer asks about, and how sure a `related` link is to say a
# document's statement is about the item.
MOST_ITEMS = 12
RELATED_EVIDENCE = 0.7
# An IRI we made: nothing in it that could close the <...> it is written in.
_IRI = re.compile(r"^urn:knoria:[^\s<>\"{}|\\^`]+$")


class DocumentEvidence(BaseModel):
    document_id: str
    document: str
    # definition | rule | metric | fact
    kind: str
    text: str
    quote: str
    segment: int
    # The word or the instance it is about, as the answer named it.
    about: str = ""
    # Its text in the project's other languages, as prepared with the analysis
    # (core.documents.texts, the graph's kn:shownText): language -> text. A language not
    # here is not prepared yet. Additive: a release before reads the evidence without it.
    texts: dict[str, str] = Field(default_factory=dict, exclude_if=lambda value: not value)


class EvidenceRead(BaseModel):
    """What was read, and whether some of the graphs asked were not (a read that failed or
    timed out): the answer then says its evidence may be partial."""

    found: list[DocumentEvidence] = []
    partial: bool = False


class GivenRule(dict[str, str]):
    """A document's statement as a question's writers read it (KnowledgeSnapshot.
    _document_rules; core.documents.given_rules)."""

    # Whether it is known to be of the question's tables: of what an entity linked to one is
    # about, of a word whose definition reads one, or bearing on one of these.
    of_tables: bool = True
    # Whether the question comes to it by its own words: it says what one of them means, bears
    # on what does, or is what that is computed with (given_rules._to_the_point).
    asked: bool = False
    # Whether it was read to say which groups are shown, or what one of none shows (Sheet.groups):
    # "a branch with no sale is listed all the same".
    groups: bool = False
    # What it says of rows written twice, where code holds it (query/repeated_rows.Upheld).
    repeats: Sequence[Any] = ()
    # What it says of rows in no figure, where code holds it (query/uncounted_rows.LeftOut).
    uncounted: Sequence[Any] = ()
    # The columns it says are kept in one unit where figures of them are given in another, turned
    # by code (query/kept_units.GivenUnit).
    units: Sequence[Any] = ()
    # Its words in the project's other languages, as they were prepared
    # (kept_evidence.Said.texts): for the code to tell a word of the document's by, never
    # among what the writer reads.
    prepared: str = ""


def prepared(rule: dict[str, str]) -> str:
    """A statement given in the languages it was prepared in, beside its own."""
    return getattr(rule, "prepared", "")


def of_tables(rule: dict[str, str]) -> bool:
    """Whether the code may carry out what a statement given says by itself (a currency to
    show amounts in, the day a month is counted back from): one known to be of the question's
    tables. A writer weighs what the others are of; the code does not."""
    return getattr(rule, "of_tables", True)


def of_question(rule: dict[str, str]) -> bool:
    """Whether what a statement given says may be why its writer wrote a condition: one known
    to be of the question's tables, or one the question comes to by its words. That a document
    says how a word is counted and no table of it is known (its calculation is not held) makes
    its rule no other table's."""
    return of_tables(rule) or getattr(rule, "asked", False)


class Asked(NamedTuple):
    # The instances' IRIs, the words, and the concepts the instances are of.
    entities: list[str]
    words: list[str]
    concepts: list[str]
    # The knowledge items the answer reads (its tables, columns and metrics), as the
    # ontology graph names them: a document entity linked to one is about it
    # (core.documents.links).
    items: tuple[str, ...] = ()


class EvidenceRequest(NamedTuple):
    """One read of the graph reader: its graphs, and the instances, words or knowledge
    items asked."""

    graphs: list[str]
    entities: list[str]
    words: list[str]
    items: tuple[str, ...] = ()


def graph_name(project_id: str, name: str) -> str:
    return f"urn:knoria:{project_id}:graph/{name}"


def document_graph_name(project_id: str, document_id: str, version: int) -> str:
    return graph_name(project_id, f"document/{document_id}/v{version:04d}")


def asked_about(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Asked:
    """The instance IRIs and words an answer is about: the values its conditions pick on a
    column that holds a concept's key, and the metrics and terms it used; with the
    concepts of those instances."""
    keyed = {
        (binding.table, binding.columns[0]): (concept.name, binding.identity_scope)
        for concept in snapshot.concepts
        if snapshot.identifier_format != "legacy" or concept.key_size == 1
        for binding in concept.bindings
        if binding.aligned and len(binding.columns) == 1
    }
    entities: list[str] = []
    concepts: list[str] = []
    # The instances every row of the answer is held to (an alternative's or a complement's
    # value is not what the answer is about: definition table cond.tree).
    for condition in required(spec.filters):
        binding = keyed.get((condition.table, condition.column))
        if binding is None or condition.op not in {"=", "in"}:
            continue
        concept, scope = binding
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        picked = [entity_iri(snapshot.project_id, concept, [v], scope=scope) for v in values if v]
        entities += picked
        concepts += [concept] if picked else []
    metrics = {m.id: m for m in snapshot.metrics}
    words: list[str] = []
    for measure in spec.measures:
        metric = metrics.get(measure.metric or "")
        words += [measure.label, *([metric.label, *metric.synonyms] if metric else [])]
        # Its names in the project's other languages too: a document written in one of
        # them defines it by that name (kn:term is the document's own word).
        for form in metric.i18n.values() if metric else ():
            words += [form.label, *form.synonyms]
    words += spec.used_terms
    unique = list(dict.fromkeys(w.strip() for w in words if w and w.strip()))
    return Asked(
        list(dict.fromkeys(entities)),
        unique,
        list(dict.fromkeys(concepts)),
        tuple(read_items(snapshot, spec)),
    )


def read_items(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """The IRIs of the tables, columns and metrics the spec reads (its conditions, groups
    and measures), at most MOST_ITEMS, as the ontology graph names them."""
    from core.knowledge.rdf import item_iri

    tables = {t.id for t in snapshot.tables}
    found: list[tuple[str, str]] = []
    for measure in spec.measures:
        if measure.metric:
            found.append(("metric", measure.metric))
    # Each column a condition reads, in its trees and its numbers too, and each breakdown's.
    read = [pair for c in spec.filters for pair in condition_columns(c)]
    read += [(d.table, d.column) for d in spec.dimensions]
    read += [
        pair
        for d in spec.dimensions
        for b in (d.labels.branches if d.labels else [])
        for pair in condition_columns(b.when)
    ]
    for table, column in read:
        if table in tables:
            found += [("table", table)]
            if column:
                found.append(("column", f"{table}.{column}"))
    iris = [item_iri(snapshot, kind, item) for kind, item in dict.fromkeys(found)]
    return [str(i) for i in iris if i is not None][:MOST_ITEMS]


def holding(
    project_id: str, document: Document
) -> Callable[[Sequence[str], Sequence[str], Sequence[str]], bool]:
    """Whether `document` may say something of the instances, words or items given: no
    where none is given, and where its complete receipt holds none of them."""

    def may(entities: Sequence[str], words: Sequence[str], items: Sequence[str]) -> bool:
        if not (entities or words or items):
            return False
        if document.evidence_index is None:
            return True
        return document.evidence_index.may_contain(
            project_id,
            document.id,
            document.analysis_version,
            {
                *(membership_key("entity", value) for value in entities),
                *(membership_key("term", value) for value in words),
                *(membership_key("item", value) for value in items),
            },
        )

    return may


def evidence_requests(
    project_id: str, documents: list[Document], asked: Asked
) -> list[EvidenceRequest]:
    """The reads an answer's evidence takes, each of a bounded number of graphs.

    An instance is only said about where a document's analysis named an instance of its
    concept (an entity linked to the instance's IRI is of that concept, resolve.link):
    the documents' concept index (Document.concepts) picks those, the ones naming the
    most such instances first, at most CANDIDATES. Words are asked in the original
    CHUNK-sized groups. A complete version-matched membership receipt can skip an
    entire group proven empty; missing receipts keep the original read.

    Never compact or regroup surviving graphs: each query has its own LIMIT and no
    ORDER BY. Even removing an empty graph from a nonempty query could change its
    planner's row order, and merging groups would share a formerly separate LIMIT."""
    analysed = sorted((d for d in documents if d.analysis_version is not None), key=lambda d: d.id)

    def named(document: Document) -> str:
        return document_graph_name(project_id, document.id, document.analysis_version or 0)

    def possible(
        group: list[Document],
        entities: list[str],
        words: list[str],
        items: tuple[str, ...] = (),
    ) -> bool:
        return any(holding(project_id, document)(entities, words, items) for document in group)

    requests: list[EvidenceRequest] = []
    if asked.entities:
        counted = [(sum(d.concepts.get(c, 0) for c in asked.concepts), d) for d in analysed]
        ranked = sorted((pair for pair in counted if pair[0] > 0), key=lambda p: -p[0])
        candidates = [d for _, d in ranked[:CANDIDATES]]
        if candidates and possible(candidates, asked.entities, []):
            requests.append(EvidenceRequest([named(d) for d in candidates], asked.entities, []))
    if asked.words:
        requests += [
            EvidenceRequest([named(d) for d in group], [], asked.words)
            for at in range(0, len(analysed), CHUNK)
            if possible(group := analysed[at : at + CHUNK], [], asked.words)
        ]
    if asked.items:
        # A document says something of a table, column or metric through an entity it
        # names that is linked to it (core.documents.links): read where one may be, in
        # one read. Its links are found from the items alone (linked_sparql), whatever
        # graphs it is given, which only keep what may be read: read in CHUNK-sized
        # groups, 797 documents made 16 reads each finding the same links again, 21 s
        # (2026-11-30).
        linked = [d for d in analysed if possible([d], [], [], asked.items)]
        if linked:
            requests.append(EvidenceRequest([named(d) for d in linked], [], [], asked.items))
    return requests


# The statements linked to the items asked that one read finds at most.
MOST_LINKED = MOST * 8


def linked_sparql(items: tuple[str, ...] | list[str], within: Sequence[str] = ()) -> str:
    """The statements about a document entity linked to one of `items` (a knowledge table,
    column, concept, term or metric: a link taken, as its plain kn:linkedTo triple), with
    the graph each is in: found from the items, the one selective pattern, alone. Read in
    the full query beside the statements' own patterns, 29 graphs took 3-21 s on Neptune
    (2026-11-29), past the 3 s a question waits for them. `within`: only those graphs,
    filtered after the items' pattern (graph_evidence_rows asks it only when the first
    read was filled by graphs it may not read)."""
    for iri in [*items, *within]:
        if not _IRI.match(iri):
            raise ValueError(f"not an IRI of ours: {iri!r}")
    linked = " ".join(f"<{i}>" for i in items)
    kept = f"\n  FILTER(?g IN ({', '.join(f'<{g}>' for g in within)}))" if within else ""
    return f"""PREFIX kn: <urn:knoria:vocab#>
SELECT DISTINCT ?g ?node ?named WHERE {{
  VALUES ?item {{ {linked} }}
  GRAPH ?g {{ ?named kn:linkedTo ?item . ?node kn:about ?named . }}{kept}
}} LIMIT {MOST_LINKED}"""


def graph_evidence_rows(
    select: Callable[[str], list[dict[str, Any]]],
    graphs: list[str],
    entities: list[str],
    words: list[str],
    items: tuple[str, ...] | list[str] = (),
) -> list[dict[str, Any]]:
    """The SPARQL rows of what `graphs` say of the entities, words and items asked: the
    statements linked to the items found first (linked_sparql), those of other graphs
    than `graphs` dropped (a reader's graphs are what it may read), then read with the
    rest by their own IRIs."""
    rows: list[dict[str, Any]] = []
    if entities or words:
        query = evidence_sparql(graphs, entities, words)
        rows += select(query) if query else []
    if items and graphs:
        allowed = set(graphs)
        linked = select(linked_sparql(items))
        found = [
            (row["g"]["value"], row["node"]["value"], row["named"]["value"])
            for row in linked
            if row["g"]["value"] in allowed
        ]
        if len(linked) >= MOST_LINKED and len(found) < MOST_LINKED:
            # The LIMIT was reached with rows of graphs not read (a document's earlier
            # analyses keep theirs): the current ones past it would go unsaid. Read again
            # within the graphs given; the usual read, filled or not by them, stays one.
            found = [
                (row["g"]["value"], row["node"]["value"], row["named"]["value"])
                for row in select(linked_sparql(items, graphs))
            ]
        nodes = list(dict.fromkeys((node, named) for _, node, named in found))
        # Read in the graphs the links were found in alone, not every graph given.
        held = sorted({g for g, _, _ in found})
        query = evidence_sparql(held, [], [], nodes)
        rows += select(query) if query else []
    return rows


def evidence_sparql(
    graphs: list[str],
    entities: list[str],
    words: list[str],
    nodes: list[tuple[str, str]] | tuple[tuple[str, str], ...] = (),
) -> str:
    """The statements of `graphs` about `entities` or defining `words`, with their quotes;
    and the statements `nodes` (statement IRI, the linked entity it is about: found by
    linked_sparql)."""
    for iri in [*graphs, *entities, *(i for pair in nodes for i in pair)]:
        if not _IRI.match(iri):
            raise ValueError(f"not an IRI of ours: {iri!r}")
    about = " ".join(f"<{e}>" for e in entities)
    terms = " ".join(Literal(w).n3() for w in words)
    # The selective patterns first (the instances and words asked, then the statements
    # naming them), and the graphs they may be in last: a statement is found by what it
    # names, not by reading each graph in turn.
    ways = []
    if about:
        ways.append(
            f"{{ VALUES ?entity {{ {about} }} ?node kn:about ?entity . BIND(?entity AS ?of) }}"
        )
    if terms:
        ways.append(f"{{ VALUES ?word {{ {terms} }} ?node kn:term ?word . BIND(?word AS ?of) }}")
    if nodes:
        pairs = " ".join(f"(<{node}> <{named}>)" for node, named in nodes)
        ways.append(f"{{ VALUES (?node ?of) {{ {pairs} }} }}")
    if not ways or not graphs:
        return ""
    return f"""PREFIX kn: <urn:knoria:vocab#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?doc ?name ?kind ?text ?quote ?segment ?of ?label ?term
  (GROUP_CONCAT(?shown; separator="{TEXTS}") AS ?texts) WHERE {{
  GRAPH ?g {{
    {" UNION ".join(ways)}
    ?node a kn:Statement ; kn:kind ?kind ; rdfs:comment ?text ; kn:inDocument ?doc .
    OPTIONAL {{ ?of rdfs:label ?label }}
    OPTIONAL {{ ?node kn:term ?term }}
    OPTIONAL {{
      ?node kn:shownText ?other . BIND(CONCAT(LANG(?other), ":", STR(?other)) AS ?shown)
    }}
    ?doc rdfs:label ?name .
    ?node kn:evidence ?at . ?at kn:quote ?quote ; kn:segment ?seg . ?seg kn:index ?segment .
  }}
  VALUES ?g {{ {" ".join(f"<{g}>" for g in graphs)} }}
}} GROUP BY ?doc ?name ?kind ?text ?quote ?segment ?of ?label ?term LIMIT {MOST * 4}"""


# What separates a statement's texts in other languages, each `lang:text`, in one binding:
# a symbol no text is written with (U+241F, the unit separator's picture).
TEXTS = "\u241f"


def _texts(said: str) -> dict[str, str]:
    found = {}
    for part in said.split(TEXTS) if said else []:
        lang, _, text = part.partition(":")
        if lang and text and lang not in found:
            found[lang] = text
    return found


def _whole_passages(
    ranked: list[tuple[int, DocumentEvidence]],
) -> list[tuple[int, DocumentEvidence]]:
    """Each passage once: one whose quote another of the same document, piece and kind
    holds whole (a quote cut short: "compare stores 강남점" of "compare stores 강남점,
    판교점 in this order") is left out, the longer kept in its place."""

    # Compared within its own piece and kind alone: a few statements, however many are read.
    quotes = [" ".join(e.quote.split()) for _, e in ranked]
    held: dict[tuple[str, int, str], list[str]] = {}
    kept: list[int] = []
    for i in sorted(range(len(ranked)), key=lambda i: -len(quotes[i])):
        e = ranked[i][1]
        beside = held.setdefault((e.document_id, e.segment, e.kind), [])
        if not any(quotes[i] in other for other in beside):
            beside.append(quotes[i])
            kept.append(i)
    return [ranked[i] for i in sorted(kept)]


def read_evidence(
    bindings: list[dict[str, Any]], words: list[str] | None = None
) -> list[DocumentEvidence]:
    """SPARQL JSON results as evidence, one per passage however many documents (or
    analyses of one) quote it, under the word it says something of: its own (kn:term)
    where it has one, else the instance it names. What defines the answer's words comes
    first, then what defines its instances by their names or says of them in the
    answer's other words, then a few other things said of them (a rule naming one among
    others, a remark). A statement only naming an instance is no definition of it
    (2026-12-03: "we run two stores" and "compare stores in this order" were shown as
    강남점's definition and rules). A passage another quotes whole, of the same
    document, piece and kind, is that one."""
    words = [w.lower() for w in words or [] if w.strip()]
    found: dict[tuple[str, str], tuple[int, DocumentEvidence]] = {}
    for row in bindings:
        value = {k: v["value"] for k, v in row.items()}
        key = (value["kind"], " ".join(value["quote"].split()))
        of = value.get("of", "")
        by_word = not of.startswith("urn:")
        label = value.get("label", "")
        term = value.get("term", "").strip()
        names_it = bool(term) and " ".join(term.lower().split()) == " ".join(label.lower().split())
        text = value["text"].lower()
        # Said in the answer's other words (매출, of a game): one of them; the instance's
        # own name in it says only that it names the instance.
        other = [w for w in words if w != " ".join(label.lower().split())]
        rank = 0 if by_word else (1 if names_it or any(w in text for w in other) else 2)
        if key in found and found[key][0] <= rank:
            continue
        found[key] = (
            rank,
            DocumentEvidence(
                document_id=unquote(value["doc"].rsplit(":document/", 1)[-1]),
                document=value["name"],
                kind=value["kind"],
                text=value["text"],
                quote=value["quote"],
                segment=int(value["segment"]),
                about=term or label or (of if by_word else ""),
                texts=_texts(value.get("texts", "")),
            ),
        )
    order = {"definition": 0, "metric": 1, "rule": 2, "fact": 3}
    ranked = sorted(found.values(), key=lambda r: (r[0], order.get(r[1].kind, 9)))
    ranked = _whole_passages(ranked)
    shown = [e for rank, e in ranked if rank < 2]
    shown += [e for rank, e in ranked if rank == 2][:ASIDE]
    return shown[:MOST]
