"""A stored answer read again under its reader's scope as it is now.

A member's answer was computed within their scope when they asked; an owner may narrow
that scope since (fewer tables, a column denied). What the answer read is checked again
on every read of it, by the check the ask path holds its SQL to (access.reads_within):
the tables its SQL and its comparison's SQL read, and the columns they name. One that
read anything the scope no longer lets its reader read is served as the question
alone: no rows, no SQL, no numbers, no spec, and why (`withheld`, a code the screen
says in the reader's words). A member kept to part of the data is never shown what the
documents say (evidence): documents describe every table.

One whose SQL reads within the scope, made within a wider one the scope no longer
covers, is served as computed alone, field by field (COMPUTED_* and SAID_* below): its
rows, its SQL and the notes that say what that SQL computed; not what was said in the
wider scope beside them (the model's reasons and words, a note naming another
definition or table, a word taught from the answer). A comparison, asked after the
answer, is held to the scope it was asked within: its SPARQL and its message are served
only while that one is covered too.

The documents a member may read are granted apart from their tables (DataScope.documents),
and an SQL computes what a document defines as it says it: one whose tables they may read
says its formula all the same. So an answer read with a document its reader may not open
(now: a grant taken back, a member of all of the data kept to part of it since) is withheld
whole (SOURCE), its SQL and its numbers with it (_documents_readable).

Every read of a stored question for a person goes through `within_scope`: the API's
question routes, the conversation's history, the answerer's stream, the steward's
opening on a question, the turns a follow-up is read in the light of.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from threading import Lock

import sqlglot
from pydantic import BaseModel
from sqlglot import exp
from sqlglot.errors import SqlglotError

from application.artifacts import ArtifactStore
from application.knowledge.views import view_of
from application.projects.access import reads_within
from application.questions.question_store import AnsweredScope, OntopRun, Question, as_served
from core.knowledge.identifiers import column_parts, physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import ACCESS_CONDITION, Answer
from core.query.column_schema import read_schema
from core.query.definitions_read import UNVERIFIABLE, field_sources_current
from core.query.execution_trace import fingerprint
from core.query.firewall import EVERYTHING, DataScope, Refused, _check_bound
from core.query.names_said import explicit_code
from core.query.notes import Note
from core.query.path import Fallthrough
from core.query.row_scope import row_view, rows_stored, unheld
from core.query.row_values import join_values_kept, values_kept
from core.query.spec import Condition
from core.query.sql_reads import _origin
from core.sqltree import made_by_with

# Why an answer is not shown: its reader's scope no longer covers what it read.
NARROWED = "access.narrowed"
# An otherwise readable calculation includes a condition the reader cannot see.
CONDITION = ACCESS_CONDITION
# Or a document it was read with is not theirs to open.
SOURCE = "source.access"

# A relation an answer's SQL reads (database.table, as written) as the knowledge names the
# table, by the id a scope names it by; None: the knowledge names no one table so (none,
# or two of one name, as two sources may hold): read as outside every scope.
Relations = Callable[[str], str | None]


@dataclass(frozen=True)
class QuestionReads:
    """What an answer stored in a project is read again by: how the project's knowledge names
    what its SQL reads; the field declarations of its documents as they are now, which a
    stored SQL answer may depend on; and whether the knowledge of a version, or a document's
    definition held now, is in the words of a document the scope does not read (`spoken`;
    None: nothing tells, and it is taken to be)."""

    names: Relations
    field_sources: Callable[[], dict[str, str]]
    spoken: Callable[[int, DataScope], bool] | None = None

    def __call__(self, name: str) -> str | None:
        return self.names(name)


def batch_reads(names: Relations) -> Relations:
    """One current document reading shared by one batch of served results."""
    if not isinstance(names, QuestionReads):
        return names
    source = names.field_sources
    current: dict[str, str] | None = None
    lock = Lock()

    def once() -> dict[str, str]:
        nonlocal current
        with lock:
            if current is None:
                current = source()
            return current

    return QuestionReads(names.names, once, names.spoken)


def field_receipts(recorded: dict[str, str] | None) -> dict[str, str]:
    """The ordinary document editions read with this result."""
    return {key: value for key, value in (recorded or {}).items() if key.startswith("document:")}


def fields_readable(recorded: dict[str, str] | None, scope: DataScope, names: Relations) -> bool:
    if not field_receipts(recorded):
        return True
    return (
        scope == EVERYTHING
        and isinstance(names, QuestionReads)
        and field_sources_current(recorded, names.field_sources())
    )


@dataclass(frozen=True)
class _Catalog:
    """One knowledge reading for both physical names and the row values a reader sees."""

    read: Callable[[], tuple[KnowledgeSnapshot | None, Relations]]
    predicates: Callable[[DataScope], _Predicates | None]

    def __call__(self, name: str) -> str | None:
        return self.read()[1](name)


def relations(
    snapshot: KnowledgeSnapshot | None, *, artifacts: ArtifactStore | None = None
) -> Relations:
    return lazily(lambda: snapshot, artifacts=artifacts)


def _names(snapshot: KnowledgeSnapshot | None) -> Relations:
    """How `snapshot`, the project's whole knowledge (not a reader's view of it: a table
    they may not see must still be found, to be one they may not read), names what SQL
    reads. Legacy knowledge names a table by its physical name; scoped, by a registry id,
    found by name only where one table has it. No knowledge names none."""
    if snapshot is None:
        return lambda _relation: None
    if snapshot.identifier_format == "legacy":
        return lambda relation: relation
    named = physical_ids(snapshot)
    return lambda relation: named.get(relation.lower())


def lazily(
    load: Callable[[], KnowledgeSnapshot | None], *, artifacts: ArtifactStore | None = None
) -> Relations:
    """`relations` of the snapshot `load` reads, read once, when a relation is first
    asked: a question with no SQL (a greeting, a choice asked back) reads none."""
    found: list[tuple[KnowledgeSnapshot | None, Relations]] = []
    lock = Lock()

    def resolve() -> tuple[KnowledgeSnapshot | None, Relations]:
        if not found:
            with lock:
                if not found:
                    snapshot = load()
                    found.append((snapshot, _names(snapshot)))
        return found[0]

    # A batch can show many statements from one immutable snapshot. Cache
    # the column index and the row policy only, never a question or a verdict.
    last: tuple[DataScope, _Predicates | None] | None = None
    row_lock = Lock()

    def predicates(scope: DataScope) -> _Predicates | None:
        nonlocal last
        with row_lock:
            if last is None or last[0] is not scope:
                last = (scope, _predicate_catalog(resolve()[0], scope, artifacts))
            return last[1]

    return _Catalog(resolve, predicates)


def _read_by(sql: str) -> tuple[set[str], set[str], exp.Expr] | None:
    """The tables (database.table) `sql` reads and the column names it reads them by
    ("*": all of a table's); None when it cannot be read (never an answer's SQL: it ran,
    held to the firewall)."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    except SqlglotError:
        return None
    if len(statements) != 1:
        return None
    [statement] = statements
    tables: set[str] = set()
    for table in statement.find_all(exp.Table):
        if not table.db and made_by_with(table):
            continue
        if not table.db:
            return None  # every table the firewall lets run is named with its database
        tables.add(f"{table.db}.{table.name}")
    columns = {c.name for c in statement.find_all(exp.Column) if c.name}
    # A star read as a row's columns (SELECT *, t.*), not a count's (COUNT(*)).
    if any(isinstance(s.parent, exp.Select | exp.Column) for s in statement.find_all(exp.Star)):
        columns.add("*")
    return tables, columns, statement


