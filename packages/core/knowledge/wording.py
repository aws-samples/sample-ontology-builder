"""Whose words the knowledge's items are in, text by text.

One item of the knowledge is written by several hands: an analysis names a figure, a
document gives it another name, a person corrects one of its conditions. Who defined it as a
whole (application.knowledge.evidence.Support) does not say whose words are still in it. So
each thing an item says is a text of its own here: its name, what is said of it, each other
name it has, a term's meaning, each part of what a figure computes or a term holds a question
to. A version's evidence keeps which documents put a text there (`Words`), by the text's mark
and not the text, but for the letters of a document's sentence a person's text quotes
(`_QUOTES`: nothing else says where in it that is). One person's view leaves out the texts of
documents they may not read, and nothing beside them (core.query.firewall.visible).

A text is a document's from the change that put it in an item that did not say it (`heard`),
and stays so. What a later form repeats of the item as it stood makes nobody else its author,
nor does a word corrected in it: what a person writes in its place is theirs once it no
longer says it in the document's words (likeness.keeps, names_alike), nor any other sentence
a document says, wherever it was read (likeness.Sentences: an assistant that read it writes it
again a little otherwise, in an item of its own). A text that moves goes with whose it is
(`followed`): a figure folded into another leaves it its name, a concept's names go to the one
it is merged into, an item is made again under another name, a program names a figure after
another ("{name} (to date)"). An item's words in another language say what its own did when
they were written, and outlive them (forms.settled): they are whose those were (`_whose`), and
what is written from them, there or in the item's own language, is held to them as to any
other text of it.
"""

import hashlib
import json
import re
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache, reduce
from typing import Any

from core.knowledge.likeness import Names, Sentences, keeps, names_alike, plain, says_name

# How a text may have been read: any of these, each the sources (DataScope.reads_source) all
# of which are read. A text stated by two documents is read by whoever reads either; one made
# of the words of two, by who reads both.
Ways = list[list[str]]
# Whose each text is that is some document's: item -> the text's mark -> the ways to it.
Words = dict[str, dict[str, Ways]]
# What an item says: field -> the text's mark -> the text.
Said = dict[str, dict[str, str]]
# Texts that are some document's, each with whose.
Stated = list[tuple[str, Ways]]

# A document there is no record of which: nobody kept to part of the data reads it.
UNKNOWN: Ways = [["document:"]]

_NAMES = ("label", "labels", "synonyms", "alt_labels", "services")
_SENTENCES = ("description", "meaning", "definition", "scope_note", "evidence")
# What a figure computes, part by part: a condition kept from a document's definition is what
# the document says as much as its sentence is.
CALCULATION = ("aggregation", "target_column", "filters", "time_column", "divide_by")
# And what a term holds a question to: the rows it points at, its definition read onto the
# catalog, and whether it is applied where a question does not say it.
_HELD_TO = ("refers", "structure", "default_scope", "default_filter")
# Neither names nor sentences: each part is what it is, and none is like another.
_RULES = frozenset({*CALCULATION, *_HELD_TO, "broader", "parameter", "kind_of"})
_CLEARED = {
    "clear_target": "target_column",
    "clear_time": "time_column",
    "clear_divide_by": "divide_by",
}
# Its words in other languages, written from its own: each of a form's a field of its own.
_FORMS = "i18n"
_FORM_FIELDS = ("label", "description", "synonyms")
# A figure as an analysis would have it, waiting beside it, and those turned down.
_PROPOSED, _DECLINED = "proposed", "declined"
# What of an item is its definition, which its evidence speaks of as one
# (application.knowledge.evidence.meanings).
DEFINING: dict[str, tuple[str, ...]] = {
    "metric": CALCULATION,
    "concept": ("description",),
    "relation_type": ("description",),
    "term": ("meaning",),
}

# What each kind of item says, by its fields.
FIELDS: dict[str, tuple[str, ...]] = {
    "table": ("label", "description"),
    "column": ("label", "description", "synonyms"),
    "metric": ("label", "description", "synonyms", *CALCULATION),
    "concept": ("label", "description", "synonyms", "broader"),
    "relation": ("label",),
    "relation_type": ("label", "description", "parameter"),
    "term": ("meaning", "synonyms", *_HELD_TO),
    "individual": ("description", "synonyms", "kind_of"),
    # `evidence`: what a person decided it on, in words.
    "meaning": ("labels", "alt_labels", "definition", "scope_note", "services", "evidence"),
}
# Of a change that writes an item: what the item is, what names it, and where its fields are.
_WRITES: dict[str, tuple[str, str, str]] = {
    "table.update": ("table", "table", ""),
    "metric.update": ("metric", "metric", ""),
    "term.add": ("term", "term", "term"),
    "term.update": ("term", "term", ""),
    "concept.add": ("concept", "name", ""),
    "concept.update": ("concept", "concept", ""),
    "relation_type.add": ("relation_type", "name", "relation"),
    "individual.add": ("individual", "name", "individual"),
    "meaning.link": ("meaning", "meaning", ""),
}
# And of one that takes an item out.
_TAKES_OUT = {
    "metric.remove": ("metric", "metric"),
    "term.remove": ("term", "term"),
    "concept.remove": ("concept", "concept"),
    "relation_type.remove": ("relation_type", "name"),
    "individual.remove": ("individual", "name"),
}
# The parts of a rule that hold a column to a value, by what they begin with.
_HOLDING = ("filters", "rows")
# How a condition compares, one way each: several values are no other way than one.
_COMPARES = {"=": "in", "!=": "not in"}
# How many ways there may be to one text.
_MOST_WAYS = 32
# Of more documents than this none is named beside what was written with them (`as_read`).
_MOST_READ = 64
# After the mark of a text a person wrote around a document's sentence: the rest of it is
# theirs. And before the letters of each sentence it quotes, as the document says it and as it
# is said there: once no item says it by itself, nothing else tells it where it is quoted next.
_AMONG, _QUOTES = "+", "="
# How many changes after an item is taken out another may be made in its place.
_IN_ITS_PLACE = 100
# A figure read at another threshold, or on another column, of the one named before it
# (core.knowledge.thresholds): its name says which.
_READING = re.compile(r"_at_\d+(?:_\d+)?$|_on_")


