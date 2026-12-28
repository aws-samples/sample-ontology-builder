"""Read exact host-written default-scope decisions across answer paths.

Stored choices keep their historical wording. Compound decisions are accepted only
when the entire value is a sequence of current host-generated scope meanings.
The execution context remembers defaults removed before planning, so a path change
cannot accidentally turn another default into a new first choice.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import cache
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.knowledge.semantics import _norm
from core.query.default_filter import _kinds, _named_other, _said, default_filters, own_value_said
from core.query.told_parts import _CLOSE, newest_reply

Reading = Literal["ours", "all"]
Form = Literal["criteria", "rows"]
_JOINED = " · "
_MOST_REPLIES = 6


@dataclass(frozen=True)
class Decision:
    """One explicit saved reading, including the host form used for its result note."""

    choice: Reading
    form: Form
    word: str


@dataclass(frozen=True)
class ApprovedDefault:
    """One native scope choice accepted for an exact reference in this execution."""

    term: str
    source: str
    kind: str
    table: str
    column: str
    values: tuple[str, ...]
    actor: str
    choice: Reading


@dataclass(frozen=True)
class AppliedDefaults:
    """This execution's original scope basis; never persisted or shared with siblings."""

    original: KnowledgeSnapshot
    question: str
    lifted: frozenset[str]
    approved: tuple[ApprovedDefault, ...] = ()


_applied: ContextVar[AppliedDefaults | None] = ContextVar("applied_defaults", default=None)


@contextmanager
def applying(
    snapshot: KnowledgeSnapshot, question: str, choices: dict[str, Decision]
) -> Iterator[None]:
    """Remember which original defaults a choice removed, including through copied contexts."""
    token = _applied.set(
        AppliedDefaults(
            snapshot,
            question,
            frozenset(name for name, decision in choices.items() if decision.choice == "all"),
        )
    )
    try:
        yield
    finally:
        _applied.reset(token)


def applied(snapshot: KnowledgeSnapshot | None = None) -> AppliedDefaults | None:
    current = _applied.get()
    if (
        current is not None
        and snapshot is not None
        and (
            current.original.project_id != snapshot.project_id
            or current.original.version != snapshot.version
        )
    ):
        return None
    return current


def _approval(term: TermKnowledge, ref: TermRef, kind: str, choice: Reading) -> ApprovedDefault:
    from core.query.asker import asker

    return ApprovedDefault(
        term.term,
        term.source,
        kind,
        ref.table or "",
        ref.column or "",
        tuple(sorted(set(ref.values))),
        asker(),
        choice,
    )


def acknowledge(
    snapshot: KnowledgeSnapshot,
    term: TermKnowledge,
    kind: str,
    refs: list[TermRef],
    choice: Reading,
    question: str,
) -> None:
    """Remember an actually matched native choice, never a speculative preflight."""
    current = applied(snapshot)
    if current is None or current.question != question:
        return
    valid = [ref for default, ref in default_filters(snapshot) if default == term]
    accepted = tuple(
        _approval(term, ref, kind, choice)
        for ref in refs
        if ref in valid and scope_kind(snapshot, ref) == kind
    )
    if accepted:
        # Context copies must never share a mutable set of approvals with siblings.
        _applied.set(
            replace(current, approved=tuple(dict.fromkeys((*current.approved, *accepted))))
        )


def approved(
    snapshot: KnowledgeSnapshot,
    term: TermKnowledge,
    ref: TermRef,
    kind: str,
    question: str,
) -> bool:
    """A lookup's wording may change; its approved default reference may not."""
    current = applied(snapshot)
    if current is None or current.question != question:
        return False
    return any(_approval(term, ref, kind, choice) in current.approved for choice in ("ours", "all"))


def _opaque(word: str) -> bool:
    """Scope identifiers carry case; ordinary multi-word role prose does not."""
    return not any(c.isspace() for c in word) and (
        "@" in word
        or (any(c.isalpha() for c in word) and any(c.isdigit() for c in word))
        or any(c in word for c in "/+=")
        or (len(word) >= 16 and word.isascii() and word.isalnum())
    )