def _matched_values(column: exp.Column) -> list[str]:
    """Literal equality matches in the evidence, in either order and inside casts."""
    side: exp.Expr = column
    while isinstance(side.parent, exp.Cast | exp.Paren):
        side = side.parent
    compare = side.parent
    if isinstance(compare, exp.EQ):
        candidates = [compare.expression if compare.this is side else compare.this]
    elif isinstance(compare, exp.In) and compare.this is side:
        candidates = compare.expressions
    else:
        return []
    values = []
    for value in candidates:
        while isinstance(value, exp.Cast | exp.Paren):
            value = value.this
        if isinstance(value, exp.Neg) and isinstance(value.this, exp.Literal):
            values.append("-" + str(value.this.this))
        elif isinstance(value, exp.Boolean):
            values.append(str(value.this).lower())
        elif isinstance(value, exp.Literal):
            values.append(str(value.this))
    return values


@dataclass(frozen=True)
class _Predicates:
    known: dict[str, str]
    columns: dict[str, set[str]]
    allowed: dict[str, frozenset[str]]
    guarded: set[tuple[str, str]]
    visible_joins: set[str]
    display: Callable[[], KnowledgeSnapshot | None]

    @cached_property
    def shown(self) -> KnowledgeSnapshot | None:
        return self.display()

    @cached_property
    def defaults(self) -> set[tuple[str, str]]:
        # Apply document, table and column permissions before considering
        # a shared default. It is public only for that precise field.
        if self.shown is None:
            return set()
        return {
            (f"{ref.table}.{ref.column.lower()}", value)
            for term in self.shown.terms
            if term.default_filter
            for ref in term.refers
            if ref.table and ref.column
            for value in ref.values
        }


def _predicate_catalog(
    snapshot: KnowledgeSnapshot | None, scope: DataScope, artifacts: ArtifactStore | None
) -> _Predicates | None:
    if snapshot is None:
        return None
    rows = scope.translated(snapshot.table_aliases).rows
    held = row_view(snapshot, rows)
    if held is None or unheld(snapshot, rows):
        return None
    allowed = {f"{t}.{c.lower()}": vs for (t, c), vs in held.names.kept.items()}
    # Keep ordinary detail lookups on row identifiers. Only the private values
    # a relationship supplies on those columns are guarded here.
    guarded = {
        (f"{j.parent_table}.{c.lower()}", v)
        for j in snapshot.joins
        for c, v in j.parent_conditions
        if not values_kept(held.names, j.parent_table, c, [v])
    }
    known = physical_ids(snapshot)
    columns = {t.id: {c.name.lower() for c in t.columns} for t in snapshot.tables}

    def display() -> KnowledgeSnapshot | None:
        # Names alone suffice to check a physical read. A shared default or
        # a relationship choice needs the evidence for this exact version.
        if artifacts is None:
            return None
        try:
            return view_of(artifacts, snapshot, scope)
        except Exception as error:
            # Do not turn failure to establish one exception into permission,
            # or prevent the other questions in this batch from being read.
            logging.getLogger(__name__).warning(
                "question.display_unavailable type=%s", type(error).__name__
            )
            return None

    visible_joins = {j.id for j in snapshot.joins if join_values_kept(held, j)}
    return _Predicates(known, columns, allowed, guarded, visible_joins, display)


def _predicates(names: Relations, scope: DataScope) -> _Predicates | None:
    while isinstance(names, QuestionReads):
        names = names.names
    return names.predicates(scope) if isinstance(names, _Catalog) else None


def _asked_filters(question: Question) -> set[tuple[str, str]]:
    """A literal explicitly requested for a field of this calculation. Neither
    the agent's subquestion nor an earlier example speaks for the person."""
    answer = question.answer
    if not answer or not answer.spec:
        return set()
    words = (
        question.person_words
        if question.agent_turn_id
        else ("" if question.parent_id else question.question)
    )
    asked: set[tuple[str, str]] = set()
    for f in answer.spec.filters:
        if not isinstance(f, Condition) or f.op not in ("=", "in"):
            continue
        for value in f.value if isinstance(f.value, list) else [f.value]:
            if explicit_code(value, words):
                asked.add((f"{f.table}.{f.column.lower()}", value))
    return asked


def _row_values_shown(
    statement: exp.Expr,
    scope: DataScope,
    names: Relations,
    asked: set[tuple[str, str]] | None = None,
) -> bool:
    """Check values by physical origin. A user's own WHERE filter is no
    permission to expose a hidden join condition, diagnostic or saved example."""
    if not any(_matched_values(c) for c in statement.find_all(exp.Column)):
        return True
    policy = _predicates(names, scope)
    if not policy or not isinstance(statement, exp.Query):
        return False
    tables = {f"{t.db}.{t.name}".lower() for t in statement.find_all(exp.Table) if t.db}
    known = {t: policy.known[t] for t in tables if t in policy.known}
    try:
        levels = _check_bound(statement, known, policy.columns, scope)
    except Refused, SqlglotError, ValueError, KeyError:
        return False
    for level in levels:
        for column in level.columns:
            values = _matched_values(column)
            if not values:
                continue
            place = _origin(level, column, known)
            if place is None:
                # An expression can hide the origin of a named relationship value.
                if any(v in values for _, v in policy.guarded):
                    return False
                continue
            for value in values:
                key = (place, value)
                private = key in policy.guarded or (
                    place in policy.allowed and value not in policy.allowed[place]
                )
                if not private:
                    continue
                if isinstance(
                    column.find_ancestor(exp.Where, exp.Join, exp.Select), exp.Where
                ) and ((asked and key in asked) or key in policy.defaults):
                    continue
                return False
    return True


