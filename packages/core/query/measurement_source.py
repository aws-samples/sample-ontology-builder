"""Bind an ad hoc aggregate to the observation its operand comes from.

Only a simple numeric column or a single mapped category can be moved together with its
row source. Equal names and equal value sets identify alternatives, never a winner. The
person can name a physical source directly. For natural language, review just these
alternatives against the person's words and require a quote identifying the selected
owner. The normal planner still resolves the grouping and applies its row policies.
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.bedrock import SHORT_ANSWER_TOKENS, tokens_of
from core.knowledge.json_columns import field_columns
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.sql import is_number
from core.outside_errors import error_code, sdk_failed
from core.prompts import text
from core.query.asked_words import asked
from core.query.context import ContextTooLarge, ModelBusy, converse_within
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import join_path
from core.query.requested_service import requested_service
from core.query.service_choice import person_words
from core.query.spec import Clarification, Expression, Mapped, Measure, Option, QuerySpec
from core.query.told_parts import in_hand
from core.query.words import is_word_of
from core.untrusted import BLOCK


def _name(word: str) -> str:
    return " ".join(word.replace("_", " ").casefold().split())


@dataclass(frozen=True)
class Source:
    table: TableKnowledge
    column: ColumnKnowledge
    parent: str
    names: frozenset[str]

    @property
    def path(self) -> str:
        return f"{self.table.name}.{self.column.name}"

    def shown(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "table_label": self.table.label,
            "row": self.table.grain,
            "row_key": self.table.key_columns,
            "field": self.column.label,
            "source_description": self.column.source_description[:500],
            "description": self.column.description[:500],
            "unit": self.column.unit,
        }

    def owner_words(self) -> set[str]:
        # Do not accept the common field name or the common enum values as an owner.
        return {
            w
            for value in (self.table.name, self.table.label, self.parent)
            for w in re.findall(r"[^\W_]+", _name(value))
            if len(w) >= 2
        }


@dataclass(frozen=True)
class Collision:
    index: int
    measure: Measure
    written: Source
    choices: tuple[Source, ...]
    names: frozenset[str]
    words: tuple[str, ...]
    picked: str = ""
    solitary: bool = False
    current_reply: str = ""

    def asking(self) -> Clarification:
        return Clarification(
            term=self.measure.label,
            question=asked("measurement_source", word=self.measure.label, options=""),
            options=[
                Option(
                    label=s.path,
                    description=s.table.grain,
                    meaning=s.path,
                    refers=[TermRef(table=s.table.id, column=s.column.name)],
                )
                for s in self.choices
            ],
        )

    def moved(self, choice: Source) -> Measure:
        update: dict[str, Any] = {"table": choice.table.id}
        if self.measure.expression is None:
            update["column"] = choice.column.name
        else:
            mapping = self.measure.expression.mapped
            assert mapping is not None
            update["expression"] = Expression(
                mapped=mapping.model_copy(
                    update={"table": choice.table.id, "column": choice.column.name}
                )
            )
        return self.measure.model_copy(update=update)


def _operand(measure: Measure) -> tuple[str, str, Mapped | None] | None:
    # Refuse population-dependent fields (filters, windows, published metrics, etc.);
    # an added Measure field must be understood before such a measure may be rebound.
    simple = {"table", "column", "expression", "aggregation", "label", "decimals"}
    if (
        measure.aggregation not in ("avg", "min", "max", "sum")
        or not measure.table
        or measure.model_dump(exclude_defaults=True, exclude=simple)
    ):
        return None
    if measure.column and measure.expression is None:
        return measure.table, measure.column, None
    expression = measure.expression
    if expression is None or expression.held or measure.column:
        return None
    mapped = expression.mapped
    if mapped is None or mapped.table != measure.table or mapped.via:
        return None
    return measure.table, mapped.column, mapped


def _sources(snapshot: KnowledgeSnapshot, tables: set[str]) -> list[Source]:
    found = []
    for table in snapshot.tables:
        if table.id not in tables:
            continue
        fields = field_columns(table)
        for column in table.columns:
            if column.role in ("identifier", "time", "other"):
                continue
            words = [column.name, column.label, *column.synonyms]
            parent = ""
            if column.name in fields:
                source, field = fields[column.name]
                parent = f"{source.name} {source.label}"
                if isinstance(field.path[-1], str):
                    words.append(str(field.path[-1]))
            found.append(Source(table, column, parent, frozenset(_name(w) for w in words if w)))
    return found


def _same_kind(a: ColumnKnowledge, b: ColumnKnowledge, mapped: Mapped | None) -> bool:
    if a.unit != b.unit:
        return False
    if mapped is None:
        return is_number(a.type) and is_number(b.type)
    return (
        bool(a.values)
        and set(a.values) == set(b.values)
        and {p.value for p in mapped.numbers} <= set(b.values)
    )


def review(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, *, chosen: Sequence[str] = ()
) -> tuple[Collision, ...]:
    """Find collisions in the caller's current visible field-column view and conversation."""
    base = spec.over or spec
    if (
        not spec.answerable
        or spec.clarify
        or spec.funnel
        or base.filters
        or base.period
        or base.windows
        or base.rows_in
        or spec.period_relative
        or any(
            d.via or d.membership or d.rows_in or d.labels or d.definition for d in base.dimensions
        )
    ):
        return ()
    operands = [(i, m, o) for i, m in enumerate(base.measures) if (o := _operand(m))]
    if not operands:
        return ()
    replies = in_hand(snapshot, documents=False)
    current = {_name(t.term): t.words for t in in_hand(snapshot, documents=False, earlier=False)}
    words = tuple(dict.fromkeys([person_words() or question, *(t.words for t in replies)]))
    allowed = {t.id for t in snapshot.tables}
    if snapshot._linked is not None:
        allowed &= snapshot._linked.tables
    if (scope := requested_service(snapshot, question, chosen)) is not None:
        allowed &= scope.tables
    sources = _sources(snapshot, allowed)
    by_ref = {(s.table.id, s.column.name): s for s in sources}
    by_path: dict[str, int] = {}
    for source in sources:
        by_path[source.path.casefold()] = by_path.get(source.path.casefold(), 0) + 1
    labels = [_name(m.label) for m in base.measures]
    found = []
    for index, measure, (table, column, mapped) in operands:
        written = by_ref.get((table, column))
        label = _name(measure.label)
        if written is None or not label or labels.count(label) > 1:
            continue
        choices = [written]
        names: set[str] = set()
        for source in sources:
            if (
                source.table.id == table
                or source.table.source_id != written.table.source_id
                or not _same_kind(written.column, source.column, mapped)
            ):
                continue
            shared = written.names & source.names
            matched = {w for w in shared if any(is_word_of(w, _name(line)) for line in words)}
            # Naming a qualified path can identify even an opaque field that shares
            # no human label. Its type, scale and named output are checked independently.
            explicit = any(_path_in(source.path, line) for line in words)
            if not matched and not explicit:
                continue
            try:
                for dim in base.dimensions:
                    join_path(snapshot, source.table.id, dim.table)
            except PlanRefusal:
                continue
            names.update(matched)
            if explicit:
                names.add(_name(source.path))
            choices.append(source)
        if 2 <= len(choices) <= 4 and all(by_path[s.path.casefold()] == 1 for s in choices):
            found.append(
                Collision(
                    index,
                    measure,
                    written,
                    tuple(sorted(choices, key=lambda s: (s.path, s.table.id))),
                    frozenset(names),
                    words,
                    next(
                        (
                            t.words.strip()
                            for t in reversed(replies)
                            if _name(t.term) == _name(measure.label)
                        ),
                        "",
                    ),
                    len(base.measures) == 1,
                    current.get(label, ""),
                )
            )
    return tuple(found)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    operand: int
    choice: int | None
    ambiguous: bool
    quote: str = Field(max_length=500)