def target_of(kind: str, id_: str) -> str:
    """An item's name in the evidence: a term's however it is written."""
    return f"{kind}:{id_.strip().casefold() if kind == 'term' else id_}"


def mark(text: str) -> str:
    """What tells a text from another, whatever its spacing, case and punctuation."""
    return hashlib.sha256((plain(text) or text.strip()).encode()).hexdigest()[:20]


def _read(item: Any, name: str) -> Any:
    """A field of an item: of its model, or of the JSON it is stored as."""
    return item.get(name) if isinstance(item, Mapping) else getattr(item, name, None)


def _raw(change: Any) -> Mapping[str, Any]:
    return change if isinstance(change, Mapping) else change.model_dump(mode="json")


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, Mapping):
        for part in value.values():
            yield from _texts(part)
    elif isinstance(value, list | tuple):
        for part in value:
            yield from _texts(part)


def _parts(name: str, value: Any) -> dict[str, str]:
    """A field's texts by their marks: of a rule, each part it is made of, as it is (an
    operator is a mark of its own)."""
    if name not in _RULES:
        return {mark(text): text for text in _texts(value)}
    parts = (json.dumps(part, ensure_ascii=False) for part in _rule(name, value))
    return {hashlib.sha256(part.encode()).hexdigest()[:20]: part for part in parts}


def _rule(name: str, value: Any) -> Iterator[list[str]]:
    """A rule in parts. A condition is one for each value it holds its column to, so that one
    more is one more part; and conditions together are a part too, so that one taken out of
    them is another rule."""
    if value is None or value is False or value == "":
        return
    if name == "filters":
        yield from _together(["filters"], [p for f in value for p in _condition(["filters"], f)])
    elif name == "refers":
        rows: dict[str, list[list[str]]] = {}
        for r in value:
            table = _read(r, "table") or ""
            held = [_one(v) for v in _read(r, "values") or [""]]
            at = ["rows", table, _read(r, "column") or "", "in"]
            rows.setdefault(table, []).extend([*at, v] for v in held)
        for table, parts in rows.items():
            yield from _together(["rows", table], parts)
    elif name == "structure":
        yield from _together(["structure"], list(_structure(value)))
    elif isinstance(value, list | tuple):
        yield from ([name, _one(v)] for v in value)
    else:
        yield [name, _one(value)]


def _together(of: list[str], parts: list[list[str]]) -> Iterator[list[str]]:
    yield from parts
    if parts:
        said = json.dumps(sorted(parts), ensure_ascii=False)
        yield [*of, hashlib.sha256(said.encode()).hexdigest()[:20]]


def _condition(at: list[str], condition: Any) -> Iterator[list[str]]:
    """What a condition holds its column to, value by value; of one of no value, itself."""
    op = str(_read(condition, "op") or "").strip().lower()
    value = _read(condition, "value")
    values = value if isinstance(value, list | tuple) else [value]
    where = [*at, str(_read(condition, "column")), _COMPARES.get(op, op)]
    yield from ([*where, _one(v)] for v in values or [""])


def _structure(structure: Any) -> Iterator[list[str]]:
    """A definition read onto the catalog (model.DefinitionStructure) in parts: its
    conditions as what its term points at says them (concept_definitions.refers_of), and not
    what a relation is to, which is its item's to say and follows it when it is merged."""
    related = _read(structure, "related_rows") or []
    relations = _read(structure, "relations") or []
    conditions = [
        c for held in (structure, *related, *relations) for c in _read(held, "conditions") or []
    ]
    for c in conditions:
        yield from _condition(["rows", str(_read(c, "table"))], c)
    table = _read(structure, "table")
    if table and not any(_read(c, "table") == table for c in conditions):
        yield ["rows", table, "", "in", ""]
    for r in related:
        said = [_read(r, name) for name in ("table", "within_days", "time_column", "absent")]
        yield ["related", *(_one(v) for v in said)]
    for r in relations:
        yield ["relation", *(_one(_read(r, name)) for name in ("relation", "value", "op"))]
    for name in ("uses", "broader", "unmapped"):
        yield from ([name, _one(v)] for v in _read(structure, name) or [])


def _one(value: Any) -> str:
    if value is None or value is False:
        return ""
    if isinstance(value, str | int | float):
        return " ".join(str(value).split()).casefold()
    raw = value if isinstance(value, Mapping) else value.model_dump(mode="json")
    return json.dumps(raw, ensure_ascii=False, sort_keys=True)


