"""Find a document's entities among the database's instances, by exact words.

A concept whose rows live in a table (its identity table) is looked up there: one
query per concept, its key and its text columns compared, case aside, with the
names the document uses ("한국", "KR" from "한국(KR)"). A row found is measured
evidence of which instance is meant; nothing is fuzzy.
"""

import re
from dataclasses import dataclass

from sqlglot import exp

from core.analysis.athena import QueryResult
from core.documents.model import DocumentEntity
from core.knowledge.concepts import natural_key
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import newest_partition
from core.sqltree import all_of, any_of, fragment, render, string
from core.sqltree import column as col
from core.sqltree import table as table_ref

MAX_WORDS = 300
MAX_TEXT_COLUMNS = 8
MAX_ROWS = 1000
_TEXT = re.compile(r"^(string|varchar|char)")
_ROLES = {"identifier", "code", "dimension", "attribute"}


@dataclass
class Lookup:
    concept: str
    table: TableKnowledge
    key: str
    columns: list[str]
    sql: str
    identity_scope: str = ""


def words(entity: DocumentEntity) -> set[str]:
    """The names a document uses for it, and the codes it puts in brackets."""
    found = set()
    for name in [entity.name, *entity.aliases]:
        found.add(name)
        found.update(re.findall(r"[(\[]([^)\]]{1,40})[)\]]", name))
        found.add(re.sub(r"\s*[(\[][^)\]]*[)\]]\s*", " ", name))
    return {w.strip().lower() for w in found if w.strip() and len(w.strip()) <= 100}


def lookups(snapshot: KnowledgeSnapshot, entities: list[DocumentEntity]) -> list[Lookup]:
    tables = {t.id: t for t in snapshot.tables}
    by_concept: dict[str, set[str]] = {}
    for entity in entities:
        by_concept.setdefault(entity.concept, set()).update(words(entity))
    found = []
    for concept in snapshot.concepts:
        asked = sorted(by_concept.get(concept.name, set()))[:MAX_WORDS]
        bindings = [b for b in concept.bindings if b.identity and b.aligned and len(b.columns) == 1]
        if snapshot.identifier_format == "legacy":
            bindings = bindings[:1] if concept.key_size == 1 else []
        for own in bindings:
            if not asked or own.table not in tables:
                continue
            table = tables[own.table]
            [key] = own.columns
            if natural_key(table) and natural_key(table) != [key]:
                continue
            text = [
                c.name
                for c in table.columns
                if c.name != key
                and not c.partition_key
                and c.role in _ROLES
                and _TEXT.match(c.type.lower())
            ][:MAX_TEXT_COLUMNS]
            columns = [key, *text]
            listed = [string(w) for w in asked]
            said = any_of(
                [
                    fragment("lower(trim(CAST(:c AS VARCHAR)))", c=col(None, c)).isin(*listed)
                    for c in columns
                ]
            )
            query = (
                exp.select(*(col(None, c) for c in columns))
                .distinct()
                .from_(table_ref(table.database, table.name))
                .where(all_of([said, *newest_partition(table)]))
                .limit(MAX_ROWS)
            )
            sql = render(query)
            found.append(Lookup(concept.name, table, key, columns, sql, own.identity_scope))
    return found


def matches(lookup: Lookup, result: QueryResult) -> dict[str, dict[str, str]]:
    """normalized word -> {key value: why}, from the rows the lookup found."""
    table = lookup.table.name
    found: dict[str, dict[str, str]] = {}
    for row in result.rows:
        values = dict(zip(lookup.columns, row, strict=False))
        key = values.get(lookup.key)
        if key is None:
            continue
        for column, value in values.items():
            if value is None:
                continue
            why = f"key:{table}.{column} = {value}"
            found.setdefault(str(value).strip().lower(), {})[str(key)] = why
    return found
