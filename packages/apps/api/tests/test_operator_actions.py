"""The operator-only worker actions are reached from the ops script alone: no route of the
API calls them, directly, through a function it calls, or by invoking the worker.

Since 2026-10-12 an editor of all of the data applies or discards a candidate from the
screen (knoria_api.knowledge promote_candidate, discard_candidate): those two routes alone
reach promote_version and discard_version, and never with what stays the operator's: the
force that drops versions published since, evaluation keys, a comparison, a measurement
defect."""

import inspect
import types

from fastapi.routing import APIRoute

from application.knowledge import knowledge_store
from application.questions import comparison, evaluation, probe, replay
from knoria_worker import analysis_worker

OPERATOR_ACTIONS = {"promote_version", "discard_version", "replay", "evaluate", "probe"}
FORBIDDEN = {
    knowledge_store.promote_version,
    knowledge_store.discard_version,
    replay.replay,
    evaluation.evaluate,
    probe.probe,
    comparison.compare_reports,
    *(getattr(analysis_worker, f"_{name}") for name in OPERATOR_ACTIONS),
}


def _codes(code: types.CodeType):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _codes(const)


def _ours(value) -> bool:
    """This code base's, and this test's own (its check of the walk)."""
    module = getattr(value, "__module__", "") or ""
    return module.startswith(("knoria_api", "application", "adapters", "core")) or (
        module == __name__
    )


def _reached(function) -> tuple[set, set[str]]:
    """`function` and every function of this code base it names, and those they name
    (through a module or a class by the attribute read of it); their string constants."""
    seen, strings, todo = set(), set(), [function]
    while todo:
        fn = inspect.unwrap(todo.pop())
        if fn in seen or not hasattr(fn, "__code__"):
            continue
        seen.add(fn)
        for code in _codes(fn.__code__):
            strings |= {c for c in code.co_consts if isinstance(c, str)}
            for name in code.co_names:
                found = fn.__globals__.get(name)
                if inspect.isfunction(found) and _ours(found):
                    todo.append(found)
                elif isinstance(found, types.ModuleType) or (
                    inspect.isclass(found) and _ours(found)
                ):
                    todo += [
                        getattr(found, attr)
                        for attr in code.co_names
                        if inspect.isfunction(getattr(found, attr, None))
                        and _ours(getattr(found, attr))
                    ]
    return seen, strings


def _api_routes(routes):
    """The app's routes, those of the routers it includes too."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        included = getattr(route, "original_router", None) or getattr(route, "app", None)
        if hasattr(included, "routes"):
            yield from _api_routes(included.routes)


# The routes a candidate is decided by, and what each may reach of the operator's.
DECIDED = {
    "/projects/{project_id}/knowledge/versions/{number}/promote": knowledge_store.promote_version,
    "/projects/{project_id}/knowledge/versions/{number}/discard": knowledge_store.discard_version,
}
OPERATORS_OWN = {"force", "evaluations", "comparison", "measurement_defect"}


def _keywords(function) -> set[str]:
    """The keyword names `function`'s own calls pass."""
    return {
        name
        for code in _codes(inspect.unwrap(function).__code__)
        for const in code.co_consts
        if isinstance(const, tuple)
        for name in const
        if isinstance(name, str)
    }


def test_no_route_of_the_api_reaches_an_operator_only_action(app):
    routes = list(_api_routes(app.routes))
    # The whole table: every operation the API serves is among them.
    served = {
        (path, method.upper()) for path, ops in app.openapi()["paths"].items() for method in ops
    }
    assert served <= {(r.path, m) for r in routes for m in r.methods}
    assert set(DECIDED) <= {r.path for r in routes}
    for route in routes:
        reached, strings = _reached(route.endpoint)
        allowed = {DECIDED[route.path]} if route.path in DECIDED else set()
        called = [f.__name__ for f in (reached & FORBIDDEN) - allowed]
        assert not called, f"{route.path} reaches {called}"
        # A route that invoked the worker would name the action.
        assert not (strings & OPERATOR_ACTIONS), f"{route.path} names {strings & OPERATOR_ACTIONS}"
        # (A change set's own /discard is a person's decision on a proposal, not this.)
        if route.path not in DECIDED:
            assert not set(route.path.split("/")) & {"promote", "replay", "evaluate", "probe"}
        else:
            assert not _keywords(route.endpoint) & OPERATORS_OWN, route.path


def test_the_keyword_check_finds_a_force_passed():
    def route_that_forces():
        return knowledge_store.promote_version(None, None, "p", 2, by="x", reason="y", force=True)

    assert "force" in _keywords(route_that_forces)


def _helper():
    return knowledge_store.promote_version


def test_the_walk_finds_an_operator_action_where_one_is_called():
    def route_that_promotes_through_a_helper():
        return _helper()

    def route_that_invokes_the_worker():
        return {"action": "promote_version"}

    assert knowledge_store.promote_version in _reached(route_that_promotes_through_a_helper)[0]
    assert "promote_version" in _reached(route_that_invokes_the_worker)[1]
