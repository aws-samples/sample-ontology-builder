"""Which spec collection describes each dataset: chosen without a person on clear evidence.

A collection is chosen for a dataset automatically when
- its name is the file's name, or what follows a prefix ending with the collection's
  service or group (`aiready_jai_agent_errors` for JAI's `agent_errors`), and the
  declared fields do not contradict the data (STRONG_NAME_FIELDS); or
- its name is at either end of the file's name on a word boundary, most of its declared
  fields are in the data and they explain much of it (WEAK_NAME_*);
and no other candidate scores within MARGIN of it. Fields alone never choose: they only
propose. A file or upload that names another service rules a collection out.

Why this is safe: choosing a collection only proposes its declarations. Each one still
binds through exact path checks (bind._targets; flattened, case-insensitive ones for a
warehouse's own columns) and type compatibility; one that fails
binds to nothing, and no declaration changes a physical column's type. A person's choice
always wins over this one, and the review shows each automatic choice with its evidence.
"""

import json
import re
from collections import defaultdict
from collections.abc import Iterable

from core.source_context.code_table import codes_only
from core.source_context.model import (
    Claim,
    Collection,
    CollectionChoice,
    CollectionEvidence,
    Dataset,
    DatasetMatch,
    Material,
    NameRelation,
    TableOrigin,
)
from core.source_context.qualified_fields import qualified_collection_id

NAME_POINTS: dict[NameRelation, float] = {
    "exact": 1.0,
    "service": 1.0,
    "suffix": 0.6,
    "prefix": 0.5,
    "none": 0.0,
}
# The lead the chosen collection needs over every other candidate, on a 0-2 score.
MARGIN = 0.25
# A name that is the collection's own still needs this share of fields to agree (of the
# collection's declared fields, or of the dataset's) when both have fields.
STRONG_NAME_FIELDS = 0.3
# A name at one end of the file's needs most of the declared fields, explaining much of
# the dataset, and at least a few of them.
WEAK_NAME_DECLARED = 0.6
WEAK_NAME_COVERED = 0.4
WEAK_NAME_MATCHED = 3
# Proposed with no name relation: half the collection's own fields (not the ones most
# collections declare, COMMON_SHARE), explaining a third of the dataset's.
PROPOSE_DECLARED = 0.5
PROPOSE_COVERED = 0.3
PROPOSE_MATCHED = 2
# A field path declared by more than this share of the collections (`id`, `createdAt`)
# tells none of them apart.
COMMON_SHARE = 0.25


