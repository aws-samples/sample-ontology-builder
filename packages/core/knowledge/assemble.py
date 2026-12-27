"""Assemble a snapshot from one analysis run: catalog, profiles, joins, interpretations."""

import re
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime

from core.analysis.geo import geo_columns
from core.analysis.interpret import (
    ColumnMeaning,
    ColumnRole,
    InterpretationResult,
    TableInterpretation,
)
from core.analysis.json_text import JsonField
from core.analysis.json_values import measured
from core.analysis.link_axes import Axis
from core.analysis.link_columns import DATE_SHARE, dated_share, no_value
from core.analysis.link_relationships import BESIDE_KEY, Relationship, confirmed, near_unique
from core.analysis.profile import (
    ColumnProfile,
    FieldProfile,
    TableProfile,
    ValueFill,
    empty_share,
    names_nothing,
    no_value_marker,
    out_of_shape,
)
from core.analysis.time_character import time_character
from core.knowledge.code_sets import code_sets
from core.knowledge.labels import a_name, distinct_table_labels
from core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    SharedAxis,
    TableKnowledge,
    UnconfirmedPair,
)
from core.query.join_contract import measured_coverage
from core.source_context.project import comment_value_labels
from core.sources.catalog import Catalog
from core.sources.comment_codes import profiled
from core.sources.value_definitions import defined_code, definitions
from core.sources.value_semantics import Meaning

MAX_DOMAIN_VALUES = 500
_HANGUL = re.compile(r"[가-힣]")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_")


MAX_LISTED_VALUES = 40
MAX_LISTED_LENGTH = 40


def _json_fields(profile: TableProfile | None, column: str) -> list[JsonField]:
    """The fields of the JSON column, each known by its profile (measured_fields)."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    if profile is None or found is None:
        return []
    fields, rows = profile.json_field_profiles, profile.sample_rows
    return measured_fields(column, found.json_fields, fields, rows)


def _beyond_keys_read(profile: TableProfile | None, column: str) -> bool:
    """Whether the JSON column's objects were read for fields beyond keys (its profile's)."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    return found is not None and bool(found.json_fields) and found.json_beyond_keys_read


def measured_fields(
    column: str, fields: Sequence[JsonField], profiles: Sequence[FieldProfile], rows: int
) -> list[JsonField]:
    """`fields` of the JSON column, each known by its profile among `profiles` (json_
    values.measured): its values listed as a column's are (_listed), and the share of the
    `rows` they were sampled over that hold none. A field with no profile there is as it was."""
    profiled = {tuple(f.path): f for f in profiles if f.name == column}
    known = []
    for field in fields:
        measured_by = profiled.get(tuple(field.path))
        listed = _listed(measured_by) if measured_by is not None else None
        known.append(measured(field, measured_by, listed, rows))
    return known


def _listed(found: ColumnProfile) -> list[str] | None:
    """Every value the profile knows of a column (or a JSON field), when it knows every
    one and they are few and short (codes); None otherwise."""
    if not found.values_complete:
        return None
    if found.distinct + len(found.rare) > MAX_LISTED_VALUES:
        return None
    # The sample's, most first, then the values only the whole partition showed (rare).
    values = [v.value for v in sorted(found.values, key=lambda v: -v.count)]
    values += [v.value for v in found.rare]
    if any(len(v) > MAX_LISTED_LENGTH for v in values):
        return None  # free text, not a set of codes
    # Observations are not a confirmed rule. In particular a punctuation code must
    # remain available even while its proposed meaning is being reviewed.
    return list(dict.fromkeys(values))


