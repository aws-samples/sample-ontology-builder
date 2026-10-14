"""A probe of what the QuerySpec can say about a project, before its users ask: a
question of the project's own data for each shape of analysis, each answered through the
QuerySpec alone (read once more against its question), and whether it held."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from pydantic import BaseModel

from application.questions.pins import Pins, tables_read
from application.questions.question_runner import QuestionRunner
from core.query.intent import catalog
from core.query.shapes import SHAPES, write_probes
from core.query.spec import QuerySpec, spec_hash


class ShapeResult(BaseModel):
    shape: str
    means: str
    question: str = ""
    # held: answered and not doubted; passed: sent on (why in `kind`); none: no question.
    outcome: str
    kind: str = ""
    reason: str = ""
    sql: str = ""
    rows: int = 0
    # The QuerySpec it was read as: what a reading that changes between runs changed.
    spec: QuerySpec | None = None
    spec_hash: str = ""
    # The data clock it was read on (application.questions.pins.Pins), for a replay.
    pins: Pins | None = None


class ProbeReport(BaseModel):
    project_id: str
    knowledge_version: int
    started_at: datetime
    shapes: list[ShapeResult]

    @property
    def held(self) -> int:
        return sum(s.outcome == "held" for s in self.shapes)

    @property
    def asked(self) -> int:
        return sum(s.outcome != "none" for s in self.shapes)


def probe(
    runner: QuestionRunner,
    project_id: str,
    *,
    workers: int = 4,
    questions: dict[str, str] | None = None,
) -> ProbeReport:
    """`questions` (shape -> question): asked again as they were, to see what changed."""
    snapshot = runner.snapshot(project_id)
    started = datetime.now(UTC)
    if questions is None:
        questions = write_probes(catalog(snapshot), runner.model_client(), runner.model_id)

    def one(shape: str, means: str) -> ShapeResult:
        question = questions.get(shape, "")
        if not question:
            return ShapeResult(shape=shape, means=means, outcome="none")
        try:
            pins = runner.pin(project_id, snapshot)
            found = runner.ask(project_id, question, snapshot, pins=pins)
        except Exception as error:  # a throttled model call fails this shape, not the probe
            return ShapeResult(
                shape=shape,
                means=means,
                question=question,
                outcome="passed",
                kind="failed",
                reason=f"{type(error).__name__}: {error}"[:300],
            )
        fell = found.fallthrough[0] if found.fallthrough else None
        held = found.status == "answered" and fell is None
        return ShapeResult(
            shape=shape,
            means=means,
            question=question,
            outcome="held" if held else "passed",
            kind=fell.kind if fell else ("" if held else found.status),
            reason=(fell.shape or fell.reason) if fell else ("" if held else found.message),
            sql=found.sql,
            rows=len(found.rows),
            spec=found.spec,
            spec_hash=spec_hash(found.spec) if found.spec else "",
            pins=pins.only(tables_read(found.sql, snapshot, found.read)),
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda s: one(*s), SHAPES))
    return ProbeReport(
        project_id=project_id,
        knowledge_version=snapshot.version,
        started_at=started,
        shapes=results,
    )
