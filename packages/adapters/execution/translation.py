"""A project's translation round started in the worker Lambda, without waiting for it
(application.knowledge.translation)."""

from collections.abc import Callable

from adapters.execution import lambdas


def translation_starter(function_name: str) -> Callable[..., None]:
    """Start round `round_` (0: a new job) of `project_id`'s translation in the worker
    named; a deployment naming none starts nothing."""

    def start(project_id: str, round_: int = 0) -> None:
        if function_name:
            lambdas.start(
                function_name, {"action": "translate", "project_id": project_id, "round": round_}
            )

    return start


def document_translation_starter(function_name: str) -> Callable[..., None]:
    """Start round `round_` (0: a new job) of `project_id`'s document translation in the
    worker named (application.documents.document_translation); none named starts nothing."""

    def start(project_id: str, round_: int = 0, *, every: bool = False, after: str = "") -> None:
        # `every`: a person's retry, every analyzed document looked at (words a release
        # added since are missing on documents their records say ready), from `after` on.
        if function_name:
            lambdas.start(
                function_name,
                {
                    "action": "translate_documents",
                    "project_id": project_id,
                    "round": round_,
                    **({"every": True, "after": after} if every else {}),
                },
            )

    return start


def case_preparation_starter(function_name: str) -> Callable[[str, str], None]:
    """Start the preparation of a confirmed case (its words in the project's languages,
    its search records: application.questions.verified_examples.prepare_case) in the
    worker named; a deployment naming none starts nothing."""

    def start(project_id: str, verified_id: str) -> None:
        if function_name:
            lambdas.start(
                function_name,
                {
                    "action": "verified_prepare",
                    "project_id": project_id,
                    "verified_id": verified_id,
                },
            )

    return start