def _empty_share(profile: TableProfile | None, column: str) -> float | None:
    """The share of the sampled rows with no value of the column (profile.empty_share); None
    of one the profile did not read."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    return empty_share(found, profile.sample_rows) if profile and found is not None else None


def _value_fills(profile: TableProfile | None, column: str) -> dict[str, ValueFill]:
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    return found.value_fills if found is not None else {}


def _observed_values(profile: TableProfile | None, column: str) -> list[str]:
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    return (_listed(found) if found is not None else None) or []


# Of a time column's sampled rows that hold a day, how many may hold one no query reads.
UNREAD_DAYS = 0.01
_CLOCK_TYPE = re.compile(r"^(?:date|timestamp)\b", re.I)
_LOOSE_DAY = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_COMPACT_DAY = re.compile(r"^(\d{4})(\d{2})(\d{2})$")


def _reads_as_day(text: str) -> bool:
    """Whether the queries read the text as a day (sqltree.text_day): its first ten letters
    as 2024-07-01, written without its zeros (2024-7-1) too, or its first eight as
    20240701, whatever time is written after either (2024070109, 20240701T093000)."""
    found = _LOOSE_DAY.match(text[:10].rstrip()) or _COMPACT_DAY.match(text[:8])
    try:
        return found is not None and bool(date(*(int(n) for n in found.groups())))
    except ValueError:
        return False


def _stands_for_no_day(text: str) -> bool:
    """A value no form of a day reads, by its digits: none (TBD), zeros alone (0000-00-00),
    or one digit all along a date's length (99999999: an end still open)."""
    digits = [ch for ch in text if ch.isdigit()]
    return set(digits) <= {"0"} or (len(set(digits)) == 1 and len(digits) >= 8)


def _role(known: ColumnMeaning | None, type: str, profile: TableProfile | None) -> ColumnRole:
    """The role the model gave a column; a time only when its days can be read. A text date
    is read as 2026-07-01 or 20260701 (sqltree.text_day), and one written another way
    (31/12/2024, 2024.07.01, a month, an epoch) reads as no day at all: a period over it
    leaves its rows out without a word. Such a column is grouped and filtered as it is
    written, a dimension, and a question of its days goes to a path that reads the text
    itself. A column with no sampled day keeps what the model said."""
    if known is None:
        return "other"
    found = (
        next((c for c in profile.columns if c.name == known.column), None)
        if profile and known.role == "time" and not _CLOCK_TYPE.match(type.strip())
        else None
    )
    if found is None:
        return known.role
    marker = _measured(found)
    days = [
        v for v in found.values if not _stands_for_no_day(v.value) and not no_value(v.value, marker)
    ]
    unread = sum(v.count for v in days if not _reads_as_day(v.value.rstrip()))
    return "dimension" if unread > UNREAD_DAYS * sum(v.count for v in days) else known.role


def _scope_proposal(known: ColumnMeaning | None) -> dict[str, object]:
    """Whom the model said the exclusion it proposed is about, as a proposal (never
    applied here): only beside an exclusion."""
    if known is None or known.excludes_rows_when is None or known.exclusion_scope is None:
        return {}
    return {
        "proposed_exclusion_scope": known.exclusion_scope,
        "proposed_exclusion_scope_reason": known.exclusion_scope_reason,
    }


def _source_meanings(known: ColumnMeaning | None, description: str) -> dict[str, Meaning]:
    """What each value the source description assigns means, as the model read it: only
    of values the description does assign (interpret.check says the others)."""
    if known is None:
        return {}
    return {s.value: s.meaning for s in known.source_values if definitions(description, s.value)}


def _no_value_proposal(
    profile: TableProfile | None,
    column: str,
    source_description: str = "",
    meanings: dict[str, Meaning] | None = None,
) -> dict[str, object]:
    """The placeholder the column's sample holds for "no value", as a proposal a person
    confirms (never applied here), with the share of sampled values it takes."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    marker = no_value_marker(found) if found else None
    if found is None or not found.non_null:
        return {}
    unusual = {value.value for value in out_of_shape(found)}
    seen = {value.value: value for value in [*found.values, *found.frequent]}
    observation: dict[str, object] = {
        "value_observations": [
            {
                "value": value.value,
                "count": value.count,
                "share": round(value.count / found.non_null, 4)
                if value.count <= found.non_null
                else None,
                "sampled": True,
            }
            for value in seen.values()
            if names_nothing(value.value) or value.value in unusual
        ]
    }
    if marker is None or defined_code(source_description, marker.value, meanings):
        return observation
    return observation | {
        "proposed_no_value_marker": marker.value,
        "proposed_no_value_share": round(marker.count / found.non_null, 4),
    }


def _measured(column: ColumnProfile) -> frozenset[str]:
    """The column's "no value" marker as its profile measures it."""
    marker = no_value_marker(column)
    return frozenset({marker.value}) if marker else frozenset()


