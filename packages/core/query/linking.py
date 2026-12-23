"""Schema linking: which of the knowledge's tables a question is about, so that a path
past its target (trim.py) is sent those in full and the rest as one line each.

A table is found by its document: its label and description, its columns' labels,
synonyms and category values, its metrics' labels, synonyms and descriptions, the code
names its columns hold, the terms that point at it. The question and the documents are
cut into the same tokens (Hangul as character pairs, as the verified examples are met,
the rest as words and their snake_case parts) and ranked by BM25. What is sent is the
knowledge restricted to the tables chosen and what they need beside them (expanded):
the dimension tables they join to, the tables their code lists and denominators are on,
the tables a term the question names points at.

Every function reads the snapshot it is given: a person's is their view already
(firewall.visible), so nothing here names a table they may not see.
"""

import json
import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from os.path import commonprefix
from typing import Any, Literal

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.model import (
    CodeDomain,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)
from core.prompts import text
from core.query.context import ContextTooLarge, converse_within, estimated_tokens
from core.query.seeds import Seeds
from core.query.table_pick_cache import TablePickCache, digest, request_key
from core.untrusted import BLOCK

log = logging.getLogger(__name__)

_HANGUL_RUN = re.compile(r"[가-힣]+")
_WORD = re.compile(r"[a-z0-9]+")
# Columns whose values are categories a question names (a platform, a country), not ids
# or amounts.
_CATEGORY_ROLES = {"dimension", "code", "attribute"}
# Tables a chosen one joins to that are sent beside it: what a breakdown names.
_BESIDE_ROLES = {"dimension", "dictionary"}
# BM25's usual constants.
_K1 = 1.2
_B = 0.75


def tokens(text: str) -> list[str]:
    """Hangul runs as their character pairs (a lone character as itself), other text as
    lowercase words and, for snake_case, the word and its parts."""
    lowered = text.lower()
    found: list[str] = []
    for run in _HANGUL_RUN.findall(lowered):
        found += [run] if len(run) == 1 else [run[i : i + 2] for i in range(len(run) - 1)]
    for word in re.findall(r"[a-z0-9_]+", lowered):
        parts = _WORD.findall(word)
        found += parts if len(parts) == 1 else [word, *parts]
    return found


def _texts_of(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    codes: dict[str, CodeDomain],
    metrics: list[MetricKnowledge],
    terms: list[TermKnowledge],
) -> Iterable[str]:
    yield table.id
    yield table.label
    yield table.description
    yield table.grain
    # Column descriptions are searched only where an approved source context wrote them:
    # a table without one is ranked as before.
    described = table.source_id in snapshot.source_context
    for c in table.columns:
        yield c.name
        yield c.label
        if described:
            yield c.description[:1000]
            yield c.source_description[:1000]
        yield from c.synonyms
        if c.role in _CATEGORY_ROLES:
            yield from c.values
        # A code table's words for its values (an approved source context's, or a catalog
        # comment's code list): a question saying a meaning or a screen label finds the
        # column holding its code.
        for code, label in c.value_labels.items():
            yield code
            yield label.meaning
            yield label.display
            yield label.category
        if c.code_domain in codes:
            yield from codes[c.code_domain].values.values()
    for m in metrics:
        if m.status == "valid":
            yield m.name
            yield m.label
            yield from m.synonyms
            yield m.description
    for t in terms:
        yield t.term
        yield t.meaning
        yield from t.synonyms


