"""A stored answer read again under its reader's scope as it is now.

A member's answer was computed within their scope when they asked; an owner may narrow
that scope since (fewer tables, a column denied). What the answer read is checked again
on every read of it, by the check the ask path holds its SQL to (access.reads_within):
the tables its SQL and its comparison's SQL read, and the columns they name. One that
read anything the scope no longer lets its reader read is served as the question
alone: no rows, no SQL, no numbers, no spec, and why (`withheld`, a code the screen
says in the reader's words). A member kept to part of the data is never shown what the
documents say (evidence): documents describe every table.

Every read of a stored question for a person goes through `within_scope`: the API's
question routes, the conversation's history, the answerer's stream, the steward's
opening on a question, the turns a follow-up is read in the light of.
"""

import sqlglot
from pydantic import BaseModel
from sqlglot import exp
from sqlglot.errors import SqlglotError

from application.projects.access import reads_within
from application.questions.question_store import Question
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope

# Why an answer is not shown: its reader's scope no longer covers what it read.
NARROWED = "access.narrowed"


def _read_by(sql: str) -> tuple[set[str], set[str]] | None:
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
    ctes = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
    tables: set[str] = set()
    for table in statement.find_all(exp.Table):
        if table.name.lower() in ctes and not table.db:
            continue
        if not table.db:
            return None  # every table the firewall lets run is named with its database
        tables.add(f"{table.db}.{table.name}")
    columns = {c.name for c in statement.find_all(exp.Column) if c.name}
    # A star read as a row's columns (SELECT *, t.*), not a count's (COUNT(*)).
    if any(isinstance(s.parent, exp.Select | exp.Column) for s in statement.find_all(exp.Star)):
        columns.add("*")
    return tables, columns


def _sql_said(question: Question) -> list[str]:
    """The SQL whose rows the question shows: its answer's and its comparison's."""
    answer, compared = question.answer, question.ontop
    said = [answer.sql if answer else "", compared.sql if compared else ""]
    return [sql for sql in said if sql]


def _reads_within(sql: str, scope: DataScope) -> bool:
    read = _read_by(sql)
    return read is not None and reads_within(scope, *read)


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
        table = column.lower().rsplit(".", 1)[0]
        if column.lower() not in denied_then and (readable_then is None or table in readable_then):
            return False
    return True


def _made_within(question: Question, scope: DataScope) -> bool:
    """Whether the question's answer was made within a scope `scope` covers; False when
    that scope was not kept (answered before it was)."""
    then = question.answered_within
    return then is not None and _covers(scope, then.as_scope())


def _says(question: Question) -> bool:
    """Whether the question says anything of its own beside its question: an answer, a
    comparison, or an error (a run that failed records it alone)."""
    return question.answer is not None or question.ontop is not None or bool(question.error)


def _readable(question: Question, scope: DataScope) -> bool:
    """Whether the question may be shown to a reader held to `scope`: its rows are what
    its SQL read, so every SQL that shows rows (its answer's, its comparison's) reads
    within `scope`. With none, what it says (a message, an error, its reading of the
    question, a choice asked back) is all it shows: held to the scope it was made within;
    one answered before that was kept has nothing to hold it to, and is withheld."""
    said = _sql_said(question)
    if not all(_reads_within(sql, scope) for sql in said):
        return False
    if said or not _says(question):
        return True
    return _made_within(question, scope)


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
        "rows",
        "notes",
        "knowledge_version",
        "elapsed_ms",
        "tokens",
        "scanned_bytes",
        "billed_bytes",
        "read",
        "plan_crash",  # never served at all (question_store.stored_json)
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
        "parts",
        "source",
        "fallthrough",
        "evidence",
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
        "top_per_group",
        "top_share",
        "compare",
        "top",
        "offset",
    }
)
SAID_SPEC = frozenset(
    {"reason", "chat", "unsupported", "used_terms", "assumed_terms", "clarify", "parts"}
)


def _cleared(record: BaseModel, said: frozenset[str]) -> dict[str, object]:
    """Each of `said`'s fields of `record` as its default: what is not served."""
    fields = type(record).model_fields
    return {name: fields[name].get_default(call_default_factory=True) for name in said}


def _unsaid(answer: Answer) -> Answer:
    """`answer` as computed alone (COMPUTED_ANSWER, COMPUTED_SPEC): its rows, SQL, notes
    and the spec's computed fields; nothing the model said beside them. Its spec stays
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
            "spec": spec,
            "estimate": answer.estimate if own else None,
        }
    )


def within_scope(question: Question, scope: DataScope) -> Question:
    """`question` as its reader, held to `scope` now, may see it. Its rows while every
    SQL showing them reads within `scope`; what it says beside them (a message, an error,
    its reading of the question, the paths passed on) while the scope it was made within
    is covered by `scope`, else without it; the documents' evidence never, for a member
    kept to part of the data. Withheld whole (NARROWED) when neither holds. Served, never
    stored (question_store.stored_json refuses it)."""
    if scope == EVERYTHING:
        return question
    if not _readable(question, scope):
        return question.model_copy(
            update={
                "answer": None,
                "ontop": None,
                "error": "",
                "knowledge_added": None,
                "applied_answer": None,
                "term_answer": None,
                "remembered": [],
                "withheld": NARROWED,
            }
        )
    if not _made_within(question, scope):
        # Its rows read within the scope, and nothing else of it is known to.
        answer = _unsaid(question.answer) if question.answer is not None else None
        return question.model_copy(update={"answer": answer, "error": ""})
    answer = question.answer
    if answer is None:
        return question
    held: dict[str, object] = {}
    if answer.evidence:
        held["evidence"] = []
    # A path passed on whose SQL (one the firewall refused, or one read before the scope
    # narrowed) reads outside `scope` is shown without it.
    passed = [
        f if not f.sql or _reads_within(f.sql, scope) else f.model_copy(update={"sql": ""})
        for f in answer.fallthrough
    ]
    if passed != answer.fallthrough:
        held["fallthrough"] = passed
    if not held:
        return question
    return question.model_copy(update={"answer": answer.model_copy(update=held)})
