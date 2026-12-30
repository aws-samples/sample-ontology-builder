"""The spec's reason, and its question back, as a person reads them: the model writes them in the
spec's own words (`period_relative(yesterday)`, `rows_in`, raw table names), and the person never
sees those.

What is a spec's word is a closed set, each part derived, never listed: the QuerySpec
schema's field names and its values written as code (last_n_days), walked from the pydantic
models (a new one is covered as it is added); the names the question is sent with
(intent.PAYLOAD_KEYS); and the keys of the catalog the model reads (newest_data). The text
is rewritten from what the spec resolved:
- a gloss in parentheses that is only such words (`집계(over)한`, `(after=1, grain=day)`)
  is taken out: the words before it already say it. What a function is given is no gloss:
  `max(1, tenure_days/365)` without its column is another formula;
- `period_relative(…)` and a relative period's kind (last_n_days) are the days the spec
  resolved, `data_until` and `today` are said;
- a table or column named as the catalog has it is its label, and so is a name of several words
  in another of the catalog's languages, whose words are never the spec's ("Invoice count");
- a sentence that still names a field of the spec is dropped whole, so what is left is
  sentences as the model wrote them.
Code values (GOOGLE_PLAY) are the data's own and stay.

A question back (shown_clarification) is said by the same labels, its sentences all kept:
each table or column the model named in it is its label, said once (`기록된 일수
(devices.day)`: 기록된 일수 (기록 일수)). It asks every word the answer still needs at once,
so it runs longer than a reason does and is never cut where a reason is (MOST_ASKED,
notes.MOST_SHOWN): what the person does not see asked is not answered.
"""

import contextlib
import json
import re
import typing
from functools import cache

from pydantic import BaseModel
from sqlglot.dialects.trino import Trino

from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot, TermRef
from core.query.asked_words import READER
from core.query.intent import PAYLOAD_KEYS, fitted_catalog
from core.query.notes import plain
from core.query.over_columns import INNER_NAME
from core.query.sentences import without
from core.query.spec import Clarification, Option, QuerySpec, RelativePeriod

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
# A word of code: a name, dotted or not, not inside another word.
# A word joined to another by a dash is a value's part ("license-name-0002"), no name.
_TOKEN = re.compile(rf"(?<![A-Za-z0-9_.\-]){_IDENT}(?![A-Za-z0-9_\-])")
# A value written as such: quoted, or an identifier with digits joined by dashes. Never
# said in other words.
_LITERAL = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|(?<![\w-])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+(?![\w-])")
_PAREN = re.compile(r"\(([^()]*)\)")
_CALL = re.compile(rf"(?<![A-Za-z0-9_.])({_IDENT})\(([^()]*)\)")
# The name a parenthesis is written against, as a call's is.
_CALLED = re.compile(rf"(?<![A-Za-z0-9_.])({_IDENT})$")
# What a gloss may hold besides names: values given to them, numbers, and the joints.
_GLOSS_REST = re.compile(r"""=\s*('[^']*'|"[^"]*"|[^\s,)]+)|[\d\s,/·:~+\-'"=]|등|및|와|과""")
# A value given to a name in a gloss.
_VALUE_GIVEN = re.compile(r"""=\s*('[^']*'|"[^"]*"|[^\s,)]+)""")
_KEY = re.compile(r"[a-z][a-z0-9_]*")
# A question back is shown whole: past this many characters it is no question of a person's.
MOST_ASKED = 4000

_SAID = {
    "ko": {"data_until": "데이터가 있는 마지막 날", "today": "오늘"},
    "ja": {"data_until": "データがある最後の日", "today": "今日"},
    "en": {"data_until": "the last day with data", "today": "today"},
}