def documents(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    """Each table's tokens, by table id."""
    return {key: tokens(text) for key, text in _document_texts(snapshot)}


def _document_texts(snapshot: KnowledgeSnapshot) -> tuple[tuple[str, str], ...]:
    """Exact visible text, before expensive tokenization or statistics."""
    codes = {d.id: d for d in snapshot.code_domains}
    metrics: dict[str, list[MetricKnowledge]] = defaultdict(list)
    terms: dict[str, list[TermKnowledge]] = defaultdict(list)
    for metric in snapshot.metrics:
        metrics[metric.table].append(metric)
    for term in snapshot.terms:
        for table_id in {ref.table for ref in term.refers if ref.table}:
            terms[table_id].append(term)
    return tuple(
        (
            t.id,
            " ".join(_texts_of(snapshot, t, codes, metrics[t.id], terms[t.id])),
        )
        for t in snapshot.tables
    )


@lru_cache(maxsize=8)
def _index(project: str, version: int, docs: tuple[tuple[str, str], ...]) -> Bm25:
    # The exact visible content is part of the key: two users on one version may see
    # different tables/columns. Never reuse an unrestricted index for a restricted view.
    return Bm25({key: tokens(text) for key, text in docs})


def index_for(snapshot: KnowledgeSnapshot) -> Bm25:
    docs = _document_texts(snapshot)
    return _index(snapshot.project_id, snapshot.version, docs)


class Bm25:
    """The tables ranked for a question by BM25 over their documents."""

    def __init__(self, docs: Mapping[str, Sequence[str]]) -> None:
        self.ids = list(docs)
        self.counts = {i: Counter(d) for i, d in docs.items()}
        self.lengths = {i: len(d) for i, d in docs.items()}
        self.average = sum(self.lengths.values()) / len(docs) if docs else 0.0
        having: Counter[str] = Counter()
        for counted in self.counts.values():
            having.update(counted.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - k + 0.5) / (k + 0.5)) for t, k in having.items()}
        # Build only the postings actually queried. Eagerly indexing every term
        # slows a first/cold question, especially when catalogs contain many codes.
        self.postings: dict[str, tuple[tuple[str, int], ...]] = {}

    def rank(self, question: str) -> list[tuple[str, float]]:
        return self.ranked(set(tokens(question)))

    def ranked(self, asked: Iterable[str]) -> list[tuple[str, float]]:
        """Ranked for tokens cut already, each counted once."""
        scores: dict[str, float] = {}
        # Accumulate only matching postings. The final stable sort preserves the
        # snapshot's tie order. Floating totals can differ at roundoff precision
        # between interpreters whose query-term sets have different hash order.
        for t in asked:
            if t not in self.idf:
                continue
            posting = self.postings.get(t)
            if posting is None:
                posting = tuple(
                    (id_, frequency)
                    for id_, counts in self.counts.items()
                    if (frequency := counts.get(t, 0))
                )
                # Concurrent readers may compute the same immutable posting.
                # Entries are bounded by this index's already known vocabulary.
                self.postings[t] = posting
            for i, f in posting:
                norm = f + _K1 * (1 - _B + _B * self.lengths[i] / (self.average or 1))
                scores[i] = scores.get(i, 0.0) + self.idf[t] * f * (_K1 + 1) / norm
        scored = [(i, scores.get(i, 0.0)) for i in self.ids]
        # Ties in the order the knowledge lists the tables: the same for the same question.
        return sorted(scored, key=lambda s: -s[1])


# A word of other letters this long is said however it is spaced: Korean is written
# both ways ("주요국가", "주요 국가"); a shorter one only as written ("가입" is in no
# "추가 입력").
SPACED = 4


def said(word: str, asked: str) -> bool:
    """Whether the question (lower-cased) says a term's word: a short Latin word (an
    abbreviation such as a product's two or three letters) only as a word of its own,
    not inside another ("ke" in "make"); a Latin word as written; any other as written,
    its spacing aside when it is SPACED letters or more."""
    word = word.strip().lower()
    if not word:
        return False
    if word.isascii() and len(word) <= 3:
        return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", asked) is not None
    if word in asked:
        return True
    plain = re.sub(r"\s+", "", word)
    return not word.isascii() and len(plain) >= SPACED and plain in re.sub(r"\s+", "", asked)


def _any_of(words: Iterable[str], deep: int = 16) -> str:
    """A pattern of any of the words, what they begin with alike written once (as deep as
    `deep` beginnings within one another)."""
    alike: dict[str, list[str]] = defaultdict(list)
    for word in sorted(words, reverse=True):  # the longest of one beginning first
        alike[word[:1]].append(word)
    found = []
    for these in alike.values():
        if len(these) == 1 or not deep:
            found += [re.escape(word) for word in these]
            continue
        begun = commonprefix(these)
        found.append(re.escape(begun) + _any_of([w[len(begun) :] for w in these], deep - 1))
    return f"(?:{'|'.join(found)})"