def _same_value(document: str, written: str) -> bool:
    """Whether a condition written in the place of a document's holds its column to the
    document's value, however it compares it now."""
    one, other = json.loads(document), json.loads(written)
    return (
        one[0] in _HOLDING
        and len(one) == len(other) > 3
        and one[-1] != ""
        and (one[:-2], one[-1]) == (other[:-2], other[-1])
    )


def _form_texts(forms: Any) -> Said:
    """The words of an item's forms, not what is kept beside them (who wrote each, for what):
    those a form gives, by its language and what they are."""
    return {
        f"{_FORMS}.{lang}.{name}": _parts(name, _read(form, name))
        for lang, form in (forms or {}).items()
        for name in _FORM_FIELDS
        if _read(form, name) is not None
    }


def _language(name: str) -> str:
    """The language a field is of a form in: none of the item's own words."""
    parts = name.split(".")
    return parts[parts.index(_FORMS) + 1] if _FORMS in parts else ""


def _names_it(name: str) -> bool:
    return name.rpartition(".")[2] in _NAMES


def _says_of_it(name: str) -> bool:
    return name.rpartition(".")[2] in _SENTENCES


def _is_rule(name: str) -> bool:
    return name.rpartition(".")[2] in _RULES


def _beside(name: str) -> bool:
    """Whether a field is of what waits or was turned down beside the item, not of it."""
    return name.startswith((f"{_PROPOSED}.", f"{_DECLINED}."))


def _is_own(name: str) -> bool:
    """Whether a field is one of the item's own names and sentences, in its own language."""
    return not (_language(name) or _is_rule(name) or _beside(name))


def said(kind: str, item: Any) -> Said:
    """What an item says, by field: of a figure, what is proposed for it and was turned down
    too."""
    found = {name: _parts(name, _read(item, name)) for name in FIELDS[kind]}
    found |= _form_texts(_read(item, _FORMS))
    if kind == "meaning":
        found["evidence"] = _parts("evidence", _read(_read(item, "decision"), "evidence"))
    if kind == "metric":
        if (proposed := _read(item, _PROPOSED)) is not None:
            found |= {f"{_PROPOSED}.{name}": t for name, t in said(kind, proposed).items()}
        for name in CALCULATION:
            declined = [_parts(name, _read(d, name)) for d in _read(item, _DECLINED) or []]
            found[f"{_DECLINED}.{name}"] = {m: t for parts in declined for m, t in parts.items()}
    return {name: texts for name, texts in found.items() if texts}


def items(snapshot: Any) -> Iterator[tuple[str, str, Any]]:
    """Every item of the knowledge (a snapshot, or the JSON one is stored as) that has words:
    its name in the evidence, its kind and the item."""
    for table in _read(snapshot, "tables") or []:
        id_ = _read(table, "id")
        yield target_of("table", id_), "table", table
        for column in _read(table, "columns") or []:
            yield target_of("column", f"{id_}.{_read(column, 'name')}"), "column", column
    for kind, name, id_of in (
        ("metric", "metrics", "id"),
        ("concept", "concepts", "name"),
        ("relation", "concept_relations", "id"),
        ("relation_type", "relation_types", "name"),
        ("term", "terms", "term"),
        ("individual", "individuals", "name"),
        ("meaning", "meanings", "id"),
    ):
        for item in _read(snapshot, name) or []:
            yield target_of(kind, _read(item, id_of)), kind, item


def _generated(item: Any) -> list[str]:
    """The languages a model put an item's words in."""
    forms = _read(item, _FORMS) or {}
    return [lang for lang, form in forms.items() if _read(form, "origin") == "generated"]


def standing(snapshot: Any) -> Callable[[str], Said]:
    """What each item of the knowledge says, read when it is asked for."""
    index = {target: (kind, item) for target, kind, item in items(snapshot)}

    def of(target: str) -> Said:
        return said(*index[target]) if target in index else {}

    return of


def written(change: Any) -> tuple[str, Said] | None:
    """The item a change writes and what it says of it, by field: those it gives alone (one it
    leaves out is as it was, one it clears is empty). None of a change that writes no words of
    its own: what a proposal accepted or a concept merged leaves is the knowledge's (`heard`)."""
    raw = _raw(change)
    kind = raw.get("kind", "")
    if kind == "column.update":
        of, id_, body = "column", f"{raw['table']}.{raw['column']}", raw
    elif kind == "metric.add":
        of, id_, body = "metric", f"{raw['table']}.{raw['name']}", raw["definition"]
    elif kind == "form.set":
        return target_of(raw["target"], raw["id"]), _form_texts({raw["lang"]: raw})
    elif kind in _WRITES:
        of, id_of, inside = _WRITES[kind]
        body = raw[inside] if inside else raw
        id_ = body[id_of]
    else:
        return None
    given: Said = {
        name: _parts(name, body[name]) for name in FIELDS[of] if body.get(name) is not None
    }
    given |= {name: {} for flag, name in _CLEARED.items() if raw.get(flag)}
    given |= _form_texts(body.get(_FORMS))
    return target_of(of, id_), given


def either(one: Ways, other: Ways) -> Ways:
    """Stated by one and by the other: read by whoever reads either."""
    return [list(way) for way in dict.fromkeys(tuple(w) for w in (*one, *other))]