@cache
def spec_words() -> frozenset[str]:
    """Every field name of the QuerySpec's models, its values written as code (with an
    underscore: a plain value, `event`, reads as a word), and the names its question is
    sent with."""
    words: set[str] = set(PAYLOAD_KEYS)

    def walk(model: type[BaseModel], seen: frozenset[type]) -> None:
        for name, field in model.model_fields.items():
            words.add(name)
            for arg in _types(field.annotation):
                if isinstance(arg, str) and "_" in arg:
                    words.add(arg)
                if isinstance(arg, type) and issubclass(arg, BaseModel) and arg not in seen:
                    walk(arg, seen | {arg})

    walk(QuerySpec, frozenset({QuerySpec}))
    return frozenset(words)


@cache
def function_names() -> frozenset[str]:
    """The names SQL calls functions by, as its grammar has them (MAX, ROUND)."""
    return frozenset(name.upper() for name in Trino.Parser.FUNCTIONS)


@cache
def relative_kinds() -> frozenset[str]:
    """The kinds a relative period is written as (RelativePeriod.relative)."""
    return frozenset(
        a for a in _types(RelativePeriod.model_fields["relative"].annotation) if isinstance(a, str)
    )


def catalog_words(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    """The keys of the catalog the model reads for this snapshot, as it is sent: its own
    words (lower snake case), not the data's codes it keys values by (NRU, GOOGLE_PLAY).
    Fitting the catalog takes a tenth of a second on a large one: kept per version (and
    the tables a member's scope leaves)."""
    key = (snapshot.project_id, snapshot.version, tuple(t.id for t in snapshot.tables))
    if key not in _CATALOG_WORDS:
        if len(_CATALOG_WORDS) >= 16:
            _CATALOG_WORDS.pop(next(iter(_CATALOG_WORDS)))
        _CATALOG_WORDS[key] = _catalog_keys(snapshot)
    return _CATALOG_WORDS[key]


_CATALOG_WORDS: dict[tuple[str, int, tuple[str, ...]], frozenset[str]] = {}


def _catalog_keys(snapshot: KnowledgeSnapshot) -> frozenset[str]:
    keys: set[str] = set()

    def walk(value: object) -> None:
        if isinstance(value, dict):
            keys.update(k for k in value if isinstance(k, str) and _KEY.fullmatch(k))
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    for block in fitted_catalog(snapshot).blocks():
        text = block.get("text", "") if isinstance(block, dict) else ""
        start = text.find("{")
        if start >= 0:
            with contextlib.suppress(ValueError):
                walk(json.loads(text[start:]))
    return frozenset(keys)


def _types(annotation: object) -> list[object]:
    """What a field's type is made of: its models and the values of its Literals."""
    args = typing.get_args(annotation)
    if not args:
        return [annotation]
    return [t for a in args for t in _types(a)]


def _as_code(token: str) -> bool:
    """Whether a name is written as code is, and no word of an English sentence is."""
    return "_" in token or "." in token


def _language(text: str) -> str:
    # A local name in a sentence does not choose the language of the explanation.
    # Outside a question there is no reader, even though READER defaults to Korean.
    reader = READER.get(None)
    if reader in _SAID:
        return reader
    if re.search("[ぁ-んァ-ン]", text):
        return "ja"
    return "ko" if re.search("[가-힣]", text) else "en"


def _shown(item, snapshot: KnowledgeSnapshot, language: str | None) -> str:
    """An item's label as said in `language`: its own in the base language (or none
    given), its form in another; none there, its catalog name, never base-language words
    in a sentence the model already wrote in the reader's language."""
    if language and language != snapshot.base_language:
        form = item.i18n.get(language)
        return form.label if form and form.label else item.name
    return item.label or item.name


def _labels(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, language: str | None = None
) -> dict[str, str]:
    """The catalog's names as the model may write them, each to its label: a table by its
    id or name, a column by table.column (with or without its database), a metric by its
    id or name; a column or a metric by its name alone when all of that name read the same."""

    def display(item) -> str:
        return _shown(item, snapshot, language)

    named: dict[str, str] = {}
    bare: dict[str, set[str]] = {}
    for metric in snapshot.metrics:
        named.setdefault(metric.id, display(metric))
        bare.setdefault(metric.name, set()).add(display(metric))
    for table in snapshot.tables:
        for key in (table.id, table.name):
            named.setdefault(key, display(table))
        for column in table.columns:
            label = display(column)
            named.setdefault(f"{table.id}.{column.name}", label)
            named.setdefault(f"{table.name}.{column.name}", label)
            bare.setdefault(column.name, set()).add(label)
    for name, labels in bare.items():
        if len(labels) == 1:
            named.setdefault(name, next(iter(labels)))
    # A metric the spec measures is the one its name means here, of those so named.
    by_id = {m.id: m for m in snapshot.metrics}
    for measure in spec.measures:
        metric = by_id.get(measure.metric or "")
        if metric is not None:
            named[metric.name] = display(metric)
    return named


def _catalog_names(snapshot: KnowledgeSnapshot) -> set[str]:
    names = {m.name for m in snapshot.metrics}
    for table in snapshot.tables:
        names |= {table.name, *(c.name for c in table.columns)}
    return names


def _named_in_words(text: str, snapshot: KnowledgeSnapshot, language: str) -> list[tuple[str, str]]:
    """The names of several words that the text calls something of the catalog by, in any of the
    catalog's languages ("Invoice count"), the longest first, each with the reader's name for it.
    One with none in the reader's language, or that names two things, is as it is written."""
    folded = text.casefold()
    called: dict[str, set[str]] = {}
    columns = (c for t in snapshot.tables for c in t.columns)
    for item in (*snapshot.metrics, *snapshot.tables, *columns):
        labels = {snapshot.base_language: item.label}
        labels |= {of: form.label for of, form in item.i18n.items()}
        for name in labels.values():
            if name and " " in name.strip() and name.casefold() in folded:
                called.setdefault(name, set()).add(labels.get(language) or name)
    return [
        (name, next(iter(said)) if len(said) == 1 else name)
        for name, said in sorted(called.items(), key=lambda x: (-len(x[0]), x[0]))
    ]


def _period(spec: QuerySpec) -> str:
    if spec.period is None:
        return ""
    start, end = spec.period.start.isoformat(), spec.period.end.isoformat()
    return start if start == end else f"{start}~{end}"


def shown_reason(reason: str, spec: QuerySpec, snapshot: KnowledgeSnapshot) -> str:
    """The reason in the person's words: see the module."""
    text = plain(reason)
    if not text:
        return ""
    lang = _language(text)
    labels = _labels(snapshot, spec, lang)
    # A name the catalog holds is the data's, even one the spec also has (reason, base_dt).
    words = (spec_words() | catalog_words(snapshot)) - _catalog_names(snapshot)

    def is_word(token: str) -> bool:
        # A spec's word, unless the catalog names something so; in English a plain word
        # is a word of the sentence unless it is written as code.
        if token in labels:
            return False
        if INNER_NAME.fullmatch(token):
            return True
        # QuerySpec.filters, top.n: a dotted name with a part of the spec's is the spec's.
        parts = token.split(".")
        if not any(p in words or p == "QuerySpec" for p in parts):
            return False
        return lang != "en" or _as_code(token)

    def said_in_words(item: str) -> bool:
        # An English gloss of words of its own, "minimum of 12 per lot", is no name of the table
        # `lot`. One with a name as it is stored, which the reader has no other for, is code.
        tokens = _TOKEN.findall(_VALUE_GIVEN.sub("", item))
        return any(t not in labels and t not in words and not _as_code(t) for t in tokens) and all(
            labels.get(t, t) != t for t in tokens if _as_code(t)
        )

    def code(item: str) -> bool:
        # Only names of the spec's or the catalog's, the values given them and joints.
        tokens = _TOKEN.findall(item)
        if not any(is_word(t) or t in labels for t in tokens):
            return False
        if lang == "en" and said_in_words(item):
            return False
        return not _GLOSS_REST.sub("", _TOKEN.sub("", item))

    def gloss(match: re.Match[str]) -> str:
        # Of what the parentheses hold, the code goes; the words stay, in them.
        items = [i for i in re.split(r"\s*,\s*", match.group(1)) if i.strip()]
        called = _CALLED.search(match.string, 0, match.start())
        if (
            called
            and called.group(1).upper() in function_names()
            and not any(is_word(t) for t in _TOKEN.findall(match.group(1)))
        ):
            return match.group(0)
        rest = [i for i in items if not code(i)]
        if len(rest) == len(items):
            return match.group(0)
        return f"({', '.join(rest)})" if rest else ""

    # The words of a name are none of the spec's: "Invoice count" names a metric, not a count.
    names: list[str] = []
    for name, theirs in _named_in_words(text, snapshot, lang):

        def keep(match: re.Match[str], theirs: str = theirs) -> str:
            same = match.group(0).casefold() == theirs.casefold()
            names.append(match.group(0) if same else theirs)
            return f"\x00{len(names) - 1}\x00"

        text = re.sub(rf"(?i)(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", keep, text)

    text = _PAREN.sub(gloss, text)

    period = _period(spec)

    def call(match: re.Match[str]) -> str:
        name, args = match.group(1), match.group(2)
        if name == "period_relative" and period:
            return period
        if name in _SAID[lang]:
            return f"{_SAID[lang][name]}({args})" if args else _SAID[lang][name]
        return match.group(0)

    text = _CALL.sub(call, text)

    def said_word(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in labels or (lang == "en" and "_" not in token):
            return token
        if token in relative_kinds() and token != "today" and period:
            return period
        return _SAID[lang].get(token, token)

    text = _TOKEN.sub(said_word, text)
    # What still names a field of the spec is not said: its sentence goes, whole.
    kept = without(text, lambda s: any(is_word(t) for t in _TOKEN.findall(s)))

    # The catalog's names last, so a label is never read as a spec's word.
    def called(match: re.Match[str]) -> str:
        # In English a plain word is the sentence's own: "each sale", where a table is `sale`.
        token = match.group(0)
        return token if lang == "en" and not _as_code(token) else labels.get(token, token)

    said = _TOKEN.sub(called, kept)
    said = re.sub("\x00([0-9]+)\x00", lambda m: names[int(m.group(1))], said)
    # A label beside the gloss it was written with says it once: 매출액(매출액).
    said = re.sub(r"([^\s(]+(?: [^\s(]+)*)\(\1\)", r"\1", said)
    said = re.sub(r"\s{2,}", " ", said)
    said = re.sub(r"\s+([,.)])", r"\1", said)
    return said.strip()


# What a gloss keeps once its names are out: no joint left at either end.
_JOINTS = " ,·:=/"
_GLOSS_OR_NAME = re.compile(rf"\((?P<gloss>[^()]*)\)|{_TOKEN.pattern}")


# An option's name and what it says of itself: a line to pick it by.
MOST_OF_AN_OPTION = 500


def _by_labels(text: str, labels: dict[str, str], most: int = MOST_OF_AN_OPTION) -> str:
    """`text` with each catalog name in it said by its label, once: in a gloss a name is its
    label unless the words beside it say that label already (`충전 사이클 (devices.
    charge_cycles)`: 충전 사이클 (충전 횟수); `단말 상태 (device_state: Enrolled)`: 단말 상태
    (Enrolled)), and in the words it is its label. In English words a plain word is the
    sentence's own, so only a name written as code (a dot or an underscore in it) is a
    name there; a gloss is names wherever it is. At most `most` characters of it."""
    text = plain(text, most)
    # Literal values kept aside as they are, put back after the names are said.
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    text = _LITERAL.sub(keep, text)
    english = _language(text) == "en"
    beside = re.sub(r"\s", "", _PAREN.sub("", text))

    def gloss(match: re.Match[str]) -> str:
        if not any(t in labels for t in _TOKEN.findall(match.group("gloss"))):
            return match.group(0)

        def said(name: re.Match[str]) -> str:
            token = name.group(0)
            if token not in labels:
                return token
            # Said already: the label, or its words before a gloss of its own (`(분)`).
            label = labels[token]
            forms = {re.sub(r"\s", "", t) for t in (label, _PAREN.sub("", label))} - {""}
            return "" if any(f in beside for f in forms) else label

        left = _TOKEN.sub(said, match.group("gloss"))
        left = re.sub(r"\s*([:=])\s*(?=[,·/]|$)|^\s*[:=]\s*", "", left)
        left = re.sub(r"\s*,\s*(?=,)", "", left).strip(_JOINTS)
        return f"({left})" if left else ""

    def name(match: re.Match[str]) -> str:
        if match.group("gloss") is not None:
            return gloss(match)
        token = match.group(0)
        if token not in labels or (english and not ({".", "_"} & set(token))):
            return token
        return labels[token]

    if not beside:  # a gloss alone is what the label says: its names are said, not dropped
        text = text.strip().removeprefix("(").removesuffix(")")
    # One pass, left to right: a label put in is never read again as a name.
    said = _GLOSS_OR_NAME.sub(name, text)
    said = re.sub(r"([^\s(]+(?: [^\s(]+)*)\s?\(\1\)", r"\1", said)
    said = re.sub(r"\(\s*\)", "", said)
    said = re.sub(r"\s{2,}", " ", said)
    said = re.sub(r"\s+([,.)])", r"\1", said).strip()
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], said)


