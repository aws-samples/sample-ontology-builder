"""Physical glossary declarations that explicitly identify or name a table's row entity."""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.join_contract import VERSION, comparison_supported, signature

# An entire assertion about the row owner can establish its name. An incidental
# occurrence of 'name', including a name of its keeper or class, establishes none.
_QUALIFIED = re.compile(r"""(?:full name:\s*['"][^'"]{1,120}['"]\.\s*explanation:\s*)?(.+)""", re.I)
_EN_OWNER = r"[a-z][a-z -]{0,60}"
_KO_OWNER = r"[가-힣]{1,20}(?: [가-힣]{1,20}){0,2}"
_JA_OWNER = r"[一-龯々ァ-ヶーぁ-ん]{1,32}"
_TITLES = (
    re.compile(
        r"(?:a |the )?(?:descriptive |display )?(?:name or label|label or name|name|label|title) "
        rf"(?:for|of|printed on) (?:this |the |each |an? )?(?P<owner>{_EN_OWNER})",
        re.I,
    ),
    re.compile(
        rf"(?:해당|이|각) (?P<owner>{_KO_OWNER})의 "
        r"(?:표시 ?이름|표시명|이름|명칭|(?:책 )?제목)(?:이다|입니다)?"
    ),
    re.compile(
        rf"(?:この|当該|各)(?P<owner>{_JA_OWNER})の(?:表示名|名称|名前|タイトル|書名)(?:です|である)?"
    ),
)
_GRAINS = (
    re.compile(rf"one (?P<owner>{_EN_OWNER})", re.I),
    re.compile(rf"(?P<owner>{_KO_OWNER}) (?:하나|한 (?:건|개|명|편|장|권|대|곳))"),
    re.compile(rf"(?P<owner>{_JA_OWNER})[ 　]?1(?:着|件|個|名|台|冊|点|枚|箇所)"),
    re.compile(rf"1つの(?P<owner>{_JA_OWNER})"),
)
_NEGATED = re.compile(
    r"\b(?:not|never|foreign|except|unless|only if|candidate|proposed)\b"
    r"|아니|않[은는]|아닌|제외|가칭|ではな|でな[いく]|未確定|を除",
    re.I,
)


def declaration(words: str) -> tuple[str, str] | None:
    if _NEGATED.search(words) or not (clean := _QUALIFIED.fullmatch(words.strip())):
        return None
    sentence = clean[1].strip()
    # Strip complete examples before splitting sentences; "e.g." is not a sentence boundary.
    sentence = re.sub(r"\s*\((?:e\.g\.,?|for example[: ]+)\s[^()]*\)", "", sentence, flags=re.I)
    parts = [s.strip() for s in re.split(r"\.(?:\s+|$)|。", sentence) if s.strip()]
    if not parts:
        return None
    if any(not _ancillary(s) for s in parts[1:]):
        return None
    first = parts[0]
    if re.match(r"primary key\b", first, re.I):
        return "key", ""
    if re.fullmatch(
        rf"(?:해당 |이 |각 )?{_KO_OWNER}의 (?:기본 ?키|고유 식별자)(?:이다|입니다)?", first
    ) or re.fullmatch(
        rf"(?:この|当該|各){_JA_OWNER}の(?:主キー|一意の識別子)(?:です|である)?", first
    ):
        return "key", ""
    for pattern in _TITLES:
        if match := pattern.fullmatch(first):
            return "name", match["owner"].strip().casefold()
    return None


def _ancillary(sentence: str) -> bool:
    return bool(
        re.fullmatch(r"(?:data type|example): [^:]{1,120}", sentence, re.I)
        or re.fullmatch(
            r"(?:several|multiple|different) [a-z -]+ (?:may|can) share (?:this|the same) name",
            sentence,
            re.I,
        )
        or re.fullmatch(
            r"(?:서로 )?다른 [가-힣 ]+(?:이|가) 같은 (?:제목|이름|표시명)(?:을|를) 쓸 수 있다",
            sentence,
        )
        or re.fullmatch(r"同じ(?:名前|表示名|タイトル)の[一-龯々ァ-ヶーぁ-ん]+が複数ある", sentence)
    )