def _sql_said(question: Question) -> list[str]:
    """The SQL whose rows the question shows: its answer's and its comparison's."""
    answer, compared = question.answer, question.ontop
    said = [answer.sql if answer else "", compared.sql if compared else ""]
    return [sql for sql in said if sql]


def _withheld_sql(
    sql: str, scope: DataScope, names: Relations, asked: set[tuple[str, str]] | None = None
) -> str:
    """Why `sql` cannot be shown: each relation it reads named once by the
    knowledge (else not: fail closed), and that table and the columns read within it."""
    read = _read_by(sql)
    if read is None:
        return NARROWED
    relations, columns, statement = read
    tables = [names(relation) for relation in relations]
    if any(table is None for table in tables):
        return NARROWED
    if not reads_within(scope, [t for t in tables if t is not None], columns):
        return NARROWED
    if scope.rows and not _row_values_shown(statement, scope, names, asked):
        return CONDITION
    return ""


def _covers(now: DataScope, then: DataScope) -> bool:
    """Whether a reader held to `now` may read all a member held to `then` could: each of
    its tables, and none of its columns `now` denies that `then` did not."""
    if now.tables is not None:
        if then.tables is None:
            return False
        if not {t.lower() for t in then.tables} <= {t.lower() for t in now.tables}:
            return False
    denied_then = {c.lower() for c in then.denied_columns}
    readable_then = None if then.tables is None else {t.lower() for t in then.tables}
    for column in now.denied_columns:
        table = column_parts(column.lower())[0]
        if column.lower() not in denied_then and (readable_then is None or table in readable_then):
            return False
    # Each of `now`'s row rules held by one of `then`'s over the same thing with values
    # it keeps (core.query.row_scope): an answer made over store 3's rows is no reader of
    # store 4's, nor one made over every row a reader of store 3's.
    for rule in now.rows:
        target = (rule.concept, rule.table.lower(), rule.column.lower())
        if not any(
            (r.concept, r.table.lower(), r.column.lower()) == target and r.values <= rule.values
            for r in then.rows
        ):
            return False
    return True


def _documents_within(then: AnsweredScope | None, scope: DataScope) -> bool:
    """Whether each document what was made within `then` may say the words of is one `scope`
    reads: each granted then is granted now, a collection by its own name. False when they
    were not kept, or were every document's (its asker read all of the data)."""
    if scope == EVERYTHING:
        return True
    granted = None if then is None else then.documents
    return granted is not None and all(scope.reads_source(target) for target in granted)


def _within(then: AnsweredScope | None, scope: DataScope) -> bool:
    """Whether what was made within `then` was made within a scope `scope` covers, its
    documents as its data; False when that scope was not kept (made before it was)."""
    return then is not None and _documents_within(then, scope) and _covers(scope, then.as_scope())


def said_to(then: AnsweredScope | None, scope: DataScope) -> bool:
    """Whether what was said to a person who could read `then` may be said again to one held
    to `scope`: to one of all of the data, always; else while `scope` covers it, and never
    where it was not kept."""
    return scope == EVERYTHING or _within(then, scope)


def _made_within(question: Question, scope: DataScope) -> bool:
    """Whether the question's answer was made within a scope `scope` covers."""
    return _within(question.answered_within, scope)


def case_readable(sql: str, then: AnsweredScope | None, scope: DataScope, names: Relations) -> bool:
    """Whether a confirmed case (verified_examples) may be shown to a reader held to
    `scope`: its SQL read within `scope` and made within a scope `scope` covers, as a
    stored answer is (_readable). One kept before the scope it was made within was is
    shown to a reader of all of the data alone: nothing says whose part it read."""
    if scope == EVERYTHING:
        return True
    return _within(then, scope) and not _withheld_sql(sql, scope, names)


def _says(question: Question) -> bool:
    """Whether the question says anything of its own beside its question: an answer, a
    comparison, or an error (a run that failed records it alone)."""
    return question.answer is not None or question.ontop is not None or bool(question.error)


def read_of(answer: Answer | None) -> list[str]:
    """The documents an answer was read with the definitions of (document:<id>): one whose
    definitions could not all be recorded, a document nobody can name with them."""
    recorded = answer.document_definitions if answer else None
    return sorted(
        {
            "document:"
            if key == UNVERIFIABLE
            else f"document:{key.removeprefix('document:').partition('#')[0]}"
            for key in recorded or ()
        }
    )


def _documents_readable(question: Question, scope: DataScope, names: Relations) -> bool:
    """Whether no document its reader may not open says any of what the question shows. The
    documents' definitions its answer was read with are kept with it (document_definitions):
    one of such a document, and it does. What was approved from a document is written into an
    SQL and recorded nowhere, so an SQL made with more documents than `scope` reads is shown
    only where the knowledge it was answered on says nothing of theirs (QuestionReads.
    spoken); one whose definitions were not all recorded, not at all."""
    answer, compared = question.answer, question.ontop
    recorded = answer.document_definitions if answer else None
    if any(
        not scope.reads_source(key if key.startswith("document:") else f"document:{key}")
        for key in recorded or ()
        if key != UNVERIFIABLE
    ):
        return False
    made = [question.answered_within] if answer and answer.sql else []
    made += [compared.compared_within] if compared and compared.sql else []
    if all(_documents_within(then, scope) for then in made):
        return True
    if answer is None or recorded is None or UNVERIFIABLE in recorded:
        return False
    spoken = names.spoken if isinstance(names, QuestionReads) else None
    return spoken is not None and not spoken(answer.knowledge_version, scope)


