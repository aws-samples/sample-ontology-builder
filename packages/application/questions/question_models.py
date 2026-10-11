"""The models a person may answer a data question with (Settings.question_models).

Claude alone: a question's model calls carry the customer's schema, samples and words,
which go to no other model family. The deployment's model (Settings.llm_model_id) is the
default and always one of them; the infra grants the answer path each listed model's
inference profile and foundation model, and nothing more (packages/infra main.ts). The
composer offers them as the API says (GET question-options).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

# A Claude model on Bedrock: a cross-region inference profile (global., us., apac., ...)
# or the model itself.
_CLAUDE = re.compile(r"^(?:[a-z]{2,6}\.)?anthropic\.claude-[a-z0-9.:-]+$")


def claude_only(ids: Iterable[str]) -> tuple[str, ...]:
    """`ids`, each a Claude model's, in order and once; ValueError names one that is not."""
    kept: list[str] = []
    for model in ids:
        if not _CLAUDE.match(model):
            raise ValueError(f"질문에 쓸 모델은 Claude만 둡니다(고객 데이터가 갑니다): {model!r}")
        if model not in kept:
            kept.append(model)
    return tuple(kept)


@dataclass(frozen=True)
class Picked:
    """The model a question is answered with; `fell_back`: the one asked for is not
    listed, so the default answers it (said to the person)."""

    model_id: str
    fell_back: bool = False


def picked(models: Sequence[str], asked: str | None) -> Picked:
    """The model `asked` among `models` (the default first); none asked, or one not
    listed: the default."""
    if not asked:
        return Picked(models[0])
    if asked in models:
        return Picked(asked)
    return Picked(models[0], fell_back=True)


# What the composer says of a model beside its name (the web words each kind).
Kind = Literal["balanced", "deep", "fast", "other"]

# The models the composer names; one listed but not here is shown by its id. A model is
# listed only once every request the question path sends it is taken as it is sent
# (scripts/model_smoke.py --model), a forced tool call as the client asks it
# (adapters.models.forced_tool).
KNOWN: dict[str, tuple[str, Kind]] = {
    "global.anthropic.claude-sonnet-5-5": ("Claude Sonnet 5.5", "balanced"),
    "global.anthropic.claude-opus-5-5": ("Claude Opus 5.5", "deep"),
    "global.anthropic.claude-haiku-5-5": ("Claude Haiku 5.5", "fast"),
}


class QuestionModel(BaseModel):
    id: str
    label: str
    kind: Kind


def described(models: Sequence[str]) -> list[QuestionModel]:
    """Each of `models` as the composer offers it: its name, what kind it is."""
    return [
        QuestionModel(id=m, label=KNOWN[m][0], kind=KNOWN[m][1])
        if m in KNOWN
        else QuestionModel(id=m, label=m, kind="other")
        for m in models
    ]
