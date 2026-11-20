"""The gap queue (BRIEF U7): questions the knowledge did not answer well, gathered by
what they ask, each group said in one line as the knowledge it lacks, for an editor to
fix (answer_fix) or set aside with a reason.

Signals, each explicit, never guessed from an answer's words:
- passed on: the QuerySpec could not say it, another path answered (Answer.fallthrough);
- asked back: the answer was a question back (needs_clarification);
- not answered (not_answerable);
- asked again: the same conversation asked it again in other words soon after;
- assumed: the person taught a word the answer assumed (remembered);
- unhelpful: a reader said the answer did not help (Question.feedback).

Questions alike are grouped by their Nova embeddings (cosine to the group's mean); Claude
says of each of the largest groups what is missing, and which kind of fix it is. A group
an editor set aside comes back folded with its reason when it is asked again."""

import hashlib
import json
import logging
import math
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from application.artifacts import ArtifactNotFound, ArtifactStore
from application.knowledge.answer_fix import Kind
from application.questions.question_store import Question
from core import prompts
from core.bedrock import READING_ANSWER_TOKENS
from core.query.tooluse import decoded

log = logging.getLogger(__name__)

# The API asks the model (packages/adapters/tests/aws_sites.py).
RUNS_AS = {"label": ("api",)}

SignalKind = Literal[
    "passed_on", "asked_back", "not_answered", "asked_again", "assumed", "unhelpful"
]
DAYS = 14
# The newest questions read, and of them the signalled ones embedded.
READ = 1000
MOST = 200
# Cosine to a group's mean at or above which a question joins it.
ALIKE = 0.9
# A set-aside group is the same group asked again at this cosine of their means.
SAME_GROUP = 0.93
# The largest groups Claude says the gap of.
LABELLED = 10
# Asked again: a question of the same conversation within this long, sharing this much
# of its letter pairs.
AGAIN_WITHIN = timedelta(minutes=15)
AGAIN_ALIKE = 0.35
TOOL = "record_gap"


class Asked(BaseModel):
    id: str
    question: str
    asked_at: datetime
    signals: list[SignalKind]


class SetAside(BaseModel):
    reason: str
    by: str
    at: datetime


class Gap(BaseModel):
    key: str
    questions: list[Asked]
    # Of the signals of its questions, how many of each.
    signals: dict[str, int] = {}
    missing: str = ""
    fix: Kind | None = None
    set_aside: SetAside | None = None


class GapQueue(BaseModel):
    built_at: datetime
    days: int = DAYS
    read: int = 0
    signalled: int = 0
    gaps: list[Gap] = []


class Dismissed(BaseModel):
    key: str
    mean: list[float]
    questions: list[str]
    reason: str
    by: str
    at: datetime


class Label(BaseModel):
    missing: str = Field(default="", description="빠진 지식 한 줄, 질문한 사람들의 언어로")
    fix: Kind | None = Field(default=None, description="고칠 종류")


def _pairs(text: str) -> set[str]:
    squeezed = "".join(text.lower().split())
    return {squeezed[i : i + 2] for i in range(len(squeezed) - 1)}


def _alike(a: str, b: str) -> float:
    x, y = _pairs(a), _pairs(b)
    return len(x & y) / (len(x | y) or 1)


def signals_of(questions: Iterable[Question], since: datetime) -> list[Asked]:
    """The questions since `since` with an explicit signal, newest first; a part of a
    split question is read as its own question."""
    asked = [q for q in questions if q.asked_at >= since and q.status != "chat"]
    by_conversation: dict[str, list[Question]] = {}
    for q in asked:
        by_conversation.setdefault(q.conversation_id, []).append(q)
    again: set[str] = set()
    for turns in by_conversation.values():
        turns.sort(key=lambda q: q.asked_at)
        for earlier, later in pairwise(turns):
            if (
                later.asked_at - earlier.asked_at <= AGAIN_WITHIN
                and _alike(earlier.question, later.question) >= AGAIN_ALIKE
                and earlier.question.strip() != later.question.strip()
            ):
                again.add(earlier.id)
    found: list[Asked] = []
    for q in asked:
        kinds: list[SignalKind] = []
        if q.answer and q.answer.fallthrough:
            kinds.append("passed_on")
        if q.status == "needs_clarification":
            kinds.append("asked_back")
        if q.status == "not_answerable":
            kinds.append("not_answered")
        if q.id in again:
            kinds.append("asked_again")
        if q.remembered:
            kinds.append("assumed")
        if q.feedback == "down":
            kinds.append("unhelpful")
        if kinds:
            found.append(Asked(id=q.id, question=q.question, asked_at=q.asked_at, signals=kinds))
    return sorted(found, key=lambda a: a.asked_at, reverse=True)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _mean(vectors: list[list[float]]) -> list[float]:
    return [sum(column) / len(vectors) for column in zip(*vectors, strict=True)]


def grouped(vectors: list[list[float]], alike: float = ALIKE) -> list[list[int]]:
    """Indexes of `vectors` by group: each joins the group whose mean it is nearest, at
    `alike` or more, else starts one; the largest groups first."""
    groups: list[list[int]] = []
    means: list[list[float]] = []
    for index, vector in enumerate(vectors):
        scores = [_cosine(vector, mean) for mean in means]
        best = max(range(len(scores)), key=scores.__getitem__, default=-1)
        if best >= 0 and scores[best] >= alike:
            groups[best].append(index)
            means[best] = _mean([vectors[i] for i in groups[best]])
        else:
            groups.append([index])
            means.append(vector)
    return sorted(groups, key=len, reverse=True)


