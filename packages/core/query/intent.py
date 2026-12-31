"""Turn a question into a QuerySpec with one model call over the knowledge catalog."""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import TypeAdapter, ValidationError

from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.knowledge.definitions import catalog_marks
from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import table_labels
from core.knowledge.model import MODEL, KnowledgeSnapshot
from core.knowledge.semantics import (
    catalog_counts,
    dynamics_shown,
    fills_shown,
    shows_dynamics,
)
from core.knowledge.sql import is_time, row_rules
from core.prompts import text, without
from core.query import kept_units
from core.query.cache_blocks import said_once
from core.query.call_ended import CUT_OFF, ended, stopped
from core.query.catalog_blocks import compact_catalog_blocks
from core.query.context import converse_within
from core.query.data_availability import shown_availability
from core.query.execution_trace import mark
from core.query.grounding import catalog_context
from core.query.group_evidence import group_hint
from core.query.held import (
    held_answered,
    held_in,
    is_document,
    is_session,
    leaves_rules,
    names_classes,
    of_each_thing,
    over_many_rows,
    undated,
    with_references,
)
from core.query.held import reference as held_reference
from core.query.held import shown as shown_held
from core.query.observation_order import writer_system
from core.query.prompt_knowledge import description_shown, source_says
from core.query.repeated_rows import carried_out, shown_rules
from core.query.row_values import join_values_kept
from core.query.rules_unheld import as_listed
from core.query.rules_unheld import asked_of as asks_rules_unheld
from core.query.second_look import Given, LookAgain
from core.query.spec import AlsoAsked, QuerySpec
from core.query.spec_edit import SpecEdit, edit_of
from core.query.subjects import names_another
from core.query.text_lists import read_as_lists
from core.query.trim import Fitted, fit
from core.query.uncounted_rows import as_written as rows_as_written
from core.sources.catalog import labels_shown
from core.untrusted import BLOCK
from core.validation_errors import field_path

# Rules about what a catalog may show (lifecycle, code sets) are each sent only when it
# shows it: a rule about what no column shows is one more thing to read wrongly.


def system_all() -> str:
    """Every rule the writer may be sent: each rule about what a catalog may show, too."""
    return text("query/intent/system-all")


# What the writer is told of the documents' statements, sent with them alone: how any path
# reads them, and how a spec writes what they give.
DOCUMENT_RULES = ("query/semantics/document-rules", "query/intent/document-figures")


def system() -> str:
    """The prompt of knowledge that shows neither (as before them)."""
    return without(
        "query/intent/system-all",
        "query/intent/lifecycle",
        "query/intent/date-parts",
        "query/intent/times",
        "query/intent/code-sets",
        "query/intent/defined-terms",
        "query/intent/held-definitions",
        "query/intent/held-measures",
        "query/intent/held-classes",
        "query/intent/held-things",
        "query/intent/held-rules",
        "query/intent/concepts",
        *DOCUMENT_RULES,
    )