@lru_cache(maxsize=64)
def any_said(words: frozenset[str], *, codes: bool = False) -> Callable[[str], bool]:
    """Whether a text says any of `words`, at one pass of it however many they are: each as
    `said` reads it. Of `codes`, the values a column stores, a Latin one only as a word of
    its own ("North", in no "northern"), and one of three letters or fewer only as it is
    written, small or capital ("IN", in no sentence's "in")."""
    exact, alone, within, spaced = set[str](), set[str](), set[str](), set[str]()
    for given in words:
        word = given.strip().lower()
        if not word:
            continue
        short = word.isascii() and len(word) <= 3
        if codes and short:
            exact.add(given.strip())
        elif short or (codes and word.isascii()):
            alone.add(word)
        else:
            within.add(word)
            if not word.isascii() and len(plain := "".join(word.split())) >= SPACED:
                spaced.add(plain)

    def looked(for_: set[str], *, apart: bool = False) -> Callable[[str], Any]:
        if not for_:
            return lambda _: None
        found = _any_of(for_)
        if apart:
            found = rf"(?<![A-Za-z0-9]){found}(?![A-Za-z0-9])"
        return re.compile(found).search

    exactly, apart = looked(exact, apart=True), looked(alone, apart=True)
    inside, plainly = looked(within), looked(spaced)

    def says(text: str) -> bool:
        low = text.lower()
        return bool(
            exactly(text) or apart(low) or inside(low) or (spaced and plainly("".join(low.split())))
        )

    return says


def expanded(
    snapshot: KnowledgeSnapshot,
    chosen: Iterable[str],
    question: str = "",
    *,
    joined: Literal["beside", "parents", "both"] = "beside",
) -> set[str]:
    """The tables chosen and what a question over them needs beside them. `joined`: the
    tables they join to that come too: those a breakdown names (dimension, dictionary),
    every parent, or every table one join away either way."""
    ids = set(chosen)
    roles = {t.id: t.role for t in snapshot.tables}
    beside = {
        j.parent_table
        for j in snapshot.joins
        if j.child_table in ids
        and (joined != "beside" or roles.get(j.parent_table) in _BESIDE_ROLES)
    }
    if joined == "both":
        beside |= {j.child_table for j in snapshot.joins if j.parent_table in ids}
    codes = {d.id: d.table for d in snapshot.code_domains}
    kept = [t for t in snapshot.tables if t.id in ids]
    beside |= {codes[c.code_domain] for t in kept for c in t.columns if c.code_domain in codes}
    metrics = {m.id: m for m in snapshot.metrics}
    beside |= {
        metrics[m.divide_by].table
        for m in snapshot.metrics
        if m.table in ids and m.divide_by in metrics
    }
    asked = question.lower()
    for term in snapshot.terms:
        if any(said(w, asked) for w in (term.term, *term.synonyms)):
            beside |= {r.table for r in term.refers if r.table}
    return (ids | beside) & set(roles)


def restricted(snapshot: KnowledgeSnapshot, ids: Iterable[str]) -> KnowledgeSnapshot:
    """The knowledge about the tables `ids` alone: their joins and pairs among them, their
    metrics, the code lists their columns use, the terms that point only at them."""
    keep = set(ids)
    used_codes = {
        c.code_domain for t in snapshot.tables if t.id in keep for c in t.columns if c.code_domain
    }

    def both(a: str, b: str) -> bool:
        return a in keep and b in keep

    return snapshot.model_copy(
        update={
            "tables": [t for t in snapshot.tables if t.id in keep],
            "joins": [j for j in snapshot.joins if both(j.child_table, j.parent_table)],
            "shared_axes": [a for a in snapshot.shared_axes if both(a.table, a.other_table)],
            "shared_domains": [d for d in snapshot.shared_domains if both(d.table, d.other_table)],
            "unconfirmed_pairs": [
                d for d in snapshot.unconfirmed_pairs if both(d.table, d.other_table)
            ],
            "code_domains": [
                d for d in snapshot.code_domains if d.id in used_codes or d.table in keep
            ],
            "metrics": [m for m in snapshot.metrics if m.table in keep],
            "code_sets": [
                s.model_copy(
                    update={"columns": [c for c in s.columns if c.rsplit(".", 1)[0] in keep]}
                )
                for s in snapshot.code_sets
            ],
            "terms": [
                t
                for t in snapshot.terms
                if all(r.table is None or r.table in keep for r in t.refers)
            ],
        }
    )