def collection_name(file_name: str) -> str:
    name = file_name.rsplit("/", 1)[-1]
    for suffix in (".gz", ".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".txt"):
        if name.casefold().endswith(suffix):
            name = name[: -len(suffix)]
    return name


def paths_of(claim: Claim) -> set[tuple[str, ...]]:
    paths = {tuple(claim.path)}
    if (
        claim.physical_name
        and claim.path
        and claim.path[-1].startswith("k:")
        and not any(char in claim.physical_name for char in ".[]")
    ):
        paths.add((*claim.path[:-1], "k:" + claim.physical_name))
    return paths


def parse_path(text: str) -> list[str]:
    """Dictionary dot notation, or an explicit JSON key array for literal dot keys."""
    value = text.strip().strip("`")
    if not value or value.startswith("("):
        return []
    if value.startswith("["):
        try:
            parts = json.loads(value)
        except ValueError:
            return []
        if not isinstance(parts, list) or any(not isinstance(p, str) for p in parts):
            return []
        return [f"k:{p}" for p in parts]
    value = value.removeprefix("$.")
    result = []
    for part in value.split("."):
        part = part.strip()
        if not part:
            return []
        arrays = 0
        while part.endswith("[]"):
            arrays += 1
            part = part[:-2]
        if not part:
            return []
        result.append("k:" + part)
        result.extend(["[]"] * arrays)
    return result if len(result) <= 64 else []


def written_path(claim: Claim) -> list[str]:
    """The path a column name written in path notation names (`jc.details.errorCode`,
    `tags[]`), as a dictionary's path header would have read it (parse_path). A column-name
    header keeps such a name literal (schema_sheet._field); bind meets it by this path only
    where the literal name meets no column, so a SQL column whose name holds a dot keeps
    its own. [] when the declaration is not such a literal name."""
    if len(claim.path) != 1 or not claim.path[0].startswith("k:"):
        return []
    name = claim.path[0][2:]
    if claim.physical_name != name or not any(mark in name for mark in (".", "[]")):
        return []
    path = parse_path(name)
    return path if path != claim.path else []


def flattened(path: Iterable[str]) -> tuple[str, ...]:
    """A path as a flattened document export names it in a warehouse.

    Such an export joins nested object keys with `_` into one column name, writes an
    array into a child table named after its keys the same way, and writes a scalar
    element to that table's `value` column; the warehouse lower-cases every name. So
    `["k:meta", "k:createdOn"]` is `("k:meta_createdon",)`, `["k:lineItems", "[]",
    "k:unitPrice"]` is `("k:lineitems", "[]", "k:unitprice")`, and `["k:tags", "[]"]`
    is `("k:tags", "[]")`: the same shape as a JSON lineage path. () when a part is
    neither an object key nor an array marker.
    """
    parts = list(path)
    if not all(p == "[]" or p.startswith("k:") for p in parts):
        return ()
    last = max((i for i, p in enumerate(parts) if p == "[]"), default=-1)

    def joined(keys: list[str]) -> str:
        return "_".join(k[2:].casefold() for k in keys if k != "[]")

    leaf = joined(parts[last + 1 :])
    if last < 0:
        return ("k:" + leaf,) if leaf else ()
    table = joined(parts[:last])
    if not table:
        return ()
    return ("k:" + table, "[]", *(("k:" + leaf,) if leaf else ()))


def aliases(claim: Claim, flat: bool) -> set[tuple[str, ...]]:
    """The physical paths a declaration names: exact ones for JSON lineage, where keys
    that differ only by case are different keys, and their flattened forms for a
    warehouse's own columns (`flat`)."""
    paths = paths_of(claim)
    if not flat:
        return paths
    return {flat_path for p in paths if (flat_path := flattened(p))}


def within(path: tuple[str, ...], flat: bool) -> set[tuple[str, ...]]:
    """The paths a value at `path` lies under: its proper prefixes, and for a flattened
    column (`meta_createdon`) the objects its name may join (`meta`)."""
    found = {path[:depth] for depth in range(1, len(path))}
    if flat and path and path[-1].startswith("k:"):
        head, name = path[:-1], path[-1][2:]
        found |= {(*head, "k:" + name[:at]) for at, char in enumerate(name) if char == "_" and at}
    return found


def _type_kind(value: str) -> str:
    text = value.casefold().strip()
    if text.startswith(("array", "list", "set", "map", "object")) or text.endswith("[]"):
        return "structure"
    if any(word in text for word in ("timestamp", "datetime", "date")):
        return "time"
    if text.startswith(("decimal(", "numeric(", "int(", "number(")) or text in {
        "int",
        "integer",
        "long",
        "bigint",
        "short",
        "double",
        "float",
        "decimal",
        "number",
    }:
        return "number"
    if text in {"boolean", "bool"}:
        return "boolean"
    if not text or text in {"-", "any", "unknown"}:
        return "unknown"
    return "text"


def compatible(declared: str, actual: str) -> bool:
    expected, found = _type_kind(declared), _type_kind(actual)
    return expected == "unknown" or expected == found


def _words(text: str) -> list[str]:
    found = []
    for part in re.split(r"[\W_]+", text):
        found.extend(
            word.casefold()
            for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\W\d_A-Za-z]+", part)
        )
    return found


