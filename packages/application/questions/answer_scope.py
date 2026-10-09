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
from sqlglot import exp
from sqlglot.errors import SqlglotError

from application.projects.access import reads_within
from application.questions.question_store import Question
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


def _readable(question: Question, scope: DataScope) -> bool:
    """Whether everything the question's answer, and its comparison, read is within
    `scope`."""
    answer, compared = question.answer, question.ontop
    said = [answer.sql if answer else "", compared.sql if compared else ""]
    for sql in filter(None, said):
        read = _read_by(sql)
        if read is None or not reads_within(scope, *read):
            return False
    return True


def within_scope(question: Question, scope: DataScope) -> Question:
    """`question` as its reader, held to `scope` now, may see it: whole when everything
    its answer read is within it (without the documents' evidence for a member kept to
    part of the data); else the question alone, said withheld (NARROWED). Served,
    never stored (question_store.stored_json refuses it)."""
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
    if question.answer is not None and question.answer.evidence:
        answer = question.answer.model_copy(update={"evidence": []})
        return question.model_copy(update={"answer": answer})
    return question
