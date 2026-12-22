"""Where each piece of knowledge went on a question's way to its answer, read from the traces
kept beside it (core.query.knowledge_use) with the knowledge they name by digest.

One line an item: how it was found, which writers' prompts showed it, and what the answer
made of it. An item found and shown by no prompt was lost to the prompt's size or its tables;
one shown and not used, to the writer; one the SQL does not hold to, to the calculation. Which
of them a question needed is for its reader: an item may be found and rightly left unused."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot
from core.query.knowledge_use import FOUND, GIVEN, USED, key, said_now

Lost = Literal["prompt", "writer", "calculation", ""]


class ItemPath(BaseModel):
    key: str
    # Its id or word; "" when the knowledge read here holds no such item.
    name: str = ""
    found: Literal["named", "searched", ""] = ""
    # The paths whose prompt showed it.
    given: list[str] = []
    # named: the answering spec names it. computed: the answer's SQL computes it as defined.
    # held, unheld: a definition in hand the SQL holds to, or not (`why`).
    used: list[Literal["named", "computed", "held", "unheld"]] = []
    why: list[str] = []
    lost: Lost = ""
    # What the prompts said of it is not what the knowledge read here says; None: not told.
    changed: bool | None = None


class Prompt(BaseModel):
    path: str
    # The question's tables alone (core.query.linking), or the whole catalog.
    linked: bool
    metrics: int
    terms: int
    tables: int
    dropped: list[str] = []


class QuestionKnowledge(BaseModel):
    question_id: str
    # The version of the knowledge it was read on, and the one its search index was of (None:
    # it searched no index), and whether a search had yet to find all of that one's records.
    version: int | None = None
    indexed: int | None = None
    unseen: bool = False
    prompts: list[Prompt] = []
    items: list[ItemPath] = []
    # The path whose SQL answered; "": none did.
    answered_by: str = ""
    # The items a prompt showed that nothing found or used.
    unused: int = 0


def names_of(snapshot: KnowledgeSnapshot, words: Iterable[str] = ()) -> dict[str, str]:
    """Each item of `snapshot` by its key, and each of `words`: a document's definition is a
    term of the question that says it, of no version."""
    return {
        **{key("metric", m.id): m.id for m in snapshot.metrics},
        **{key("concept", c.name): c.name for c in snapshot.concepts},
        **{key("term", w): w for w in [*(t.term for t in snapshot.terms), *words]},
    }


def _lost(item: ItemPath, answered: str) -> Lost:
    if "unheld" in item.used:
        return "calculation"
    if item.used or not answered:
        return ""
    if item.found and answered not in item.given:
        return "prompt"
    return "writer" if item.found else ""


def _read(
    question: str,
    spans: Sequence[Mapping[str, Any]],
    names: Mapping[str, str],
    now: Mapping[str, str],
) -> QuestionKnowledge:
    out = QuestionKnowledge(question_id=question)
    items: dict[str, ItemPath] = {}
    said: dict[str, set[str]] = {}
    whole: list[str] = []

    def item(of: str) -> ItemPath:
        return items.setdefault(of, ItemPath(key=of, name=names.get(of, "")))

    for s in spans:
        if s.get("kind") == "search.knowledge":
            out.indexed, out.unseen = s.get("indexed"), bool(s.get("unseen"))
        elif s.get("kind") == FOUND:
            for how in ("searched", "named"):  # named last: it says more
                for of in s[how]:
                    item(of).found = how
        elif s.get("kind") == GIVEN:
            out.version = s["version"]
            out.prompts.append(Prompt.model_validate({k: s[k] for k in Prompt.model_fields}))
            if not s["linked"]:
                whole.append(s["path"])
            for of, digest in s["items"].items():
                said.setdefault(of, set()).add(digest)
                if s["path"] not in item(of).given:
                    items[of].given.append(s["path"])
        elif s.get("kind") == USED:
            # The last answer in hand is the one kept: a doubted one before it was not.
            out.answered_by, out.version = s["path"], s["version"]
            for kept in items.values():
                kept.used, kept.why = [], []
            for how in ("named", "computed", "held"):
                for of in s[how]:
                    item(of).used.append(how)
            for of, why in s["unheld"].items():
                item(of).used.append("unheld")
                items[of].why = why
    for kept in items.values():
        # A whole catalog shows every item of its version.
        kept.given += [p for p in dict.fromkeys(whole) if p not in kept.given]
        kept.lost = _lost(kept, out.answered_by)
        if kept.key in now and kept.key in said:
            kept.changed = said[kept.key] != {now[kept.key]}
    told = [i for i in items.values() if i.found or i.used]
    out.items = sorted(told, key=lambda i: (not i.used, i.lost == "", i.key))
    out.unused = len(items) - len(told)
    return out


def knowledge_path(
    traces: Iterable[Mapping[str, Any]],
    snapshot: KnowledgeSnapshot | None = None,
    words: Iterable[str] = (),
) -> list[QuestionKnowledge]:
    """What became of the knowledge in each question `traces` are of, in the order they were
    asked. `snapshot`: the knowledge the items are named from and compared with; `words`: the
    documents' definitions beside it."""
    names = names_of(snapshot, words) if snapshot is not None else {}
    now = said_now(snapshot) if snapshot is not None else {}
    by_question: dict[str, list[Mapping[str, Any]]] = {}
    for trace in sorted(traces, key=lambda t: str(t.get("started_at", ""))):
        spans = sorted(trace.get("spans", []), key=lambda s: s.get("start_ms", 0))
        if any(s.get("kind") in (FOUND, GIVEN, USED) for s in spans):
            by_question.setdefault(str(trace.get("question_id", "")), []).extend(spans)
    return [_read(q, spans, names, now) for q, spans in by_question.items()]