class Decisions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decisions: list[Decision] = Field(max_length=4)


# A quote cannot discard the rest of its clause ("do not use …"), join two
# observations, or override a newer instruction about the same physical input.
_CLAUSE = re.compile(r"[;!?。\uFF01\uFF1F\uFF1B\n]|[.\uFF0E](?=\s|$)")
_NEGATED = re.compile(
    r"\b(?:not|never|no|exclude|excluding|without|except|ignore|instead of|rather than|"
    r"don't|isn't)\b|제외|아니|아닌|아닙|말고|않|빼고|除外|ではなく|でなく|ない|除く",
    re.I,
)
_EXPLICIT = re.compile(
    r"(?:\b(?:using|use|from|read|average of)\s+|"
    r"(?:사용|대상|측정값|열|컬럼|列|項目)\s*[=:]\s*)$",
    re.I,
)
_PARTS = re.compile(r"\s+(?:and|but|while|whereas)\s+|(?:그리고|반면|一方)", re.I)


def _path_in(path: str, words: str) -> bool:
    return re.search(r"(?<![\w.])" + re.escape(path) + r"(?![\w]|\.[\w])", words, re.I) is not None


def _clause_spans(words: str) -> list[tuple[str, str]]:
    """The full context of each clause and its contiguous citation including the delimiter.

    Neither form joins two clauses. An actual terminal period can be quoted with the
    observation it closes, and cannot be supplied for a source clause ending in a comma.
    """
    parts = []
    start = 0
    for stop in _CLAUSE.finditer(words):
        body = words[start : stop.start()].strip()
        if body:
            parts.append((body, words[start : stop.end()].strip()))
        start = stop.end()
    if tail := words[start:].strip():
        parts.append((tail, tail))
    return parts


