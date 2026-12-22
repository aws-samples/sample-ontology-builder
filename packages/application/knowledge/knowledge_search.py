"""Knowledge search: each knowledge item a record of the search index (KNOWLEDGE), found
for a question by its words (BM25 with nori and kuromoji) and its meaning (Nova vectors),
so a name nobody registered (a paraphrase, another language) still finds the metric.

What it gives is seeds (core.query.seeds), never an answer: the linking starts from them
and the prompt keeps them. An approved name the question says is matched exactly on the
snapshot itself (seeds.named), stronger than anything found here, so this is only for
what that does not find.

Visibility: a record names every table and column its item needs (required_tables,
required_columns). A search for a person whose scope hides some refuses any record
needing one of them (must_not over the hidden ones: a keyword list matches when any one
value does, so "all visible" is said as "none hidden"); and every hit is checked again
against the person's own view (Seeds.within), which alone decides.

Indexing: the active version's records, each keyed by its project, kind, id and the
digest of what it says, so a version that changes ten items embeds ten. A ledger in the
artifacts holds the keys indexed and the version they are of; a record no longer held is
deleted. A question on a project whose ledger is behind its active version asks for the
index to be brought up (in the background) and searches what is there: a record of the
version before names an item the post-check finds or drops.
"""

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from application.artifacts import ArtifactNotFound, ArtifactStore
from application.search.search_index import (
    KNOWLEDGE,
    All,
    Eq,
    Filter,
    In,
    Not,
    SearchIndex,
    SearchQuery,
    SearchRecord,
    found_now,
)
from core.knowledge.meanings import normalised, stale
from core.knowledge.model import KnowledgeSnapshot, TextForm
from core.query.seeds import Seeds
from core.search.fusion import by_kind, fuse

log = logging.getLogger(__name__)

Embedding = Callable[[str, str], list[float]]
# Beside the versions: read where they are (the answerer reads projects/*/knowledge/*),
# erased with the project.
LEDGER = "projects/{project}/knowledge/search-ledger.json"
# Records embedded at once (the worker holds this many vectors) and in parallel.
BATCH = 100
POOL = 8
# A text past this is cut before it is embedded (Nova takes 8192 characters).
EMBEDDED = 4000
# Hits each retrieval gives, and how many of each kind become seeds.
HITS = 60
QUOTA = {"metric": 8, "term": 6, "concept": 4, "table": 6, "column": 10}
# The kind of a confirmed case's records in this index (application/questions/
# verified_examples.py): no knowledge item, never in the ledger, left out of every read of
# the knowledge (find, lookup), indexed and deleted by its case alone.
EXAMPLE = "example"
# The strongest definition hits (metric, term) whose tables a selection may add;
# the rest are kept only where their tables are linked already. Over 51 questions of a
# 231-table project, BM25 links 94 to 158 tables before these; tables added by the 3
# strongest of any kind: 37 questions, by the 1 strongest definition: 6.
ANCHORS = 1
# A definition's word is offered an item found by meaning alone only this near (cosine,
# both indexes: 1 - distance). Measured on Nova (2026-11-24, 23 pairs: same 0.48-0.76,
# different 0.39-0.72, the high different ones things of one kind, 새봄마트 for 별마트): 0.6
# missed 옆, 손님, 안에 있음; at 0.55 a few alike things are offered too, each the person's to
# take or not (an offer is never taken without them). A first floor, small N: measured again
# as the index grows.
LOOKUP_NEAR = 0.55
READY_WAIT_S = 120.0
READY_POLL_S = 2.0
READY_SAMPLE = 50


@dataclass(frozen=True)
class Record:
    kind: str
    item_id: str
    names: tuple[str, ...]
    text: str
    required_tables: tuple[str, ...]
    required_columns: tuple[str, ...]
    meaning_id: str | None = None

    @property
    def sha(self) -> str:
        said = json.dumps(
            [
                self.kind,
                self.item_id,
                self.names,
                self.text,
                self.required_tables,
                self.required_columns,
                self.meaning_id,
            ],
            ensure_ascii=False,
        )
        return hashlib.sha256(said.encode()).hexdigest()[:16]

    def key(self, project_id: str) -> str:
        item = hashlib.sha256(self.item_id.encode()).hexdigest()[:16]
        return f"{project_id}#{self.kind}#{item}#{self.sha}"

    def embedded(self) -> str:
        return f"{self.kind}: {' / '.join(self.names)}\n{self.text}"[:EMBEDDED]

    def fields(self, project_id: str) -> dict[str, Any]:
        return {
            "project_id": project_id,
            "kind": self.kind,
            "item_id": self.item_id,
            "text_sha": self.sha,
            **({"meaning_id": self.meaning_id} if self.meaning_id else {}),
            "required_tables": list(self.required_tables),
            "required_columns": list(self.required_columns),
            "aliases": sorted({normalised(n) for n in self.names if n.strip()}),
            "labels": " / ".join(self.names),
            "text": self.text,
        }