def both(one: Ways, other: Ways) -> Ways:
    """Made of the words of one and of the other: read by who reads both, no way asking for
    more than another does. Of too many ways to be told, by who reads every one of them."""
    ours, theirs = ({frozenset(way) for way in ways} for ways in (one, other))
    for ways, these, those in ((one, ours, theirs), (other, theirs, ours)):
        if all(way in those or any(less <= way for less in those) for way in these):
            return ways
    if len(ours) * len(theirs) <= _MOST_WAYS**2:
        made = {a | b for a in ours for b in theirs}
        least = [way for way in made if not any(less < way for less in made)]
        if len(least) <= _MOST_WAYS:
            return sorted(sorted(way) for way in least)
    return [sorted(frozenset().union(*ours, *theirs))]


def _marks(says: Said, of: Callable[[str], bool] = lambda _: True) -> set[str]:
    return {m for name, texts in says.items() if of(name) for m in texts}


def _whose(texts: Mapping[str, Ways], says: Said) -> dict[str, Ways]:
    """Whose each text of an item is that is a document's, by what is kept of it: and of its
    words in other languages, those its own were written from are (beside one that says what
    its own words do, which are somebody else's)."""
    held = dict(texts)
    written_from = [texts[m] for m in _marks(says, _is_own) if m in texts]
    if written_from:
        whose = reduce(both, written_from)
        own = _marks(says, lambda name: not _language(name) and not _beside(name))
        for m in _marks(says, lambda name: bool(_language(name))) - own:
            held[m] = both(texts[m], whose) if m in texts else whose
    return held


def _written_there(marked: Mapping[str, Ways], held: Mapping[str, Ways]) -> dict[str, Ways]:
    """The texts of `held` that are a document's whole, not a person's that quote one: what
    is written in the place of one is written from it."""
    return {m: ways for m, ways in held.items() if m + _AMONG not in marked}


def _documents(held: Mapping[str, Ways], says: Said, of: Callable[[str], bool]) -> Stated:
    """The texts of the fields `of` says that are a document's, each with whose."""
    return [
        (text, held[m])
        for name, texts in says.items()
        if of(name)
        for m, text in texts.items()
        if m in held
    ]


@dataclass
class _Gone:
    """What was said in a document's words and is not any more, each with whose it was: an
    item says it still, written elsewhere in it. Of one taken out, so does the one made in
    its place, and one of the very rule it was is that rule."""

    names: Stated = field(default_factory=list)
    sentences: Stated = field(default_factory=list)
    rules: Stated = field(default_factory=list)
    # Of one taken out: its rule, part by part, whose each part was, and which change it was.
    whole: set[str] = field(default_factory=set)
    whose: dict[str, Ways] = field(default_factory=dict)
    at: int = 0

    def add(self, held: Mapping[str, Ways], says: Said) -> None:
        self.names += _documents(held, says, _names_it)
        self.sentences += _documents(held, says, _says_of_it)
        self.rules += _documents(held, says, _is_rule)


