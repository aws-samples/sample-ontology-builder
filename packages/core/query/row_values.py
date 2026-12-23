"""What a person kept to some rows (row_scope) is told of the rows kept from them: nothing
the knowledge read off those.

The knowledge is of the whole data: a column's sampled values, a dictionary's names, a
document's "2 is the Jeju store, closing in March". The SQL that runs reads the person's rows
alone; what the knowledge says is held here, on the view they see (firewall.visible) and on
the documents' definitions they are read with (document_definitions.scoped):

- Of a column a rule is of, the values it keeps and what those are called; its description,
  where it names another, is not shown.
- Of any other column of a restricted table, no sampled value: which rows hold it is not known
  (a partner of the US alone, shown to one who reads Korea's rows: 2026-12-24). What its codes
  mean stays, for it does not say whose they are, but not where the codes are the rows of a
  restricted table themselves (its key, a column referring to it).
- A definition, a term or a metric naming a value kept from them, by a condition, by a code's
  name or in its words, and a named thing of a concept a rule is of are left out whole: cut to
  a part, a definition would say another thing. Of a metric whose description alone names one,
  the description is.
- Of any item, a description naming one is not shown, nor another word for it that does.
- Where the names of a rule's values are in a column of their own (a store's name beside its
  key), whose name each is is not known: every one the sample holds is another's, a
  definition of the person's own store by its name with them.

A name people call a value by is said in any letters; so is the value itself, as a word of its
own ("busan" by "Busan closes in March", "North" by no "northern"), but one of three letters
or fewer only as it is stored ("IN" by no "in" of a sentence). What a text says of such rows by
no name the knowledge or a document gives them cannot be told, and how many rows the whole has
is said as before."""

from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import (
    CodeDomain,
    CodeSet,
    ColumnKnowledge,
    Individual,
    KnowledgeSnapshot,
    Meaning,
    MetricComputation,
    MetricKnowledge,
    RowIdentity,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)
from core.query.row_scope import RowNames, RowView


def says_another(names: RowNames, *texts: str) -> bool:
    """Whether a text names a value kept from the person: by a name people call it by, or by
    the value itself as a code is said (linking.any_said)."""
    from core.query.linking import any_said

    if not (names.others or names.codes):
        return False
    text = "\0".join(texts)
    return any_said(names.others)(text) or any_said(names.codes, codes=True)(text)


def values_kept(names: RowNames, table: str, column: str, values: Iterable[str]) -> bool:
    """Whether the person may see each of these values of a column: those of one a rule is of
    it keeps, none of one naming the rows of a restricted table, any of another."""
    place = (table, column)
    if place in names.kept:
        return all(v in names.kept[place] for v in values)
    return place not in names.naming or not any(True for _ in values)


def _said_values(part: Any, table: str = "") -> Iterable[tuple[str, str, list[str]]]:
    """(table, column, values) of each part of a stored definition giving a column values: a
    condition, a related row's, a code's name."""
    if isinstance(part, list):
        for each in part:
            yield from _said_values(each, table)
        return
    if not isinstance(part, Mapping):
        return
    table = part["table"] if isinstance(part.get("table"), str) else table
    given = [part.get("value"), part.get("values")]
    values = [str(v) for x in given for v in (x if isinstance(x, list) else [x]) if v is not None]
    if isinstance(part.get("column"), str) and values:
        yield table, part["column"], values
    for each in part.values():
        yield from _said_values(each, table)


def with_documents_names(names: RowNames, held: Iterable[Any]) -> RowNames:
    """`names` with what the documents' definitions (`held`) call the values of the columns
    the rules are of."""
    called = []
    for d in held:
        for label in (d.structure or {}).get("code_labels") or []:
            kept = names.kept.get((label.get("table"), label.get("column")))
            if kept is not None:
                value = str(label.get("value"))
                said = [label.get("label") or "", *(label.get("aliases") or [])]
                called.append((value in kept, value, said))
    return names.calling(called) if called else names


def definition_kept(names: RowNames, definition: Any) -> bool:
    """Whether a document's definition says nothing of the rows kept from the person: by no
    value a condition of it or a code it names holds, nor in its words."""
    read = [definition.structure, definition.calculation and definition.calculation.held]
    if not all(values_kept(names, *said) for part in read for said in _said_values(part)):
        return False
    forms = definition.i18n.values()
    words = [definition.word, definition.meaning, definition.formula, *definition.quotes]
    return not says_another(names, *words, *(x for f in forms for x in (f.label, f.description)))