def _table_label(meaning: TableInterpretation | None, name: str) -> str:
    """The table's short name: the model's when it is one (labels.a_name), else the name
    before a description's dash ("매출 거래 — ..."), else the table's own name, never a
    description's sentence."""
    if meaning is None:
        return ""
    if a_name(meaning.label):
        return meaning.label
    head, dash, _ = meaning.description.partition(" — ")
    return head if dash and a_name(head) else name


def _described(label: str, description: str) -> str:
    """The description, or a label that is no name written where the description was
    left empty (a model that put the one in the other's place)."""
    return description or ("" if a_name(label) else label)


def label_notes(interpretations: dict[str, InterpretationResult]) -> list[str]:
    """Each label the model gave that is no name (labels.a_name), coded, by where: the
    analysis wrote its description, or its derived name, in its place (assemble)."""
    notes = []
    for table_id, result in sorted(interpretations.items()):
        meaning = result.interpretation
        if meaning is None:
            continue
        named = [("table", table_id, meaning.label)]
        named += [("column", f"{table_id}.{c.column}", c.label) for c in meaning.columns]
        named += [("metric", f"{table_id}.{_slug(m.name)}", m.label) for m in meaning.metrics]
        named += [("concept", _slug(c.name) or "entity", c.label) for c in meaning.concepts]
        notes += [
            f"[label.not_a_name] {kind} {where}"
            for kind, where, label in named
            if label.strip() and not a_name(label)
        ]
    return notes


# A display name is what a person reads, never a machine's token: a column that is the
# system's own (a leading underscore), a key other tables join on, values that are mostly
# opaque tokens (a uuid, a hash, a hex digest), or mostly short upper-case codes (a buyer
# code "BX7", a country code "KR") names nothing a person would read. With none left, no
# name is published: an id shown as a name is worse than the id shown as the id.
_UUID = re.compile(r"^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$", re.I)
_HEX = re.compile(r"^(?:0x)?[0-9a-f]{12,}$", re.I)
# A long token of letters and digits without a space (a base64 or base32 digest).
_TOKEN = re.compile(r"^[A-Za-z0-9+/=_\-]{20,}$")
_SHORT_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_\-.]{0,7}$")
OPAQUE_SHARE = 0.5
CODE_SHARE = 0.8
NAME_VARIED = 0.8


def _opaque(value: str) -> bool:
    if _UUID.match(value):
        return True
    if _HEX.match(value) and any(ch.isdigit() for ch in value):
        return True
    return (
        bool(_TOKEN.match(value))
        and any(ch.isdigit() for ch in value)
        and any(ch.isalpha() for ch in value)
    )


def _short_code(value: str) -> bool:
    return bool(_SHORT_CODE.match(value)) and any(ch.isalpha() for ch in value)


def names_nothing_read(name: str, values: list[str]) -> bool:
    """Whether a column cannot be a display name (above): the system's own, or values
    mostly opaque tokens or short upper-case codes."""
    if name.startswith("_"):
        return True
    if sum(_opaque(v) for v in values) >= OPAQUE_SHARE * len(values):
        return True
    return sum(_short_code(v) for v in values) >= CODE_SHARE * len(values)


# What a column is, as interpreted, that is no one's name: an identifier (a transaction
# id), a time (an update time), a measure. A name is a text label (else a device id is
# "named" by its update time, an ISO time with a zone the date pattern does not read, and
# a license by its transaction id).
NOT_NAME_ROLES = frozenset({"identifier", "time", "measure"})
# Types whose values are no text, however varied: times and numbers.
_NOT_TEXT_TYPE = re.compile(
    r"^(?:timestamp|date|time|interval|tinyint|smallint|int|integer|bigint|"
    r"double|float|real|decimal|numeric|boolean)\b",
    re.I,
)


def not_names(columns: list[ColumnMeaning] | list[ColumnKnowledge]) -> frozenset[str]:
    """The columns whose interpreted role says they are no name (NOT_NAME_ROLES)."""
    return frozenset(
        c.column if isinstance(c, ColumnMeaning) else c.name
        for c in columns
        if c.role in NOT_NAME_ROLES
    )