# A generated table id (scoped-v1: table_ and 32 hex), offered to the pick by an alias.
_RANDOM_ID = re.compile(r"table_[0-9a-f]{32}")


# R2: the model picks the tables, reading one line of each (tier 0).
def pick_system() -> str:
    return text("query/linking/pick")


def tier0(snapshot: KnowledgeSnapshot, *, described: bool = True) -> list[list[str]]:
    """One line of each table: what linking offers whole, and the model reads to pick.
    Not `described` (a lean prompt's table list): its id, label, role and service, region
    and collection, without the description. The service is what tells one service's
    table from its twins in others (service_choice): a lean list of [id, label] alone
    lost some of the service ask-backs."""
    identities = (snapshot._source_context or {}).get("tables", {})
    return [
        [
            t.id,
            t.label,
            t.role,
            " · ".join(
                filter(
                    None,
                    [
                        " / ".join(
                            identities.get(t.id, {}).get(key, "")
                            for key in ("service", "region", "collection")
                            if identities.get(t.id, {}).get(key)
                        ),
                        t.description[:80] if described else "",
                    ],
                )
            ),
        ]
        for t in snapshot.tables
    ]


def pick_tables(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    *,
    most: int = 8,
    among: list[str] | None = None,
    cache: TablePickCache | None = None,
    scope_key: str | None = None,
) -> tuple[list[str], dict[str, int]]:
    """The tables the model picks for `question`, of those `among` (default: every
    table), in its order; ids it names that are not offered are left out."""
    lines = [line for line in tier0(snapshot) if among is None or line[0] in set(among)]
    # A random id is offered by a short alias of this request's own (T0, T1, ...): the
    # model writes a few tokens for each table instead of 30-odd characters of hex: the
    # same tables picked, with a fraction of the output tokens and time. Minted and read
    # back here only; a name no line has is left out, never matched to a near one. A
    # readable id stays itself.
    aliased = not any(re.fullmatch(r"T\d+", line[0]) for line in lines)
    real = {
        (f"T{index}" if aliased and _RANDOM_ID.fullmatch(line[0]) else line[0]): line[0]
        for index, line in enumerate(lines)
    }
    shown = {v: k for k, v in real.items()}
    offered = [[shown[line[0]], *line[1:]] for line in lines]
    ids = set(real)
    request = dict(
        modelId=model_id,
        system=[
            {"text": pick_system()},
            {"text": "TABLES " + json.dumps(offered, ensure_ascii=False)},
            {"cachePoint": {"type": "default"}},
        ],
        messages=[
            {
                "role": "user",
                "content": [
                    {"text": json.dumps({"question": question, "most": most}, ensure_ascii=False)}
                ],
            }
        ],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": "record_tables",
                        "description": "The tables the question needs, most relevant first.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {
                                    "tables": {"type": "array", "items": {"type": "string"}}
                                },
                                "required": ["tables"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "record_tables"}},
        },
        inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
    )
    key = None
    if cache is not None and scope_key is not None:
        # Only the provider-visible table-pick request is reused. The full current
        # snapshot still drives BM25, dependencies, compilation and scope checks.
        namespace = request_key(client, request)
        if namespace is not None:
            try:
                key = (
                    namespace,
                    snapshot.project_id,
                    scope_key,
                    digest(request),
                )
            except TypeError, ValueError:
                key = None
        if key is not None and (saved := cache.get(key)) is not None:
            if saved and len(saved) <= most and all(table in shown for table in saved):
                from core.query.execution_trace import annotate

                annotate(table_pick_cache_hit=True)
                return list(saved), {}
            cache.discard(key)
    response = converse_within(client, "linking", **request)
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    named = (tool or {}).get("input", {}).get("tables", []) if tool else []
    picked = list(dict.fromkeys(real[t] for t in named if isinstance(t, str) and t in ids))
    valid = (
        isinstance(named, list)
        and 0 < len(named) <= most
        and len(picked) == len(named)
        and tool is not None
        and tool.get("name") == "record_tables"
        and sum("toolUse" in block for block in blocks) == 1
        and response.get("stopReason") in {"end_turn", "tool_use"}
    )
    if cache is not None and key is not None and valid:
        cache.put(key, picked)
    return picked[:most], tokens