class _Hearing:
    """The items as the changes of a version are made to them, one after another."""

    def __init__(
        self,
        words: Words,
        says: Callable[[str], Said],
        sentences: Callable[[], Sentences[Ways]] | None,
        told: list[tuple[str, Ways, bool]],
    ) -> None:
        """`sentences`: every one a document says, and `told`, what the changes say it does,
        each with whether it is a name, or another text no part of is told by itself."""
        self.words = {target: dict(texts) for target, texts in words.items()}
        # Each text an item said once in a document's words, wherever it is said now or not.
        self._once: dict[str, Ways] = {}
        for texts in words.values():
            for m, ways in texts.items():
                self._once[m] = either(self._once.get(m, []), ways)
        self.change = 0
        self._says = says
        self._sentences = sentences
        self._every: Sentences[Ways] | None = None
        self._told = told
        self._now: dict[str, Said] = {}
        self._gone: dict[str, _Gone] = {}
        self._out: deque[_Gone] = deque()

    def at(self, target: str) -> Said:
        """What an item says by now."""
        if target not in self._now:
            self._now[target] = {name: dict(texts) for name, texts in self._says(target).items()}
        return self._now[target]

    def gone(self, target: str) -> _Gone:
        return self._gone.setdefault(target, _Gone())

    def take_out(self, target: str) -> None:
        says, marked = self.at(target), self.words.get(target, {})
        held = _written_there(marked, _whose(marked, says))
        out = _Gone(at=self.change)
        out.add(held, says)
        out.whole = _marks(says, lambda name: _is_rule(name) and not _beside(name))
        out.whose = {m: held[m] for m in out.whole if m in held}
        self._out.append(out)
        self._told += [(text, ways, False) for text, ways in out.sentences]
        self._told += [(text, ways, True) for text, ways in out.names]
        self._now[target] = {}

    def _restated(self, text: str, beside: list[str]) -> tuple[Ways, dict[str, Ways]]:
        """Whose a text a person wrote is that says a document's sentence, of whatever item,
        and where it says it among their own, each one it quotes."""
        if self._sentences is None:
            return [], {}
        if self._every is None:
            self._every = self._sentences()
        while self._told:
            told, ways, name = self._told.pop()
            self._every.add(told, ways, name=name)
        again = self._every.restated(text, beside)
        told_by = [reduce(either, whose) for whose in again.whose]
        if (once := self._once.get(mark(text))) is not None:
            told_by.append(once)
        quoted = {f"{_QUOTES}{one}": reduce(either, whose) for one, whose in again.said.items()}
        return reduce(both, told_by) if told_by else [], quoted

    def merge(self, target: str, into: str) -> None:
        """One concept's names given to another (edit.ConceptMerge), each whose it was: a name
        either called its own is no document's alone."""
        says, there = self.at(target), self.at(into)
        held = _whose(self.words.get(target, {}), says)
        known = _marks(there, _names_it)
        marked = self.words.setdefault(into, {})
        names = {
            m: text
            for name, texts in says.items()
            if _is_own(name) and _names_it(name)
            for m, text in texts.items()
        }
        for m in names:
            if m not in held:
                marked.pop(m, None)
            elif m not in known:
                marked[m] = held[m]
            elif m in marked:
                marked[m] = either(marked[m], held[m])
        self.take_out(target)
        there["synonyms"] = {**there.get("synonyms", {}), **names}

    def settle(self, target: str, accepted: bool) -> None:
        """What waited beside a figure taken as the figure, or turned down."""
        says = self.at(target)
        given: Said = {name: {} for name in says if name.startswith(f"{_PROPOSED}.")}
        if accepted:
            given |= {name: says.get(f"{_PROPOSED}.{name}", {}) for name in FIELDS["metric"]}
        self.write(target, given, [])

    def write(self, target: str, given: Said, ways: Ways) -> None:
        """What a change says of an item, in the words of the documents of `ways` or a
        person's."""
        before = self.at(target)
        marked = self.words.setdefault(target, {})
        held = _whose(marked, before)
        known = _marks(before)
        still = _marks({**before, **given})
        dropped = {
            name: {m: t for m, t in before.get(name, {}).items() if m not in still}
            for name in given
        }
        if _documents(marked, dropped, _is_own):
            # Its words in another language outlive those they were written from.
            marked |= {
                m: held[m] for m in _marks(before, lambda n: bool(_language(n))) if m in held
            }
        gone, there_was = self.gone(target), _written_there(marked, held)
        gone.add(there_was, dropped)
        while self._out and self._out[0].at + _IN_ITS_PLACE < self.change:
            self._out.popleft()
        left = [gone, *self._out]
        # A sentence may be written from any of the item's, in any language.
        sentences = _documents(there_was, before, _says_of_it)
        sentences += [s for g in left for s in g.sentences]
        beside = [
            text
            for name, texts in before.items()
            if _says_of_it(name)
            for m, text in texts.items()
            if m not in held
        ]
        for name, texts in given.items():
            for m, text in texts.items():
                if ways:
                    # Several documents beside a list of names do not say which said which.
                    listed = [sorted({s for way in ways for s in way})]
                    said_by = listed if _names_it(name) else ways
                    marked.pop(m + _AMONG, None)
                    if m not in known:
                        marked[m] = said_by
                    elif m in held and not _names_it(name):
                        marked[m] = either(held[m], said_by)
                    continue
                if m in known:
                    if m in held:
                        marked[m] = held[m]
                    continue
                if _is_rule(name):
                    sources, alike = [r for g in left for r in g.rules], _same_value
                elif _names_it(name):
                    # From the one it takes the place of, or from what another language calls
                    # it: another name beside it is one of its own.
                    there = _language(name)
                    others = _documents(
                        held, before, lambda n, there=there: _names_it(n) and _language(n) != there
                    )
                    sources, alike = others + [n for g in left for n in g.names], names_alike
                else:
                    sources, alike = sentences, keeps
                for source, whose in sources:
                    if alike(source, text):
                        marked[m] = both(marked[m], whose) if m in marked else whose
                        marked.pop(m + _AMONG, None)
                if _says_of_it(name):
                    whose, quoted = self._restated(text, beside)
                    if quoted and m not in marked:
                        marked |= {m + _AMONG: whose, **quoted}
                    if whose:
                        marked[m] = both(marked[m], whose) if m in marked else whose
                if m in marked and not _is_rule(name):
                    # As it is said here, it is theirs too.
                    alone = _names_it(name) or m + _AMONG in marked
                    self._told.append((text, marked[m], alone))
            before[name] = dict(texts)
        # So is what says a document's words in another language, whoever put it so.
        whose_now = _whose(marked, before)
        self._told += [
            (text, whose_now[m], _names_it(name))
            for name, texts in before.items()
            if _language(name)
            for m, text in texts.items()
            if m in whose_now and m not in marked and m not in held
        ]
        rule = _marks(given, _is_rule)
        for out in self._out:
            if not ways and rule and rule == out.whole:
                marked |= {m: w for m, w in out.whose.items() if m not in known}