def label_column(
    dictionary: TableProfile,
    code_column: str,
    condition_columns: set[str],
    keys: frozenset[str] = frozenset(),
    unnamed: frozenset[str] = frozenset(),
) -> str | None:
    """The column naming each code: text, as varied as the codes, preferably the shortest
    of those (a name, not a note on each), then Korean; never a join key (`keys`: the columns other
    tables join on), a column of a type holding no text (a time, a number), one
    interpreted as no name (`unnamed`: not_names), the system's own column, nor opaque
    tokens or short codes (names_nothing_read)."""
    found: list[tuple[ColumnProfile, float, float]] = []
    for column in dictionary.columns:
        if column.name in condition_columns or column.name == code_column:
            continue
        if column.name in keys:
            continue  # a key joined on is what is named, not its name
        if column.name in unnamed or _NOT_TEXT_TYPE.match(column.type.strip()):
            continue  # an id, a time or a measure is not what a value is called
        # Measured once a column: each value asking again was quadratic in the values (a
        # source's 231 tables took 15 minutes of each publish round, before any read).
        marker = _measured(column)
        values = [v.value for v in column.values if not no_value(v.value, marker)]
        if not values or all(v.lstrip("-").replace(".", "").isdigit() for v in values):
            continue
        if dated_share(column) >= DATE_SHARE:
            continue  # a time is when, not what a code is called
        if names_nothing_read(column.name, values):
            continue
        korean = sum(bool(_HANGUL.search(v)) for v in values) / len(values)
        length = sum(len(v.strip()) for v in values) / len(values)
        found.append((column, korean, length))
    if not found:
        return None
    # The most varied, the shortest text first among those about as varied (a name beside
    # a note or a description of each: what a row is called is said in fewer letters than
    # what is said of it): a name that groups the codes (fewer values) is no name of each.
    most = max(column.distinct for column, _, _ in found)

    def rank(item: tuple[ColumnProfile, float, float]) -> tuple[bool, float, int, float]:
        column, korean, length = item
        varied = column.distinct >= NAME_VARIED * most
        return (varied, -length if varied else 0.0, column.distinct, korean)

    return max(found, key=rank)[0].name


def name_column(
    profile: TableProfile,
    key: str,
    condition_columns: set[str],
    said: frozenset[str],
    keys: frozenset[str] = frozenset(),
    unnamed: frozenset[str] = frozenset(),
) -> str | None:
    """The column naming each value of a key: of the columns the analysis said name the
    entity the key points at (`said`: ColumnMeaning.name_of), what label_column picks
    among those about as varied as the key (a name per key: not a grouping of them, nor
    free text more varied than they are). A key that is part of a composite one (a
    server within a game) is named as varied as the whole key can be."""
    distinct = {c.name: c.distinct for c in profile.columns}
    keys_seen = distinct.get(key, 0)
    if not keys_seen:
        return None
    whole = keys_seen
    for other in condition_columns:
        whole *= max(distinct.get(other, 1), 1)
    fitting = [
        c
        for c in profile.columns
        if c.name == key or (c.name in said and 0.8 * keys_seen <= c.distinct <= 1.05 * whole)
    ]
    return label_column(
        profile.model_copy(update={"columns": fitting}), key, condition_columns, keys, unnamed
    )


def join_keys(relationships: list[Relationship]) -> dict[str, frozenset[str]]:
    """Each table's columns a join is on, on either side: keys, never names."""
    found: dict[str, set[str]] = defaultdict(set)
    for rel in relationships:
        if rel.status != "join":
            continue
        found[rel.child_table].update(p.child for p in rel.pairs)
        found[rel.parent_table].update(p.parent for p in rel.pairs)
    return {table: frozenset(columns) for table, columns in found.items()}


