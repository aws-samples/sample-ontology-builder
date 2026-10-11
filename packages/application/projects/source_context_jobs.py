"""Durable context jobs return small workflow messages, never the uploaded contents."""

from dataclasses import dataclass
from typing import Any

from application.analysis.analysis import AlreadyRunning, Starter, start_run
from application.analysis.analysis_store import AnalysisRepository, AnalysisRun
from application.projects.source_context import ContextService
from application.projects.source_context_store import ContextDraft
from application.projects.source_store import Source


class DeferredAnalysis:
    def start(self, run: AnalysisRun) -> None:
        """The workflow starts the analysis machine after the run and its pin are stored."""


@dataclass
class ContextJobs:
    service: ContextService
    runs: AnalysisRepository
    default_budget: int

    def apply(self, project: str, draft: str, revision: str) -> dict[str, Any]:
        def begin(source: Source, run_id: str, candidate: bool) -> AnalysisRun:
            return start_run(
                self.runs,
                DeferredAnalysis(),
                source,
                self.default_budget,
                candidate=candidate,
                run_id=run_id,
                pin_context=self.service.pin,
            )

        try:
            result = self.service.plan_analysis(project, draft, revision, begin)
            return {"done": True, **result}
        except AlreadyRunning:
            return {"done": False}


@dataclass
class InlineContextStarter:
    jobs: ContextJobs
    analysis: Starter

    def start(self, draft: ContextDraft, mode: str = "prepare") -> None:
        if mode == "prepare":
            # on_document_finished advances this in local mode. Cloud uses a wait loop.
            self.jobs.service.prepare(draft.project_id, draft.id, draft.attempt)
            return
        if mode != "apply":
            raise ValueError("unknown source context action")
        result = self.jobs.apply(draft.project_id, draft.id, draft.confirmed_revision)
        if result["done"]:
            run = self.jobs.runs.get(draft.project_id, result["analysis"]["run_id"])
            if run and run.status == "running" and run.stage == "queued":
                self.analysis.start(run)