def _withheld(question: Question, scope: DataScope, names: Relations) -> str:
    """Why the question is held from a reader, or empty when it can be shown. Its rows are what
    its SQL read, so every SQL that shows rows (its answer's, its comparison's) reads
    within `scope`. With none, what it says (a message, an error, its reading of the
    question, a choice asked back) is all it shows: held to the scope it was made within;
    one answered before that was kept has nothing to hold it to, and is withheld."""
    said = _sql_said(question)
    if (
        scope.rows
        and question.answer
        and (pretty := question.answer.sql_pretty)
        and pretty not in said
    ):
        said.append(pretty)
    check_rows = bool(scope.rows) if said else _says(question)
    if check_rows and not _made_within(question, scope):
        return NARROWED
    if (
        scope.rows
        and question.answer
        and question.answer.status == "not_answerable"
        and any(f.code == CONDITION for f in question.answer.fallthrough)
    ):
        return CONDITION
    if scope.rows and question.answer and (choice := question.answer.clarification):
        paths = [option.join_path for option in choice.options if option.join_path]
        if paths:
            policy = _predicates(names, scope)
            # A saved choice can name a private value in the path id alone.
            view = policy.shown if policy else None
            shown = {j.id for j in view.joins} if view else set()
            if any(not path.via or not shown.issuperset(path.via) for path in paths):
                return CONDITION
    asked = _asked_filters(question) if scope.rows and said else None
    for sql in said:
        if reason := _withheld_sql(sql, scope, names, asked):
            return reason
    return ""


def _documents_alone(question: Question, scope: DataScope) -> bool:
    """Whether it is by its documents alone that a question that shows no SQL's rows is kept
    from its reader: they read all of the data it was asked within still."""
    then = question.answered_within
    return not _sql_said(question) and then is not None and _covers(scope, then.as_scope())