def system_for(snapshot: KnowledgeSnapshot) -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, that of the parts of a date only where a table has one
    (holds_dates), that of how long it is from one time to another only where a row has two
    (times_in_a_row), the code sets' only where its catalog lists some, the defined
    concepts' only where a person defined one (defined_concepts), the held definitions' only
    where this conversation holds one whole (core.query.held), the concepts' only where a
    column is of one (concept_columns), those of the documents' rules code holds and of the
    units it turns only where one is among those given (repeated_rows, kept_units), and that of
    rows that name others of their own table only where some do (names_own_rows)."""
    left_out = [
        *([] if shows_dynamics(snapshot) else ["query/intent/lifecycle"]),
        *([] if holds_dates(snapshot) else ["query/intent/date-parts"]),
        *([] if times_in_a_row(snapshot) else ["query/intent/times"]),
        *([] if code_set_list(snapshot) else ["query/intent/code-sets"]),
        *([] if any(t.structure for t in snapshot.terms) else ["query/intent/defined-terms"]),
        *([] if (held := shown_held(snapshot)) else ["query/intent/held-definitions"]),
        *([] if over_many_rows(held.values()) else ["query/intent/held-measures"]),
        *([] if names_classes(held.values()) else ["query/intent/held-classes"]),
        *([] if of_each_thing(held.values()) else ["query/intent/held-things"]),
        *([] if leaves_rules(held.values()) else ["query/intent/held-rules"]),
        *([] if concept_columns(snapshot) else ["query/intent/concepts"]),
        *([] if snapshot._document_rules else DOCUMENT_RULES),
    ]
    sent = without("query/intent/system-all", *left_out)
    if snapshot.identifier_format == "scoped-v1":
        sent += text("query/intent/scoped-ids")
    if carried_out(snapshot):
        sent += text("query/intent/kept-rules")
    if kept_units.carried(snapshot):
        sent += text("query/intent/given-units")
    if names_own_rows(snapshot):
        sent += text("query/intent/own-rows")
    return sent


def names_own_rows(snapshot: KnowledgeSnapshot) -> bool:
    """Whether the rows of some table name others of it, by one relation of the table with itself,
    and a spec may ask which of them are named (definition table rows_in.naming)."""
    named = [t for t in snapshot.tables if names_another(snapshot, t) is not None]
    return any(not (r.own or r.inherited) for t in named for r in [row_rules(snapshot, t)])


def holds_dates(snapshot: KnowledgeSnapshot) -> bool:
    """Whether a column of some table is a date or a time: each part of it is a column of that
    table then (core.knowledge.date_parts), which no catalog lists."""
    return any(is_time(c) for t in snapshot.tables for c in t.columns)


def times_in_a_row(snapshot: KnowledgeSnapshot) -> bool:
    """Whether a row of some table has two dates or times, or one and another of the row it
    refers to: how long it is from the one to the other is then a number of that row
    (Expression.elapsed), which the writer is told of only then."""
    times = {t.id: sum(is_time(c) for c in t.columns) for t in snapshot.tables}
    return any(n > 1 for n in times.values()) or any(
        times.get(j.child_table) and times.get(j.parent_table) for j in snapshot.joins
    )


def _newest_data(snapshot: KnowledgeSnapshot) -> str:
    """The latest day any table holds, as far as the knowledge says."""
    days = [
        value[:10]
        for table in snapshot.tables
        if not table._month_clock_hidden
        for value in [table.newest_date or "", *table.latest_partition.values()]
        if len(value) >= 8 and value[:4].isdigit()
    ]
    normal = [d if "-" in d else f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in days]
    return max(normal) if normal else ""


# Roles whose sample values name no category (a time, an amount). An id's values stay:
# they show which column is the key, and without them a name beside it wins the group by.
VALUELESS_ROLES = frozenset({"time", "measure"})


def _writer_view(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """A join naming a value outside the reader's rows stays out of the prompt.
    Dropping only the condition would offer a different join. Keep the original
    snapshot intact for row restrictions and execution.
    """
    view = snapshot._row_view
    if view is None:
        return snapshot
    offered = [join for join in snapshot.joins if join_values_kept(view, join)]
    if len(offered) == len(snapshot.joins):
        return snapshot
    return snapshot.model_copy(update={"joins": offered})


def catalog(
    snapshot: KnowledgeSnapshot, *, alike_grouped: bool = True, source_words: bool = False
) -> dict[str, Any]:
    """What the model may choose from, compact. The metrics alike are listed once, each
    group of ids together, not beside each metric (with a figure defined on P tables, P
    groups of P ids instead of P x (P - 1)); `alike_grouped` False lists them beside each,
    as before (prompt A/B's base). A column's sample values are shown where they name a
    category or a key: a time or an amount is rarely what a question filters by.
    `source_words`: each column with what its source says of it (source_says)."""
    from core.query.join_choice import nothing_to_choose

    snapshot = _writer_view(snapshot)
    tables = []
    shown_labels = table_labels(snapshot)  # alike labels told apart (labels.py)
    sets_of = code_sets_of(snapshot)
    # What thing each key column is of (the knowledge's concepts): `is` the rows' own
    # identity, `of` a thing the rows refer to. Said where it is known only.
    things = concept_columns(snapshot)
    for table in snapshot.tables:
        columns = [
            {
                "name": c.name,
                "label": c.label,
                "role": c.role,
                **things.get((table.id, c.name), {}),
                **description_shown(snapshot, table, c),
                **(source_says(c) if source_words else {}),
                **({"synonyms": c.synonyms} if c.synonyms else {}),
                **({"code_list": c.code_domain} if c.code_domain else {}),
                **({"value_labels": labels_shown(dict(c.value_labels))} if c.value_labels else {}),
                **({"code_sets": s} if (s := sets_of.get(f"{table.id}.{c.name}")) else {}),
                **(
                    {"values": c.values}
                    if c.values and not c.code_domain and c.role not in VALUELESS_ROLES
                    else {}
                ),
                **fills_shown(snapshot, table, c),
                **({"dynamics": shown} if (shown := dynamics_shown(c)) else {}),
            }
            for c in table.columns
            if c.role in {"dimension", "code", "time", "identifier", "attribute", "measure"}
            or (source_words and c.json_fields and source_says(c))
        ]
        tables.append(
            {
                "id": table.id,
                **(
                    {
                        "source_id": table.source_id,
                        "source_name": table.source_name,
                        "database": table.database,
                        "name": table.name,
                    }
                    if snapshot.identifier_format == "scoped-v1"
                    else {}
                ),
                "label": shown_labels[table.id],
                "role": table.role,
                "grain": table.grain,
                "newest_data": None
                if table._month_clock_hidden
                else table.latest_partition
                or ({"date": table.newest_date} if table.newest_date else None),
                **shown_availability(snapshot, table.id),
                "columns": columns,
            }
        )
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    roles = {t.id: t.role for t in snapshot.tables}
    # One figure defined on several tables (a payer count on the payments and on a daily
    # user table): the model is told which they are, to choose by the question.
    named: dict[str, list[str]] = {}
    for m in valid:
        named.setdefault(re.sub(r"[^0-9a-z가-힣]", "", m.name.lower()), []).append(m.id)
    # What a metric counts in time, beside those whose label names several things.
    counts = catalog_counts(snapshot)
    # One figure defined twice, measured apart: the other, or which is the project's.
    defined = catalog_marks(snapshot, lambda m: m.id)
    metrics = [
        {
            "id": m.id,
            "label": m.label,
            "synonyms": m.synonyms,
            "table": m.table,
            "table_role": roles.get(m.table, ""),
            "description": m.description[:160],
            **({"divide_by": m.divide_by} if m.divide_by else {}),
            **({"counts": counts[m.id]} if m.id in counts else {}),
            **defined.get(m.id, {}),
            **(
                {"alike": [i for i in alike if i != m.id]}
                if not alike_grouped
                and len(alike := named[re.sub(r"[^0-9a-z가-힣]", "", m.name.lower())]) > 1
                else {}
            ),
        }
        for m in valid
    ]
    groups = [ids for ids in named.values() if len(ids) > 1] if alike_grouped else []
    # Where several joins, or chains of them, lead from one table to another and every row
    # reaches one row by them all, which is meant is no question (knowledge/same_rows.py).
    one_row = nothing_to_choose(snapshot)
    # Keep distinct roles between the same tables and expose the exact IDs `via`
    # accepts. This catalog is prompt-only; direct SQL and SPARQL use their own forms.
    joins = [
        {
            "id": join.id,
            "child": join.child_table,
            "parent": join.parent_table,
            "pairs": [list(pair) for pair in join.pairs],
            # Many child rows to one parent (N:1): a parent's figure summed over its
            # children repeats it.
            "cardinality": join.cardinality,
            **(
                {"parent_conditions": [list(condition) for condition in join.parent_conditions]}
                if join.parent_conditions
                else {}
            ),
        }
        for join in sorted(snapshot.joins, key=lambda join: join.id)
    ]
    codes = {d.id: d.values for d in snapshot.code_domains if d.values}
    held = shown_held(snapshot)
    every = held_in(snapshot) if names_classes(held.values()) else held
    terms = [
        # A concept a person defined is applied by the code as defined (defined_concepts):
        # named here with the table of its things, never its conditions, which the model
        # would otherwise write again in its own reading of them.
        {
            "term": t.term,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            "defined": t.structure.table or "",
        }
        if t.structure is not None
        # One the person defined in this conversation, held (core.query.held): named by its
        # id, never its words, which the model would otherwise write out again.
        else {
            "term": t.term,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            **held_reference(held[key], every),
        }
        if (key := t.term.strip().casefold()) in held and is_session(t)
        # A document's formula held for this question (core.query.document_held): its words
        # as the document writes them, and its id to refer to in place of writing it out.
        else {
            "term": t.term,
            "meaning": t.meaning,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            **held_reference(held[key], every),
            **group_hint(snapshot, held[key]),
        }
        if key in held and is_document(t)
        else {
            "term": t.term,
            "meaning": t.meaning,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            # What this release knows of a reference, nothing a newer one kept beside it.
            "refers": [
                r.model_dump(exclude_defaults=True, include=set(type(r).model_fields))
                for r in t.refers
            ],
        }
        for t in snapshot.terms
    ]
    axes = [
        f"{a.table}.{a.column} = {a.other_table}.{a.other_column}" for a in snapshot.shared_axes
    ]
    # The business meanings a person linked (knowledge/meanings.py): every name a meaning
    # goes by, its definition, and the items shown here that are it (a member whose
    # definition changed since is not one until reviewed: meanings.stale). Only when one
    # is linked: a catalog without them is as it was, byte for byte.
    from core.knowledge.meanings import members, stale

    changed = set(stale(snapshot))
    meanings = [
        {
            "names": sorted(
                {*m.labels.values(), *(n for names in m.alt_labels.values() for n in names)}
            ),
            **({"definition": m.definition} if m.definition else {}),
            **({"scope": m.scope_note} if m.scope_note else {}),
            "items": linked_items,
        }
        for m in snapshot.meanings
        if (
            linked_items := [
                f"{n.kind}:{n.id}"
                for n in members(snapshot, m.id)
                if (m.id, f"{n.kind}:{n.id}") not in changed
            ]
        )
    ]
    shown_concepts = concepts_shown(snapshot, things)
    return {
        **catalog_context(snapshot),
        **({"concepts": shown_concepts} if shown_concepts else {}),
        **({"meanings": meanings} if meanings else {}),
        "terms": terms,
        "metrics": metrics,
        "tables": tables,
        "joins": joins,
        **({"joins_reach_same_row": one_row} if one_row else {}),
        **({"shared_axes": axes} if axes else {}),
        "code_lists": codes,
        **({"code_sets": sets} if (sets := code_set_list(snapshot)) else {}),
        **({"alike": groups} if groups else {}),
        **({"document_rules": rules} if (rules := _rules_shown(snapshot)) else {}),
    }


def _rules_shown(snapshot: KnowledgeSnapshot) -> list[dict[str, str]]:
    """The documents' statements, each one code holds or turns the unit by marked so."""
    return kept_units.shown_rules(snapshot, shown_rules(snapshot))


def concept_columns(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], dict[str, str]]:
    """(table, column) -> {"is": concept} where the column is the identity of the table's
    rows (each row one of that thing), {"of": concept} where it names one the rows refer
    to: each aligned binding of one column (a key of another shape names no instance)."""
    found: dict[tuple[str, str], dict[str, str]] = {}
    for concept in snapshot.concepts:
        for b in concept.bindings:
            if not b.aligned or len(b.columns) != 1 or b.columns[0].startswith("_"):
                continue
            key = (b.table, b.columns[0])
            if "is" not in found.get(key, {}):
                found[key] = {"is" if b.identity else "of": concept.name}
    return found


