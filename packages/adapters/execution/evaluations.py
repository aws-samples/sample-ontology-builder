"""Start a registered evaluation on the existing worker; the event contains IDs only."""

from collections.abc import Callable

from adapters.execution.lambdas import start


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