class _Name:
    """A name joined without separators, with the offsets where its words begin and end."""

    def __init__(self, text: str) -> None:
        words = _words(text)
        self.text = "".join(words)
        self.bounds = {0}
        at = 0
        for word in words:
            at += len(word)
            self.bounds.add(at)

    def runs(self, part: str, within: int | None = None) -> list[int]:
        """Where `part` starts as whole words, before `within` when given."""
        end = len(self.text) if within is None else within
        found, at = [], self.text.find(part)
        while at >= 0 and at + len(part) <= end:
            if at in self.bounds and at + len(part) in self.bounds:
                found.append(at)
            at = self.text.find(part, at + 1)
        return found


def stem(dataset: Dataset) -> str:
    return (
        dataset.origin.collection
        or collection_name(dataset.file_name)
        or dataset.root_table.rsplit(".", 1)[-1]
    )


def _tags(collection: Collection) -> set[str]:
    """The collection's service and group, as they would be written in a file's name."""
    found = {"".join(_words(collection.service)), "".join(_words(collection.group))}
    return {t for t in found if len(t) >= 2}


def names_scope(scope: str, collection: Collection) -> bool:
    """Whether `scope` (a service or group, as a column, a sheet or a section title gives
    it) names the collection's service or group: either's words a whole-word run of the
    other's (`Billing` and `billing-api`, `api` and `web, api`, `Billing codes` and
    `Billing`)."""
    own = _Name(scope)
    if len(own.text) < 2:
        return False
    for tag in (collection.service, collection.group):
        theirs = _Name(tag)
        if len(theirs.text) >= 2 and (theirs.runs(own.text) or own.runs(theirs.text)):
            return True
    return False


def in_scope(
    own: Collection, candidates: list[Collection], every: Iterable[Collection]
) -> tuple[list[Collection], bool]:
    """The candidates within the group and service `own` gives, and whether either told
    them apart. A scope that names no collection of `every` (a sheet titled `codes`) is
    not a service, and narrows nothing."""
    every = list(every)
    found, scoped = candidates, False
    for scope in (own.group, own.service):
        if scope and any(names_scope(scope, c) for c in every):
            found = [c for c in found if names_scope(scope, c)]
            scoped = True
    return found, scoped


def relation(name: _Name, own: str, tags: set[str]) -> tuple[NameRelation, tuple[int, int]]:
    """How a collection's name (`own`, its words joined) stands in the file's name, and
    where: the rest of the file's name may name a service. `tags`: its service and group."""
    nowhere = (0, 0)
    if not own or own not in name.text:
        return "none", nowhere
    if name.text == own:
        return "exact", (0, len(own))
    best: tuple[NameRelation, tuple[int, int]] = ("none", nowhere)
    order = list(NAME_POINTS)
    for at in name.runs(own):
        end = at + len(own)
        before, after = name.text[:at], name.text[end:]
        served = any(before.endswith(t) and at - len(t) in name.bounds for t in tags)
        if not after:
            found: NameRelation = "service" if served else "suffix"
        elif not before or served:
            found = "prefix"
        else:
            continue
        if order.index(found) < order.index(best[0]):
            best = (found, (at, end))
    return best


def _names_outside(name: _Name, tags: Iterable[str], span: tuple[int, int]) -> bool:
    """Whether the file's name holds one of `tags` as whole words, apart from `span`."""
    return any(
        start + len(tag) <= span[0] or start >= span[1] for tag in tags for start in name.runs(tag)
    )


def _physical(
    dataset: Dataset, origins: Iterable[TableOrigin]
) -> tuple[dict[tuple[str, ...], str], bool]:
    """The dataset's value fields by path, and whether their names are flattened."""
    found = [o for o in origins if o.table in dataset.tables]
    flat = any(o.flattened for o in found)
    return {
        (flattened(field.path) if origin.flattened else tuple(field.path)): field.type
        for origin in found
        for field in origin.fields
        if field.kind == "value" and field.path
    }, flat


