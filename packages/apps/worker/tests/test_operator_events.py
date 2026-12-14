"""Operator actions live in a separate Lambda registry, never the API's worker registry.
API events still name their keys explicitly and never carry evaluator overrides."""

import ast
import sys
from pathlib import Path

from knoria_worker.analysis_worker import ACTIONS
from knoria_worker.operator_worker import ACTIONS as OPERATOR_ACTIONS

sys.path.insert(0, str(Path(__file__).parents[4] / "packages/adapters/tests"))
from code_paths import sources

# The worker's own actions the API never asks: an operator's alone.
OPERATOR = {
    "evaluate", "probe", "replay", "promote_version", "discard_version", "scope_probe",
    "source_inventory", "source_probe_inventory", "copy_manifest", "copy_objects",
    "copy_catalog", "copy_counts",
    "copy_connect", "copy_delete",
    "file_attach", "redrive_erasures",
}  # fmt: skip


# The MCP connection-management command goes to its own Lambda, not the worker; that
# function accepts only its strict Command model (knoria_mcp.oauth_management).
MANAGEMENT_KIND = "mcp_connection_management"


def _kind(node: ast.Dict) -> object:
    for key, value in zip(node.keys, node.values, strict=True):
        named = isinstance(key, ast.Constant) and key.value == "kind"
        if named and isinstance(value, ast.Constant):
            return value.value
    return None


def _events() -> list[tuple[str, int, ast.Dict]]:
    """Every dict literal with an "action" key outside the worker: an event it is sent."""
    found = []
    for path, where in sources():
        if where.startswith("knoria_worker/"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Dict) and any(
                isinstance(k, ast.Constant) and k.value == "action" for k in node.keys
            ):
                if _kind(node) == MANAGEMENT_KIND:
                    continue
                found.append((where, node.lineno, node))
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
        # The model an evaluation asks with is an operator's; a question's is its record's.
        assert "model_id" not in keys, f"{where}:{line} carries model_id"
        action = event.values[keys.index("action")]
        assert isinstance(action, ast.Constant), f"{where}:{line} names its action by a value"
        assert action.value in ACTIONS and action.value not in OPERATOR, f"{where}:{line}"


def test_the_operator_actions_are_the_worker_s_and_the_ops_script_s():
    assert set(OPERATOR_ACTIONS) == OPERATOR | {
        "ask",
        "publish",
        "source_query",
        "knowledge_index",
        "verified_prepare",
    }
    assert set(ACTIONS).isdisjoint(OPERATOR)
    # The ops script and its commands' modules (scripts/ops/).
    scripts = Path(__file__).parents[4] / "scripts"
    ops = "".join(
        p.read_text(encoding="utf-8")
        for p in [scripts / "knoria_ops.py", *scripts.glob("ops/*.py")]
    )
    assert '"action": "evaluate"' in ops and 'event["split"]' in ops
    assert 'event["model_id"]' in ops


# Data clocks belong to evaluators, never normal question requests. Registered project
# evaluations store the editor's cases first; the event carries only the run's IDs.
CLOCKED = {f"application/questions/{name}.py" for name in ("evaluation", "replay", "probe")}
CLOCKED |= {
    "application/knowledge/evaluation_models.py",
    "application/knowledge/evaluation_runner.py",
    # Identifier benchmarks are operator-only comparisons of frozen inputs.
    "application/knowledge/identifier_verification.py",
}


def _calls_and_fields():
    for path, where in sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                yield where, node.lineno, "call", node
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                yield where, node.lineno, "field", node.target.id


def test_normal_questions_cannot_pin_the_clock_only_isolated_evaluators_do():
    seen = set()
    for where, line, kind, node in _calls_and_fields():
        if kind == "field":
            if node in {"as_of", "pins"}:
                seen.add(("field", where))
                assert where in CLOCKED, f"{where}:{line} has a field {node}"
            continue
        name = node.func.attr
        if name == "pin" and (len(node.args) >= 3 or any(k.arg == "today" for k in node.keywords)):
            seen.add(("pin", where))
            assert where in {
                "application/questions/evaluation.py",
                "application/questions/replay.py",
                "application/knowledge/evaluation_runner.py",
            }, f"{where}:{line} pins a day"
        if any(k.arg == "pins" for k in node.keywords):
            seen.add(("pins", where))
            assert where in CLOCKED, f"{where}:{line} hands a question pins"
    # The guard read them where they are (not an empty walk).
    evaluation = "application/questions/evaluation.py"
    assert ("pin", evaluation) in seen and ("field", evaluation) in seen
    # And those are reached by the worker's operator actions alone (above: no API event
    # names one), never by a route: the runs are called in the worker and nowhere else.
    assert {"evaluate", "replay", "probe"} <= OPERATOR
    runs = set()
    for path, where in sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # The operator runs as this module imports them, by whatever name.
        names = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module
            in {
                "application.questions.evaluation",
                "application.questions.replay",
                "application.questions.probe",
            }
            for alias in node.names
            if alias.name in {"evaluate", "replay", "probe"}
        }
        if any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names
            for node in ast.walk(tree)
        ):
            runs.add(where)
    assert runs == {"knoria_worker/analysis_worker.py"}, runs


def test_registered_evaluation_events_carry_only_server_record_identifiers():
    registered = []
    for where, line, event in _events():
        values = {
            key.value: value
            for key, value in zip(event.keys, event.values, strict=True)
            if isinstance(key, ast.Constant)
        }
        action = values.get("action")
        if isinstance(action, ast.Constant) and action.value == "evaluate_registered":
            registered.append((where, line))
            assert set(values) == {"action", "project_id", "run_id"}
    assert registered