def term_kept(names: RowNames, term: TermKnowledge) -> TermKnowledge | None:
    """The term as the person may read it: one whose word or meaning names a value kept from
    them, or that points at such values alone, is none of theirs, as one read through a table
    kept from them is. A default the project counts by holds for everyone, whatever it
    names."""
    if term.default_scope or term.default_filter:
        return term
    forms = term.i18n.values()
    if says_another(
        names, term.term, term.meaning, *(x for f in forms for x in (f.label, f.description))
    ):
        return None
    structure = term.structure.model_dump(mode="json") if term.structure else None
    if not all(values_kept(names, *said) for said in _said_values(structure)):
        return None
    refers: list[TermRef] = []
    for ref in term.refers:
        if ref.table and ref.column and ref.values:
            place = (ref.table, ref.column)
            left = [v for v in ref.values if values_kept(names, *place, [v])]
            if not left:
                continue
            ref = ref.model_copy(update={"values": left})
        refers.append(ref)
    if term.refers and not refers:
        return None
    return _worded(names, term.model_copy(update={"refers": refers}))


def _called(item: Any) -> list[str]:
    """All that an item is called by, in every language."""
    forms = item.i18n.values()
    return [*item.synonyms, *(x for f in forms for x in (f.label, *f.synonyms))]


def _counts(names: RowNames, table: str, computed: MetricKnowledge | MetricComputation) -> bool:
    """Whether what a metric counts by names values the person may see alone."""
    return all(
        values_kept(names, table, f.column, f.value if isinstance(f.value, list) else [f.value])
        for f in computed.filters
        if f.value not in ("", [])
    )


def metric_kept(names: RowNames, metric: MetricKnowledge) -> MetricKnowledge | None:
    """The metric as the person may read it: none where a condition of it, or what it is
    called, names a value kept from them. What is proposed for it, what was declined and what
    is not settled of it are held to the same."""
    if not _counts(names, metric.table, metric):
        return None
    if says_another(names, metric.name, metric.label, *_called(metric)):
        return None
    proposed = metric.proposed and metric_kept(names, metric.proposed)
    open_points = [x for x in metric.unknowns if not says_another(names, x)]
    return _worded(
        names,
        metric.model_copy(
            update={
                "proposed": proposed or None,
                "proposed_by": metric.proposed_by if proposed else None,
                "declined": [d for d in metric.declined if _counts(names, metric.table, d)],
                "problems": [x for x in metric.problems if not says_another(names, x)],
                "unknowns": open_points,
                "unknown_forms": {
                    x: _forms(names, forms)
                    for x, forms in metric.unknown_forms.items()
                    if x in open_points
                },
            }
        ),
    )


def individual_kept(names: RowNames, thing: Individual) -> bool:
    """Whether a named thing is not one of the rows kept from the person: of a concept a rule
    is of, only one of a name the values kept go by."""
    known = {s.strip().lower() for s in (thing.name, *thing.synonyms)}
    if thing.kind_of in names.concepts:
        return bool(known & names.all_mine)
    return not known & names.all_others


def _domain(view: RowView, domain: CodeDomain) -> CodeDomain:
    if domain.table not in view.found:
        return domain
    kept = view.names.kept.get((domain.table, domain.code_column), frozenset())
    return domain.model_copy(
        update={"values": {v: name for v, name in domain.values.items() if v in kept}}
    )


def _code_set(view: RowView, found: CodeSet) -> CodeSet | None:
    """A set of codes as listed for the person's rows: none of a dictionary whose rows are
    another's or not known to be theirs."""
    names = view.names
    if found.table not in view.found:
        return found
    kept = names.kept.get((found.table, found.code_column), frozenset())
    codes = [c for c in found.codes if c in kept]
    if not codes or not all(values_kept(names, found.table, c, [v]) for c, v in found.key):
        return None
    return found.model_copy(update={"codes": codes})


# The texts of an item said of what it is: left out where they name another's.
_TEXTS = ("description", "source_description", "grain", "definition", "scope_note")


def _forms(names: RowNames, forms: Mapping[str, TextForm]) -> dict[str, TextForm]:
    return {lang: _worded(names, form) for lang, form in forms.items()}


