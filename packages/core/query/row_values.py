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
- A metric, a term or a definition naming a value kept from them by a condition or by a code's
  name, and a named thing of a concept a rule is of, are left out whole: cut to a part, one
  would say another thing. Of the others, what one counts decides, not the words it is said in:
  a metric, a term that points at something and a definition read onto the tables count the
  rows the person reads ("순이익: 영업이익에서 법인세를 뺀 값", to one kept from the 영업
  department). The words a structure or a calculation leaves beside it count nothing, and are
  asked as words are.
- A definition nothing of the data is read by tells what a document says of a thing. Of the
  things whose rows the rules keep (a store: RowNames.of_rows), one that names another's is
  none of theirs; of anything else, its words are the whole project's, as a term's are that
  points at nothing. One of either that is of the very name of another's is not shown.
- Of any item, a description naming one is not shown, nor another word for it that does.
- Where the names of a rule's values are in a column of their own (a store's name beside its
  key), whose name each is is not known: every one the sample holds is another's, a
  definition of the person's own store by its name with them.

The longest name wins. A department's name is an ordinary word as often as not: 영업 is in
"영업이익" (an amount) and "영업일" (a day), and a store's in one's own store's (제주 in
"제주공항점"). A text says another's name only where it says no longer name of the knowledge
there (RowNames.longer): one the person's own rows go by, a table's, a column's or a metric's,
or that of a term or a definition they may read, written onto more letters. A name in Latin
letters is said as a word of its own ("West", by no "Lowest"), in any letters, and so is the
value itself, but one of three letters or fewer only as it is stored ("IN" by no "in" of a
sentence: names_said). What a text says of such rows by no name the knowledge or a document
gives them cannot be told, and how many rows the whole has is said as before."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from pydantic import BaseModel