# What a reader is served of an answer made within a scope theirs does not cover, field by
# field (each field of Answer and QuerySpec is one or the other: a field added to either is
# decided here, test_answer_scope holds them to it). Served: what was computed, each read
# by the SQL whose reads the scope was checked against, and how. Not served: what the
# model said of the question beside it, made within the wider scope (its reasons, a reply,
# a term read as something, the words it used, a choice asked back, its parts), and what
# no check read (a comparison's SPARQL, the documents' evidence, the paths passed on).
COMPUTED_ANSWER = frozenset(
    {
        "question",
        "status",
        "engine",
        "spec_engine",
        "model_id",
        "sql",
        "sql_pretty",
        "columns",
        "column_types",
        "column_schema",  # output roles only; no names, knowledge IDs, or values
        "column_readings",  # how each column is shown, of its measures or its SQL
        "asked_columns",  # positions alone
        "rows",
        "total_rows",  # how many rows its SQL returns, counted over that SQL
        "notes",  # those of COMPUTED_NOTES alone, below
        "knowledge_version",
        "elapsed_ms",
        "tokens",
        "scanned_bytes",
        "billed_bytes",
        "read",
        "plan_crash",  # never served at all (question_store.stored_json)
        # The documents' definitions it was read with, never served at all: what a copy
        # served once is held to again (_documents_readable).
        "document_definitions",
        "said",  # never served at all (in-process: claims held to the SQL and rows)
        "spec",  # its computed fields alone, below
        "estimate",  # with the spec it estimates
    }
)
SAID_ANSWER = frozenset(
    {
        "reason_shown",
        "message",
        "refusal",
        "clarification",
        "scope_selection",  # saved query scopes, readable only within the original scope
        "parts",
        "source",
        "fallthrough",
        "evidence",
        "coverage",  # model judgments and source references made within the original scope
        "explored",  # looks at tables its SQL may not read, and what the model made of them
        # The spec as its writer wrote it and the conversation's definitions in hand, never
        # served at all (question_store.stored_json).
        "written",
        "conversation_definitions",
        "corrected_request",
        "headings",  # the question's words for its columns, or its writer's
    }
)
COMPUTED_SPEC = frozenset(
    {
        "answerable",
        "over",
        "measures",
        "dimensions",
        "filters",
        "time_sense",
        "period",
        "period_relative",
        "funnel",
        "during",
        "windows",
        "rows_in",
        # The rows near another table's (its conditions and table are its SQL's reads).
        "near",
        "top_per_group",
        "top_share",
        "compare",
        "top",
        "dimension_order",
        "sort",
        "newest_period_first",
        "offset",
        # The tables read with their family's members (each one the reader may see).
        "combined",
    }
)
SAID_SPEC = frozenset(
    {
        # An author's requested population can name a table the failed query never read.
        "records_from",
        "reason",
        # What the reason claims, quoted (query/said.py): its words, as the reason.
        "said",
        "chat",
        "unsupported",
        # Why the spec refused, its writer's judgment beside its reason.
        "refused_for",
        # What a refusal names missing, as its writer names it.
        "lacks",
        "used_terms",
        # The defined concepts counted outside of (their conditions are in `filters`).
        "excluded_terms",
        "assumed_terms",
        "clarify",
        "parts",
        # The default filters' terms (their conditions are in `filters`, computed).
        "defaulted",
        # The documents' rules rows were counted once by (their conditions are in `filters`).
        "counted_once",
        # The question's words saying who asks (query/scope_choice.py), no condition.
        "asked_as",
        # What the question says of whole kinds, quoted (query/stated_scopes.py): words
        # that may name a service or a part the reader does not see, no condition.
        "scopes",
        # The question's words bounding the count as the writer listed them (QuerySpec.stated).
        "stated",
        # The question's words narrowing its rows and the columns or terms the writer
        # read them by (query/restricting_words.py): words, no condition of their own.
        "restricting",
        # What the question asks the answer to show, in its words, and the columns the
        # writer named for it (query/asked_outputs.py): words, no condition.
        "outputs",
        # What a document says of the figure that the spec does not hold: its words.
        "rules_unheld",
    }
)
# The question's own record (who asked it, when, how its run went: the path and step
# codes, no words) is served with what was computed. Not served: what its asker was told
# or taught beside the answer, each made within the wider scope: the run's error, the
# word a confirmed assumption or a clarification's answer taught (its meaning names the
# table and column it read the word as), the answer to the clarification asked back.
COMPUTED_QUESTION = frozenset(
    {
        "id",
        "project_id",
        "conversation_id",
        "question",
        "asked_by",
        "asked_at",
        "status",
        "stage",
        "step",
        "tried",
        "progress",  # stage and step codes, as `stage` and `step`
        "started_at",
        "finished_at",
        "answer",  # its computed fields alone (COMPUTED_ANSWER)
        "ontop",  # its computed fields alone (COMPUTED_ONTOP)
        "answered_within",  # never served at all (Question: exclude)
        "full_result",  # never served at all (Question: exclude): a route of its own asks again
        "verified_id",
        "feedback",  # that a reader found it unhelpful: no data
        "feedback_reason",  # the reader's own words, as `question`
        "parts",  # each part served as it is read (its own within_scope)
        "parent_id",
        "part_index",  # scheduling position, not data or a source label
        "agent_turn_id",
        "person_words",  # the asker's own words, as `question`
        "asked_as",  # who the asker said they are, their own words, as `question`
        "source_access_guard",  # access marker, not source text or a database fact
        "reference_day",
        "model_id",
        "response_language",  # the person's ko/en/ja UI preference, not data-derived words
        "cancel_requested",
        "spent",  # a failure's token and byte counts, no words of the data
        "lease",  # never served at all (Question: exclude)
        "withheld",
        "projection_scope",  # Opaque identity of the scope that removed served fields.
    }
)
SAID_QUESTION = frozenset(
    {
        "error",
        "term_answer",
        "knowledge_added",
        "applied_answer",
        # What a running calculation is about to compute (its metrics, period, filters).
        "planned",
        "pending_calculation",  # private storage proof, never serialized directly
        "calculation_preview",  # filled only after separately projecting its answer
        # Ambiguous, so not served: the indices of the assumptions confirmed name nothing,
        # but each points to one of assumed_terms, which is not served.
        "remembered",
    }
)
# The comparison, where the scope it was asked within (compared_within) is not covered:
# its SQL is checked as the answer's is (_sql_said), and its rows, columns and whether
# they agree are what that SQL read. Its SPARQL (read by no check: a prefix or a class
# may name any table) and its message (the model's words, or an error's) are not served.
COMPUTED_ONTOP = frozenset(
    {
        "status",
        "sql",
        "columns",
        "column_types",
        "column_schema",
        "rows",
        "started_at",
        "truncated",
        "same_as_answer",
        "elapsed_ms",
        "compared_within",  # never served at all (OntopRun: exclude)
    }
)
SAID_ONTOP = frozenset({"sparql", "message"})
# An answer's notes, by code (core.query.notes.KO; each code is one or the other,
# test_answer_scope holds them to it). Served: a note whose values say what this answer's
# SQL computed, by the labels of what it read (its periods, partitions, rows left out,
# the tables it met, what its rows held, what it scanned), or nothing at all (how the run
# went: read again, the catalog trimmed). Not served: words as they were written (the
# model's reason, a metric's caveat, an error), a note naming knowledge beside what was
# read (another definition of the figure, a table alike, a namesake metric, a table
# written and not read, a term's default), and a refusal said before any SQL ran (its
# names are of what the path would have read). A code not here (a newer release's) is
# not served.
COMPUTED_NOTES = frozenset(
    {
        "membership.current",
        "membership.overlap",
        "membership.unclassified",
        "membership.subset_totals",
        # Phrases said inside other notes.
        "unit.year",
        "unit.month",
        "unit.day",
        "unit.hour",
        "unit.minute",
        "unit.second",
        "moment.first_of",
        "moment.latest_of",
        "moment.earliest_of",
        "round.down",
        "round.up",
        "round.nearest",
        "all",
        "whose.same",
        "whose.each",
        "point.column",
        "point.latest",
        "point.earliest",
        "span.before",
        "span.before_range",
        "span.within",
        "span.range",
        "window.phrase",
        "between",
        "later.day",
        "later.week",
        "later.month",
        "later.span",
        "days.range",
        "days.from",
        "days.to",
        "ratio.numerator",
        "ratio.denominator",
        "having.sum",
        "having.count",
        "having.count_distinct",
        "having.avg",
        "having.min",
        "having.max",
        "having.median",
        "having.p90",
        "having.p95",
        "having.p99",
        "having.var_pop",
        "having.var_samp",
        "having.stddev_pop",
        "having.stddev_samp",
        "having.of_rows",
        "having.made",
        "thing.comes_to",
        "thing.naming",
        "thing.naming_of",
        "thing.same_day",
        "thing.same_week",
        "thing.same_month",
        "thing.later_day",
        "thing.later_week",
        "thing.later_month",
        "thing.unknown",
        "one_row.once",
        "one_row.once_per_group",
        "one_row.graded",
        "one_row.unordered",
        "periods.day",
        "periods.week",
        "periods.month",
        "periods.year",
        "relative.today",
        "relative.yesterday",
        "relative.this_week",
        "relative.last_week",
        "relative.this_month",
        "relative.last_month",
        "relative.this_year",
        "relative.last_year",
        "relative.last_n_days",
        "relative.last_n_months",
        "relative.named_month",
        "relative.named_day",
        "relative.named_range",
        "relative.month_last_week",
        "relative.from_day",
        "period.each_bucket",
        "period.the_period",
        # What the SQL counted, and how.
        "during.each",
        "during.once",
        "groups.elsewhere",
        "groups.named",
        "groups.named_of",
        "groups.other_identifier",  # the identifier its SQL reads in place of the row's
        "presence.has",
        "presence.lacks",
        "presence.named",
        "presence.unnamed",
        "presence.named_of",
        "presence.unnamed_of",
        "measure.window",
        "measure.gap",
        "measure.gap_no_subject",
        "measure.between",
        "measure.expression",
        "measure.formula",
        "measure.when_missing",
        "measure.overall",
        "measure.overall_within",
        "expression.mapped",
        "expression.mapped_unlisted",
        "figure.values_unnumbered",  # and how many of the rows it read hold them
        "figure.rows_left_out",  # and what is empty in how many of the rows it read
        "figure.definition_before_day",  # and how many of them are from before its day
        "expression.divided",
        "expression.undefined",
        # A condition tree, a case's branches and labels, said in words (their phrases
        # are parts of the notes that hold them).
        "expression.case",
        "expression.elapsed",
        "expression.rounded",
        "filter.case",
        "filter.elapsed",
        "filter.rounded",
        "filter.tree",
        "condition.by_day",
        "filter.tree_null",
        "measure.filter_tree",
        "groups.labels",
        "groups.date_part",
        "measure.labels",
        "condition.group",
        "condition.and",
        "condition.or",
        "condition.not",
        "condition.then",
        "condition.next",
        "condition.otherwise",
        "condition.no_value",
        "condition.no_label",
        "ratio.expression_all_rows",
        "ratio.defined_rows",  # the measures a denominator counted only where they hold one
        "condition.entries",
        "condition.holders",
        "rows.excluded",
        "rows.inherited",  # the rule's table is one its SQL joins
        "rows.inherited_day",
        "rows.inherited_row_day",
        "join.newest_day",
        "join.parent_repeats",
        "rows.hidden_rule",  # names nothing
        "scope.default_withheld",  # nor do these
        "scope.default_withheld_unreached",
        "scope.default_withheld_unapplied",
        "membership.has",
        "membership.lacks",
        "near.at_most",  # phrases said inside near.has, near.lacks
        "near.less_than",
        "near.has",
        "near.lacks",
        "near.no_place",
        "rows_in.within",
        "rows_in.ever",
        "rows_in.named",
        "rows_in.unnamed",
        "rows_in.named_of",
        "rows_in.unnamed_of",
        "rows_in.naming_ever",
        "rows_in.own_days",
        "rows_in.latest",
        "rows_in.undated",
        "rows_in.conditions",
        "rows_in.own_period",
        "rows_in.period_partial",
        "rows_in.having",
        "rows_in.no_subject",
        "rows_in.range_partial",
        "rows_in.partial",
        "window.rows",
        "window.rows_partial",
        "period.snapshot",
        "period.snapshot_last",
        "period.snapshot_last_asked",
        "period.on",
        "measure.period_on",
        "sense.own_date",  # the counted table's own date the period was read on
        "sense.dated_by",  # the days of its own date a figure's conditions keep
        "sense.undated",  # a figure of every date, beside those of the period asked
        "sense.current_rows",  # a day's state read as the table's current rows
        "filter.matched_values",  # the values of a column read, a like matched
        "filter.matched_picked",  # the values the person picked for a term
        "filter.stored_values",  # the stored values of a column read, a value compared
        "fallthrough.other_path",  # names nothing
        "filter.shared_name",  # the rows a name it filtered by is held by, their keys
        "filter.value_unheld",  # a name it filtered by that no row holds
        "filter.value_unheld_near",  # the values of a column read, the nearest to that name
        "period.recent_default",  # how a bare "최근" was read
        "period.month_last_week",  # how "N월 마지막 주" was read
        "period.week_before",
        "condition.age_reference",  # the day an age or tenure bound was held on
        "measure.partition_range",
        "measure.bucket_on",
        "period.no_data",
        "period.data_clock",
        "period.counted_to_data",
        "period.no_data_before",
        "period.whole",
        "period.latest",
        "period.late_rows",
        "period.partition_lag",
        "period.spine_from_rows",
        "period.lag_unmeasured",
        "period.partition_other",
        "period.newest_unmeasured",
        "period.newest_unsized",
        "period.range",
        "period.relative",
        "period.data_year",  # the year a period said without one was read in
        "period.unstated",  # names nothing
        "period.unheld",  # the question's own words of a period
        "period.covered_until",
        "period.read_back",
        "across.axis",
        "across.dates",
        "across.met",
        "across.met_along",
        "roster.every",  # the table whose rows its SQL lists every one of
        "roster.every_blank",
        "roster.unlisted",  # and the kinds of those rows it leaves out
        "roster.or_empty",  # a phrase said inside roster.never_named
        "empty.snapshot",
        "empty.snapshot_days",
        "empty.snapshot_average",
        "empty.snapshot_asked_days",
        "empty.snapshot_asked_average",
        "empty.after_newest",
        "empty.before_earliest",
        "groups.lookback_only",  # the groups its own rows carried
        "groups.lookback_only_more",
        "shift.previous",
        "shift.year_ago",
        "shift.opening",
        "shift.previous_opening",
        "shift.year_ago_opening",
        "top.per_group",
        "top.ties_key",
        "top.ties_key_low",
        "top.ties_columns",
        "top.ties_columns_low",
        # Each group's place among the groups (derive.rank): its figure, the groups it is
        # among and the order, as this SQL placed them; the phrases said inside them.
        "rank.rank",
        "rank.dense_rank",
        "rank.percent_rank",
        "rank.cume_dist",
        "rank.ntile",
        "rank.all",
        "rank.each",
        "rank.highest",
        "rank.lowest",
        "compare.kept",
        "compare.unknown",
        "compare.none_kept",
        "over.twice",
        "over.population",
        "over.population_any",
        "over.inner_top",
        "over.inner_bottom",
        "over.top_share",
        "funnel.steps",
        "funnel.same_day",
        # The tables it read: the one picked earlier in the conversation, each of several.
        "table.chosen_before",
        "table.each",
        "service.each",
        "service.each_ids",  # the ids each service held, as the answer counted them
        "service.each_unchecked",  # and the services the id could not be looked for in
        "clarify.options_agree",  # the readings it measured, by their labels
        "service.registry",  # the registry it read, by its label
        "table.combined",
        "table.combined_days",
        "filter.value_unnamed",
        "filter.null_kept",
        "scan.all_partitions",
        "scan.no_newest",
        "scan.lag",
        "scan.lag_unmeasured",
        "date.form_unmeasured",
        # What its SQL scanned, in bytes and days.
        "cost.cap",
        "cost.estimate",
        "cost.estimate_fits",
        "cost.cap_whole",
        # How the run went, naming nothing.
        "answer.retried_unreadable",
        "answer.retried_relative_days",
        "answer.retried_calendar",
        "answer.retried_matched_values",
        "answer.retried_compile",
        "answer.retried_run",
        "answer.retried_picked_none",
        "answer.retried_empty",
        "answer.retried_unlinked",
        "answer.retried_doubted",
        "answer.retried_constant_figure",
        "answer.retried_items_empty",
        "answer.retried_figure_blank",
        "answer.retried_rate_zero",
        "answer.retried_figure_twice",
        "answer.retried_name_unheld",
        "answer.retried_unshown",
        "answer.retried_partial",
        "answer.retried_missing_found",
        "answer.retried_sent_back",
        "answer.constant_figure_kept",
        "answer.blank_figure_kept",
        "answer.catalog_linked",
        "answer.catalog_trimmed",
        # The base the SQL computed a log with (query/log_base), a number naming nothing.
        "answer.log_base_e",
        "answer.log_base",
        "answer.truncated",
        "answer.truncated_newest",
        "answer.selection_uncounted",
        "answer.rows_counted",
        "answer.rows_uncounted",
        "documents.evidence_partial",
    }
)
SAID_NOTES = frozenset(
    {
        # Words as they were written.
        "relative.data_month",  # includes the earlier scope's latest data date
        "text",
        "metric.caveat",
        "answer.retried",  # the model's reason, as it was stored before kinds
        "source.unreachable",  # the error's words
        "join.selected",  # reference and relationship labels read under the earlier scope
        "join.same_rows",
        # What the analysis read of it, over every row there was that day.
        "same_rows.on",
        "same_rows.undated",
        "same_rows.counted",
        "same_rows.uncounted",
        "document.route",  # a document's name and the reference read by its rule
        "document.route_conflict",  # the documents' names whose rules disagree
        "document.route_partial",  # the documents' names whose rules are of other rows too
        "document.whole_list",  # the name of the document whose rule has every one listed
        # The question's word, and how many of a kind the rows its asker may read never name.
        "roster.never_named",
        # The name of the document whose rule counts a row written twice once.
        "document.rows_once",
        "document.copies_out",
        "document.rows_every",
        # That of the one that says in which unit columns are kept, and what they are called.
        "document.unit_given",
        "document.unit_compared",
        "document.unit_kept",
        # That of the one whose rule leaves rows out of every figure, and what tells those rows.
        "document.rows_left_out",
        "document.rows_left_in",
        # The person's cut identifier, and the value of the rows it matched.
        "answer.prefix_read",
        "answer.prefix_read_one",
        # Knowledge beside what was read.
        "figure.document_definition",
        "figure.document_definition_used",
        "figure.document_rules_unfound",  # what a document rules of the word, in its words
        "figure.document_example_apart",  # the numbers a document works the word out in
        "figure.document_left_open",  # what a document's owner is asked of the word
        "figure.definition_value_unseen",
        # A document's average, by the labels of the rows that repeat its subject.
        "figure.repeated_once",
        "figure.repeated_each",
        "figure.repeated_by_owner",
        "figure.repeated_by_document",
        # A definition in hand the SQL left part of out, in its own words (told_parts).
        "told.number_unheld",
        "told.value_unheld",
        "told.column_unread",
        "told.part_unheld",
        "told.declined",
        # A column's values read as numbers no one gave, and a proposal the person agreed
        # to (value_mappings, proposals), in their own values and words.
        "told.mapping_unsourced",
        "told.assumed",
        # A word of the question as the writer read it, in the writer's words (assumed_words).
        "word.read_as",
        "word.read_by",
        # A definition the person gave in this conversation, held and applied by the code,
        # in its own words and columns (core.query.held, plan/binding.py).
        "held.applied",
        "held.changed",
        "held.applied_over",
        "held.otherwise",
        # What is said of the rows beside a document's calculation, in the question's terms
        # and the knowledge's labels (query/restated_rows.py).
        "held.restated",
        "held.narrowed",
        "held.same_rows",
        "told.misbound",
        # What a path's first writing did and was sent back for, in its own values.
        "sent_back.untold_value",
        "sent_back.mapping_unsourced",
        "sent_back.restricting_dropped",
        "sent_back.restricting_guessed",
        "sent_back.unkept",
        "sent_back.unplaced",
        "sent_back.condition_dropped",
        "sent_back.missing_found",  # the names a refusal said were missing
        "sent_back.formula_uncomputed",  # the documents' words a reading did not compute
        "sent_back.period_undated",  # the figures whose period was on no date of their rows
        "figure.other_definition",
        "figure.project_definition",
        "table.alike",
        "group.no_value",
        "group.named",  # the table of names it read beside the answer's SQL
        "answer.asked_unshown",  # the question's words for what the result does not show
        "answer.figure_left_out",  # the question's words for a figure left out, its needs
        "value.document_labels",
        "value.document_names",
        "table.picked_by_value",
        "table.default_scope",
        "service.assumed",  # the other services that hold the concept
        "service.by_term",  # the other services the word moved it from
        "service.only",  # the other services that lack its data
        "service.elsewhere_empty",  # the other services that hold the role
        "scope.default_filter",
        "scope.default_filter_unapplied",
        "scope.default_filter_unreached",
        "scope.default_filter_uncovered",
        "scope.default_filter_picked_all",
        "scope.default_filter_chosen_all",
        "scope.lookup_in_copy",
        "scope.lookup_found_in_copy",
        "answer.literal_unlike_values",
        "scope.default_filter_lifted",
        "scope.previous_left_out",  # the conditions of the answer before, by their columns
        # A concept people defined, named by its word as a default filter's term is
        # (query/defined_concepts.py): counted as defined, or what of it was not.
        "defined.conditions",
        "defined.near",
        "defined.near_none",
        "defined.near_answered",
        "defined.empty",
        "defined.excluded",
        "defined.unlisted",
        "defined.rows",
        "defined.no_rows",
        "defined.rows_ever",
        "defined.no_rows_ever",
        "defined.undated",
        "defined.data_ends",
        "defined.unplaced",
        "metric.read_as",  # the senses of namesake metrics it did not count
        "measure.namesake_period",  # a namesake metric it did not count
        "measure.covering_period",  # the namesake whose data does not cover the period
        "measure.history_period",  # the current state not read for a past period
        "measure.last_activity_past",  # a past period read from the last activity
        "over.table_ignored",  # a table written and not read
        # Refusals, before any SQL ran: what the path would have read.
        "metric.sense_missing",
        "sense.event_period",
        "sense.no_time",
        "sense.state_newest",
        "sense.snapshot_state",
        "point.none",
        "point.none_any",
        "table.partition_part",  # a part of a figure another path read, refused
        "across.figures_unmet",  # figures left out, and the tables their SQL never read
    }
)