def _worded[T: BaseModel](names: RowNames, item: T) -> T:
    """An item with none of its descriptions, nor of the other words for it, that names a
    value kept from the person, in any language."""
    texts = {f: x for f in _TEXTS if (x := getattr(item, f, None))}
    words = getattr(item, "synonyms", None) or []
    forms = getattr(item, "i18n", None) or {}
    said = (x for f in forms.values() for x in (f.description, *f.synonyms))
    if not says_another(names, *texts.values(), *words, *said):
        return item
    told: dict[str, Any] = {f: "" for f, x in texts.items() if says_another(names, x)}
    if words:
        told["synonyms"] = [w for w in words if not says_another(names, w)]
    if forms:
        told["i18n"] = _forms(names, forms)
    return item.model_copy(update=told)


def _column(names: RowNames, table: str, column: ColumnKnowledge) -> ColumnKnowledge:
    kept = names.kept.get((table, column.name))
    if kept is None:
        labels = {} if (table, column.name) in names.naming else column.value_labels
        return column.model_copy(
            update={
                "values": [],
                "value_labels": labels,
                "value_dynamics": {v: d for v, d in column.value_dynamics.items() if v in labels},
                "value_observations": [],
                "no_value_groups": _groups(names, table, column.no_value_groups),
                "json_fields": [
                    f.model_copy(update={"values": [], "values_complete": None})
                    for f in column.json_fields
                ],
            }
        )
    return column.model_copy(
        update={
            "values": [v for v in column.values if v in kept],
            "value_labels": {v: x for v, x in column.value_labels.items() if v in kept},
            "value_dynamics": {v: d for v, d in column.value_dynamics.items() if v in kept},
            "value_observations": [o for o in column.value_observations if o.value in kept],
            "no_value_groups": _groups(names, table, column.no_value_groups),
        }
    )


def _groups(
    names: RowNames, table: str, groups: Mapping[str, list[str]], *, unsaid: bool = False
) -> dict[str, list[str]]:
    """A finding's groups (column -> values): of a column a rule is of, those it keeps; of
    another, left out, or kept as they are where a figure is counted by them (`unsaid`)."""
    found = {}
    for column, values in groups.items():
        kept = names.kept.get((table, column))
        if kept is not None:
            found[column] = [v for v in values if v in kept]
        elif unsaid:
            found[column] = values
    return found


def _identities(names: RowNames, table: str, found: list[RowIdentity]) -> list[RowIdentity]:
    return [
        i.model_copy(update={"groups": _groups(names, table, i.groups, unsaid=True)}) for i in found
    ]


def _table(view: RowView, table: TableKnowledge) -> TableKnowledge:
    names, columns = view.names, table.columns
    told: dict[str, Any] = {}
    if table.id in view.found:
        columns = [_column(names, table.id, c) for c in columns]
        told = {
            f: _identities(names, table.id, getattr(table, f))
            for f in ("row_identities", "proposed_row_identities")
        }
    told["columns"] = [_worded(names, c) for c in columns]
    return _worded(names, table.model_copy(update=told))


def _meaning(names: RowNames, meaning: Meaning) -> Meaning:
    labels = {k: x for k, x in meaning.labels.items() if not says_another(names, x)}
    others = {
        k: [x for x in words if not says_another(names, x)]
        for k, words in meaning.alt_labels.items()
    }
    return _worded(names, meaning.model_copy(update={"labels": labels, "alt_labels": others}))


def rows_kept(seen: KnowledgeSnapshot, view: RowView) -> KnowledgeSnapshot:
    """A person's view with what was read off the restricted tables' rows as they may be told
    it (module docstring); its metrics, terms and named things are told by metric_kept,
    term_kept and individual_kept, where the view leaves out what is made of one it does."""
    names = view.names
    return seen.model_copy(
        update={
            "tables": [_table(view, t) for t in seen.tables],
            "concepts": [_worded(names, c) for c in seen.concepts],
            "relation_types": [_worded(names, r) for r in seen.relation_types],
            "individuals": [_worded(names, i) for i in seen.individuals],
            "meanings": [_meaning(names, m) for m in seen.meanings],
            "code_domains": [_domain(view, d) for d in seen.code_domains],
            "code_sets": [s for found in seen.code_sets if (s := _code_set(view, found))],
        }
    )