def _clauses(words: str) -> list[str]:
    return [body for body, _ in _clause_spans(normalize("NFKC", words).replace("\u2019", "'"))]


def _sources_in(case: Collision, clause: str) -> list[Source]:
    present = [s for s in case.choices if _path_in(s.path, clause)]
    if present:
        return present
    name = _name(clause)
    if not any(is_word_of(w, name) for w in case.names):
        return []
    tokens = [(s, s.owner_words()) for s in case.choices]
    return [
        s
        for s, own in tokens
        if any(
            is_word_of(w, name)
            for w in own
            - case.names
            - set().union(*(others for other, others in tokens if other is not s))
        )
    ]


def _current_words(case: Collision) -> tuple[str, ...]:
    # A newer instruction specifying an observation for this measure supersedes
    # every earlier reply. The words are the person's, not the learned paraphrase.
    # A same-turn reply addressed to this exact measure can explicitly correct the
    # original request. An inherited reply, or a detail about another measure, cannot.
    if case.current_reply:
        for clause in _clauses(case.current_reply):
            if _NEGATED.search(clause):
                continue
            for source in case.choices:
                if clause == source.path:
                    return (case.current_reply,)
                if _directive(case, source, clause, addressed=True):
                    return (case.current_reply,)
    if any(_sources_in(case, c) for c in _clauses(case.words[0])):
        return (case.words[0],)
    return case.words


def _directive(case: Collision, source: Source, clause: str, *, addressed: bool) -> bool:
    if not _path_in(source.path, clause):
        return False
    at = clause.casefold().index(source.path.casefold())
    prefix = clause[:at]
    binding = _EXPLICIT.search(prefix)
    return bool(
        binding
        and (
            is_word_of(_name(case.measure.label), _name(clause))
            or (addressed and binding.start() == 0)
        )
    )


def _explicit_choice(case: Collision) -> Source | None:
    records = _current_words(case)
    if case.picked and case.picked in records:
        picked = [s for s in case.choices if s.path == case.picked]
        if len(picked) == 1:
            return picked[0]
    candidates: dict[tuple[str, str], Source] = {}
    named_paths = {s.path for line in records for s in case.choices if _path_in(s.path, line)}
    if case.solitary and len(named_paths) > 1:
        return None  # May be describing another figure, a rejected path, or a prior answer.
    for words in records:
        for clause in _clauses(words):
            if _NEGATED.search(clause):
                continue
            for part in _PARTS.split(clause):
                sources = [s for s in case.choices if _path_in(s.path, part)]
                if len(sources) == 1:
                    source = sources[0]
                    if _directive(case, source, part, addressed=words == case.current_reply):
                        candidates[(source.table.id, source.column.name)] = source
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _decision(case: Collision, pick: Decision) -> Source | None:
    if pick.choice is None or not 0 <= pick.choice < len(case.choices):
        return None
    chosen = case.choices[pick.choice]
    quote = pick.quote.strip()
    if not quote:
        return None
    # Check the quotation against the original characters. The terminal delimiter stays
    # with its clause; normalized source words are used only for semantic checks below.
    words = _current_words(case)
    quoted = [
        normalize("NFKC", body).replace("\u2019", "'")
        for line in words
        for body, span in _clause_spans(line)
        if quote in span
    ]
    pieces = [c for line in words for c in _clauses(line)]
    if not quoted or any(_NEGATED.search(c) for c in quoted):
        return None
    if _sources_in(case, quote) != [chosen]:
        return None
    owners = {s.table.id for c in pieces if not _NEGATED.search(c) for s in _sources_in(case, c)}
    # A definition may describe several operands. A quotation belonging to
    # another one, even on the same scale, is no authority to move this one.
    if (len(owners) > 1 or not case.solitary) and not all(
        is_word_of(_name(case.measure.label), _name(c)) for c in quoted
    ):
        return None
    return chosen


