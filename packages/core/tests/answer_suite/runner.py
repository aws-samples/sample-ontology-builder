"""Run the *answer* path, including metric/threshold/age normalization, on real rows.

The model is scripted; SQL results never are. Gold and wrong SQL are authored separately
from the product compiler. No compiler/interpreter helper computes the expected answer.
"""

from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, InvalidOperation

import duckdb
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.answer import answer

from .model import Case, Reading, World


class ScriptedModel:
    def __init__(self, reading: Reading):
        self.payload = reading.spec.model_dump(mode="json")
        self.calls = 0

    def converse(self, **_request):
        self.calls += 1
        if self.calls > 8:
            raise AssertionError("Answer path repeatedly requested the scripted model")
        return {
            "output": {"message": {"content": [{"toolUse": {"input": deepcopy(self.payload)}}]}},
            "usage": {"inputTokens": 0, "outputTokens": 0},
        }


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def database(case: Case, world: World):
    db = duckdb.connect(config={"enable_external_access": "false", "threads": "1"})
    try:
        # Bulk fixture creation stays in one transaction, including larger count golds.
        db.execute("BEGIN")
        for table in case.snapshot.tables:
            db.execute(f"CREATE SCHEMA IF NOT EXISTS {quoted(table.database)}")
            types = {
                "string": "VARCHAR",
                "bigint": "BIGINT",
                "double": "DOUBLE",
                "date": "DATE",
                "timestamp": "TIMESTAMP",
            }
            columns = ", ".join(f"{quoted(c.name)} {types[c.type]}" for c in table.columns)
            target = f"{quoted(table.database)}.{quoted(table.name)}"
            db.execute(f"CREATE TABLE {target} ({columns})")
            rows = world.rows.get(table.id, [])
            if rows:
                if any(len(row) != len(table.columns) for row in rows):
                    raise AssertionError(f"Wrong fixture width for {table.id}")
                # One vector per column avoids thousands of Python/SQL round trips.
                vectors = [list(values) for values in zip(*rows, strict=True)]
                selected = ", ".join("unnest(?)" for _ in table.columns)
                db.execute(f"INSERT INTO {target} SELECT {selected}", vectors)
        db.execute("COMMIT")
        yield db
    finally:
        db.close()


def run_answer(case: Case, world: World, reading: Reading | None, *, model=None, **options):
    """`case` answered on `world`'s rows by the reading scripted (or `model`'s own), with
    `options` given to answer (another snapshot, what the person answered)."""
    model = model or ScriptedModel(reading)
    snapshot = options.pop("snapshot", case.snapshot)
    executed: list[str] = []
    with database(case, world) as db:

        def run_sql(_table, sql, *_args, **_kwargs):
            executed.append(sql)
            result = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in result.description],
                [[None if v is None else str(v) for v in row] for row in result.fetchall()],
                0,
            )

        found = answer(
            case.question,
            snapshot.model_copy(deep=True),
            client=model,
            model_id="answer-suite-scripted",
            run_sql=run_sql,
            today=case.today,
            check=False,
            later=(),
            **options,
        )
    return found, executed, model.calls


def normalize(rows, kinds):
    normalized = []
    for row in rows:
        if len(row) != len(kinds):
            raise AssertionError(f"Expected {len(kinds)} columns, got {row!r}")
        values = []
        for value, kind in zip(row, kinds, strict=True):
            if value is None:
                values.append(None)
            elif kind == "text":
                values.append(str(value))
            else:
                try:
                    number = Decimal(str(value))
                except InvalidOperation as error:
                    raise AssertionError(f"Not a numeric answer: {value!r}") from error
                if not number.is_finite():
                    raise AssertionError(f"Non-finite answer: {value!r}")
                values.append(number)
        normalized.append(tuple(values))
    return sorted(normalized, key=lambda row: tuple((v is not None, v) for v in row))


def same_table(actual, expected, kinds):
    actual, expected = normalize(actual, kinds), normalize(expected, kinds)
    if len(actual) != len(expected):
        return False
    for left, right in zip(actual, expected, strict=True):
        for got, gold, kind in zip(left, right, kinds, strict=True):
            if got is None or gold is None:
                if got is not gold:
                    return False
            elif kind == "number":
                if abs(got - gold) > max(Decimal("1e-9"), abs(gold) * Decimal("1e-9")):
                    return False
            elif got != gold:
                return False
    return True