# How many tables each retriever gives before expansion (the bench's k).
MOST = 8
# A whole prompt past this is near the target (trim.TARGET_TOKENS): the knowledge's own
# 30-question comparison, linked against whole, is due before it crosses.
NEAR_TOKENS = 150_000


@dataclass(frozen=True)
class Linked:
    """The tables a question's prompt is sent in full, and the one line each of all."""

    tables: frozenset[str]
    tier0: list[list[str]]
    most: int
    tokens: dict[str, int] = field(default_factory=dict)
    question: str = ""
    repair: tuple[str, ...] = ()
    # The tables picked, the most relevant first (the model's pick, then BM25's): what a
    # retry past its budget keeps of them (replanning.within_budget).
    ranked: tuple[str, ...] = ()
    # The tokens its prompts are fitted toward (trim._fit_linked); None: trim.TARGET_TOKENS.
    budget: int | None = None
    # The items the question names by an approved name (core.query.seeds): their tables
    # are among `tables`, and the prompt's detail keeps every one of them.
    seeds: Seeds = field(default_factory=lambda: Seeds())
    # The items the knowledge search found: kept in the detail where their tables are
    # shown; only the tables it names (`found.tables`, its strongest hits') are added.
    found: Seeds = field(default_factory=lambda: Seeds())
    # Lean (link(lean=True)): the tables the question was found to be about (the model's
    # pick, the seeds'), whose every column the detail keeps; the others (joined
    # through, region copies, a rule's) keep their keys and the columns asked for, and the
    # table list is each table's id and label. Empty: every linked table whole, as before.
    whole: frozenset[str] = frozenset()


def needed(snapshot: KnowledgeSnapshot) -> bool:
    """Whether the whole catalog is past the target, the size linking is for: below it
    every prompt is the catalog as it always was."""
    from core.query import intent, trim

    whole = "CATALOG " + json.dumps(intent.catalog(snapshot), ensure_ascii=False)
    around = intent.system() + BLOCK["text"] + json.dumps(intent.tool_spec(), ensure_ascii=False)
    tokens = estimated_tokens(around + whole)
    # Once a question: how near the knowledge is to where linking turns on. Past
    # NEAR_TOKENS a project is measured on its own knowledge before it crosses.
    near = tokens > NEAR_TOKENS
    log.log(
        logging.WARNING if near else logging.INFO,
        "context.size path=intent tokens=%d target=%d%s",
        tokens,
        trim.TARGET_TOKENS,
        " near_target" if near else "",
    )
    return tokens > trim.TARGET_TOKENS


