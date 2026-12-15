"""The layers' boundaries (docs/engineering/architecture.md), read from the sources: every import, a
lazy one inside a function included. core imports none of application, adapters, an app
or the AWS SDK; application imports neither adapters nor an app, nor the AWS SDK (their
ports are Protocols, their AWS implementations adapters'); adapters import no app, nor the
MCP contract or the MCP SDK (the workers' bundles hold neither); the MCP contract imports
no adapters, no app and no AWS SDK (it reaches Knoria through the scoped API alone). An app
(knoria_api, knoria_worker, knoria_steward, knoria_answerer, knoria_evaluator, knoria_mcp,
knoria_evaluation_worker)
may import anything."""

import ast
from pathlib import Path

import pytest

PACKAGES = Path(__file__).parents[2]
APPS = (
    "knoria_api",
    "knoria_worker",
    "knoria_steward",
    "knoria_answerer",
    "knoria_evaluator",
    "knoria_mcp",
    "knoria_evaluation_worker",
)
# The AWS SDK and what ships with it.
AWS_SDK = ("boto3", "botocore", "s3transfer", "aiobotocore", "aioboto3")
# What each layer may not import.
REFUSED = {
    "core": ("application", "adapters", *APPS, *AWS_SDK),
    # A refusal is application.refusals.Refused; the apps answer it on the web.
    "application": ("adapters", *APPS, *AWS_SDK, "fastapi", "starlette"),
    "adapters": (*APPS, "mcp_contract", "mcp", "httpx"),
    "mcp_contract": ("adapters", *APPS, *AWS_SDK),
}


def imports(path: Path) -> list[tuple[int, str]]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.append((node.lineno, node.module))
    return found


def sources(layer: str) -> list[Path]:
    folder = PACKAGES / layer
    return sorted(p for p in folder.rglob("*.py") if "tests" not in p.relative_to(folder).parts)


@pytest.mark.parametrize("layer", sorted(REFUSED))
def test_a_layer_imports_nothing_above_it(layer):
    assert sources(layer)  # the layer's sources were read
    crossed = [
        f"{path.relative_to(PACKAGES)}:{line} imports {name}"
        for path in sources(layer)
        for line, name in imports(path)
        if name.split(".")[0] in REFUSED[layer]
    ]
    assert crossed == []


def test_the_check_sees_a_lazy_import_inside_a_function(tmp_path):
    module = tmp_path / "m.py"
    module.write_text("def f():\n    from knoria_api.app import create_app\n")
    assert imports(module) == [(2, "knoria_api.app")]