def word_said(word: str, question: str, who: str = "") -> bool:
    """Match a whole identity exactly; a model's case rewrite cannot pick its scope."""
    from core.query.service_choice import person_words

    word, question, who = (" ".join(value.split()) for value in (word, question, who))
    if not word:
        return False
    opaque = _opaque(word)
    if not opaque:
        word, question, who = _norm(word), _norm(question), _norm(who)
    if word == who:
        return True
    if opaque and who and _norm(word) == _norm(who):
        return False  # A differently cased opaque identity is a different person/value.
    if who and _norm(word) in _norm(who):
        question = re.sub(re.escape(who), " ", question, flags=re.IGNORECASE)
    pattern = rf"(?<![a-zA-Z0-9_@./+-]){re.escape(word)}(?![a-zA-Z0-9_@=/+-]|\.[a-zA-Z0-9_])"
    original = person_words() if opaque else None
    if original is not None:
        # Only the person's exact token authorizes reuse; repeated variants are
        # ambiguous, including an old token beside a newly cased lookup value.
        written = {match.group() for match in re.finditer(pattern, original, re.IGNORECASE)}
        return written == {word}
    return re.search(pattern, question) is not None


_QUOTED = re.compile(
    r"```[\s\S]*?```|`[^`]*`|\"[^\"]*\"|(?<!\w)'[^'\n]*'|“[^”]*”|\u2018[^\u2019]*\u2019|「[^」]*」|『[^』]*』"
)


def current_scope(
    snapshot: KnowledgeSnapshot, term: TermKnowledge, question: str, *, original: str | None = None
) -> Literal["own", "ambiguous"] | None:
    """Current words can replace an old pick, but ambiguous mentions ask again."""
    from core.query.service_choice import person_words

    def own(words: str) -> bool:
        return bool(words) and (_said(term, words.lower(), words) or own_value_said(term, words))

    if own(question):
        return "own"
    original = person_words() if original is None else original
    if not original or not own(original):
        return None
    refs = [ref for default, ref in default_filters(snapshot) if default == term]
    if not refs:
        return None
    # An explicitly selected child's all/other-customer request wins over a
    # parent's own-customer phrase. Do not infer a common scope for other children.
    if any(_named_other(snapshot, term, ref, question, []) for ref in refs):
        return None
    plain = _QUOTED.sub(" ", original)
    if own(plain) and not any(_named_other(snapshot, term, ref, plain, []) for ref in refs):
        return "own"
    # A quoted label or a request comparing scopes is not sufficient to reuse a
    # previous all-customer pick, nor to assume that every selected child means ours.
    return "ambiguous"


def meanings(word: str, term: TermKnowledge, kind: str, form: Form) -> dict[Reading, str]:
    values = ", ".join(sorted({v for r in term.refers for v in r.values}))
    if form == "criteria":
        return {
            "ours": f"'{word}'은(는) 기본 필터 '{term.term}'({values}) 기준",
            "all": (
                f"'{word}'은(는) 전체 {kind} 기준: 기본 필터 '{term.term}'만 걸지 않고 "
                "다른 기본 조건은 그대로"
            ),
        }
    return {
        "ours": f"'{word}'은(는) 기본 필터 '{term.term}'({values})의 행에서 찾음",
        "all": (
            f"'{word}'은(는) 기본 필터 '{term.term}'를 걸지 않고 볼 수 있는 전체 {kind}의 "
            "행에서 찾음"
        ).replace("  ", " "),
    }


def scope_kind(snapshot: KnowledgeSnapshot, ref: TermRef) -> str | None:
    """The kind of an actual identity column the current default holds, else none."""
    table = next((t for t in snapshot.tables if t.id == ref.table), None)
    column = next((c for c in table.columns if c.name == ref.column), None) if table else None
    if column is None:
        return None
    bound = any(
        b.table == ref.table and ref.column in b.columns
        for concept in snapshot.concepts
        for b in concept.bindings
    )
    if column.role != "identifier" and not bound:
        return None
    kinds = _kinds(snapshot, ref)
    return kinds[0] if kinds else ""


def default_kinds(snapshot: KnowledgeSnapshot) -> list[tuple[TermKnowledge, str]]:
    """One decision per registered default and kind, even when it binds many tables."""
    found: dict[tuple[int, str], tuple[TermKnowledge, str]] = {}
    for term, ref in default_filters(snapshot):
        kind = scope_kind(snapshot, ref)
        if kind is not None:
            found.setdefault((id(term), kind), (term, kind))
    return list(found.values())