def heard(
    words: Words,
    says: Callable[[str], Said],
    changes: Iterable[tuple[Any, Ways]],
    sentences: Callable[[], Sentences[Ways]] | None = None,
) -> Words:
    """`words` once `changes` were made in order, each with the documents it is written in
    (none: a person's), to items that said what `says` tells of each before them. `sentences`:
    every sentence a document says (`said_by_documents`), read where a person writes one."""
    made = [(_raw(change), ways) for change, ways in changes]
    told = [
        (text, ways, _names_it(name))
        for raw, ways in made
        if ways and (wrote := written(raw)) is not None
        for name, texts in wrote[1].items()
        if not _is_rule(name)
        for text in texts.values()
    ]
    hearing = _Hearing(words, says, sentences, told)
    for hearing.change, (raw, ways) in enumerate(made):
        kind = raw.get("kind", "")
        if kind in _TAKES_OUT:
            of, id_of = _TAKES_OUT[kind]
            hearing.take_out(target_of(of, raw[id_of]))
        elif kind == "concept.merge":
            hearing.merge(target_of("concept", raw["concept"]), target_of("concept", raw["into"]))
        elif kind in ("proposal.accept", "proposal.reject"):
            hearing.settle(target_of("metric", raw["metric"]), kind == "proposal.accept")
        elif (wrote := written(raw)) is not None:
            hearing.write(*wrote, ways)
    return {target: texts for target, texts in hearing.words.items() if texts}


def sentences_of(change: Any) -> Iterator[str]:
    """What a change says of its item in sentences, in whatever language."""
    if (told := written(change)) is not None:
        for name, texts in told[1].items():
            if _says_of_it(name):
                yield from texts.values()


def said_by_documents(
    words: Words, snapshot: Any, waiting: Iterable[tuple[str, Ways]] = ()
) -> Sentences[Ways]:
    """Every sentence of the knowledge, a document's with whose it is, each name a document
    gave, and `waiting`, the documents' sentences of the changes that wait for review: what a
    sentence written anew may say again."""
    found: Sentences[Ways] = Sentences()
    for marked in words.values():
        for m, ways in marked.items():
            if m.startswith(_QUOTES):
                found.add(m.removeprefix(_QUOTES), ways)
    for target, kind, item in items(snapshot):
        says, marked = said(kind, item), words.get(target, {})
        whose = _whose(marked, says)
        for name, texts in says.items():
            if _is_rule(name) or _beside(name):
                continue
            for m, text in texts.items():
                if _says_of_it(name) or m in whose:
                    alone = _names_it(name) or m + _AMONG in marked
                    found.add(text, whose.get(m), name=alone)
    for text, ways in waiting:
        found.add(text, ways)
    return found


def followed(
    words: Words,
    says: Callable[[str], Said] | None,
    after: Any,
    *,
    made: bool = False,
    apart: Callable[[str, str], bool] = lambda target, m: False,
) -> Words:
    """`words` once a document's text stands in an item that did not say it before: its
    sentence, wherever it is written again; a name, where the item that had it has it no
    more. A form the model wrote says what its own item's words do, whatever else says the
    same. `says` tells what each item said before (None: not known, and taken as new).

    `made`: programs wrote it and no person's change (an analysis published), which name one
    thing after another (`_named_after`). `apart`: of an item's texts, those a person wrote,
    whose each sentence is `heard` tells."""
    if not words:
        return words
    here: dict[str, Said] = {}
    generated = set()
    for target, kind, item in items(after):
        here[target] = said(kind, item)
        generated |= {(target, lang) for lang in _generated(item)}
    stood = says or (lambda target: here.get(target, {}))
    whose = {target: _whose(texts, stood(target)) for target, texts in words.items()}
    marks: dict[str, list[str]] = {}
    for target, texts in whose.items():
        for m in texts:
            marks.setdefault(m, []).append(target)

    def moved_from(target: str, m: str) -> bool:
        # What an item of a kind not read here says now is not known: nothing left it.
        if target.partition(":")[0] not in FIELDS:
            return False
        if says is not None and m not in _marks(says(target)):
            return False
        return m not in _marks(here.get(target, {}))

    found = dict(words)
    for target, fields in here.items():
        before = None
        for name, texts in fields.items():
            if _is_rule(name) or (target, _language(name)) in generated:
                continue
            for m in texts:
                if m not in marks or m in found.get(target, {}):
                    continue
                if before is None:
                    before = _marks(says(target)) if says is not None else set()
                if m in before:
                    continue
                if _says_of_it(name) and apart(target, m):
                    continue
                for source in marks[m]:
                    if not _says_of_it(name) and not moved_from(source, m):
                        continue
                    held = dict(found.get(target, {}))
                    ways = whose[source][m]
                    held[m] = either(held[m], ways) if m in held else ways
                    found[target] = held
    if made and says is not None:
        _written_anew(found, says, here)
        _told_anew(found, says, here, generated)
    if made:
        _named_after(found, whose, says, here, apart)
    return found


def _written_anew(found: Words, says: Callable[[str], Said], here: dict[str, Said]) -> None:
    """A rule whose part a program wrote otherwise (what a figure is divided by, folded into
    another) is whose it was."""
    for target in [t for t in found if t in here]:
        held = dict(found[target])
        for name, texts in says(target).items():
            if not _is_rule(name) or _beside(name):
                continue
            now = here[target].get(name, {})
            gone = [held[m] for m in texts if m in held and m not in now]
            if gone:
                held |= {m: reduce(both, gone) for m in now if m not in texts and m not in held}
        found[target] = held