def _cleared(record: BaseModel, said: frozenset[str]) -> dict[str, object]:
    """Each of `said`'s fields of `record` as its default: what is not served."""
    fields = type(record).model_fields
    return {name: fields[name].get_default(call_default_factory=True) for name in said}


def _computed_note(note: Note) -> bool:
    """Whether `note` says what its answer's SQL computed alone (COMPUTED_NOTES): its code
    and each phrase said inside it."""
    return note.code in COMPUTED_NOTES and all(
        _computed_note(value) for value in note.params.values() if isinstance(value, Note)
    )


def _unsaid(answer: Answer) -> Answer:
    """`answer` as computed alone (COMPUTED_ANSWER, COMPUTED_SPEC, COMPUTED_NOTES): its
    rows, SQL, computed notes and the spec's computed fields; nothing the model said
    beside them. Its spec stays
    only as the SQL's own (compiled from it), whose reads the scope was checked against: a
    later path's answer carries the QuerySpec's reading, which may name a metric, table or
    column its SQL never read, as may the estimate of what the spec's SQL would have
    scanned."""
    own = answer.engine == "queryspec" and bool(answer.sql)
    spec = (
        answer.spec.model_copy(update=_cleared(answer.spec, SAID_SPEC))
        if answer.spec and own
        else None
    )
    return answer.model_copy(
        update={
            **_cleared(answer, SAID_ANSWER),
            "notes": [n for n in answer.notes if _computed_note(n)],
            "spec": spec,
            "column_schema": read_schema(answer.columns, answer.column_schema),
            "estimate": answer.estimate if own else None,
        }
    )