def _one_scope(snapshot: KnowledgeSnapshot, term: TermKnowledge, kind: str) -> bool:
    """A legacy meaning has no reference id. Never bridge an ambiguous default.

    The registered term supplies the table/column/value bindings, not a label alone.
    Every binding must still exist and describe one kind and configured issuer scope.
    """
    if any(
        other.default_filter and other.term == term.term and other != term
        for other in snapshot.terms
    ):
        return False
    refs = [ref for default, ref in default_filters(snapshot) if default == term]
    if not refs or len(refs) != len(term.refers):
        return False
    if any(scope_kind(snapshot, ref) != kind for ref in refs):
        return False
    if not kind and len(refs) > 1:
        return False
    bindings = [
        [
            (concept.name, binding)
            for concept in snapshot.concepts
            for binding in concept.bindings
            if binding.table == ref.table and binding.columns == [ref.column]
        ]
        for ref in refs
    ]
    if len(refs) > 1 and any(not binding.aligned for row in bindings for _, binding in row):
        return False
    domains = {
        frozenset((name, binding.identity_scope) for name, binding in row if binding.aligned)
        for row in bindings
    }
    return len(domains) == 1 and (len(refs) == 1 or all(len(domain) <= 1 for domain in domains))


def _parts(snapshot: KnowledgeSnapshot, taught: TermKnowledge) -> tuple[str, ...]:
    """Recognize a complete host join, never extract a choice from arbitrary prose. An option taken
    in words is kept whole as it was offered (told_parts.Reply): it is that option, taken alone."""
    if took := newest_reply(taught.meaning).took:
        return (took[0][1],) if len(took) == 1 else ()
    # One clicked after a reply in words, which ends in a closing mark: the newer alone.
    text = taught.meaning.rpartition(f"{_CLOSE}{_JOINED}")[2].strip()
    if _JOINED not in text:
        return (text,)
    current = applied(snapshot)
    basis = (
        current.original if current is not None and taught in current.original.terms else snapshot
    )
    tokens = {
        meaning
        for term, kind in default_kinds(basis)
        for form in ("criteria", "rows")
        for meaning in meanings(taught.term, term, kind, form).values()
    }
    if text in tokens:
        return (text,)
    ordered = sorted(tokens, key=len, reverse=True)

    @cache
    def parse(at: int, count: int) -> tuple[tuple[str, ...], ...]:
        if count >= _MOST_REPLIES:
            return ()
        found: list[tuple[str, ...]] = []
        for token in ordered:
            if not text.startswith(token, at):
                continue
            end = at + len(token)
            if end == len(text):
                found.append((token,))
            elif text.startswith(_JOINED, end):
                found.extend((token, *rest) for rest in parse(end + len(_JOINED), count + 1))
            if len(found) > 1:
                return tuple(found[:2])
        return tuple(found)

    found = parse(0, 0)
    return found[0] if len(found) == 1 else ()


def decision(
    snapshot: KnowledgeSnapshot,
    taught: TermKnowledge,
    term: TermKnowledge,
    kind: str,
    native: Form,
    *,
    question: str = "",
) -> Decision | None:
    """Read one exact current default decision; the latest complete host clause wins.

    A native single-clause reply keeps its historical meaning. A different host form,
    or a compound reply, also requires unambiguous current references. Current words
    explicitly naming the default itself take precedence over a saved conversation pick.
    """
    if not taught.source.startswith("conversation:"):
        return None
    current = applied(snapshot)
    words = question or (
        current.question if current is not None and taught in current.original.terms else ""
    )
    if current_scope(snapshot, term, words) is not None:
        return None  # The current explicit scope takes precedence over a past choice.
    forms: tuple[Form, Form] = (native, "rows" if native == "criteria" else "criteria")
    parts = _parts(snapshot, taught)
    if len(parts) > 1 and not _one_scope(snapshot, term, kind):
        return None
    for said in reversed(parts):
        for form in forms:
            for chosen, expected in meanings(taught.term, term, kind, form).items():
                if said == expected:
                    if form == native or _one_scope(snapshot, term, kind):
                        return Decision(chosen, form, taught.term)
                    return None
    return None


def reading(
    snapshot: KnowledgeSnapshot,
    taught: TermKnowledge,
    term: TermKnowledge,
    kind: str,
    native: Form,
) -> Reading | None:
    found = decision(snapshot, taught, term, kind, native)
    return found.choice if found is not None else None
