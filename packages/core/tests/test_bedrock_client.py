"""A model client is made in one place (adapters/models/bedrock.py), which drops a Bedrock API
key the environment holds outside Lambda, so the model is asked as the profile."""

import os
from pathlib import Path

import pytest

from adapters.models import bedrock

ROOT = Path(__file__).parents[3]
# The packages that are their folders: their sources, not their tests.
FLAT = [ROOT / "packages" / name for name in ("core", "application", "adapters")]
SOURCES = [
    p
    for p in [
        *ROOT.glob("packages/*/src/**/*.py"),
        *ROOT.glob("packages/apps/*/src/**/*.py"),
        *(p for f in FLAT for p in f.glob("**/*.py") if "tests" not in p.relative_to(f).parts),
        *ROOT.glob("scripts/*.py"),
    ]
    if "cdk.out" not in p.parts
]


def test_a_key_in_the_environment_is_dropped_outside_lambda(monkeypatch):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    monkeypatch.setenv(bedrock.KEY, "a-key-of-another-account")
    assert bedrock.drop_foreign_key() is True
    assert bedrock.KEY not in os.environ


def test_a_deployed_function_is_left_as_it_is(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "fn")
    monkeypatch.setenv(bedrock.KEY, "its-own")
    assert bedrock.drop_foreign_key() is False
    assert os.environ[bedrock.KEY] == "its-own"


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_module_makes_a_model_client_but_the_factory(path):
    text = path.read_text(encoding="utf-8")
    if path.name == "bedrock.py" and path.parent.parts[-2:] == ("adapters", "models"):
        return
    assert '"bedrock-runtime"' not in text and "'bedrock-runtime'" not in text
    if "BedrockModel(" in text:
        # strands makes its own client: the key is dropped before it is.
        assert "drop_foreign_key()" in text