def repeated_names(
    profile: TableProfile | None, meaning: TableInterpretation | None, joined: frozenset[str]
) -> dict[str, str]:
    """Keep a measured name_of proposal separately from the names available to a query."""
    if (
        not profile
        or profile.status != "profiled"
        or not meaning
        or len(meaning.grain_columns) != 1
    ):
        return {}
    key = meaning.grain_columns[0]
    candidates = [c for c in meaning.columns if c.name_of == key]
    if len(candidates) != 1:
        return {}
    name = candidates[0]
    if name.role not in {"attribute", "dimension"} or name.column in joined or name.column == key:
        return {}
    columns = {c.name: c for c in profile.columns}
    identity, label = columns.get(key), columns.get(name.column)
    if (
        not identity
        or not label
        or identity.distinct != profile.sample_rows
        or label.non_null != profile.sample_rows
        or not 1 < label.distinct < identity.distinct * 0.8
        or not label.type.lower().startswith(("string", "varchar", "char", "text"))
        or any(not v.value.strip() for v in [*label.values, *label.frequent])
    ):
        return {}
    readable = label_column(profile.model_copy(update={"columns": [label]}), key, set())
    return {key: name.column} if readable == name.column else {}


# Column roles a key is read in: an identifier, a code.
_KEY_ROLES = frozenset({"identifier", "code"})


def beside_keys(
    relationships: list[Relationship], interpretations: dict[str, InterpretationResult]
) -> list[Relationship]:
    """A single-pair join whose two columns the analysis read as no key (BESIDE_KEY: an
    attribute, a dimension, a time), between a child and a parent a join onto the
    parent's identifier already ties, left unconfirmed: the copies of an address or a
    name meet by coincidence beside the reference (an invoice's billing postal code
    joined the customer's postal code beside its customer_id). Never one the source
    declares (a foreign-key comment, a declared key: Relationship.declared): a reference
    someone wrote, an approver's email to an account's contact email, is a reference."""
    roles = {
        (table, c.column): c.role
        for table, result in interpretations.items()
        if result.interpretation
        for c in result.interpretation.columns
    }

    def plain(rel: Relationship) -> bool:
        return rel.status == "join" and len(rel.pairs) == 1 and not rel.parent_conditions

    keyed = {
        (r.child_table, r.parent_table)
        for r in relationships
        if plain(r) and roles.get((r.parent_table, r.pairs[0].parent)) == "identifier"
    }
    kept = []
    for rel in relationships:
        child = roles.get((rel.child_table, rel.pairs[0].child)) if rel.pairs else None
        parent = roles.get((rel.parent_table, rel.pairs[0].parent)) if rel.pairs else None
        if (
            plain(rel)
            and not rel.declared
            and (rel.child_table, rel.parent_table) in keyed
            and child is not None
            and parent is not None
            and child not in _KEY_ROLES
            and parent not in _KEY_ROLES
        ):
            rel = rel.model_copy(update={"status": "shared_domain", "why": BESIDE_KEY})
        kept.append(rel)
    return kept


def join_id(rel: Relationship) -> str:
    """A join's id: its tables and child columns, the same for the same join each analysis."""
    return f"{rel.child_table}->{rel.parent_table}:" + "+".join(p.child for p in rel.pairs)


def measured_join(rel: Relationship, project_id: str, source_id: str) -> JoinKnowledge:
    """A join with what its relationship measured of it."""
    m = rel.measurement
    return JoinKnowledge(
        id=join_id(rel),
        child_table=rel.child_table,
        parent_table=rel.parent_table,
        pairs=[(p.child, p.parent) for p in rel.pairs],
        parent_conditions=[(c.column, c.value) for c in rel.parent_conditions],
        cardinality="1:1" if rel.cardinality == "1:1" else "N:1",
        inner_safe=bool(rel.inner_safe),
        verification=rel.verification.model_copy(
            update={"project_id": project_id, "source_id": source_id}
        )
        if rel.verification
        else None,
        coverage=measured_coverage(m.child_matched_rows, m.child_rows) if m else None,
        parent_unique=(
            m.max_rows_per_parent_key <= 1 if m and m.max_rows_per_parent_key is not None else None
        ),
        parent_repeats=(m.parent_duplicate_keys or 0) if m and near_unique(m) else 0,
        aligned_on=(rel.aligned_on.child, rel.aligned_on.parent) if rel.aligned_on else None,
        aligned_coverage=rel.aligned_coverage,
    )