# A concept's other names shown at most: what a question may call it.
CONCEPT_SYNONYMS = 5


def concepts_shown(
    snapshot: KnowledgeSnapshot, things: dict[tuple[str, str], dict[str, str]]
) -> list[dict[str, Any]]:
    """The concepts a shown column is of, each by its name, label and a few other names,
    and the broader concepts it is a kind of (Concept.broader), themselves shown: a
    question asking by the broader word (라이선스) reads the narrower ones shown as it."""
    by_name = {c.name: c for c in snapshot.concepts}
    named = {v for kinds in things.values() for v in kinds.values()}
    shown = set(named)
    for name in sorted(named):
        shown.update(b for b in ancestors(snapshot, name) if b in by_name)
    return [
        {
            "name": c.name,
            "label": c.label,
            **({"synonyms": c.synonyms[:CONCEPT_SYNONYMS]} if c.synonyms else {}),
            **({"kind_of": [b for b in c.broader if b in by_name]} if c.broader else {}),
        }
        for c in sorted(snapshot.concepts, key=lambda c: c.name)
        if c.name in shown
    ]


def ancestors(snapshot: KnowledgeSnapshot, concept: str) -> list[str]:
    """The broader concepts `concept` is a kind of, near ones first, each once."""
    parents = {c.name: c.broader for c in snapshot.concepts}
    found: list[str] = []
    todo = list(parents.get(concept, []))
    while todo:
        name = todo.pop(0)
        if name in found or name == concept:
            continue
        found.append(name)
        todo += parents.get(name, [])
    return found