def _fields(
    claims: list[Claim],
    physical: dict[tuple[str, ...], str],
    prefixes: set[tuple[str, ...]],
    common: set[tuple[str, ...]],
    flat: bool = False,
) -> dict[str, int]:
    """How one collection's declared fields meet the dataset's value fields."""
    seen: set[tuple[str, ...]] = set()
    covered: set[tuple[str, ...]] = set()
    found = dict.fromkeys(["matched", "incompatible", "distinct_matched", "distinct_declared"], 0)
    for claim in claims:
        key = tuple(claim.path)
        if not key or key in seen:
            continue
        seen.add(key)
        paths = aliases(claim, flat)
        exact = [physical[p] for p in paths if p in physical]
        covered.update(p for p in paths if p in physical)
        # An array or object declared as a whole is there when a value lies under it.
        there = bool(exact) or any(p in prefixes for p in paths)
        found["matched"] += there
        if exact and not any(compatible(claim.declared_type, kind) for kind in exact):
            found["incompatible"] += 1
        if key not in common:
            found["distinct_declared"] += 1
            found["distinct_matched"] += there
    return found | {"declared": len(seen), "covered": len(covered)}


def score(evidence: CollectionEvidence) -> float:
    field = 0.0
    if evidence.declared and evidence.fields:
        typed = (evidence.matched - evidence.incompatible) / evidence.declared
        field = 0.7 * typed + 0.3 * evidence.covered / evidence.fields
    return round(NAME_POINTS[evidence.name] + field, 4)


def _shares(evidence: CollectionEvidence) -> tuple[float, float]:
    return (
        evidence.matched / evidence.declared if evidence.declared else 0.0,
        evidence.covered / evidence.fields if evidence.fields else 0.0,
    )


def decisive(evidence: CollectionEvidence) -> bool:
    """Enough on its own to choose the collection, given no rival within MARGIN."""
    if evidence.other_service:
        return False
    declared, covered = _shares(evidence)
    if evidence.name in {"exact", "service"}:
        known = evidence.declared and evidence.fields
        return not known or max(declared, covered) >= STRONG_NAME_FIELDS
    if evidence.name in {"suffix", "prefix"}:
        return (
            evidence.matched >= WEAK_NAME_MATCHED
            and declared >= WEAK_NAME_DECLARED
            and covered >= WEAK_NAME_COVERED
        )
    return False


def relevant(evidence: CollectionEvidence) -> bool:
    """Worth proposing to a person: a name relation, or fields that largely agree beyond
    the ones most collections declare."""
    _, covered = _shares(evidence)
    return evidence.name != "none" or (
        evidence.distinct_matched >= PROPOSE_MATCHED
        and evidence.distinct_matched >= PROPOSE_DECLARED * evidence.distinct_declared
        and covered >= PROPOSE_COVERED
    )


def coded_collections(materials: list[Material]) -> set[str]:
    """The collections every declaration of which is a code table's (code_table)."""
    claims: dict[str, list[Claim]] = defaultdict(list)
    for material in materials:
        for claim in material.claims:
            claims[claim.collection].append(claim)
    return {
        id
        for id, found in claims.items()
        if found and all(codes_only(c.description, c.key_note) for c in found)
    }