def _uncompared(compared: OntopRun) -> OntopRun:
    """The comparison as computed alone (COMPUTED_ONTOP): its SQL's rows, not its SPARQL
    or what it said."""
    return compared.model_copy(update=_cleared(compared, SAID_ONTOP))


def _projected(question: Question, scope: DataScope, update: dict[str, object]) -> Question:
    """Tag only actual redactions; preserve the existing served-copy storage fence."""
    if any(getattr(question, key) != value for key, value in update.items()):
        canonical = {
            "tables": None if scope.tables is None else sorted({t.lower() for t in scope.tables}),
            "denied_columns": sorted({c.lower() for c in scope.denied_columns}),
            "no_star": sorted({t.lower() for t in scope.no_star}),
            **({"rows": rows_stored(scope.rows)} if scope.rows else {}),
            **({"documents": sorted(scope.documents)} if scope.documents else {}),
        }
        update = {**update, "projection_scope": fingerprint(canonical)}
    return as_served(question, update)


def within_scope(question: Question, scope: DataScope, names: Relations) -> Question:
    """`question` as its reader, held to `scope` now, may see it. Its rows while every
    SQL showing them reads within `scope`; what it says beside them (a message, an error,
    its reading of the question, a note of other knowledge, a word taught from it, the
    paths passed on) while the scope it was made within is covered by `scope`, else
    without it; what its comparison said (its SPARQL, its message) while the scope that
    was asked within is; the documents' evidence never, for a member kept to part of the
    data. Withheld whole (NARROWED) when neither holds, and where a document its reader may
    not open says any of it (SOURCE). `names`: how the project's knowledge names the tables
    its SQL reads, and what of it documents say (QuestionReads; lazily). A copy served with
    any of it left out is never stored (question_store.as_served: stored_json refuses it)."""
    sourced = {
        **_cleared(question, SAID_QUESTION),
        "answer": None,
        "ontop": None,
        "parts": [],
        "withheld": SOURCE,
    }
    if question.answer and not fields_readable(question.answer.document_definitions, scope, names):
        return _projected(question, scope, sourced)
    # model_copy/model_construct can bypass field validators. Isolate a damaged
    # metadata envelope at the public boundary without changing the numeric answer.
    for field in ("answer", "ontop"):
        result = getattr(question, field)
        if result is not None:
            checked = (
                read_schema(result.columns, result.column_schema)
                if result.status == "answered"
                else None
            )
            if checked != result.column_schema:
                question = as_served(
                    question, {field: result.model_copy(update={"column_schema": checked})}
                )
    if question.pending_calculation is not None or question.calculation_preview is not None:
        from application.questions.calculation_preview import active
        from application.questions.question_store import CalculationPreview

        observed_at = datetime.now(UTC)
        pending = active(question, observed_at)
        clean = question.model_copy(
            update={"pending_calculation": None, "calculation_preview": None}
        )
        shown = within_scope(clean, scope, names)
        if pending is None or shown.withheld:
            return shown
        # The same SQL, notes, evidence and scope rules used for a stored answer.
        # It is a projection only: neither this answered probe nor the public
        # preview is ever written back as the authoritative running question.
        checked = within_scope(
            clean.model_copy(update={"answer": pending.answer, "status": "answered"}),
            scope,
            names,
        )
        if checked.withheld or checked.answer is None:
            return shown
        preview = CalculationPreview(
            **pending.model_dump(exclude={"answer", "run_token", "observed_at"}),
            observed_at=observed_at,
            answer=checked.answer,
        )
        return as_served(shown, {"calculation_preview": preview, "pending_calculation": pending})
    if scope == EVERYTHING:
        return question
    unsaid = _cleared(question, SAID_QUESTION)
    if reason := _withheld(question, scope, names):
        if reason == NARROWED and _documents_alone(question, scope):
            return _projected(question, scope, sourced)
        return _projected(
            question, scope, update={**unsaid, "answer": None, "ontop": None, "withheld": reason}
        )
    if not _documents_readable(question, scope, names):
        return _projected(question, scope, sourced)
    if question.answer is not None:
        from application.questions.membership_scope import projected as membership_projected

        answer = membership_projected(question.answer, scope)
        if scope.rows and answer.read and answer.read.joins:
            # Old answers can name a different, private relationship inferred
            # from the same columns, even with a safe SQL statement.
            policy = _predicates(names, scope)
            read = answer.read.with_join_ids(policy.visible_joins if policy else set())
            if read is not answer.read:
                answer = answer.model_copy(update={"read": read})
        if answer is not question.answer:
            question = _projected(question, scope, {"answer": answer})
    held: dict[str, object] = {}
    compared = question.ontop
    if compared is not None and not _within(compared.compared_within, scope):
        # Compared within a scope of its own (asked after the answer, the asker's then):
        # what it said is held to that one.
        held["ontop"] = _uncompared(compared)
    if not _made_within(question, scope):
        # Its rows read within the scope, and nothing else of it is known to.
        answer = question.answer
        return _projected(
            question,
            scope,
            update={**unsaid, **held, "answer": _unsaid(answer) if answer is not None else None},
        )
    answer = question.answer
    if answer is not None:
        kept: dict[str, object] = {}
        if answer.evidence:
            kept["evidence"] = []
        # A path passed on whose SQL (one the firewall refused, or one read before the
        # scope narrowed) reads outside `scope` is shown without it. For a row
        # restriction remove its free text too, which may repeat the value.
        passed = [
            f
            if not f.sql or not _withheld_sql(f.sql, scope, names)
            else (
                Fallthrough(engine=f.engine, kind=f.kind, code=f.code, reason="")
                if scope.rows
                else f.model_copy(update={"sql": ""})
            )
            for f in answer.fallthrough
        ]
        if passed != answer.fallthrough:
            kept["fallthrough"] = passed
        if kept:
            held["answer"] = answer.model_copy(update=kept)
    if not held:
        return question
    return _projected(question, scope, update=held)