def _read(
    client: Any, model_id: str, cases: Sequence[Collision]
) -> tuple[list[Decision], dict[str, int]]:
    if client is None:
        return [], {}
    operands = [
        {
            "operand": c.index,
            "measure": c.measure.label,
            "aggregation": c.measure.aggregation,
            "mapping": {p.value: p.number for p in c.measure.expression.mapped.numbers}
            if c.measure.expression and c.measure.expression.mapped
            else None,
            "names": sorted(c.names),
            "choices": [s.shown() for s in c.choices],
        }
        for c in cases
    ]
    payload = {"question_and_replies": cases[0].words, "operands": operands}
    schema = Decisions.model_json_schema()
    try:
        response = converse_within(
            client,
            "measurement_source",
            modelId=model_id,
            system=[{"text": text("query/measurement-source/system")}, BLOCK],
            messages=[
                {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
            ],
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": "choose_measurement_source",
                            "description": "Identify where each requested observation was made.",
                            "inputSchema": {"json": schema},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": "choose_measurement_source"}},
            },
            inferenceConfig={"maxTokens": SHORT_ANSWER_TOKENS},
        )
    except ContextTooLarge, ModelBusy, ConnectionError, TimeoutError:
        return [], {}
    except Exception as error:
        if sdk_failed(error, "ConnectionClosedError", "HTTPClientError") or error_code(error) in {
            "InternalServerException",
            "ModelErrorException",
            "ModelTimeoutException",
        }:
            return [], {}
        raise
    usage = tokens_of(response.get("usage") or {})
    calls = [
        b["toolUse"]
        for b in response.get("output", {}).get("message", {}).get("content", [])
        if "toolUse" in b
    ]
    if len(calls) != 1 or calls[0].get("name") != "choose_measurement_source":
        return [], usage
    try:
        decisions = Decisions.model_validate(calls[0].get("input")).decisions
    except ValidationError:
        return [], usage
    if sorted(d.operand for d in decisions) != sorted(c.index for c in cases):
        return [], usage
    return decisions, usage


@dataclass
class SourceReview:
    """One bounded review per spec path. A retry can replay a validated selection only
    over the same visible alternatives, statement and measure with the same grouping."""

    consulted: bool = False
    chosen: dict[str, tuple[str, str]] = field(default_factory=dict)

    def bind(
        self, spec: QuerySpec, cases: Sequence[Collision], client: Any, model_id: str
    ) -> tuple[QuerySpec, Clarification | None, dict[str, int]]:
        if not cases or len(cases) > 4:
            return spec, None, {}
        base = spec.over or spec
        measures = list(base.measures)
        keys: dict[int, str] = {}
        for case in cases:
            keys[case.index] = json.dumps(
                [
                    spec.over is not None,
                    [d.model_dump(mode="json", exclude_defaults=True) for d in base.dimensions],
                    case.index,
                    case.measure.model_dump(mode="json", exclude_defaults=True),
                    case.words,
                    case.current_reply,
                    case.picked,
                    case.solitary,
                    [
                        (s.table.source_id, s.table.id, s.column.name, s.shown())
                        for s in case.choices
                    ],
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
        if self.consulted:
            for case in cases:
                before = self.chosen.get(keys[case.index])
                if before is not None:
                    choice = next(
                        (s for s in case.choices if (s.table.id, s.column.name) == before), None
                    )
                    if choice is not None:
                        measures[case.index] = case.moved(choice)
            return _with_measures(spec, measures), None, {}
        self.consulted = True
        written, asking, usage = bind(spec, cases, client, model_id)
        bound = written.over or written
        if asking is None:
            for case in cases:
                measured = bound.measures[case.index]
                if measured != case.measure and (operand := _operand(measured)) is not None:
                    self.chosen[keys[case.index]] = (operand[0], operand[1])
        return written, asking, usage


def _with_measures(spec: QuerySpec, measures: list[Measure]) -> QuerySpec:
    base = spec.over or spec
    if measures == base.measures:
        return spec
    if spec.over:
        return spec.model_copy(update={"over": spec.over.model_copy(update={"measures": measures})})
    return spec.model_copy(update={"measures": measures})


def bind(
    spec: QuerySpec, cases: Sequence[Collision], client: Any, model_id: str
) -> tuple[QuerySpec, Clarification | None, dict[str, int]]:
    """A reply consisting of an offered qualified path is already a decision. Otherwise
    consult the bounded reader once. Patch only the exact reviewed aggregate."""
    if not cases or len(cases) > 4:
        return spec, None, {}
    base = spec.over or spec
    measures = list(base.measures)
    remaining = []
    for case in cases:
        explicit = _explicit_choice(case)
        if explicit is not None:
            if explicit is not case.written:
                measures[case.index] = case.moved(explicit)
        else:
            remaining.append(case)
    usage: dict[str, int] = {}
    if remaining:
        decisions, usage = _read(client, model_id, remaining)
        by_index = {d.operand: d for d in decisions}
        for case in remaining:
            decision = by_index.get(case.index)
            if decision is None:
                continue
            if decision.ambiguous and decision.choice is None:
                if (
                    decision.quote.strip()
                    and any(decision.quote in w for w in case.words)
                    and any(is_word_of(name, _name(decision.quote)) for name in case.names)
                ):
                    return spec, case.asking(), usage
                continue
            selected = _decision(case, decision) if not decision.ambiguous else None
            if selected is not None and selected is not case.written:
                measures[case.index] = case.moved(selected)
    return _with_measures(spec, measures), None, usage
