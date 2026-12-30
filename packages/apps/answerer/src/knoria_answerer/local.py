"""Explicit development entry point: run query planning from this checkout.

The deployed entry point never imports the full API or its local query setup.
Only source SQL may be delegated when a source worker is configured.
"""

import os

from fastapi import FastAPI

from application.questions.full_result import FullResults
from application.questions.question_starters import BackgroundQuestionStarter
from application.settings import Settings
from knoria_answerer import main as runtime
from knoria_api.app import create_app


def backend(settings: Settings) -> FastAPI:
    if settings.auth_mode != "dev" or settings.question_function_name:
        raise ValueError(
            "Local query planning requires dev authentication and an empty "
            "KNORIA_QUESTION_FUNCTION_NAME."
        )
    app = create_app(settings=settings)
    app.state.question_runner.parts_at_once = settings.parts_at_once
    starter = BackgroundQuestionStarter(
        app.state.question_runner,
        turns=app.state.agent_service.turns if settings.plan_ahead else None,
        full_results=FullResults(app.state.question_runner, app.state.full_result_files),
    )
    app.state.question_starter = starter
    app.state.question_runner.start_part = starter.start
    app.router.add_event_handler("shutdown", lambda: starter.close(wait=False))
    return app


def main() -> None:
    runtime.configure_local_backend(backend)
    runtime.app.run(port=int(os.environ.get("PORT", "8081")))


if __name__ == "__main__":
    main()