class Matcher:
    """The collections of the materials, indexed once for every dataset of a source."""

    def __init__(self, materials: list[Material]) -> None:
        # A collection only a code table names (code_table.codes_only) is no candidate: its
        # codes bind where a collection of its name was chosen (bind).
        coded = coded_collections(materials)
        self.collections = {c.id: c for m in materials for c in m.collections if c.id not in coded}
        self.claims: dict[str, list[Claim]] = defaultdict(list)
        declaring: dict[tuple[str, ...], set[str]] = defaultdict(set)
        for material in materials:
            for claim in material.claims:
                if claim.kind == "field" and claim.collection in self.collections:
                    self.claims[claim.collection].append(claim)
                    declaring[tuple(claim.path)].add(claim.collection)
        many = max(2, COMMON_SHARE * len(self.collections))
        self.common = {path for path, ids in declaring.items() if len(ids) > many}
        # Only a path few collections declare makes one a candidate by its fields.
        # Exact paths for JSON lineage, flattened ones for a warehouse's own columns.
        self.by_path: dict[bool, dict[tuple[str, ...], set[str]]] = {
            False: defaultdict(set),
            True: defaultdict(set),
        }
        for id, claims in self.claims.items():
            for claim in claims:
                if tuple(claim.path) not in self.common:
                    for flat, index in self.by_path.items():
                        for path in aliases(claim, flat):
                            for depth in range(1, len(path) + 1):
                                index[path[:depth]].add(id)
        self.qualified = {
            id: c.name.casefold()
            for id, c in self.collections.items()
            if id == qualified_collection_id(c.name)
        }
        self.names = {id: ("".join(_words(c.name)), _tags(c)) for id, c in self.collections.items()}
        self.services = {t for _, tags in self.names.values() for t in tags}

    def evidence(self, dataset: Dataset, origins: list[TableOrigin]) -> list[CollectionEvidence]:
        """Every candidate with some evidence, best first."""
        name = _Name(stem(dataset))
        physical, flat = _physical(dataset, origins)
        prefixes = {prefix for path in physical for prefix in within(path, flat)}
        overlapping = {c for path in physical for c in self.by_path[flat].get(path, ())}
        upload = "".join(_words(dataset.origin.service))
        found = []
        for id, (own, tags) in self.names.items():
            if id in self.qualified:
                if dataset.root_table.rsplit(".", 1)[-1].casefold() != self.qualified[id]:
                    continue
                kind, span = "exact", (0, len(name.text))
            else:
                kind, span = relation(name, own, tags)
            if kind == "none" and id not in overlapping:
                continue
            fields = _fields(self.claims[id], physical, prefixes, self.common, flat)
            other = bool(tags) and (
                bool(upload and upload not in tags)
                or (
                    not _names_outside(name, tags, span)
                    and _names_outside(name, self.services - tags, span)
                )
            )
            item = CollectionEvidence(
                collection=id, name=kind, fields=len(physical), other_service=other, **fields
            )
            item.score = score(item)
            found.append(item)
        order = list(NAME_POINTS)
        return sorted(found, key=lambda e: (-e.score, order.index(e.name), e.collection))

    def match(
        self, dataset: Dataset, origins: list[TableOrigin], choice: CollectionChoice | None = None
    ) -> tuple[DatasetMatch, list[CollectionEvidence]]:
        """How the dataset's collection is chosen, and every candidate's evidence. A
        collection the person pinned is theirs; otherwise the evidence decides."""
        every = self.evidence(dataset, origins)
        found = decide(dataset.id, every)
        if choice is None or not choice.pin:
            return found, every
        first = [e for e in every if e.collection == choice.collection]
        return (
            DatasetMatch(
                dataset=dataset.id,
                basis="person",
                collection=choice.collection,
                candidates=[*first, *[e for e in found.candidates if e not in first]][:3],
            ),
            every,
        )


def decide(dataset: str, every: list[CollectionEvidence]) -> DatasetMatch:
    """`every` best first: chosen when one is decisive and MARGIN ahead of the others."""
    ranked = [e for e in every if relevant(e)]
    # Ruled out by another service: offered last, never a rival or a choice.
    open_ = [e for e in ranked if not e.other_service]
    chosen = next((e for e in open_ if decisive(e)), None)
    if chosen is not None:
        rival = max((e.score for e in open_ if e is not chosen), default=0.0)
        if chosen.score - rival >= MARGIN:
            return DatasetMatch(
                dataset=dataset,
                basis="auto",
                collection=chosen.collection,
                candidates=[chosen, *[e for e in ranked if e is not chosen][:2]],
            )
    if not open_:
        # Nothing, or only another service's collections: kept to say so, not proposed.
        return DatasetMatch(dataset=dataset, basis="none", candidates=ranked[:3])
    lead = open_[0]
    close = [e for e in open_ if lead.score - e.score < MARGIN]
    return DatasetMatch(
        dataset=dataset,
        basis="ambiguous" if len(close) > 1 else "suggested",
        candidates=(close + [e for e in ranked if e not in close])[:3],
    )