def code_sets_of(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    """Column ("database.table.column") -> the ids of the code sets it is of."""
    found: dict[str, list[str]] = {}
    for code_set in snapshot.code_sets:
        for column in code_set.columns:
            found.setdefault(column, []).append(code_set.id)
    return found


def code_set_list(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
    """Each code set some column is of, as a catalog names it: its name, what tells it
    from another of its name (its key), and its codes as analysed (a condition reads
    them on each row's day)."""
    return {
        s.id: {"name": s.name, "key": dict(s.key), "codes": s.codes}
        for s in snapshot.code_sets
        if s.columns
    }


_ROOT_TERM = r"(?:square[- ]roots?\b|sqrt\b|√|제곱근|平方根)"
_SQUARE_ROOT = re.compile(r"√|\\sqrt\b|\bsqrt\s*\(|\bsquare[- ]roots?\s+of\b|제곱근|平方根", re.I)
_NO_ROOT = re.compile(
    rf"\b(?:without|avoid|omit|exclude|instead of|rather than|not)\s+"
    rf"(?:(?:the|a|taking|using|its)\s+)*{_ROOT_TERM}"
    rf"|\b(?:do not|don['\u2019]t|never) (?:use|take|apply|compute) "
    rf"(?:(?:a|the|its) )*{_ROOT_TERM}"
    r"|제곱근(?:을|은|이|으로)?\s*(?:빼|제외|사용하지|말고|대신|아니라|쓰지)"
    r"|平方根(?:を|は)?\s*(?:使わ|除|ではなく|でなく|の代わりに|を使わ)",
    re.I,
)
_EXAMPLE = re.compile(
    r"^\s*(?:(?:the\s+)?(?:previous\s+)?example\b|for example\b|e\.g\."
    r"|(?:이전\s*)?예(?:시|를 들어)|(?:前の)?例(?:では|として)|例えば)",
    re.I,
)


def _root_reading(words: str) -> str:
    # Drop quoted hypothetical commands, while keeping a quoted name available
    # for the project's ordinary formula lookup.
    words = re.sub(
        r'"[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』',
        lambda m: "" if _SQUARE_ROOT.search(m[0]) else m[0],
        words,
    )
    clauses = re.split(r"(?<=[.!?。;])\s*|\n+", words)
    return " ".join(c for c in clauses if not _EXAMPLE.match(c))


def square_root_for(
    snapshot: KnowledgeSnapshot, question: str, answered: list[dict[str, str]] | None
) -> bool:
    """Expose the operation for the current formula or an edit of a result using it."""
    from core.query.definition_choice import formulas_of
    from core.query.previous_answer import previous_answer
    from core.query.told_parts import reply_of

    readings = [
        _root_reading(text)
        for text in [question, *(reply_of(a.get("meaning", "")) for a in answered or [])]
    ]
    for words in reversed(readings):
        if _NO_ROOT.search(words):
            return False
        if _SQUARE_ROOT.search(words):
            return True
    if snapshot._document_definitions:
        for words in readings:
            for candidate in formulas_of(snapshot, words):
                if candidate.formula and _SQUARE_ROOT.search(candidate.formula):
                    from core.knowledge.document_definitions import canonical

                    canon = canonical(snapshot)
                    alternatives = {
                        (d.formula or "").strip()
                        for d in snapshot._document_definitions
                        if canon(d.word) == canon(candidate.word)
                    }
                    if alternatives == {candidate.formula.strip()}:
                        return True
    previous = previous_answer()
    return bool(
        previous
        and previous.spec
        and re.match(
            r"(?:now restrict|from that list|keep only|also (?:show|include|add))\b"
            r"|(?:그중|이어서|そのうち)",
            question.strip(),
            re.I,
        )
        and '"sqrt":{' in previous.spec.model_dump_json(exclude_defaults=True)
    )


def fitted_catalog(
    snapshot: KnowledgeSnapshot,
    *,
    question: str = "",
    membership: bool = False,
    square_root: bool = False,
    period_order: bool = False,
    source_words: bool = False,
) -> Fitted:
    """The CATALOG block the model is sent: cut toward the target when past it (trim.py), what
    the sources say of their columns (`source_words`) before anything else."""
    from core.query.membership_authoring import annotate, rules

    snapshot = _writer_view(snapshot)

    def shown_catalog(shown: KnowledgeSnapshot, taken: frozenset[str]) -> str:
        value = catalog(
            shown, alike_grouped="alike" in taken, source_words=source_words and not taken
        )
        if membership:
            value = annotate(value, shown)
        return "CATALOG " + json.dumps(value, ensure_ascii=False)

    return fit(
        "intent",
        snapshot,
        shown_catalog,
        writer_system(system_for(snapshot), question, snapshot)
        + BLOCK["text"]
        + (rules() if membership else "")
        + json.dumps(
            tool_spec(
                snapshot, membership=membership, square_root=square_root, period_order=period_order
            ),
            ensure_ascii=False,
        ),
    )


def _asks_back(answer: object, answered: Sequence[Mapping[str, str]]) -> bool:
    """Whether a writer's call asks the person something in place of an answer: of words not all
    of which they have answered already (`answered`)."""
    from core.query.second_look import same_term

    if not isinstance(answer, dict) or answer.get("answerable") is True:
        return False
    asking = answer.get("clarify")
    if not isinstance(asking, dict) or not asking.get("question"):
        return False
    more = asking.get("also")
    asked = [asking, *(w for w in (more if isinstance(more, list) else []) if isinstance(w, dict))]
    words = [str(w.get("term") or "") for w in asked]
    told = [a.get("term", "") for a in answered]
    return not all(any(same_term(word, t) for t in told) for word in words)


def tool_spec(
    snapshot: KnowledgeSnapshot | None = None,
    *,
    membership: bool = False,
    square_root: bool = False,
    period_order: bool = False,
) -> dict[str, Any]:
    from core.query.membership_authoring import schema as membership_schema

    schema = membership_schema() if membership else QuerySpec.model_json_schema()
    schema.pop("title", None)
    schema["properties"].pop("dimension_order", None)
    schema.get("$defs", {}).pop("DimensionOrder", None)
    if not period_order:
        schema["properties"].pop("newest_period_first", None)
    # API readers need the server's relationship-choice metadata, and the formula of figures
    # a held definition is computed by; the model cannot author either and must not see it as
    # part of the record_query tool's contract.
    definitions = schema.get("$defs", {})
    if not square_root:
        definitions["Expression"]["properties"].pop("sqrt", None)
    if snapshot is None or not any(t.role == "snapshot" for t in snapshot.tables):
        # What a period opens with is read of a table that keeps a state of each day.
        definitions["Measure"]["properties"].pop("opening")
    if snapshot is not None and times_in_a_row(snapshot):
        # (Whole units alone are what a DATE_DIFF written as SQL counts: written_sql.)
        definitions["ElapsedTime"]["properties"].pop("whole")
    else:
        definitions["Expression"]["properties"].pop("elapsed")
        definitions.pop("ElapsedTime")
        definitions.pop("Moment")
    option = definitions.get("Option", {})
    option.get("properties", {}).pop("join_path", None)
    if "required" in option:
        option["required"] = [field for field in option["required"] if field != "join_path"]
    definitions.pop("JoinPathChoice", None)
    derived = definitions["Derived"]["properties"]
    derived.pop("formula")
    derived["op"]["enum"] = [op for op in derived["op"]["enum"] if op != "formula"]
    definitions.pop("FigureFormula")
    # The other words one question back asks about: the model's to write (the prompt asks
    # either writer for them), left out of the API's schema (Clarification.also), so a screen
    # reading `question` alone is unchanged.
    _with_also(definitions)
    # What it takes to read a word by a guess is asked with each one (assumed_words); a spec
    # written before it was asked for reads without it.
    guess = definitions["AssumedTerm"]
    guess["required"] = [*guess["required"], "needs_rule", "could_be"]
    guess["properties"]["needs_rule"]["type"] = "boolean"
    for left in ("anyOf", "default"):
        guess["properties"]["needs_rule"].pop(left)
    guess["properties"]["could_be"].pop("default")
    # A newly authored spec is a closed contract, including nested objects. Storage
    # readers keep their permissive defaults for specs written by another release.
    for model in [schema, *definitions.values()]:
        if model.get("type") == "object":
            model["additionalProperties"] = False
    # The authoring tool always asks for the nullable declaration. Stored legacy
    # QuerySpecs still default to None; only fresh record lists require a table.
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), "records_from"]))
    if asks_rules_unheld(snapshot):
        # Asked each time a document's statements are given, never left to be thought of.
        schema["required"].append("rules_unheld")
    else:
        schema["properties"].pop("rules_unheld")
    if snapshot is not None and (held := shown_held(snapshot)):
        # A definition held in this conversation is written by its id: the reference is the
        # schema's only while one is (a request without one is as before), for either
        # writer, as the catalog and the rules name it by its id alone for either.
        schema = with_references(
            schema,
            measures=over_many_rows(held.values()),
            classes=names_classes(held.values()),
            days=undated(held.values()),
        )
    if snapshot and snapshot.identifier_format == "scoped-v1":
        for model in [schema, *schema.get("$defs", {}).values()]:
            field = model.get("properties", {}).get("table")
            if field is not None:
                field["description"] = (
                    "The catalog table id exactly as supplied, not a physical SQL name."
                )
    return {
        "toolSpec": {
            "name": "record_query",
            "description": "Record the QuerySpec. The input is the spec itself, with answerable, "
            "measures, dimensions, filters and period at the top level.",
            "inputSchema": {"json": schema},
        }
    }


