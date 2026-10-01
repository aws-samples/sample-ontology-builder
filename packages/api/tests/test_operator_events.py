"""The worker's operator actions (an evaluation, its `split` for the run, a replay, a
promotion) are reached only by an operator invoking the worker (scripts/knoria_ops.py),
never by a request to the API: every event the API sends the worker is a literal of named
keys, none spread from a request's body, none an operator action, none carrying `split`.
A body's field cannot reach the worker's event."""

import ast
from pathlib import Path

from knoria_api.workers.analysis_worker import ACTIONS

SOURCE = Path(__file__).parents[1] / "src" / "knoria_api"
# The worker's own actions the API never asks: an operator's alone.
OPERATOR = {"evaluate", "probe", "replay", "promote_version", "discard_version", "scope_probe"}


def _events() -> list[tuple[str, int, ast.Dict]]:
    """Every dict literal with an "action" key outside the worker: an event it is sent."""
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        if "workers" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Dict) and any(
                isinstance(k, ast.Constant) and k.value == "action" for k in node.keys
            ):
                found.append((str(path.relative_to(SOURCE)), node.lineno, node))
    return found


def _literal_keys(spread: ast.expr, where: str) -> list[str]:
    parts = [spread.body, spread.orelse] if isinstance(spread, ast.IfExp) else [spread]
    keys = []
    for part in parts:
        assert isinstance(part, ast.Dict), f"{where} spreads what is not a literal"
        assert all(isinstance(k, ast.Constant) for k in part.keys), f"{where} spreads a spread"
        keys += [k.value for k in part.keys if isinstance(k, ast.Constant)]
    return keys


def test_every_event_the_api_sends_the_worker_names_its_keys_and_none_is_an_operator_s():
    events = _events()
    assert len(events) >= 5  # ask, compare, source_query, athena_glue, delete_project
    for where, line, event in events:
        keys = [k.value if isinstance(k, ast.Constant) else None for k in event.keys]
        # None: a `**` spread, which could carry any field of what it spreads; only a
        # literal of named keys (or one of two, `{...} if c else {}`) is one.
        for key, value in zip(event.keys, event.values, strict=True):
            if key is None:
                keys += _literal_keys(value, f"{where}:{line}")
        assert "split" not in keys, f"{where}:{line} carries split"
        action = event.values[keys.index("action")]
        assert isinstance(action, ast.Constant), f"{where}:{line} names its action by a value"
        assert action.value in ACTIONS and action.value not in OPERATOR, f"{where}:{line}"


def test_the_operator_actions_are_the_worker_s_and_the_ops_script_s():
    assert set(ACTIONS) >= OPERATOR
    ops = (Path(__file__).parents[3] / "scripts" / "knoria_ops.py").read_text(encoding="utf-8")
    assert '"action": "evaluate"' in ops and 'event["split"]' in ops