from core.knowledge.model import (
    CodeDomain,
    CodeSet,
    ColumnKnowledge,
    Individual,
    JoinKnowledge,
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
from core.query.names_said import names_said, said_at
from core.query.row_scope import RowNames, RowView


def says_another(names: RowNames, *texts: str, of: Iterable[str] = ()) -> bool:
    """Whether a text names a value kept from the person: anywhere but within a longer name it
    says there (RowNames.longer), or within the item's own (`of`: the word a definition is of)
    where that one is written onto more letters."""
    others, text = names.of_others, "\0".join(texts)
    if not others.said(text):
        return False
    longer = names_said(names.longer).places(text)
    longer += [at for word in of if others.said(word) and others.joined(word)
               for at in said_at(word, text)]  # fmt: skip
    return any(not any(a <= x and y <= b for a, b in longer) for x, y in others.places(text))


def knowing(
    names: RowNames, tables: Iterable[TableKnowledge], metrics: Iterable[MetricKnowledge]
) -> RowNames:
    """`names` beside what the tables, columns and metrics the person sees are called, in every
    language: what a text may be saying where it says another's within one. The other words of
    a column that holds the others' values, or their names, may be those names: left out."""
    known: set[str] = set()

    def called(item: Any, *, words: bool = True) -> None:
        forms = item.i18n.values()
        known.update((item.name, item.label, *(f.label for f in forms)))
        if words:
            known.update(item.synonyms, *(f.synonyms for f in forms))

    for t in tables:
        called(t, words=False)
        for c in t.columns:
            called(c, words=(t.id, c.name) not in names.holding)
    for m in metrics:
        called(m)
    return replace(names, known=frozenset(known))


def _own(word: str, forms: Mapping[str, TextForm]) -> list[str]:
    """What a term or a definition is called, in every language."""
    return [word, *(f.label for f in forms.values() if f.label)]


def _is_another(names: RowNames, word: str, forms: Mapping[str, TextForm]) -> bool:
    """Whether a term or a definition is of the very name of a value kept from the person, in
    any language: a name no table, column or metric they see is called by ("Sales", an amount,
    is not the Sales department)."""
    others, longer = names.of_others, names_said(names.longer)
    return any(others.named(x) and not longer.named(x) for x in _own(word, forms))


def values_kept(names: RowNames, table: str, column: str, values: Iterable[str]) -> bool:
    """Whether the person may see each of these values of a column: those of one a rule is of
    it keeps, none of one naming the rows of a restricted table, any of another."""
    place = (table, column)
    if place in names.kept:
        return all(v in names.kept[place] for v in values)
    return place not in names.naming or not any(True for _ in values)


def join_values_kept(view: RowView | None, join: JoinKnowledge) -> bool:
    """Only offer a relationship if every condition on its parent may be shown.
    Dropping one condition would turn it into a different relationship.
    """
    return view is None or all(
        values_kept(view.names, join.parent_table, column, [value])
        for column, value in join.parent_conditions
    )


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


def _reads(part: Any) -> bool:
    """Whether a stored definition is read onto the data: a part of it names a table."""
    if isinstance(part, list):
        return any(_reads(each) for each in part)
    if not isinstance(part, Mapping):
        return False
    return bool(isinstance(part.get("table"), str) and part["table"]) or any(
        _reads(each) for each in part.values()
    )


def with_documents_names(names: RowNames, held: Iterable[Any]) -> RowNames:
    """`names` with what the documents' definitions (`held`) call the values of the columns
    the rules are of, one read in part too."""
    called = []
    for d in held:
        for label in (d.read_to or {}).get("code_labels") or []:
            kept = names.kept.get((label.get("table"), label.get("column")))
            if kept is not None:
                value = str(label.get("value"))
                said = [label.get("label") or "", *(label.get("aliases") or [])]
                called.append((value in kept, value, said))
    return names.calling(called) if called else names


def definition_kept(names: RowNames, definition: Any) -> bool:
    """Whether a document's definition is one the person may be read with: by no value a
    condition of it or a code it names holds. Read onto the tables by none, it is theirs
    whatever words it is said in. Read by nothing, it is not where it is of the very name of
    another's (a figure of that name is a figure), nor where it is of the things the rules
    keep the rows of and names another's. A longer word than such a name ("영업일" beside 영업)
    is no saying of it. One given in its words alone is asked both: by the values it was read
    to (DocumentDefinition.read_to), and by whose name they say; so are the words beside a
    structure or a calculation that are no part of it ("most of them the Harbour store's"),
    and all those of one whose calculation is of its rows or classes alone: what else they
    say of them is not kept with it (ReadCalculation.left_out: a number's clauses)."""
    held = definition.calculation and definition.calculation.held
    counted = [definition.structure, held, definition.read_to]
    if not all(values_kept(names, *said) for part in counted for said in _said_values(part)):
        return False
    called = _own(definition.word, definition.i18n)
    figure = held if held and held.get("kind") in ("figure", "measures") else None
    if any(_reads(part) for part in (definition.structure, figure)):
        left = (definition.structure or {}).get("left_out") or []
        said = [str(part.get("words") or "") for part in left]
        said += definition.calculation.left_out if held else []
    elif definition.kind != "metric" and _is_another(names, definition.word, definition.i18n):
        return False
    else:
        said = [*called, definition.meaning, definition.formula, *definition.quotes]
        said += [f.description for f in definition.i18n.values()]
    return names.of_rows.isdisjoint(definition.concepts) or not says_another(
        names, *said, of=called
    )


def _called(items: Iterable[Any]) -> frozenset[str]:
    """What the terms or the documents' definitions are called. A default the project counts
    by is held for everyone as it is: what it is called says nothing of whose rows."""
    return frozenset(
        word
        for x in items
        if not (getattr(x, "default_scope", None) or getattr(x, "default_filter", None))
        for word in _own(x.term if isinstance(x, TermKnowledge) else x.word, x.i18n)
    )


def definitions_kept(
    names: RowNames, held: Sequence[Any], terms: Iterable[TermKnowledge]
) -> list[Any]:
    """The documents' definitions a person is read with (definition_kept), beside what the
    terms they may read are called and what those definitions are: each is read once more
    beside the others' words, no further."""
    names = replace(names, defined=_called(terms))
    kept = [definition_kept(names, d) for d in held]
    beside = replace(
        names,
        defined=names.defined | _called(d for d, k in zip(held, kept, strict=True) if k),
    )
    if beside.longer != names.longer:
        kept = [k or definition_kept(beside, d) for d, k in zip(held, kept, strict=True)]
    return [d for d, k in zip(held, kept, strict=True) if k]


def term_kept(names: RowNames, term: TermKnowledge) -> TermKnowledge | None:
    """The term as the person may read it: one of a condition on a value kept from them, of
    such values alone or of a relation to a thing of one's name is none of theirs, as one
    read through a table kept from them is. One of their values beside others' is told of
    theirs, where its words name none of the rest.
    One that points at nothing is not theirs where it is of the very name of another's, and
    one adopted from a document's definition only as that is (definition_kept). A default the
    project counts by holds for everyone, whatever it names."""
    if term.default_scope or term.default_filter:
        return term
    structure = term.structure.model_dump(mode="json") if term.structure else None
    if not all(values_kept(names, *said) for said in _said_values(structure)):
        return None
    # A named thing it is told by ("near the Harbour store") is one of the rows too.
    related = [r.target for r in term.structure.relations] if term.structure else []
    if any(_is_another(names, said, {}) for said in related):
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
    if not (_reads(structure) or refers) and _is_another(names, term.term, term.i18n):
        return None
    if term.document_definition is not None and not definition_kept(names, _adopted(term)):
        return None
    if refers != term.refers:
        said = [term.meaning, *(f.description for f in term.i18n.values())]
        if says_another(names, *said, of=_own(term.term, term.i18n)):
            return None
    others, longer = names.of_others, names_said(names.longer)
    known = [w for w in term.synonyms if not others.named(w) or longer.named(w)]
    return term.model_copy(update={"refers": refers, "synonyms": known})


def _adopted(term: TermKnowledge) -> Any:
    from core.knowledge.document_definitions import DocumentDefinition

    return DocumentDefinition.model_validate(term.document_definition)


def terms_kept(
    names: RowNames,
    terms: Sequence[TermKnowledge],
    left: Callable[[list[TermKnowledge]], list[TermKnowledge]],
) -> tuple[list[TermKnowledge], RowNames]:
    """The terms as the person may read them (term_kept; `left`: those whose definitions are
    made of nothing kept from them), and `names` with what those are called: each is read once
    more beside the others' words, no further."""

    def read(beside: RowNames) -> list[TermKnowledge]:
        return left([k for t in terms if (k := term_kept(beside, t))])

    kept = read(names)
    beside = replace(names, defined=_called(kept))
    return (kept if beside.longer == names.longer else read(beside)), beside


def _counts(names: RowNames, table: str, computed: MetricKnowledge | MetricComputation) -> bool:
    """Whether what a metric counts by names values the person may see alone."""
    return all(
        values_kept(names, table, f.column, f.value if isinstance(f.value, list) else [f.value])
        for f in computed.filters
        if f.value not in ("", [])
    )


def metric_kept(names: RowNames, metric: MetricKnowledge) -> MetricKnowledge | None:
    """The metric as the person may read it: none where a condition of it names a value kept
    from them. What it is called is no reason: it counts the rows they read ("영업이익", an
    amount, to one kept from the 영업 department). What is proposed for it and what was
    declined are held to the same; its words are told by rows_kept."""
    if not _counts(names, metric.table, metric):
        return None
    theirs = metric.proposed and _counts(names, metric.table, metric.proposed)
    return metric.model_copy(
        update={
            "proposed": metric.proposed if theirs else None,
            "proposed_by": metric.proposed_by if theirs else None,
            "declined": [d for d in metric.declined if _counts(names, metric.table, d)],
        }
    )


def _metric(names: RowNames, metric: MetricKnowledge) -> MetricKnowledge:
    """A metric's words, those of what is proposed for it and what is not settled of it."""
    open_points = [x for x in metric.unknowns if not says_another(names, x)]
    forms = {x: _forms(names, f) for x, f in metric.unknown_forms.items() if x in open_points}
    told = {
        "proposed": _metric(names, metric.proposed) if metric.proposed else None,
        "problems": [x for x in metric.problems if not says_another(names, x)],
        "unknowns": open_points,
        "unknown_forms": forms,
    }
    return _worded(names, metric.model_copy(update=told))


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
        told["synonyms"] = [w for w in words if not says_another(names, w, of=(w,))]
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
                    f.model_copy(
                        update={"values": [], "values_complete": None, "empty_share": None}
                    )
                    for f in column.json_fields
                ],
                "empty_share": None,
                "value_fills": {},
            }
        )
    return column.model_copy(
        update={
            "values": [v for v in column.values if v in kept],
            "value_labels": {v: x for v, x in column.value_labels.items() if v in kept},
            "value_dynamics": {v: d for v, d in column.value_dynamics.items() if v in kept},
            "value_observations": [o for o in column.value_observations if o.value in kept],
            "no_value_groups": _groups(names, table, column.no_value_groups),
            "empty_share": None,
            "value_fills": {},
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
    it (module docstring); which metrics, terms and named things are theirs is said by
    metric_kept, terms_kept and individual_kept, where the view leaves out what is made of one
    it does."""
    names = view.names
    return seen.model_copy(
        update={
            "tables": [_table(view, t) for t in seen.tables],
            "metrics": [_metric(names, m) for m in seen.metrics],
            "concepts": [_worded(names, c) for c in seen.concepts],
            "relation_types": [_worded(names, r) for r in seen.relation_types],
            "individuals": [_worded(names, i) for i in seen.individuals],
            "meanings": [_meaning(names, m) for m in seen.meanings],
            "code_domains": [_domain(view, d) for d in seen.code_domains],
            "code_sets": [s for found in seen.code_sets if (s := _code_set(view, found))],
        }
    )