def _with_also(definitions: dict[str, Any]) -> None:
    """Clarification.also shown in the record_query tool's schema (its own is skipped)."""
    clarification = definitions.get("Clarification")
    if clarification is None:
        return
    also = TypeAdapter(list[AlsoAsked]).json_schema(ref_template="#/$defs/{model}")
    definitions.update(also.pop("$defs", {}))
    clarification.setdefault("properties", {})["also"] = also | {
        "default": [],
        "description": "kind term일 때 같은 질문으로 함께 묻는 다른 말들 (답에 필요한데 아직 "
        "모르는 말이 둘 이상이면 모두 한 번에). 이때 options는 비우고 question은 말마다 묻는다",
    }


MAX_DIAGNOSTIC = 1200


@dataclass(frozen=True)
class InvalidSpec:
    """The original model input and the value-free reason it could not be validated."""

    raw: str
    diagnostic: str

    def __str__(self) -> str:
        return self.diagnostic


# A spec sent back, and what its writer is told of it: why it did not hold, or what to look at
# in it once more (second_look.LookAgain).
type SpecFailure = tuple[QuerySpec | None, str | InvalidSpec]


class IntentError(ValueError):
    """Keep the model input separate from the diagnostic sent as its tool result."""

    def __init__(
        self, message: str, raw: str = "", *, code: str = "intent", diagnostic: str = ""
    ) -> None:
        super().__init__(message)
        self.raw = raw
        self.code = code
        self.retry = InvalidSpec(raw, (diagnostic or message)[:MAX_DIAGNOSTIC])


def _validation_diagnostic(error: ValidationError) -> str:
    issues = error.errors(include_input=False, include_context=False, include_url=False)
    lines = [f"- {field_path(issue['loc'])}: {issue['type']}" for issue in issues[:8]]
    return (
        "record_query input validation failed. Correct these fields using its schema:\n"
        + "\n".join(lines)
    )[:MAX_DIAGNOSTIC]


def _answers(found: dict[str, Any]) -> bool:
    """Whether a reading says it answers, `answerable` read as the spec reads it (a "false"
    string is false); one unreadable or missing is held as answering. A question back or a
    refusal reads no records: no record table is held to it (spec._record_source_authored)."""
    try:
        return TypeAdapter(bool).validate_python(found.get("answerable", True))
    except ValidationError:
        return True


def _missing_record_source(found: Any) -> bool:
    return (
        isinstance(found, dict)
        and found.get("answerable") is True
        and bool(found.get("dimensions"))
        and not found.get("measures")
        and not found.get("over")
        and not found.get("funnel")
        and not found.get("records_from")
    )


def _unwrapped(found: Any, depth: int = 0) -> Any:
    """The QuerySpec in a tool input: as given, or wrapped in another object or written
    as JSON text inside one (a model sometimes nests it under a parameter name)."""
    if isinstance(found, str) and depth:
        try:
            found = json.loads(found)
        except ValueError:
            return None
    if not isinstance(found, dict):
        return None
    if "answerable" in found or depth > 3:
        return found if "answerable" in found else None
    for value in found.values():
        inner = _unwrapped(value, depth + 1)
        if inner is not None:
            return inner
    return found if depth == 0 else None