def _forms(i18n: dict[str, TextForm]) -> list[str]:
    return [w for f in i18n.values() for w in (f.label, *f.synonyms) if w]


def _descriptions(i18n: dict[str, TextForm]) -> list[str]:
    return [f.description for f in i18n.values() if f.description]


def _unique(words: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(w.strip() for w in words if w and w.strip()))


def records(snapshot: KnowledgeSnapshot) -> list[Record]:
    """Every item a question may be about, with the tables and columns it needs. A
    meaning's labels are its members' names too: one of them found finds the item."""
    meaning_names = {
        m.id: [*m.labels.values(), *(a for v in m.alt_labels.values() for a in v)]
        for m in snapshot.meanings
    }
    meaning_text = {
        m.id: " ".join(x for x in (m.definition, m.scope_note) if x) for m in snapshot.meanings
    }

    changed = {key for _, key in stale(snapshot)}

    def of_meaning(meaning_id: str | None, key: str = "") -> tuple[list[str], str]:
        # A member whose definition changed since the decision is not found by its
        # meaning's names until a person reviews it (meanings.stale).
        if meaning_id is None or key in changed:
            return [], ""
        return meaning_names.get(meaning_id, []), meaning_text.get(meaning_id, "")

    found: list[Record] = []
    by_id = {m.id: m for m in snapshot.metrics}
    for m in snapshot.metrics:
        if m.status != "valid":
            continue
        tables = [m.table]
        columns = [
            f"{m.table}.{c}"
            for c in (m.target_column, m.time_column, *(f.column for f in m.filters))
            if c
        ]
        if m.divide_by and m.divide_by in by_id:
            tables.append(by_id[m.divide_by].table)
        names, text = of_meaning(m.meaning_id, f"metric:{m.id}")
        found.append(
            Record(
                "metric",
                m.id,
                _unique([m.label, m.name, *m.synonyms, *_forms(m.i18n), *names]),
                " ".join(x for x in (m.description, *_descriptions(m.i18n), text) if x),
                _unique(tables),
                _unique(columns),
                m.meaning_id,
            )
        )
    for t in snapshot.terms:
        names, text = of_meaning(t.meaning_id, f"term:{t.term}")
        found.append(
            Record(
                "term",
                t.term,
                _unique([t.term, *t.synonyms, *_forms(t.i18n), *names]),
                " ".join(x for x in (t.meaning, *_descriptions(t.i18n), text) if x),
                _unique(r.table for r in t.refers if r.table),
                _unique(f"{r.table}.{r.column}" for r in t.refers if r.table and r.column),
                t.meaning_id,
            )
        )
    for c in snapshot.concepts:
        names, text = of_meaning(c.meaning_id, f"concept:{c.name}")
        found.append(
            Record(
                "concept",
                c.name,
                _unique([c.label, c.name, *c.synonyms, *_forms(c.i18n), *names]),
                " ".join(x for x in (c.description, *_descriptions(c.i18n), text) if x),
                _unique(i.rsplit(".", 1)[0] for i in c.identifiers if "." in i),
                _unique(c.identifiers),
                c.meaning_id,
            )
        )
    # The named things and the relations definitions speak of: found for a word of a
    # definition (concept_definitions.resolved), never seeds of a question (QUOTA).
    for i in snapshot.individuals:
        found.append(
            Record(
                "individual",
                i.name,
                _unique([i.name, *i.synonyms, *_forms(i.i18n)]),
                " ".join(x for x in (i.description, *_descriptions(i.i18n)) if x),
                (),
                (),
            )
        )
    for r in snapshot.relation_types:
        found.append(
            Record(
                "relation",
                r.name,
                _unique([r.name, r.label, *_forms(r.i18n)]),
                " ".join(x for x in (r.description, *_descriptions(r.i18n)) if x),
                (),
                (),
            )
        )
    for table in snapshot.tables:
        found.append(
            Record(
                "table",
                table.id,
                _unique([table.label, table.name, table.id, *_forms(table.i18n)]),
                " ".join(
                    x for x in (table.description, table.grain, *_descriptions(table.i18n)) if x
                ),
                (table.id,),
                (),
            )
        )
        for column in table.columns:
            found.append(
                Record(
                    "column",
                    f"{table.id}.{column.name}",
                    _unique([column.label, column.name, *column.synonyms, *_forms(column.i18n)]),
                    " ".join(
                        x for x in (column.description[:1000], *_descriptions(column.i18n)) if x
                    ),
                    (table.id,),
                    (f"{table.id}.{column.name}",),
                )
            )
    return found