def row_entity(grain: str, declared: str) -> str:
    for pattern in _GRAINS:
        if match := pattern.fullmatch(grain.strip().casefold()):
            entity = match["owner"]
            if declared == entity or (pattern is _GRAINS[0] and declared.endswith(" " + entity)):
                return entity
    return ""


def _name_label(label: str, entity: str, owner: str) -> bool:
    # An independent consistency check against a wrong name_of. A localized label
    # can never establish the binding without its named owner in the source.
    meanings = {
        "표시명",
        "표시 이름",
        "책 제목",
        "제목",
        "명칭",
        "表示名",
        "名称",
        "名前",
        "タイトル",
        "書名",
    }
    for name in (entity, owner):
        meanings.update(
            f"{name} {role}"
            for role in (
                "name",
                "label",
                "display name",
                "title",
                "표시 이름",
                "이름",
                "제목",
                "명칭",
            )
        )
        meanings.update(f"{name}{role}" for role in ("명", "名", "名称", "表示名", "タイトル"))
    return label.strip().casefold() in meanings


def with_document_names(
    snapshot: KnowledgeSnapshot,
    edits: Sequence[dict[str, Any]],
    ordinary: Mapping[tuple[str, str], set[tuple[str, str]]] | None,
) -> KnowledgeSnapshot:
    if not ordinary or not any(t.repeated_names for t in snapshot.tables):
        return snapshot
    edited = {
        (snapshot.table_aliases.get(table, table), column)
        for e in edits
        if e.get("kind") == "column.update"
        and isinstance(table := e.get("table"), str)
        and isinstance(column := e.get("column"), str)
    }
    join_columns = {
        place
        for j in snapshot.joins
        for child, parent in j.pairs
        for place in ((j.child_table, child), (j.parent_table, parent))
    }
    join_columns.update(
        (j.parent_table, col) for j in snapshot.joins for col, _ in j.parent_conditions
    )
    tables = []
    for table in snapshot.tables:
        tables.append(table)
        if (
            not table.key_verified
            or table.role not in {"dictionary", "dimension"}
            or len(table.key_columns) != 1
            or table.temporal_partition_keys
            or table.key_columns in table.counted_not_unique
            or "key" in table.unverified
            or table.source_id in snapshot.source_context
        ):
            continue
        key = table.key_columns[0]
        label = table.repeated_names.get(key)
        if (
            not label
            or key in table.names
            or (table.id, label) in edited
            or (table.id, key) in edited
            or (table.id, label) in join_columns
        ):
            continue
        columns = {c.name: c for c in table.columns}
        if (
            key not in columns
            or label not in columns
            or columns[key].role != "identifier"
            or columns[label].role not in {"attribute", "dimension"}
            or columns[label].code_domain
            or columns[label].value_labels
        ):
            continue
        if any(
            c.source_description.strip().casefold() not in {"", c.name.casefold()}
            for c in (columns[key], columns[label])
        ):
            continue
        keys = ordinary.get((table.id, key), set())
        names = ordinary.get((table.id, label), set())
        if len(keys) != 1 or len(names) != 1:
            continue
        ((key_words, key_source),) = keys
        ((name_words, name_source),) = names
        role = declaration(name_words)
        if (
            declaration(key_words) != ("key", "")
            or not role
            or role[0] != "name"
            or not key_source.startswith("document:")
            or not name_source.startswith("document:")
            or key_source.partition("/segment-")[0] != name_source.partition("/segment-")[0]
        ):
            continue
        # The analyzed ownership proposal plus a literal declaration for the same
        # row grain is required independently of how the UI localizes column labels.
        entity = row_entity(table.grain, role[1])
        if not entity or not _name_label(columns[label].label, entity, role[1]):
            continue
        changed = table.model_copy(update={"names": {**table.names, key: label}})
        changed._name_declarations = {
            key: (key_words, key_source, key),
            label: (name_words, name_source, key),
        }
        tables[-1] = changed
    named = (
        snapshot.model_copy(update={"tables": tables})
        if any(a is not b for a, b in zip(snapshot.tables, tables, strict=True))
        else snapshot
    )
    return _with_declared_references(named, ordinary, edited)