def assemble(
    *,
    project_id: str,
    version: int,
    source_id: str,
    run_id: str,
    catalog: Catalog,
    profiles: dict[str, TableProfile],
    relationships: list[Relationship],
    interpretations: dict[str, InterpretationResult],
    dictionary_rows: dict[str, list[list[str | None]]] | None = None,
    shared_axes: list[Axis] | None = None,
) -> KnowledgeSnapshot:
    dictionary_rows = dictionary_rows or {}
    tables: list[TableKnowledge] = []
    concepts: dict[str, Concept] = {}
    metrics: list[MetricKnowledge] = []

    code_domains: dict[str, CodeDomain] = {}
    code_of: dict[tuple[str, str], str] = {}  # (table, column) -> domain id
    joins: list[JoinKnowledge] = []
    relationships = beside_keys(relationships, interpretations)
    keys_of = join_keys(relationships)
    for rel in relationships:
        if rel.status != "join":
            continue
        conditions = [(c.column, c.value) for c in rel.parent_conditions]
        joins.append(measured_join(rel, project_id, source_id))
        if conditions and len(rel.pairs) == 1:
            dictionary = profiles.get(rel.parent_table)
            code_column = rel.pairs[0].parent
            domain_id = rel.parent_table + ":" + ",".join(f"{c}={v}" for c, v in conditions)
            if domain_id not in code_domains and dictionary is not None:
                parent = interpretations.get(rel.parent_table)
                label = label_column(
                    dictionary,
                    code_column,
                    {c for c, _ in conditions},
                    keys_of.get(rel.parent_table, frozenset()),
                    not_names(parent.interpretation.columns)
                    if parent and parent.interpretation
                    else frozenset(),
                )
                values = _domain_values(
                    dictionary,
                    dictionary_rows.get(rel.parent_table, []),
                    code_column,
                    label,
                    conditions,
                )
                # A domain naming none of its codes, nor listing them, says nothing, and
                # a column given one is read through it, not through its join (else
                # purchase orders' vendor names come out blank).
                if label or values:
                    code_domains[domain_id] = CodeDomain(
                        id=domain_id,
                        table=rel.parent_table,
                        code_column=code_column,
                        label_column=label,
                        conditions=conditions,
                        values=values,
                    )
            if domain_id in code_domains:
                code_of[(rel.child_table, rel.pairs[0].child)] = domain_id

    # The keys the other tables join to, each with the columns that join beside it (a
    # server code's game id): their names are measured on the table's own profile.
    # A composite key is named once, beside its most varied part (a server within a game):
    # its other parts are what that part is within.
    keyed: dict[str, dict[str, set[str]]] = defaultdict(dict)
    for rel in relationships:
        if rel.status != "join":
            continue
        parent = profiles.get(rel.parent_table)
        distinct = {c.name: c.distinct for c in parent.columns} if parent else {}
        part = max((p.parent for p in rel.pairs), key=lambda c: (distinct.get(c, 0), c))
        beside = {p.parent for p in rel.pairs} | {c.column for c in rel.parent_conditions}
        keyed[rel.parent_table][part] = beside - {part}
    shared_domains = [
        SharedAxis(
            id=f"{rel.child_table}.{rel.pairs[0].child}~{rel.parent_table}.{rel.pairs[0].parent}",
            table=rel.child_table,
            column=rel.pairs[0].child,
            other_table=rel.parent_table,
            other_column=rel.pairs[0].parent,
            shared=max(e.shared for e in rel.evidence),
            overlap=max(e.containment for e in rel.evidence),
        )
        for rel in relationships
        if rel.status == "shared_domain" and len(rel.pairs) == 1 and rel.evidence and confirmed(rel)
    ]
    unconfirmed_pairs = [
        UnconfirmedPair(
            id=f"{rel.child_table}.{rel.pairs[0].child}~{rel.parent_table}.{rel.pairs[0].parent}",
            table=rel.child_table,
            column=rel.pairs[0].child,
            other_table=rel.parent_table,
            other_column=rel.pairs[0].parent,
            shared=max((e.shared for e in rel.evidence), default=0),
            overlap=max((e.containment for e in rel.evidence), default=0.0),
            reason=rel.why,
        )
        for rel in relationships
        if len(rel.pairs) == 1 and not confirmed(rel)
    ]

    for source_table in catalog.tables:
        table_id = f"{source_table.database}.{source_table.name}"
        profile = profiles.get(table_id)
        result = interpretations.get(table_id)
        meaning = result.interpretation if result and result.interpretation else None
        by_column = {c.column: c for c in meaning.columns} if meaning else {}
        pin = profile.partition if profile else None
        columns = []
        for column in [*source_table.columns, *source_table.partition_keys]:
            known = by_column.get(column.name)
            said = _source_meanings(known, column.description)
            columns.append(
                ColumnKnowledge(
                    name=column.name,
                    type=column.type,
                    label=known.label if known and a_name(known.label) else "",
                    description=_described(known.label, known.description) if known else "",
                    source_description=column.description,
                    # A dated partition's form is its newest value's (sql.date_form).
                    role=known.role
                    if known and column in source_table.partition_keys
                    else _role(known, column.type, profile),
                    synonyms=known.synonyms if known else [],
                    unit=known.unit if known else None,
                    time_sense=known.time_sense if known else None,
                    outcomes=known.outcomes if known else [],
                    empty_means=known.empty_means if known else None,
                    **_no_value_proposal(profile, column.name, column.description, said),
                    source_value_meanings=said,
                    proposed_exclusion=known.excludes_rows_when if known else None,
                    **_scope_proposal(known),
                    partition_key=column in source_table.partition_keys,
                    code_domain=code_of.get((table_id, column.name)),
                    values=_observed_values(profile, column.name),
                    empty_share=_empty_share(profile, column.name),
                    value_fills=_value_fills(profile, column.name),
                    # The code list its catalog comment carries; a source context's code
                    # table, applied after, wins code by code (apply_context).
                    value_labels=comment_value_labels(
                        column.description, *profiled(profile, column.name)
                    ),
                    json_fields=_json_fields(profile, column.name),
                    json_beyond_keys_read=_beyond_keys_read(profile, column.name),
                )
            )
        tables.append(
            TableKnowledge(
                id=table_id,
                source_id=source_id,
                database=source_table.database,
                name=source_table.name,
                label=_table_label(meaning, source_table.name),
                description=_described(meaning.label, meaning.description)
                if meaning
                else source_table.description,
                role=meaning.role if meaning else "other",
                grain=meaning.grain if meaning else "",
                grain_columns=meaning.grain_columns if meaning else [],
                time_character=time_character(
                    meaning, source_table, profile, pin.temporal_keys if pin else []
                ),
                temporal_partition_keys=pin.temporal_keys if pin else [],
                latest_partition=pin.values if pin else {},
                earliest_partition={k: pin.first[k] for k in pin.values if k in pin.first}
                if pin
                else {},
                rows=profile.partition_rows if profile else None,
                partition_bytes=profile.partition_bytes if profile else None,
                storage_format=profile.storage_format if profile else None,
                column_bytes=profile.column_bytes if profile else {},
                file_layout=profile.file_layout if profile else None,
                files_digest=profile.files_digest if profile else "",
                columns=columns,
                geo=geo_columns(
                    columns, profile, {c.column: c.coordinate for c in by_column.values()}
                ),
                names=_names(
                    profile,
                    keyed.get(table_id, {}),
                    columns,
                    meaning,
                    keys_of.get(table_id, frozenset()),
                ),
                repeated_names=repeated_names(profile, meaning, keys_of.get(table_id, frozenset())),
            )
        )
        if not meaning:
            continue
        for concept in meaning.concepts:
            name = _slug(concept.name) or "entity"
            label = concept.label if a_name(concept.label) else name
            merged = concepts.setdefault(name, Concept(name=name, label=label))
            merged.synonyms = sorted(set(merged.synonyms) | set(concept.synonyms))
            merged.identifiers = sorted(
                set(merged.identifiers) | {f"{table_id}.{c}" for c in concept.identifier_columns}
            )
        problems_by_metric: dict[str, list[str]] = defaultdict(list)
        for issue in result.issues:
            if issue.where.startswith("metric "):
                problems_by_metric[issue.where.removeprefix("metric ")].append(issue.problem)
        for metric in meaning.metrics:
            problems = problems_by_metric.get(metric.name, [])
            metrics.append(
                MetricKnowledge(
                    id=f"{table_id}.{_slug(metric.name)}",
                    name=_slug(metric.name),
                    label=metric.label if a_name(metric.label) else _slug(metric.name),
                    description=_described(metric.label, metric.description),
                    synonyms=metric.synonyms,
                    table=table_id,
                    aggregation=metric.aggregation,
                    target_column=metric.target_column,
                    filters=metric.filters,
                    time_column=metric.time_column,
                    divide_by=f"{table_id}.{_slug(metric.divide_by)}" if metric.divide_by else None,
                    denominator_scope=metric.denominator_scope,
                    unknowns=metric.unknowns,
                    status="invalid" if problems else "valid",
                    problems=problems,
                )
            )

    # A relationship whose measuring the engine turned away is no verdict: its child table
    # says so, and the previous version's join holds (verify.carry_unverified).
    turned_away: dict[str, dict[str, str]] = {}
    for rel in relationships:
        if rel.status == "failed" and rel.turned_away:
            turned_away.setdefault(rel.child_table, {})[f"join:{join_id(rel)}"] = rel.error
    tables = [
        t.model_copy(update={"unverified": {**t.unverified, **turned_away[t.id]}})
        if t.id in turned_away
        else t
        for t in tables
    ]
    # Tables the model named alike, each labelled by what its structure has that the
    # others' do not (labels.py); any nothing tells apart are said by the run.
    relabelled, _ = distinct_table_labels(tables)
    tables = [
        t.model_copy(update={"label": relabelled[t.id]}) if t.id in relabelled else t
        for t in tables
    ]
    return KnowledgeSnapshot(
        project_id=project_id,
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[run_id],
        tables=tables,
        joins=joins,
        shared_domains=shared_domains,
        unconfirmed_pairs=unconfirmed_pairs,
        shared_axes=[
            SharedAxis(
                id=f"{a.table}.{a.column}~{a.other_table}.{a.other_column}",
                **a.model_dump(),
            )
            for a in shared_axes or []
        ],
        code_domains=list(code_domains.values()),
        # The sets of codes the dictionaries list, on the columns holding their codes.
        code_sets=code_sets(
            list(code_domains.values()),
            profiles,
            dictionary_rows,
            catalog.captured_at.date(),
            code_of,
        ),
        concepts=sorted(concepts.values(), key=lambda c: c.name),
        # Made one per definition, namesakes told apart, once the rows are counted
        # (namesakes.one_per_definition, at publish).
        metrics=metrics,
    )


