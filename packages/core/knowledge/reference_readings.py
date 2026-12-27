"""What a column refers to, read where neither its name nor its label says so.

The link stage keeps a column that holds another table's keys under a name saying nothing of
that table as a pair to confirm (UNSAID): lists are lettered and numbered alike, so the values
cannot tell. A label that is the parent's own ties it (described_joins); one that says more
names a role of it ("Returned to") or another list of the like ("Supplier's site"), and no rule
of words tells one from the other. The pair then waited for a person no screen asked, and the
rows had no way to their parent's name: a question naming a site by its name was asked back for
its code (2026-12-26: so in two of the six newest businesses tried).

What such a column is said to be is therefore read by a model, twice. Each reading names the
table whose rows the values are, or none, and copies the words that say so. Code believes only a
table whose keys the column holds, words standing in the text of the column or of its own table,
and what both readings say alike. The values then decide, as the link stage measured them over
the data: DESCRIBED_FOUND of the rows naming a key find it, one row a key. The join says that it
was read (JoinKnowledge.by_reading), and is no one's statement; the words stay with the analysis
that read them, for they may be a document's, which not everyone who reads the tables may read.
A request that fails reads none, and the pair waits as it did.
"""

import json
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from core.analysis.link_relationships import (
    CODES_ALONE,
    LOW_CARDINALITY_PARENT,
    PARENTS_ALIKE,
    SHORT_NAME,
    Relationship,
)
from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.knowledge.assemble import measured_join
from core.knowledge.described_joins import (
    DESCRIBED_FOUND,
    NAMED_ROLES,
    described_candidates,
    one_key,
)
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.prompts import text
from core.query.join_contract import comparison_supported
from core.sources.json_files import SYSTEM
from core.untrusted import BLOCK

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "read_references": ("api", "worker"),
}

log = logging.getLogger(__name__)

TOOL = "record_references"
# Why the link stage keeps a pair for what its names leave unsaid.
UNSAID = frozenset({CODES_ALONE, SHORT_NAME, LOW_CARDINALITY_PARENT, PARENTS_ALIKE})
# How often each is read, and the same said each time.
READINGS = 2
# The columns one request reads, and all of a source's, those of letters first: digits alone
# are in every list.
COLUMNS_A_REQUEST = 20
MOST_COLUMNS = 60
VALUES_SHOWN = 12


@dataclass(frozen=True)
class Unsaid:
    """A column, and the tables whose keys it holds."""

    table: str
    column: str
    parents: tuple[str, ...]


class ReferenceReading(BaseModel):
    """The table a column was read to refer to, and the words that say so."""

    table: str
    column: str
    parent: str
    said: str


class ReferenceReadings(BaseModel):
    """What one source's columns were read to refer to, and what reading them took. `failed`:
    how many of them were not read, the model not answering."""

    readings: list[ReferenceReading] = []
    failed: int = 0
    model: str = ""
    tokens: dict[str, int] = {}


def unsaid(snapshot: KnowledgeSnapshot) -> list[Unsaid]:
    """The columns kept with a table to confirm for what their names leave unsaid, that no join
    leaves from yet, nor their label ties to one (described_joins)."""
    tables = {t.id: t for t in snapshot.tables}
    keys = {t.id: k for t in snapshot.tables if (k := one_key(t)) is not None}
    leaving = {(j.child_table, child) for j in snapshot.joins for child, _ in j.pairs}
    leaving |= {(r.child_table, p.child) for r in described_candidates(snapshot) for p in r.pairs}
    held: dict[tuple[str, str], list[str]] = defaultdict(list)
    for pair in snapshot.unconfirmed_pairs:
        table, key = tables.get(pair.table), keys.get(pair.other_table)
        column = _column(table, pair.column)
        if (
            pair.reason in UNSAID
            and column is not None
            and key is not None
            and key.name == pair.other_column
            and column.role in NAMED_ROLES
            and column.name not in SYSTEM
            and (pair.table, column.name) not in leaving
            # Its own table's rows are what a key names.
            and keys.get(pair.table) is not column
            and comparison_supported(column.type, key.type)
        ):
            held[pair.table, pair.column].append(pair.other_table)

    def digits(one: Unsaid) -> bool:
        values = _column(tables[one.table], one.column).values  # type: ignore[union-attr]
        return all(v.strip().isdigit() for v in values)

    found = [Unsaid(t, c, tuple(dict.fromkeys(parents))) for (t, c), parents in held.items()]
    return sorted(found, key=digits)[:MOST_COLUMNS]