_REFERENCE = re.compile(
    r"(?:FK|Foreign key) referencing (?P<table>\w+)\((?P<key>\w+)\) "
    rf"linking this (?P<child>{_EN_OWNER}) to (?:a specific|one) (?P<parent>{_EN_OWNER})\.?",
    re.I,
)


def _with_declared_references(
    snapshot: KnowledgeSnapshot,
    ordinary: Mapping[tuple[str, str], set[tuple[str, str]]],
    edited: set[tuple[str, str]],
) -> KnowledgeSnapshot:
    tables = {t.id: t for t in snapshot.tables}
    references: dict[str, dict[str, tuple[str, str, str, str]]] = {}
    for j in snapshot.joins:
        child, parent = tables.get(j.child_table), tables.get(j.parent_table)
        proof = j.verification
        if (
            not child
            or not parent
            or not parent._name_declarations
            or not proof
            or j.child_table == j.parent_table
            or len(j.pairs) != 1
            or j.parent_conditions
            or j.parent_unique is not True
            or j.parent_repeats
            or j.aligned_on
            or child.temporal_partition_keys
            or parent.temporal_partition_keys
            or child.source_id in snapshot.source_context
            or child.source_id != parent.source_id
            or child.key_columns in child.counted_not_unique
            or not child.key_verified
            or f"join:{j.id}" in child.unverified
            or "key" in child.unverified
            or proof.contract != VERSION
            or not proof.parent_complete
            or proof.child_sampled
            or proof.child_scope
            or proof.parent_scope
            or proof.parent_partition
            or proof.aligned_days
            or proof.project_id != snapshot.project_id
            or proof.source_id != child.source_id
            or proof.signature != signature(j.pairs, j.parent_conditions)
        ):
            continue
        [(col, key)] = j.pairs
        declarations = ordinary.get((child.id, col), set())
        title = parent.names.get(key)
        if (
            len(declarations) != 1
            or not title
            or title not in parent._name_declarations
            or (child.id, col) in edited
        ):
            continue
        column = next((c for c in child.columns if c.name == col), None)
        other = next((c for c in parent.columns if c.name == key), None)
        if (
            not column
            or not other
            or column.role != "identifier"
            or column.code_domain
            or column.value_labels
            or column.source_description.strip().casefold() not in {"", col.casefold()}
            or proof.child_types.get(col) != column.type
            or proof.parent_types.get(key) != other.type
            or not comparison_supported(column.type, other.type)
        ):
            continue
        [(words, origin)] = declarations
        text, name_source, _ = parent._name_declarations[title]
        role = declaration(text)
        match = _REFERENCE.fullmatch(words.strip())
        if (
            not match
            or not role
            or role[0] != "name"
            or origin.partition("/segment-")[0] != name_source.partition("/segment-")[0]
            or (match["table"].casefold(), match["key"].casefold())
            != (parent.name.casefold(), key.casefold())
            or row_entity(child.grain, match["child"].casefold()) != match["child"].casefold()
            or row_entity(parent.grain, role[1]) != match["parent"].casefold()
        ):
            continue
        references.setdefault(child.id, {})[col] = (j.id, match["parent"].casefold(), words, origin)
    if not references:
        return snapshot
    for ident, sources in references.items():
        # "The associated station" does not select between origin and destination
        # stations. Count other visible, measured routes even without a document
        # for their own FK column, so an incomplete glossary cannot resolve the role.
        source_table = tables[ident]
        eligible = {}
        for col, declaration_ in sources.items():
            join_id, owner, _, _ = declaration_
            routes = {
                edge.id
                for edge in snapshot.joins
                if edge.child_table == ident
                and not edge.parent_conditions
                and (dest := tables.get(edge.parent_table)) is not None
                and row_entity(dest.grain, owner) == owner
            }
            if routes == {join_id}:
                eligible[col] = declaration_
        copy = source_table.model_copy()
        copy._display_references = eligible
        tables[ident] = copy
    return snapshot.model_copy(update={"tables": list(tables.values())})