# The fields of a spec that list things, none of them by default.
_LISTS = frozenset(name for name, field in QuerySpec.model_fields.items() if field.default == [])


def _lists_as_written(answer: dict[str, Any]) -> dict[str, Any]:
    """`answer` with "" written for a list read as none of it, and one rule of a document
    written alone as the list of it: a figure right in every other field was read again, or
    lost, for the shape of an empty list."""
    return as_listed({n: v for n, v in answer.items() if v != "" or n not in _LISTS})


# The names the question is sent to the model with (question_payload): the model may write
# them in its reason, and the reason shown says them in words (shown_reason).
PAYLOAD_KEYS = (
    "today",
    "question",
    "reader_language",
    "data_until",
    "answered",
    "requested_services",
)


def question_payload(
    question: str,
    snapshot: KnowledgeSnapshot,
    today: date,
    answered: list[dict[str, str]] | None = None,
    chosen: tuple[str, ...] = (),
) -> dict[str, Any]:
    """The question as the model reads it, with the day and the data's last day."""
    from core.query.alike_tables import selection_payload
    from core.query.asked_words import reader_payload
    from core.query.partitioned_scope import payload as partitioned_payload
    from core.query.requested_service import requested_service

    payload: dict[str, Any] = {
        "today": today.isoformat(),
        "question": question,
        **reader_payload(),
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
    }
    selected = requested_service(snapshot, question, chosen)
    if selected is not None:
        payload["requested_services"] = {
            "names": list(selected.names),
            "tables": sorted(selected.tables),
            "rule": (
                "These services were explicitly selected by the person. Choose metrics "
                "and clarification alternatives within them. Other tables are "
                "join/dependency context only."
            ),
        }
    from core.query.service_choice import person_words

    person = person_words()
    if person and person.strip() != question.strip():
        # An agent's calculation: `question` is its rewording of what the person said.
        payload["person_said"] = {
            "words": person,
            "rule": (
                "The person's own words; `question` is an assistant's rewording of them, "
                "or one part of them. Compute what `question` asks, no more. A date, number, "
                "name or value the person stated holds over the rewording; quote a stated "
                "period from these words as the person wrote it."
            ),
        }
    newest = _newest_data(snapshot)
    if newest:
        # Measured coverage of the catalog. The resolver uses the requested facts for last month.
        payload["data_until"] = newest
    if answered:
        payload["answered"] = held_answered(snapshot, answered)
    return payload


# The id the sent-back answer's tool call and its result share (the first answer's own is
# not kept: Bedrock reads only that the two match).
_SENT_BACK_ID = "record_query_sent_back"


# The fields of a spec that say which rows are read and what is computed of them.
_READS = ("over", "funnel", "measures", "dimensions", "filters", "period", "during")
_READS += ("windows", "rows_in", "near")


def _without_counted_source(answer: dict[str, Any], snapshot: KnowledgeSnapshot) -> dict[str, Any]:
    """`answer` (a tool input) without the record table it names beside figures, an inner
    question or steps, where the spec reads that very table: it reads those records, and the
    field, a plain record list's, says no more. Sent back for it, the whole spec was written
    again, 10 to 20 s to say the same: in 29 of 390 recorded turns where the figures were on
    that table alone, once with a term of its formula lost, then in 12 of 806 where it was read
    beside them or inside, 10 of them written again to the letter. A table nothing of the spec
    reads is sent back still: which of the two holds the records asked is the model's to say."""
    source = answer.get("records_from")
    if (
        not _answers(answer)
        or not isinstance(source, dict)
        or not any(answer.get(field) for field in ("measures", "over", "funnel"))
    ):
        return answer
    on = {metric.id: metric.table for metric in snapshot.metrics}
    if source.get("table") not in _tables_of([answer.get(field) for field in _READS], on):
        return answer
    return {field: value for field, value in answer.items() if field != "records_from"}


def _tables_of(part: Any, metrics: Mapping[str, str]) -> list[str]:
    """The tables a part of a spec, as it was written, names to be read. A metric is
    computed on its own (`metrics`), whatever table is written beside it."""
    if isinstance(part, list):
        return [table for one in part for table in _tables_of(one, metrics)]
    if not isinstance(part, dict):
        return []
    metric = part.get("metric")
    named = metrics.get(str(metric)) if metric else part.get("table")
    inner = [value for value in part.values() if isinstance(value, dict | list)]
    return [*([named] if isinstance(named, str) else []), *_tables_of(inner, metrics)]


def _sent_back(
    spec: QuerySpec | None, error: str | InvalidSpec, edit: SpecEdit | None = None
) -> list[dict[str, Any]]:
    """The turns a previous answer is sent back with: its record_query call as made (`edit`: with
    its record of the answer it edits), and the call's result, an error saying why it did not
    answer, to be mended by what changes in it alone (query/amended.py). Told as a tool call and its
    result, never as text: echoed as a text turn, the model answered the forced call with
    the call's bare template ({"$PARAMETER_NAME": "answerable"}) in about one send-back
    in six, whichever chat rule it was told; told as a call, in none."""
    if spec is None:
        # The answer did not hold a QuerySpec at all: what it wrote, a call when it is one.
        raw = error.raw if isinstance(error, InvalidSpec) else error
        try:
            given: Any = json.loads(raw)
        except ValueError:
            given = None
        retry = (
            "이 답은 QuerySpec 형식이 아니었습니다. record_query 도구의 입력으로 "
            "QuerySpec의 필드(answerable부터)를 그대로 채워 다시 답하세요."
        )
        if isinstance(error, InvalidSpec):
            retry += f"\n{error.diagnostic}"
        if not isinstance(given, dict):
            # Not a call's input (cut, or not JSON): its turn as it answered; never an
            # empty block (Bedrock refuses one).
            return [
                {"role": "assistant", "content": [{"text": raw.strip() or "(빈 답)"}]},
                {"role": "user", "content": [{"text": retry}]},
            ]
    else:
        from core.query.amended import as_called, how

        given = as_called(spec, edit)
        if isinstance(error, LookAgain):
            return _called(given, f"{error}{how(given, looked=True)}", "success")
        retry = (
            f"이 spec으로는 답하지 못했습니다: {error}\n"
            "카탈로그에 있는 지표 id와 컬럼만 써서 다시 답하세요."
        )
    if (
        isinstance(given, dict)
        and given.get("records_from")
        and (
            given.get("measures")
            or given.get("over")
            or given.get("funnel")
            or not given.get("dimensions")
        )
    ):
        retry += " 집계·인사·확인 질문에는 records_from을 null로 두세요."
    if _missing_record_source(given):
        retry += (
            " 기록 목록의 기준 테이블을 records_from.table에 명시하세요. "
            "출력 컬럼 순서로 추측하지 마세요."
        )
    if spec is not None:
        from core.query.amended import how

        retry += how(given)
    return _called(given, retry, "error")