def _told_anew(
    found: Words,
    says: Callable[[str], Said],
    here: dict[str, Said],
    generated: set[tuple[str, str]],
) -> None:
    """An item's words in another language that a model wrote again say what its own do now:
    they are whose those are (`_whose`), where one of them was a document's before."""
    for target, lang in generated:
        if target not in found:
            continue
        there, before = here[target], says(target)
        now = _marks(there, lambda name, lang=lang: _language(name) == lang)
        if now == _marks(before, lambda name, lang=lang: _language(name) == lang):
            continue
        beside = _marks(there, lambda name, lang=lang: _language(name) != lang)
        found[target] = {m: w for m, w in found[target].items() if m not in now - beside}


def _read_of(target: str, known: Callable[[str], bool]) -> str | None:
    """The figure one is a reading of, by its name (`_READING`)."""
    for at in _READING.finditer(target):
        if known(base := target[: at.start()]):
            return base
    return None


def _named_after(
    found: Words,
    whose: Mapping[str, Mapping[str, Ways]],
    says: Callable[[str], Said] | None,
    here: dict[str, Said],
    apart: Callable[[str, str], bool],
) -> None:
    """What programs say of a figure in the names of others: a reading of one at another
    threshold is called by its name and computes what it does, one told apart from its
    namesake or counted to a day by its own, a rate by the role it is of. Of a name the
    figure's table says for itself, it is the table's word."""

    def stood(target: str) -> Said:
        return {**here.get(target, {}), **(says(target) if says is not None else {})}

    named: Names[tuple[str, Ways]] = Names()
    for target, texts in {**whose, **found}.items():
        for name, said_ in stood(target).items():
            if _names_it(name) and not _language(name) and not _beside(name):
                for m, text in said_.items():
                    if m in texts:
                        named.add(text, (target, texts[m]))
    tables: dict[str, list[str]] = {}

    def said_plainly(table: str, name: str) -> bool:
        """Whether the figure's table says the name where no document put it."""
        if table not in tables:
            of = [t for t in here if t == f"table:{table}" or t.startswith(f"column:{table}.")]
            if says is not None:
                of += [t for t in here if t.startswith(f"metric:{table}.") and says(t)]
            tables[table] = [
                text
                for t in of
                for name_, texts in (says(t) if t.startswith("metric:") else here[t]).items()
                if not _is_rule(name_) and not _language(name_)
                for m, text in texts.items()
                if m not in whose.get(t, {}) and m not in found.get(t, {})
            ]
        return any(says_name(name, text) for text in tables[table])

    for target, fields in here.items():
        if not target.startswith("metric:"):
            continue
        before = _marks(says(target)) if says is not None else set()
        table = target.removeprefix("metric:").rpartition(".")[0]
        base = _read_of(target, lambda t: t in here or t in whose) if not before else None
        held = dict(found.get(target, {}))
        theirs = found.get(base, whose.get(base, {})) if base else {}
        if base and theirs:
            of_base = stood(base)
            for rule in (_is_rule, lambda name: name == "label"):
                ways = [theirs[m] for m in _marks(of_base, rule) if m in theirs]
                if ways:
                    held |= {
                        m: reduce(both, ways)
                        for m in _marks(fields, rule)
                        if m not in held and not apart(target, m)
                    }
        for name, texts in fields.items():
            if _is_rule(name) or _language(name):
                continue
            for m, text in texts.items():
                if m in held or m in before or apart(target, m):
                    continue
                ways = [
                    w
                    for called, (source, w) in named.said_in(text)
                    if source in (target, base) or not said_plainly(table, called)
                ]
                if ways:
                    held[m] = reduce(both, ways)
        if held:
            found[target] = held


def recounted(
    snapshot: Any, whose: Callable[[Any], Ways], waiting: Callable[[], Stated] = list
) -> Words:
    """`Words` of a version that keeps none, read again from every change its knowledge
    records (KnowledgeSnapshot.edits), each with the documents `whose` says it is written in,
    beside those that wait now (said_by_documents). What an item said before its first change
    is not told by them: a document's change that repeats an analysis's own words is taken to
    have said them first."""
    made = [(e, whose(e)) for e in _read(snapshot, "edits") or []]
    proposed = cache(waiting)
    wrote = {
        (told[0], m)
        for change, ways in made
        if not ways and (told := written(change)) is not None
        for m in _marks(told[1])
    }

    def again(known: Words) -> Words:
        return heard({}, lambda _: {}, made, lambda: said_by_documents(known, snapshot, proposed()))

    found = again({})
    if wrote and any(_generated(item) for _, _, item in items(snapshot)):
        # No change says what a model put a document's words in another language as, which a
        # person may have written elsewhere: known once whose the item's own are is.
        found = again(found)
    return followed(found, None, snapshot, made=True, apart=lambda t, m: (t, m) in wrote)


def unrecorded(snapshot: Any) -> Words:
    """`Words` of a version of which nothing tells whose its changes were: each text one ever
    wrote is a document's nobody can name. What an analysis found of the data is not one."""
    return recounted(snapshot, lambda _: UNKNOWN)