def _referred(snapshot: KnowledgeSnapshot, refs: list[TermRef], language: str) -> str:
    """What an option refers to, in labels: a column's label and its values, a table's."""
    said = []
    for ref in refs:
        if ref.table and ref.column:
            column = next(
                (c for c in snapshot.table(ref.table).columns if c.name == ref.column), None
            )
            named = _shown(column, snapshot, language) if column else ref.column
        elif ref.table:
            named = _table(snapshot, ref.table, language)
        else:
            named = ""
        values = ", ".join(ref.values)
        said.append(f"{named} ({values})" if named and values else named or values)
    return " · ".join(s for s in said if s)


def _table(snapshot: KnowledgeSnapshot, table_id: str, language: str) -> str:
    """A table's short label (labels.table_label), its form in another language."""
    table = snapshot.table(table_id)
    if language != snapshot.base_language and (form := table.i18n.get(language)) and form.label:
        return form.label
    return table_label(snapshot, table_id)


def shown_clarification(
    clarification: Clarification, spec: QuerySpec, snapshot: KnowledgeSnapshot
) -> Clarification:
    """The spec's question back as a person reads it: its question and each option's label
    and description with every table or column named by its label (_by_labels); a column
    named alone by a name tables share is the label of the one the option refers to. An
    option whose label says nothing then is named by what it refers to; two that read the
    same are told apart by their tables. What an option refers to (`refers`, the ids) is
    kept as given: the answer chosen is learned from it (terms.term_from_option)."""
    known = {t.id for t in snapshot.tables}
    # In the reader's language (answer.answer sets it), as the model wrote the question.
    language = READER.get()
    labels = _labels(snapshot, spec, language)

    def of(refs: list[TermRef]) -> dict[str, str]:
        own = dict(labels)
        for table in dict.fromkeys(r.table for r in refs if r.table in known):
            own.update(
                {c.name: _shown(c, snapshot, language) for c in snapshot.table(table).columns}
            )
        return own

    shown: list[Option] = []
    for option in clarification.options:
        own = of(option.refers)
        label = _by_labels(option.label, own) or _referred(snapshot, option.refers, language)
        shown.append(
            option.model_copy(
                update={"label": label, "description": _by_labels(option.description, own)}
            )
        )
    said = [o.label for o in shown]
    for i, option in enumerate(shown):
        tables = [r.table for r in option.refers if r.table in known]
        if said.count(option.label) > 1 and tables:
            told = f"{option.label} ({_table(snapshot, tables[0], language)})"
            shown[i] = option.model_copy(update={"label": told})
    return clarification.model_copy(
        update={
            # The question names what its options refer to, all of them.
            "question": _by_labels(
                clarification.question,
                of([r for o in clarification.options for r in o.refers]),
                MOST_ASKED,
            ),
            "options": shown,
        }
    )