def _one(kind: str, item: str) -> Seeds:
    field = {"metric": "metrics", "term": "terms", "concept": "concepts", "column": "columns"}
    if kind == "table":
        return Seeds(tables=frozenset({item}))
    return Seeds(**{field[kind]: frozenset({item})})


def _sampled(keys: list[str]) -> list[str]:
    return keys[:: max(1, len(keys) // READY_SAMPLE)][:READY_SAMPLE]


def hidden(whole: KnowledgeSnapshot, view: KnowledgeSnapshot) -> tuple[set[str], set[str]]:
    """The tables and columns of `whole` a person's `view` does not hold."""
    seen = {t.id: {c.name for c in t.columns} for t in view.tables}
    tables = {t.id for t in whole.tables} - seen.keys()
    columns = {
        f"{t.id}.{c.name}"
        for t in whole.tables
        if t.id in seen
        for c in t.columns
        if c.name not in seen[t.id]
    }
    return tables, columns


@dataclass
class KnowledgeSearch:
    artifacts: ArtifactStore
    index_records: SearchIndex
    embed: Embedding
    model: str
    ready_wait_s: float = READY_WAIT_S
    # The vectors' dimension (Nova's 1024; the tests' stand-in, fewer).
    dimension: int = 1024
    # The index its ledger is of (search_backends.backend): another's is no ledger here.
    backend: str = "opensearch"

    def ledger(self, project_id: str) -> dict[str, Any] | None:
        try:
            held = json.loads(self.artifacts.get_json(LEDGER.format(project=project_id)))
        except ArtifactNotFound:
            return None
        # A ledger of another model, or of another backend's index, holds nothing here.
        same = (
            isinstance(held, dict)
            and held.get("model") == self.model
            and held.get("backend", "opensearch") == self.backend
        )
        return held if same else None

    def indexed_version(self, project_id: str) -> int | None:
        return self.standing(project_id)[0]

    def standing(self, project_id: str) -> tuple[int | None, bool]:
        """The version the index is of (None: none yet), and whether a search had yet to
        find some of its records when it was written: a pass looks for them again (index)."""
        held = self.ledger(project_id) or {}
        version = held.get("version")
        return version if isinstance(version, int) else None, bool(held.get("unseen"))

    def pending(self, snapshot: KnowledgeSnapshot) -> dict[str, int]:
        """What indexing `snapshot` would do: records to put, to delete, already held."""
        project = snapshot.project_id
        before = set((self.ledger(project) or {}).get("keys", []))
        wanted = {r.key(project) for r in records(snapshot)}
        return {
            "put": len(wanted - before),
            "deleted": len(before - wanted),
            "kept": len(wanted & before),
        }

    def index(self, snapshot: KnowledgeSnapshot) -> dict[str, int]:
        """The index brought to `snapshot` (the active version): what it does not hold put
        (embedded), what it holds of no item now deleted, the ledger written last.

        An item said otherwise than before is found by its record of before until a search
        finds the one put in its place: a record names its item alone, whose words are read
        of the active version. Not found in the wait, both are kept, and the ledger says
        which were looked for (`unseen`), for the pass a question then asks for."""
        project = snapshot.project_id
        held = self.ledger(project) or {}
        before = set(held.get("keys", []))
        wanted = {r.key(project): r for r in records(snapshot)}
        new = [r for k, r in wanted.items() if k not in before]
        gone = sorted(before - wanted.keys())
        put: list[str] = []
        with ThreadPoolExecutor(max_workers=POOL) as pool:
            for at in range(0, len(new), BATCH):
                block = new[at : at + BATCH]
                vectors = list(pool.map(lambda r: self.embed(r.embedded(), "GENERIC_INDEX"), block))
                self.index_records.put(
                    KNOWLEDGE,
                    [
                        SearchRecord(r.key(project), r.fields(project), v)
                        for r, v in zip(block, vectors, strict=True)
                    ],
                )
                put += [r.key(project) for r in block]
        unseen = _sampled([*put, *(k for k in held.get("unseen", []) if k in wanted)])
        ready = self._ready(project, unseen) if unseen else True
        if not ready:
            items = {k.rpartition("#")[0] for k in wanted}
            gone = [k for k in gone if k.rpartition("#")[0] not in items]
        if gone:
            self.index_records.delete(KNOWLEDGE, gone)
        self.artifacts.put_json(
            LEDGER.format(project=project),
            json.dumps(
                {
                    "model": self.model,
                    "backend": self.backend,
                    "version": snapshot.version,
                    # What the index holds: a record waiting for the one in its place too.
                    "keys": sorted((before | wanted.keys()) - set(gone)),
                    **({} if ready else {"unseen": unseen}),
                },
                ensure_ascii=False,
            ),
        )
        done = {
            "put": len(put),
            "deleted": len(gone),
            "kept": len(wanted) - len(put),
            **({} if ready else {"not_found_yet": 1}),
        }
        log.info("knowledge_search.indexed %s", json.dumps({"project": project, **done}))
        return done

    def forget(self, project_id: str) -> int:
        held = self.ledger(project_id) or {}
        keys = list(held.get("keys", []))
        if keys:
            self.index_records.delete(KNOWLEDGE, keys)
        with suppress(ArtifactNotFound):
            self.artifacts.delete(LEDGER.format(project=project_id))
        return len(keys)

    def _ready(self, project: str, sample: list[str]) -> bool:
        """Whether a sample of the records put is found by a search within the wait."""
        scope = Eq("project_id", project)
        deadline = time.monotonic() + self.ready_wait_s
        while not found_now(lambda: self.index_records.visible(KNOWLEDGE, sample, scope)):
            if time.monotonic() > deadline:
                log.warning("knowledge_search.not_found_yet project=%s", project)
                return False
            time.sleep(READY_POLL_S)
        return True

    def warm(self, project_id: str) -> None:
        """One small search of the project's records (words and meaning), its answer
        unread: the collection, scaled to nothing when idle, is woken for the question's
        own search. Nothing when the project has no index; a failure is only logged."""
        try:
            if self.indexed_version(project_id) is None:
                return
            self.index_records.search(
                KNOWLEDGE,
                SearchQuery(
                    filter=Eq("project_id", project_id),
                    text="warm",
                    text_fields=("labels",),
                    # A unit vector: a meaning search, which wakes what a word search does not.
                    vector=[1.0] + [0.0] * (self.dimension - 1),
                    size=1,
                ),
            )
        except Exception as error:
            log.info("knowledge_search.warm_failed error=%s", type(error).__name__)

    def lookup(
        self,
        view: KnowledgeSnapshot,
        text: str,
        kinds: Iterable[str],
        *,
        hidden_tables: Iterable[str] = (),
        hidden_columns: Iterable[str] = (),
        size: int = 10,
    ) -> list[tuple[str, str]]:
        """The items of `kinds` the words and meaning of `text` find, best first, as (kind,
        id): a word of a definition looked for in the knowledge before it is made new
        (concept_definitions.Search). Within what the person may read, as `find`; nothing
        when the search fails (the word is offered as new)."""
        # A confirmed case is no item a word may be of.
        wanted = tuple(sorted(set(kinds) - {EXAMPLE}))
        if not wanted:
            return []
        parts: list[Filter] = [Eq("project_id", view.project_id), In("kind", wanted)]
        tables, columns = sorted(set(hidden_tables)), sorted(set(hidden_columns))
        # What the filter may still compare beside the project and the kinds; past it the
        # post-check alone keeps the hidden ones out (as `find`).
        room = self.index_records.filter_values - len(wanted) - 1
        if tables and len(tables) + len(columns) < room:
            parts.append(Not(In("required_tables", tuple(tables))))
        if columns and len(tables) + len(columns) < room:
            parts.append(Not(In("required_columns", tuple(columns))))
        try:
            vector: list[float] | None = self.embed(text, "TEXT_RETRIEVAL")
        except Exception as error:  # words alone, then
            log.warning("knowledge_search.embed_failed error=%s", type(error).__name__)
            vector = None
        try:
            found = self.index_records.search(
                KNOWLEDGE,
                SearchQuery(
                    filter=All(tuple(parts)),
                    text=text,
                    text_fields=("labels", "text"),
                    vector=vector,
                    size=size,
                ),
            )
        except Exception as error:
            log.warning("knowledge_search.lookup_failed error=%s", type(error).__name__)
            return []
        # The nearest by meaning is always some item: only one near enough is offered.
        near = [h for h in found.meaning if h.score >= LOOKUP_NEAR]
        items = {h.key: h.fields for h in (*found.words, *near)}
        fused = fuse({"words": [h.key for h in found.words], "meaning": [h.key for h in near]})
        out: list[tuple[str, str]] = []
        for hit in fused:
            kind = str(items[hit.key].get("kind", ""))
            item = str(items[hit.key].get("item_id", ""))
            if kind in wanted and item and (kind, item) not in out:
                out.append((kind, item))
        return out

    def find(
        self,
        view: KnowledgeSnapshot,
        question: str,
        *,
        hidden_tables: Iterable[str] = (),
        hidden_columns: Iterable[str] = (),
    ) -> Seeds:
        """The items of `view` the question's words and meaning find, at most QUOTA of each
        kind, best first; nothing when the search fails (the question is linked without)."""
        # The knowledge's items alone: a confirmed case's records take no hit of theirs.
        parts: list[Filter] = [Eq("project_id", view.project_id), Not(In("kind", (EXAMPLE,)))]
        tables, columns = sorted(set(hidden_tables)), sorted(set(hidden_columns))
        if len(tables) + len(columns) < self.index_records.filter_values - 1:
            if tables:
                parts.append(Not(In("required_tables", tuple(tables))))
            if columns:
                parts.append(Not(In("required_columns", tuple(columns))))
        else:
            # More hidden than a filter takes: the post-check alone keeps them out.
            log.warning("knowledge_search.filter_over hidden=%d", len(tables) + len(columns))
        try:
            vector: list[float] | None = self.embed(question, "TEXT_RETRIEVAL")
        except Exception as error:  # words alone, then
            log.warning("knowledge_search.embed_failed error=%s", type(error).__name__)
            vector = None
        try:
            found = self.index_records.search(
                KNOWLEDGE,
                SearchQuery(
                    filter=All(tuple(parts)),
                    text=question,
                    text_fields=("labels", "text"),
                    vector=vector,
                    size=HITS,
                ),
            )
        except Exception as error:  # a help: the question is linked without it
            log.warning("knowledge_search.failed error=%s", type(error).__name__)
            return Seeds()
        items = {h.key: h.fields for h in (*found.words, *found.meaning)}
        fused = fuse(
            {"words": [h.key for h in found.words], "meaning": [h.key for h in found.meaning]}
        )
        kinds = {k: str(f.get("kind", "")) for k, f in items.items()}
        chosen: dict[str, set[str]] = {k: set() for k in QUOTA}
        reasons = []
        taken: dict[str, int] = {}
        anchors: set[str] = set()
        anchored = 0
        for hit in by_kind(fused, kinds, max(QUOTA.values())):
            kind, item = kinds[hit.key], str(items[hit.key].get("item_id", ""))
            if kind not in QUOTA or taken.get(kind, 0) >= QUOTA[kind] or not item:
                continue
            taken[kind] = taken.get(kind, 0) + 1
            chosen[kind].add(item)
            # Definitions only: a column or a table matched by its words alone added a
            # table no question needed.
            if anchored < ANCHORS and kind in {"metric", "term"}:
                one = _one(kind, item).within(view)
                if one:
                    anchored += 1
                    anchors |= one.table_ids(view)
            ranks = ",".join(f"{r}#{n}" for r, n in sorted(hit.ranks.items()))
            reasons.append(f"search:{ranks} -> {kind} {item}")
        seeds = Seeds(
            metrics=frozenset(chosen["metric"]),
            terms=frozenset(chosen["term"]),
            concepts=frozenset(chosen["concept"]),
            # Not every table found: the strongest hits' (ANCHORS), each item's own.
            tables=frozenset(anchors),
            columns=frozenset(chosen["column"]),
            reasons=tuple(reasons),
        ).within(view)
        log.info(
            "knowledge_search.found %s",
            json.dumps(
                {
                    "project": view.project_id,
                    "words": len(found.words),
                    "meaning": len(found.meaning),
                    "seeds": {k: len(v) for k, v in chosen.items()},
                }
            ),
        )
        return seeds