def renamed(words: Words, before: Any, after: Any) -> Words:
    """`words` of knowledge whose items were given other ids and nothing else (an identifier
    migration): each text at the item it is of now, and a part of a rule that names one by
    its id as it is written now."""
    if not words:
        return words
    was, now = list(items(before)), list(items(after))
    if [kind for _, kind, _ in was] != [kind for _, kind, _ in now]:
        raise ValueError("The knowledge was changed beside its identifiers")
    found: Words = {}
    for (old, kind, one), (new, _, other) in zip(was, now, strict=True):
        if old not in words:
            continue
        says, said_now = said(kind, one), said(kind, other)
        again = {
            m: written_now
            for name, texts in says.items()
            if len(texts) == len(said_now.get(name, {}))
            for m, written_now in zip(texts, said_now[name], strict=True)
        }
        found[new] = {again.get(m, m): ways for m, ways in words[old].items()}
    return found


def spoken(words: Words, snapshot: Any) -> Words:
    """`words` of what the knowledge's items say now: what one said once, and each sentence
    quoted in it, is not read with it."""
    here = {t: _marks(said(kind, item)) for t, kind, item in items(snapshot) if t in words}
    found = {t: {m: w for m, w in words[t].items() if m in texts} for t, texts in here.items()}
    return {target: texts for target, texts in found.items() if texts}


def read_in(words: Words, targets: Iterable[str], already: Iterable[str] = ()) -> set[str]:
    """What of the documents is read with these items (all of `words`: a model given the whole
    of the knowledge): of each text of theirs that is a document's, the sources of one way to
    it, of several one `already` read."""
    read = set(already)
    each = [ways for target in targets for ways in words.get(target, {}).values() if ways]
    for ways in sorted(each, key=len):
        if not any(read.issuperset(way) for way in ways):
            read |= set(min(ways, key=len))
    return read


def as_read(read: Iterable[str]) -> list[str]:
    """What a model had read of the documents, as it is kept beside what it wrote then: its
    reader reads all of it. More than are worth naming beside each text are one nobody can
    name (`UNKNOWN`): who may read them all reads every document, or nearly."""
    found = sorted(set(read))
    return found if len(found) <= _MOST_READ else list(UNKNOWN[0])


def unread(words: Mapping[str, Mapping[str, Ways]], target: str, reads: Callable[[str], bool]):
    """The marks of an item's texts that are not theirs to read who reads what `reads` says."""
    return frozenset(
        m
        for m, ways in words.get(target, {}).items()
        if not any(all(map(reads, way)) for way in ways)
    )


def without(kind: str, item: Any, hidden: frozenset[str]) -> Any | None:
    """An item without the texts of `hidden`: a name falls back to what the knowledge calls it
    by, and its forms in other languages, written from the words left out, go with them. None
    where what is left out is what it is: a term's meaning, a part of what a figure computes.
    A term a part of whose rule is left out holds a question to none of it, and says what it
    means still."""
    if not hidden:
        return item
    says = said(kind, item)
    out = {name for name, texts in says.items() if not hidden.isdisjoint(texts)}
    if not out:
        return item
    own = {name for name in out if not _beside(name)}
    if "meaning" in own or own & set(CALCULATION):
        return None
    update: dict[str, Any] = {}
    if kind == "metric":
        # What waits beside it is written from it.
        declined = [
            d
            for d in item.declined
            if all(hidden.isdisjoint(_parts(name, _read(d, name))) for name in CALCULATION)
        ]
        update = {_PROPOSED: None, "proposed_by": None, _DECLINED: declined}
    if any(_is_own(name) for name in own):
        update[_FORMS] = {}
        if "unknown_forms" in type(item).model_fields:
            update["unknown_forms"] = {}
    elif unread_in := {_language(name) for name in own if _language(name)}:
        update[_FORMS] = {lang: f for lang, f in item.i18n.items() if lang not in unread_in}
    for name in own:
        if name == "evidence":
            left = _left(name, item.decision.evidence, hidden)
            update["decision"] = item.decision.model_copy(update={"evidence": left})
        elif not _language(name) and name not in _HELD_TO:
            update[name] = _left(name, getattr(item, name), hidden)
    if own & set(_HELD_TO):
        update |= _held_to_less(item, hidden, own)
    if not update.get("label", "x"):
        # A column's or a table's name is shown where it has no label.
        update["label"] = "" if kind in ("table", "column", "relation") else item.name
    return item.model_copy(update=update)


def _held_to_less(term: Any, hidden: frozenset[str], out: set[str]) -> dict[str, Any]:
    """A term's rule without what is not theirs to read: the whole of it where it was defined
    in parts, or what it says of a table where it points at several. What is left of a rule
    counts other rows than the rule does."""
    refers = [
        r
        for r in term.refers
        if hidden.isdisjoint(_parts("refers", [o for o in term.refers if o.table == r.table]))
    ]
    if term.structure is not None and out & {"structure", "refers"}:
        refers = []
    return {
        "refers": refers,
        **({"structure": None} if out & {"structure", "refers"} else {}),
        "default_scope": term.default_scope and bool(refers) and "default_scope" not in out,
        "default_filter": term.default_filter and bool(refers) and "default_filter" not in out,
    }


def _left(name: str, value: Any, hidden: frozenset[str]) -> Any:
    if name in _RULES:
        if isinstance(value, list):
            return [v for v in value if hidden.isdisjoint(_parts(name, [v]))]
        return None
    if isinstance(value, str):
        return "" if mark(value) in hidden else value
    if isinstance(value, Mapping):
        kept = {k: _left(name, v, hidden) for k, v in value.items()}
        return {k: v for k, v in kept.items() if v}
    return [v for v in value if mark(v) not in hidden]
