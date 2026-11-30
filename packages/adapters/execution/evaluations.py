"""Start a registered evaluation on its dedicated worker; the event contains IDs only."""

import hashlib
import json
from collections.abc import Callable, Sequence
from functools import cache
from pathlib import Path

from adapters.execution.lambdas import start
from application.knowledge.evaluation_runner import AnswerPath
from application.questions.question_runner import QuestionRunner
from application.settings import Settings


@cache
def local_revision() -> str:
    """No empty-code exemption for local runs, whose packages may be editable installs."""
    root = Path(__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for package in (
        "core",
        "application",
        "adapters",
        "mcp_contract",
        "apps/api/src",
        "apps/worker/src",
        "apps/evaluation-worker/src",
    ):
        for source in sorted((root / package).rglob("*.py")):
            if "tests" not in source.parts:
                digest.update(str(source.relative_to(root)).encode())
                digest.update(source.read_bytes())
    return f"local:{digest.hexdigest()}"


def execution_config(
    runner: QuestionRunner,
    settings: Settings,
    answer_path: AnswerPath = "engine",
    prompt_set: str = "",
    ablate: Sequence[str] = (),
) -> tuple[str, dict[str, str | int | bool]]:
    """The run's fingerprint and what it is of. `answer_path`: how its cases are answered,
    as the deployment answers the project's questions (the agent, or the engine): a run
    is never resumed on the other. `prompt_set`: the prompts it runs (core/prompts), the
    live ones by default; a run is never resumed on others. `ablate`: the parts of the
    ontology's use its answers leave out (application/knowledge/ablation.py): a run is
    never resumed or compared with other parts left out; none, the fingerprint is as it
    was before ablations were."""
    from core.prompts import live_id

    values: dict[str, str | int | bool] = {
        "answer_path": answer_path,
        "code": settings.commit or local_revision(),
        "prompt_set": prompt_set or live_id(),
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
    if ablate:
        values["ablate"] = ",".join(sorted(set(ablate)))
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
