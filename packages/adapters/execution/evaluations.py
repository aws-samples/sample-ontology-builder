"""Start a registered evaluation on its dedicated worker; the event contains IDs only."""

import hashlib
import json
from collections.abc import Callable
from functools import cache
from pathlib import Path

from adapters.execution.lambdas import start
from application.questions.question_runner import QuestionRunner
from application.settings import Settings


@cache
def local_revision() -> str:
    """No empty-code exemption for local runs, whose packages may be editable installs."""
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for package in ("core", "application", "adapters", "apps/api/src", "apps/worker/src"):
        for source in sorted((root / package).rglob("*.py")):
            if "tests" not in source.parts:
                digest.update(str(source.relative_to(root)).encode())
                digest.update(source.read_bytes())
    return f"local:{digest.hexdigest()}"


def execution_config(
    runner: QuestionRunner, settings: Settings
) -> tuple[str, dict[str, str | int | bool]]:
    values: dict[str, str | int | bool] = {
        "code": settings.commit or local_revision(),
        "spec_engine": runner.spec_engine,
        "split": runner.split_questions,
        "direct": runner.direct,
        "review": runner.review,
        "ontop": bool(settings.ontop_function_name or runner.translate),
        "scope_engine": settings.scope_engine,
        "scan_limit_bytes": settings.question_scan_limit_bytes,
        "model_timeout_seconds": 60,
        "model_attempts": 1,
        "evidence": bool(settings.graph_reader_function_name or runner.evidence),
    }
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest(), values


def evaluation_starter(function_name: str) -> Callable[[str, str], None]:
    def launch(project_id: str, run_id: str) -> None:
        start(
            function_name,
            {
                "action": "evaluate_registered",
                "project_id": project_id,
                "run_id": run_id,
            },
        )

    return launch