def link(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    *,
    most: int = MOST,
    cache: TablePickCache | None = None,
    scope_key: str | None = None,
    found: Seeds | None = None,
    lean: bool = False,
    pick: bool = True,
    taught: Iterable[str] = (),
) -> Linked:
    """The question's tables: BM25's top `most` and the model's pick of as many (R1 + R2,
    the one that found every answer's tables at every size measured), with what they need
    beside them one join away either way. The model failing leaves BM25's. A bracketed
    label of the person's ("(test-07)": follow_up.TEST_LABEL) is no word to link by: its
    parts match other tables' words.

    The items the question names by an approved name (seeds.named, with their meanings'
    other members) start the selection: their tables first, every one kept in the
    prompt's detail. The knowledge search's (`found`) are weaker: the tables it names
    (its strongest hits') are added, and its items are kept where their tables are.

    Lean: the picked and seeded tables whole, connected by their shortest joins; the rest
    (joined through, the picked tables' twins, BM25's own tables without the paths
    to them) by their keys and the columns asked for (Linked.whole). BM25's tables are
    kept so: on the right answers' SQL they added no table the pick missed, but a
    question rightly asked back reads them, such as the role and permission tables of
    "the services Red has rights to" (left out, the model finds no definition and asks
    what was meant instead of which services).

    Not `pick`: the model is not asked which tables; the approved names, the knowledge
    search and BM25 select alone. Below the target (`needed`) they kept every table and
    column the gold SQL of four projects reads (65 questions, scripts/real_gold_retrieval
    forced_linked: 167 of 167 tables), the model's pick adding none of them; past it the
    pick is kept. A miss is linked again wide, with the pick.

    `taught`: the terms the person taught this question by replying to its questions
    back, seeds as the names it says are (seeds.taught)."""
    from core.query.follow_up import TEST_LABEL
    from core.query.knowledge_use import found as knowledge_found
    from core.query.seeds import named, named_widely
    from core.query.seeds import taught as taught_seeds

    question = TEST_LABEL.sub(" ", question).strip() or question
    seeds = named(snapshot, question) | taught_seeds(snapshot, taught)
    # A name many items share is kept as the search's are: where their tables are linked.
    searched = (found or Seeds()).within(snapshot) | named_widely(snapshot, question)
    seeded = sorted(seeds.table_ids(snapshot) | searched.tables)
    ranked = [i for i, _ in index_for(snapshot).rank(question)]
    picked: list[str] = []
    tokens: dict[str, int] = {}
    try:
        if pick:
            picked, tokens = pick_tables(
                question, snapshot, client, model_id, most=most, cache=cache, scope_key=scope_key
            )
    except ContextTooLarge:
        raise
    except Exception as error:  # the pick is a help: BM25's tables are sent without it
        log.warning("linking.pick_failed error=%s", type(error).__name__)
    from core.query.prompt_knowledge import needed_tables

    roots = [*seeded, *picked] if lean and picked else [*seeded, *ranked[:most], *picked]
    tables = needed_tables(snapshot, roots, question)
    if lean and picked:
        from core.query.service_choice import region_copies, service_twins

        # The tables the question is about, as every service holds them: shown by their
        # keys (not whole), so that a spec reading one service's is asked which.
        twins = service_twins(snapshot, frozenset(seeded) | frozenset(picked))
        # BM25's tables as they are, not connected through more: the words of the question
        # they hold (a role, a permission) let it be seen what it may mean.
        tables = tables | twins | region_copies(snapshot, twins) | frozenset(ranked[:most])
    tables = _one_member(snapshot, tables, set(seeded) | set(picked))
    log.info(
        "linking.chosen %s",
        json.dumps(
            {
                "tables": len(tables),
                "of": len(snapshot.tables),
                "most": most,
                "lean": lean and bool(picked),
                "picked_by_model": pick,
                "seeded": len(seeded),
                "seeds": list((seeds | searched).reasons[:20]),
            },
            ensure_ascii=False,
        ),
    )
    knowledge_found(snapshot, seeds, searched, len(tables))
    order = tuple(dict.fromkeys([*seeded, *picked, *ranked[:most]]))
    whole = frozenset(seeded) | frozenset(picked) if lean and picked else frozenset()
    return Linked(
        frozenset(tables),
        tier0(snapshot, described=False) if whole else tier0(snapshot),
        most,
        tokens,
        question,
        ranked=order,
        seeds=seeds,
        found=searched,
        whole=whole & frozenset(tables),
    )


def _one_member(snapshot: KnowledgeSnapshot, tables: set[str], chosen: set[str]) -> set[str]:
    """`tables` with each confirmed partitioned family (partitions.confirmed: a table a
    period) by the members the pick or a name chose, else its first: a spec reads one
    member, the others combined, so a member another way found adds nothing but a wrong
    one to read. BM25 matched "상위 3개" to five families' _03 months, and the spec read
    those payments for rentals."""
    from core.knowledge.partitions import confirmed

    families = confirmed(snapshot)
    for family in {families[t] for t in tables if t in families}:
        members = set(family)
        tables = (tables - members) | (members & chosen or {family[0]})
    return tables


def linked(snapshot: KnowledgeSnapshot, chosen: Linked) -> KnowledgeSnapshot:
    """`snapshot` whose prompts send `chosen` (trim.fit); what it compiles and checks
    against is the whole of it still."""
    marked = snapshot.model_copy()
    marked._linked = chosen
    return marked
