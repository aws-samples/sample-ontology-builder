"""Replay a metamorphic failure written by test_metamorphic.recorded: each spec it asked,
counted by the interpreter and answered by the plan compiler and by phase 1 on the rows
it ran on, so the cause is classified interpreter first.

    mise exec -- uv run python packages/core/tests/oracle/replay.py FAILURE.json
"""

import json
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler import CompileError
from knoria_core.query.spec import QuerySpec
from oracle.engine import Unplanned, compare, execute
from oracle.interpreter import Undefined, interpret


def _typed(kind: str, value):
    if value is None or not isinstance(value, str):
        return value
    if kind == "date":
        return date.fromisoformat(value[:10])
    if kind == "timestamp":
        return datetime.fromisoformat(value)
    return value


def world(failure: dict, recorded: dict | None = None) -> tuple[KnowledgeSnapshot, dict]:
    """The knowledge and the rows a spec ran on (`recorded`: an ask's own rows, when it
    ran on another world than the example's first)."""
    knowledge = KnowledgeSnapshot.model_validate(failure["knowledge"])
    rows = {}
    for table in knowledge.tables:
        kinds = [c.type for c in table.columns]
        rows[table.id] = [
            tuple(_typed(k, v) for k, v in zip(kinds, row, strict=True))
            for row in (recorded or failure["rows"]).get(table.id, [])
        ]
    return knowledge, rows


def replay(path: str) -> None:
    failure = json.loads(Path(path).read_text(encoding="utf-8"))
    print(f"{failure['test']} seed {failure['seed']} ({failure['compiler']})")
    print(failure["failure"][:600])
    for asked in failure["asked"]:
        knowledge, rows = world(failure, asked.get("rows"))
        spec = QuerySpec.model_validate(asked["spec"])
        print("\nspec", json.dumps(asked["spec"], ensure_ascii=False))
        try:
            expected = interpret(knowledge, spec, rows)
            print("  interpreter", [r.values for r in expected.rows])
        except Undefined as error:
            expected = None
            print("  interpreter undefined", error.code)
        for compiler in ("plan", "phase1"):
            try:
                got, _, _ = execute(knowledge, spec, rows, compiler)
                verdict = compare(expected, got) if expected is not None else "-"
                print(f"  {compiler:<6} {got}  vs interpreter: {verdict or 'match'}")
            except (CompileError, Unplanned) as error:
                print(f"  {compiler:<6} refused {str(error)[:100]}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        replay(arg)