def _column(table: TableKnowledge | None, name: str) -> ColumnKnowledge | None:
    return next((c for c in table.columns if c.name == name), None) if table is not None else None


def _said(thing: TableKnowledge | ColumnKnowledge) -> dict[str, str]:
    """What the analysis says a table or a column is."""
    words = {"name": thing.name, "label": thing.label, "description": thing.description}
    return {k: v for k, v in words.items() if v and v.strip()}


def request(
    snapshot: KnowledgeSnapshot, columns: Sequence[Unsaid], model_id: str
) -> dict[str, Any]:
    """The model request reading which of their tables `columns` refer to."""
    tables = {t.id: t for t in snapshot.tables}
    asked = []
    for i, one in enumerate(columns):
        table = tables[one.table]
        column = _column(table, one.column)
        assert column is not None
        asked.append(
            {
                "id": f"C{i}",
                "column": _said(column) | {"values": column.values[:VALUES_SHOWN]},
                "of_table": _said(table),
                "may_be_of": [
                    {"id": f"T{n}", **_said(tables[parent]), "key": _said(key)}
                    for n, parent in enumerate(one.parents)
                    if (key := one_key(tables[parent])) is not None
                ],
            }
        )
    words = {"type": "string"}
    read = {
        "type": "object",
        "properties": {
            "id": words | {"description": "The column's id"},
            "words": words | {"description": "The words that say what it holds, as written"},
            "holds": words | {"description": "What each value stands for, in a few words"},
            "table": words | {"description": 'The id of the table whose rows those are, or ""'},
        },
        "required": ["id", "words", "holds", "table"],
    }
    return dict(
        modelId=model_id,
        system=[{"text": text("knowledge/references/system")}, BLOCK],
        messages=[
            {
                "role": "user",
                "content": [{"text": json.dumps({"columns": asked}, ensure_ascii=False)}],
            }
        ],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "What each column's values name, and the words that say so.",
                        "inputSchema": {
                            "json": {
                                "type": "object",
                                "properties": {"references": {"type": "array", "items": read}},
                                "required": ["references"],
                            }
                        },
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )


def _plain(words: str) -> str:
    return " ".join(words.split()).casefold()


def named_in(
    response: Mapping[str, Any], snapshot: KnowledgeSnapshot, columns: Sequence[Unsaid]
) -> dict[int, tuple[str, str]]:
    """The table each column (by its place) was read to refer to and the words copied: "" for
    none, for one whose keys it does not hold, and where the words do not stand in what it, or
    its own table, is said to be. A column answered twice, two ways, is not read."""
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    uses = [b["toolUse"] for b in blocks if isinstance(b, dict) and "toolUse" in b]
    if len(uses) != 1 or uses[0].get("name") != TOOL:
        return {}
    body = uses[0].get("input")
    items = body.get("references") if isinstance(body, dict) else None
    tables = {t.id: t for t in snapshot.tables}
    places = {f"C{i}": i for i in range(len(columns))}
    # Of each, the table it was given and the words first copied for it.
    found: dict[int, dict[str, str]] = defaultdict(dict)
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or (at := places.get(str(item.get("id")))) is None:
            continue
        one = columns[at]
        ids = {f"T{n}": parent for n, parent in enumerate(one.parents)}
        words, table = str(item.get("words", "")).strip(), tables[one.table]
        column = _column(table, one.column)
        assert column is not None
        given = [table.label, table.description, column.label, column.description]
        stands = bool(words) and any(_plain(words) in _plain(g) for g in given if g)
        found[at].setdefault(ids.get(str(item.get("table")), "") if stands else "", words)
    return {at: next(iter(read.items())) for at, read in found.items() if len(read) == 1}