def _names(
    profile: TableProfile | None,
    keyed: dict[str, set[str]],
    columns: list[ColumnKnowledge],
    meaning: TableInterpretation | None,
    joined_on: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Each key's name column: the keys other tables join to, and the table's own key
    when it is one column, each named by a column the analysis said names the entity
    that key points at (ColumnMeaning.name_of): the name of another thing the row
    refers to (a customer's employer) is no name of the customer, though there is one a
    row, as varied as the keys. A table the analysis did not read names none of its keys."""
    if profile is None or meaning is None:
        return {}
    keys = dict(keyed)
    if len(meaning.grain_columns) == 1:
        keys.setdefault(meaning.grain_columns[0], set())
    # As the model read them: a time whose days no query reads (_role) is no name either.
    unnamed = not_names(columns) | not_names(meaning.columns)
    found = {
        key: name_column(
            profile,
            key,
            beside,
            frozenset(c.column for c in meaning.columns if c.name_of == key),
            joined_on,
            unnamed,
        )
        for key, beside in keys.items()
    }
    return {key: name for key, name in found.items() if name and name != key}


def _domain_values(
    dictionary: TableProfile,
    rows: list[list[str | None]],
    code_column: str,
    label: str | None,
    conditions: list[tuple[str, str]],
) -> dict[str, str]:
    if not rows or label is None:
        return {}
    names = [c.name for c in dictionary.columns]
    index = {n: i for i, n in enumerate(names)}
    if code_column not in index or label not in index:
        return {}
    values: dict[str, str] = {}
    for row in rows:
        if all(row[index[c]] == v for c, v in conditions if c in index):
            code, name = row[index[code_column]], row[index[label]]
            if code is not None and name is not None:
                values[code] = name
        if len(values) >= MAX_DOMAIN_VALUES:
            break
    return values