def _called(given: Any, told: str, status: str) -> list[dict[str, Any]]:
    """A record_query call with the input `given`, and its result `told`."""
    call = {"toolUseId": _SENT_BACK_ID, "name": "record_query", "input": given}
    result = {"toolUseId": _SENT_BACK_ID, "content": [{"text": str(told)}], "status": status}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


def to_spec(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    history: list[dict[str, str]] | None = None,
    failed: SpecFailure | None = None,
    answered: list[dict[str, str]] | None = None,
    fitted: Fitted | None = None,
    chosen: tuple[str, ...] = (),
    *,
    membership: bool = False,
) -> tuple[QuerySpec, dict[str, int]]:
    """The spec and its tokens of `written` (its follow-up's record of an edit aside)."""
    spec, tokens, _, _ = written(
        question,
        snapshot,
        client,
        model_id,
        today,
        history,
        failed,
        answered,
        fitted,
        chosen,
        membership=membership,
    )
    return spec, tokens


def written(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    history: list[dict[str, str]] | None = None,
    failed: SpecFailure | None = None,
    answered: list[dict[str, str]] | None = None,
    fitted: Fitted | None = None,
    chosen: tuple[str, ...] = (),
    *,
    membership: bool = False,
    failed_edit: SpecEdit | None = None,
) -> tuple[QuerySpec, dict[str, int], SpecEdit | None, Given]:
    """`failed`: a previous spec for this question and why it could not run (`failed_edit`: what
    its writer said of the answer it edits).
    `answered`: the user's answers to what was asked back about it. `fitted`: the
    catalog, fitted already (fitted_catalog), else fitted here. With the spec and its
    tokens, a follow-up's record of how it edits the spec shown before it (spec_edit), none
    when there was no spec before; and what it was given to read the question by (Given)."""
    # The catalog is the same for every question on this version: cache it.
    from core.query.membership_authoring import rules
    from core.query.period_order import newest_grain

    period_grain = newest_grain(question)
    square_root = square_root_for(snapshot, question, answered)
    knowledge = compact_catalog_blocks(
        (
            fitted
            or fitted_catalog(
                snapshot,
                question=question,
                membership=membership,
                square_root=square_root,
                period_order=bool(period_grain),
            )
        ).blocks()
    )
    system = [
        {"text": writer_system(system_for(snapshot), question, snapshot)},
        BLOCK,
        *([{"text": rules()}] if membership else []),
        *knowledge,
    ]
    from core.query.previous_answer import edits_elsewhere, previous_answer, with_edit_fields
    from core.query.previous_answer import payload as previous_payload

    previous = previous_answer()
    # A spec shown before is edited as typed (spec_edit): what of it is removed or replaced.
    edit_fields = SpecEdit if previous is not None and previous.spec is not None else None

    payload = question_payload(question, snapshot, today, answered, chosen)
    # The answer shown before it, when there is one: what an edit of it starts from.
    payload |= previous_payload("spec", snapshot=snapshot)
    from core.query.worked_examples import payload as examples_payload

    # Confirmed answers alike, when there are some: how they were computed, in the
    # request alone (never what the question was given: _spec_unsaid reads none).
    payload |= examples_payload()
    messages = []
    for turn in history or []:
        messages.append({"role": "user", "content": [{"text": turn["question"]}]})
        messages.append({"role": "assistant", "content": [{"text": turn["summary"]}]})
    messages.append(
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    )
    given = Given(
        knowledge=tuple(b["text"] for b in knowledge if "text" in b),
        said=tuple(b["text"] for m in messages for b in m["content"]),
    )
    messages = said_once(messages)
    before: dict[str, Any] | None = None
    if failed:
        spec, why = failed
        # As it wrote it: what the code placed by a document's rule is no fault of its own.
        sent = _sent_back(spec and rows_as_written(snapshot, spec), why, failed_edit)
        if spec is not None:
            before = sent[0]["content"][0]["toolUse"]["input"]
        messages.extend(sent)
    from core.query.prompt_aliases import aliases

    tool_given = with_edit_fields(
        tool_spec(
            snapshot,
            membership=membership,
            square_root=square_root,
            period_order=bool(period_grain),
        ),
        edit_fields,
    )
    # The request's generated ids as short aliases, read back from its answer below.
    names = aliases(snapshot)
    response = converse_within(
        client,
        "intent",
        modelId=model_id,
        system=names.minted(system),
        messages=names.minted(messages),
        toolConfig={
            "tools": [tool_given],
            "toolChoice": {"tool": {"name": "record_query"}},
        },
        # No sampling setting: the model refuses `temperature` (phase 3 measures what varies).
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    if stopped(response):
        # A reading cut at its limit is none, whole as its form may be: what it holds never
        # says what it was about to write (a breakdown with its figures gone, figures with
        # their conditions gone). Asked again under the same limit it is cut again, so a
        # later path writes the question (no retry: no raw). 2026-12-28: a long formula cut
        # twice, its second reading held to be a list of records, ended with no answer.
        how = ended(response, "record_query")
        raise IntentError(
            "모델의 답이 출력 한도에서 잘렸습니다."
            if how.why == CUT_OFF
            else "모델이 질문을 해석하지 못했습니다.",
            code=f"intent.{how.why}",
        )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        raise IntentError("모델이 질문을 해석하지 못했습니다.")
    tool = {**tool, "input": names.unmint(tool["input"])}
    answer = _unwrapped(tool["input"])
    if before is not None and isinstance(answer, dict):
        from core.query.amended import laid_over

        # What it changed of the call shown it, the rest as that said it.
        answer = laid_over(before, answer)
        tool["input"] = answer
    # Whether it edits the previous answer: a record of the follow-up, never the spec's.
    edits = answer.pop("edits_previous", None) if isinstance(answer, dict) else None
    changed = (
        answer.pop("changed", None)
        if isinstance(answer, dict) and edit_fields is not None
        else None
    )
    if isinstance(tool["input"], dict):
        edits = tool["input"].pop("edits_previous", edits)
        if edit_fields is not None:
            changed = tool["input"].pop("changed", changed)
    edit = (
        edit_of({"edits_previous": edits, "changed": changed}) if edit_fields is not None else None
    )
    if (elsewhere := edits_elsewhere(edits)) is not None and not _asks_back(answer, answered or []):
        from core.query.previous_answer import FOLLOWS_ELSEWHERE, FOLLOWS_ELSEWHERE_REASON

        # SQL another path wrote is no spec to edit: that path edits it (no retry: no raw),
        # once the person has said what the question leaves open. It can ask them nothing, and
        # what they have said is not asked of them again.
        raise IntentError(
            FOLLOWS_ELSEWHERE_REASON.format(engine=elsewhere.engine), code=FOLLOWS_ELSEWHERE
        )
    context = {**MODEL, "allow_row_sqrt": square_root}
    if membership:
        context["membership"] = True

    def taken(given: dict[str, Any]) -> QuerySpec | None:
        """The spec an input is, None for one that is none."""
        try:
            kept = _without_counted_source(given, snapshot)
            return QuerySpec.model_validate(kept, context=context, extra="forbid")
        except ValidationError:
            return None

    if isinstance(answer, dict):
        schema = tool_given["toolSpec"]["inputSchema"]["json"]
        answer = read_as_lists(_lists_as_written(answer), schema, taken)
        if (kept := _without_counted_source(answer, snapshot)) is not answer:
            mark("record_source.dropped")
            answer = kept
    from core.query.membership_intent import INVALID, declared, raw_marker

    membership_declared = membership and (declared(answer) or declared(tool["input"]))
    membership_failure = (
        raw_marker(answer.get("unsupported")) or INVALID if isinstance(answer, dict) else INVALID
    )
    if _missing_record_source(answer):
        from core.query.record_source import MISSING, REQUIRED

        raise IntentError(
            MISSING,
            raw=json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000],
            code=membership_failure if membership_declared else REQUIRED,
            diagnostic="record_query input validation failed:\n- records_from.table: missing",
        )
    try:
        spec = QuerySpec.model_validate(answer, context=context, extra="forbid")
        if spec.newest_period_first and (
            period_grain is None
            or len(spec.dimensions) != 1
            or spec.dimensions[0].time_grain != period_grain
        ):
            raise IntentError("newest_period_first requires the requested calendar dimension.")
        if (
            snapshot.identifier_format == "scoped-v1"
            and canonical_tables(spec, snapshot.table_aliases) != spec
        ):
            raise IntentError(
                "물리 테이블 이름 대신 카탈로그에 표시된 테이블 id를 그대로 사용하세요.",
                raw=json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000],
                code=membership_failure if membership_declared else "intent",
            )
        from core.query.dimension_order import requested_dimension_order

        prior = (
            previous.spec
            if previous
            and edit
            and edit.edits_previous
            and not any(c.part in ("order", "grain") for c in edit.changed)
            else None
        )
        if spec.newest_period_first and spec.sort is not None and spec.sort.dimension == 0:
            # Said twice: the order asked stands, with what follows it, but the other way round.
            turned = spec.sort.descending
            spec = spec.model_copy(
                update={"newest_period_first": False} if turned else {"sort": None}
            )
        order = requested_dimension_order(question, spec, prior)
        if spec.dimension_order is not None and spec.dimension_order != order:
            raise IntentError("A dimension order must be grounded in the current request.")
        # The writer's own order by that dimension says what follows it too.
        if order and not (spec.sort and spec.sort.dimension == order.dimension):
            spec = spec.model_copy(update={"dimension_order": order, "sort": None})
        from core.query.shown_places import places_shown

        edited = previous.spec if previous and edit and edit.edits_previous else None
        return places_shown(spec, edited), tokens, edit, given
    except ValidationError as error:
        raw = json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000]
        diagnostic = _validation_diagnostic(error)
        if membership_declared:
            from core.query.refusals import KO

            # No valid spec exists to freeze for a retry. Do not let a rewrite erase
            # the explicit operation and then answer a different population.
            raise IntentError(
                KO["membership.unsupported"],
                raw=raw,
                code=membership_failure,
                diagnostic=diagnostic,
            ) from error
        if (
            isinstance(answer, dict)
            and _answers(answer)
            and (
                answer.get("records_from")
                or (
                    answer.get("dimensions")
                    and not answer.get("measures")
                    and not answer.get("over")
                    and not answer.get("funnel")
                )
            )
        ) or any(
            error["type"] in {"record_source_required", "record_source_forbidden"}
            or error["loc"][:1] == ("records_from",)
            for error in error.errors()
        ):
            from core.query.record_source import FORBIDDEN, MISSING, REQUIRED

            message = (
                FORBIDDEN
                if any(item["type"] == "record_source_forbidden" for item in error.errors())
                else MISSING
            )
            raise IntentError(message, raw=raw, code=REQUIRED, diagnostic=diagnostic) from error
        # Which fields, never the values the model wrote in them (its raw output).
        fields = sorted({field_path(e["loc"]) for e in error.errors()})
        said = f"해석 결과가 형식에 맞지 않습니다(필드: {', '.join(fields[:5])})."
        raise IntentError(said, raw=raw, diagnostic=diagnostic) from error