def read_references(snapshot: KnowledgeSnapshot, client: Any, model_id: str) -> ReferenceReadings:
    """What the columns their names leave unsaid refer to, each read READINGS times and the
    same said each time. None to read: nothing is asked."""
    asked, spent, failed = unsaid(snapshot), dict[str, int](), 0
    found: list[ReferenceReading] = []
    for start in range(0, len(asked), COLUMNS_A_REQUEST):
        columns = asked[start : start + COLUMNS_A_REQUEST]
        reads = []
        for _ in range(READINGS):
            try:
                response = client.converse(**request(snapshot, columns, model_id))
            except Exception:  # not read: left for a person, as it was
                log.warning("reference_readings.failed columns=%d", len(columns), exc_info=True)
                break
            for kind, count in tokens_of(response.get("usage", {})).items():
                spent[kind] = spent.get(kind, 0) + count
            reads.append(named_in(response, snapshot, columns))
        if len(reads) < READINGS:
            failed += len(columns)
            continue
        for at, one in enumerate(columns):
            parents = {read[at][0] if at in read else "" for read in reads}
            if len(parents) == 1 and (parent := parents.pop()):
                found.append(
                    ReferenceReading(
                        table=one.table, column=one.column, parent=parent, said=reads[0][at][1]
                    )
                )
    if asked:
        log.info("reference_readings.read columns=%d referring=%d", len(asked), len(found))
    return ReferenceReadings(
        readings=found, failed=failed, model=model_id if asked else "", tokens=spent
    )


def joined_as_read(
    snapshot: KnowledgeSnapshot,
    relationships: Iterable[Relationship],
    readings: Iterable[ReferenceReading],
    source_id: str,
) -> KnowledgeSnapshot:
    """The snapshot with each column read to refer to a table joined to it, where the rows bear
    it out: a join that says it was read, and no longer a pair to confirm."""
    have = {(j.child_table, child) for j in snapshot.joins for child, _ in j.pairs}
    read = [(r.table, r.column, r.parent) for r in readings if (r.table, r.column) not in have]
    return joined_where_borne_out(snapshot, relationships, read, source_id, by_reading=True)


def borne_out(rel: Relationship) -> bool:
    """Whether the rows bear out a reference said of a column, as the link stage measured them:
    DESCRIBED_FOUND of those naming a key find it, one row a key."""
    m = rel.measurement
    return (
        m is not None
        and m.named_containment >= DESCRIBED_FOUND
        and m.max_parent_rows_per_child_key <= 1
        and (m.max_rows_per_parent_key or 0) <= 1
    )


def joined_where_borne_out(
    snapshot: KnowledgeSnapshot,
    relationships: Iterable[Relationship],
    refers: Iterable[tuple[str, str, str]],
    source_id: str,
    *,
    by_reading: bool = False,
) -> KnowledgeSnapshot:
    """The snapshot with each column said to refer to a table (`refers`: its table, itself, that
    table) joined to its one key, once a column, where the rows bear it out as the link stage
    measured them (`relationships`, of the source `source_id`), and no longer a pair to confirm.
    `by_reading`: a model said so (JoinKnowledge.by_reading)."""
    keys = {t.id: k.name for t in snapshot.tables if (k := one_key(t)) is not None}
    measured = {
        (r.child_table, r.parent_table, r.pairs[0].child, r.pairs[0].parent): r
        for r in relationships
        if len(r.pairs) == 1 and not r.parent_conditions
    }
    joins, joined = [*snapshot.joins], dict[tuple[str, str], tuple[str, str, str, str]]()
    for table, column, parent in refers:
        pair = (table, parent, column, keys.get(parent, ""))
        rel = measured.get(pair)
        if rel is None or not borne_out(rel) or (table, column) in joined:
            continue
        join = measured_join(rel, snapshot.project_id, source_id)
        joins.append(join.model_copy(update={"by_reading": True}) if by_reading else join)
        joined[table, column] = pair
    pairs = [
        p
        for p in snapshot.unconfirmed_pairs
        if (p.table, p.other_table, p.column, p.other_column) not in joined.values()
    ]
    return snapshot.model_copy(update={"joins": joins, "unconfirmed_pairs": pairs})