def _key(ids: list[str]) -> str:
    return "gap-" + hashlib.sha256("|".join(sorted(ids)).encode()).hexdigest()[:16]


def system() -> str:
    return prompts.text("question/gaps/system")


def label(questions: list[Asked], client: Any, model_id: str) -> Label:
    """What the group's questions show the knowledge lacks, in one line, and the kind of
    fix it is; empty when Claude says nothing usable."""
    schema = Label.model_json_schema()
    schema.pop("title", None)
    asked = [{"question": q.question, "signals": q.signals} for q in questions[:20]]
    response = client.converse(
        modelId=model_id,
        system=[{"text": system()}],
        messages=[{"role": "user", "content": [{"text": json.dumps(asked, ensure_ascii=False)}]}],
        toolConfig={
            "tools": [
                {
                    "toolSpec": {
                        "name": TOOL,
                        "description": "Record the knowledge these questions show is missing.",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": TOOL}},
        },
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    try:
        said = Label.model_validate(decoded(tool["input"]) if tool else {})
    except ValidationError:
        return Label()
    return said.model_copy(update={"missing": said.missing.strip()[:300]})


def _vectors_key(project_id: str) -> str:
    return f"projects/{project_id}/gaps/vectors.json"


def queue_key(project_id: str) -> str:
    return f"projects/{project_id}/gaps/queue.json"


def dismissed_key(project_id: str) -> str:
    return f"projects/{project_id}/gaps/dismissed.json"


def _read(artifacts: ArtifactStore, key: str, default: Any) -> Any:
    try:
        return json.loads(artifacts.get_json(key))
    except ArtifactNotFound:
        return default


def dismissed(artifacts: ArtifactStore, project_id: str) -> list[Dismissed]:
    return [Dismissed.model_validate(d) for d in _read(artifacts, dismissed_key(project_id), [])]


def stored(artifacts: ArtifactStore, project_id: str) -> GapQueue | None:
    raw = _read(artifacts, queue_key(project_id), None)
    return GapQueue.model_validate(raw) if raw else None


def build(
    questions: list[Question],
    project_id: str,
    artifacts: ArtifactStore,
    embed: Callable[[str, str], list[float]],
    client: Any,
    model_id: str,
    now: datetime,
) -> GapQueue:
    """The queue of the last DAYS days, written where `stored` reads it. Embeddings are
    kept by question, so a question is embedded once."""
    since = now - timedelta(days=DAYS)
    found = signals_of(questions, since)[:MOST]
    cached: dict[str, list[float]] = _read(artifacts, _vectors_key(project_id), {})
    missing = [a for a in found if a.id not in cached]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for a, vector in zip(
            missing,
            pool.map(lambda a: embed(a.question[:2000], "GENERIC_INDEX"), missing),
            strict=True,
        ):
            cached[a.id] = vector
    kept = {a.id: cached[a.id] for a in found}
    artifacts.put_json(_vectors_key(project_id), json.dumps(kept))
    vectors = [kept[a.id] for a in found]
    groups = [[found[i] for i in g] for g in grouped(vectors)]
    aside = dismissed(artifacts, project_id)
    gaps: list[Gap] = []
    for members in groups:
        ids = [m.id for m in members]
        mean = _mean([kept[i] for i in ids])
        counts: dict[str, int] = {}
        for m in members:
            for s in m.signals:
                counts[s] = counts.get(s, 0) + 1
        same = next(
            (
                d
                for d in aside
                if (d.mean and _cosine(mean, d.mean) >= SAME_GROUP)
                or len(set(ids) & set(d.questions)) * 2 >= len(ids)
            ),
            None,
        )
        gaps.append(
            Gap(
                key=same.key if same else _key(ids),
                questions=members,
                signals=counts,
                set_aside=SetAside(reason=same.reason, by=same.by, at=same.at) if same else None,
            )
        )
    open_gaps = [g for g in gaps if g.set_aside is None][:LABELLED]
    with ThreadPoolExecutor(max_workers=4) as pool:
        labels = list(pool.map(lambda g: label(g.questions, client, model_id), open_gaps))
    for gap, said in zip(open_gaps, labels, strict=True):
        gap.missing, gap.fix = said.missing, said.fix
    queue = GapQueue(built_at=now, read=len(questions), signalled=len(found), gaps=gaps)
    artifacts.put_json(queue_key(project_id), queue.model_dump_json())
    return queue


def set_aside(
    artifacts: ArtifactStore,
    project_id: str,
    key: str,
    reason: str,
    by: str,
    now: datetime,
) -> GapQueue:
    """The group `key` of the stored queue set aside with `reason`: kept, so the group
    asked again comes back folded with it."""
    queue = stored(artifacts, project_id)
    gap = next((g for g in queue.gaps if g.key == key), None) if queue else None
    if queue is None or gap is None:
        raise LookupError(key)
    vectors: dict[str, list[float]] = _read(artifacts, _vectors_key(project_id), {})
    held = [vectors[q.id] for q in gap.questions if q.id in vectors]
    kept = [d for d in dismissed(artifacts, project_id) if d.key != key]
    kept.append(
        Dismissed(
            key=key,
            mean=_mean(held) if held else [],
            questions=[q.id for q in gap.questions],
            reason=reason,
            by=by,
            at=now,
        )
    )
    artifacts.put_json(
        dismissed_key(project_id), json.dumps([d.model_dump(mode="json") for d in kept])
    )
    gap.set_aside = SetAside(reason=reason, by=by, at=now)
    artifacts.put_json(queue_key(project_id), queue.model_dump_json())
    return queue
