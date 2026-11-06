"""Bounded response timings, with no customer data in the emitted metric.

Server timings describe when work was ready; browser timings describe visible DOM.
Both are reported at most once per ended turn. The marker is saved before printing,
so a crash can lose a sample but cannot turn retries into extra samples. Missing or
backgrounded browser observations must not be read as end-to-end latency coverage.
"""

import logging
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from application.questions.agent_models import ENDED, AgentTurn
from application.questions.agent_steps import first_result_ms, total_ms
from application.questions.agent_store import TurnChanged, TurnRepository
from application.questions.emf import say

log = logging.getLogger(__name__)
MAX_DISPLAY_MS = 3_600_000
Milliseconds = Annotated[int, Field(strict=True, ge=0, le=MAX_DISPLAY_MS)]


class DisplayTiming(BaseModel):
    """One completed observation; names, text, IDs and arbitrary metrics are rejected."""

    model_config = ConfigDict(extra="forbid")
    origin: Literal["submit", "resume"]
    first_feedback_ms: Milliseconds | None
    first_result_ms: Milliseconds | None
    max_silence_ms: Milliseconds
    total_ms: Milliseconds
    backgrounded: StrictBool

    @model_validator(mode="after")
    def ordered(self) -> Self:
        first = self.first_feedback_ms
        result = self.first_result_ms
        if any(
            elapsed is not None and elapsed > self.total_ms
            for elapsed in (first, result, self.max_silence_ms)
        ):
            raise ValueError("A milestone cannot follow completion")
        if result is not None and (first is None or result < first):
            raise ValueError("A displayed result is meaningful feedback")
        return self


def _claim(
    turns: TurnRepository,
    project: str,
    turn_id: str,
    *,
    user: str,
    sample: DisplayTiming,
) -> AgentTurn | None:
    """CAS protects across workers, tabs and API retries; no active run is written."""
    for _ in range(3):
        turn = turns.get(project, turn_id)
        if (
            turn is None
            or turn.user != user
            or turn.status not in ENDED
            or turn.finished_at is None
        ):
            return None
        if turn.display_timing_reported:
            return None
        now = datetime.now(UTC)
        # Ignore historical-page samples and timings impossible for this turn.
        # Intake and network delay may precede the stored acceptance timestamp.
        if (
            now - turn.finished_at > timedelta(days=1)
            or sample.total_ms > max(0, (now - turn.created_at).total_seconds() * 1000) + 60_000
        ):
            return None
        turn.display_timing_reported = True
        try:
            turns.save(turn)
            return turn
        except TurnChanged:
            continue
    return None


def display_finished(
    turns: TurnRepository, project: str, turn_id: str, user: str, sample: DisplayTiming
) -> None:
    """Called after project membership/turn ownership checks. Telemetry is best effort."""
    try:
        turn = _claim(turns, project, turn_id, user=user, sample=sample)
        if turn is None:
            return
        values: dict[str, float] = {
            "DisplaySamples": 1,
            "DisplayTotalMs": sample.total_ms,
            "DisplayMaxSilenceMs": sample.max_silence_ms,
            "DisplayFeedbackObserved": int(sample.first_feedback_ms is not None),
            "DisplayResultObserved": int(sample.first_result_ms is not None),
        }
        if sample.first_feedback_ms is not None:
            values["DisplayFirstFeedbackMs"] = sample.first_feedback_ms
        if sample.first_result_ms is not None:
            values["DisplayFirstResultMs"] = sample.first_result_ms
        say(
            values,
            {name: "Milliseconds" for name in values if name.endswith("Ms")},
            (("Origin", "Visibility", "Outcome"),),
            {
                "Origin": sample.origin,
                "Visibility": "backgrounded" if sample.backgrounded else "foreground",
                "Outcome": turn.status,
            },
        )
    except Exception:
        # No exception values, turn IDs, payload or traceback in numeric telemetry.
        log.warning("response_metrics.display_failed")


def server_finished(turn: AgentTurn) -> None:
    """Called only by the winning terminal checkpoint, with its marker already saved.

    This adds no database read/write to the response path. Stored timestamps describe
    readiness, not browser visibility, and include failed/cancelled turns.
    """
    try:
        if turn.status not in ENDED or not turn.response_timing_reported:
            return
        total = total_ms(turn)
        if total is None:
            return
        previews = [
            max(0, min(total, int((at - turn.created_at).total_seconds() * 1000)))
            for at in turn.response_preview_at
        ]
        milestones = [
            max(0, min(total, int((at - turn.created_at).total_seconds() * 1000)))
            for at in (
                *[step.started_at for step in turn.steps if step.step != "understanding"],
                *[line.at for line in turn.narration],
                *[part.ready_at for part in turn.ready],
            )
        ] + previews
        observed_result = first_result_ms(turn)
        if observed_result is not None:
            milestones.append(min(observed_result, total))
        # A preview is feedback, including when its question later fails or is
        # withheld. Only a completed turn's settled result is a result sample.
        result = observed_result if turn.status == "completed" else None
        points = sorted({0, total, *milestones})
        values: dict[str, float] = {
            "ResponseSamples": 1,
            "ResponseTotalMs": total,
            "ResponseMaxMilestoneGapMs": max(
                (right - left for left, right in pairwise(points)), default=0
            ),
            "ResponseFeedbackObserved": int(bool(milestones)),
            "ResponseResultObserved": int(result is not None),
            "ResponsePreviewObserved": int(bool(previews)),
        }
        if milestones:
            values["ResponseFirstFeedbackMs"] = min(milestones)
        if result is not None:
            values["ResponseFirstResultMs"] = min(result, total)
        if previews:
            values["ResponseFirstPreviewMs"] = min(previews)
        say(
            values,
            {name: "Milliseconds" for name in values if name.endswith("Ms")},
            (("Outcome",),),
            {"Outcome": turn.status},
        )
    except Exception:
        log.warning("response_metrics.server_failed")
