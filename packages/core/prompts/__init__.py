"""The text the models are sent: a set of prompts, one file each beside this module.

The repository's files are the prompts' source. A deploy stores them as one set, named by
the SHA-256 of its content, in the artifact bucket (`prompts/sets/<id>.json`), and pins
that id in each function's environment (KNORIA_PROMPT_SET): a function reads that set,
or one a person applied over it (below), and nothing else. Its own copy of the files
(`bundled`) is the same set when the ids are equal; it is used only then, if the bucket
cannot be read, and where nothing is pinned (tests, a local process).

A person may apply another stored set on the prompt screen, without a deploy
(`Activation`, read every FRESH_SECONDS): questions then run it, until the next deploy
pins a new set and brings the repository's prompts back (`live_id`).

An evaluation may run another set (`use`): a candidate stored the same way, by id, so a
prompt is measured before it is deployed. Every run records the set it ran (`active_id`).

A prompt's name is its file's path under this folder without `.md` ("query/review/system").
A file holds its text and one final newline, which is not part of the text. A file may
hold another prompt by name (INCLUDE).
"""

import hashlib
import json
import logging
import math
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FOLDER = Path(__file__).parent
PINNED = "KNORIA_PROMPT_SET"
PREFIX = "prompts/sets/"


class PromptSetError(RuntimeError):
    """A set that cannot be read or does not hold what its id says."""


def key(set_id: str) -> str:
    return f"{PREFIX}{set_id}.json"


def encoded(texts: Mapping[str, str]) -> bytes:
    """A set's stored form, the bytes its id is the hash of."""
    return json.dumps(
        dict(texts), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()


def set_id(texts: Mapping[str, str]) -> str:
    return hashlib.sha256(encoded(texts)).hexdigest()


def read_folder(folder: Path) -> dict[str, str]:
    """The prompts of a folder laid out as this one: every `.md` under it, by name."""
    texts = {}
    for path in sorted(folder.rglob("*.md")):
        body = path.read_text(encoding="utf-8")
        if not body.endswith("\n"):
            raise PromptSetError(f"{path} does not end with a newline")
        texts[path.relative_to(folder).with_suffix("").as_posix()] = body[:-1]
    return texts


@cache
def bundled() -> Mapping[str, str]:
    return read_folder(FOLDER)


@cache
def bundled_id() -> str:
    return set_id(bundled())


def decoded(set_id_: str, body: bytes) -> dict[str, str]:
    """A stored set's texts, after checking its bytes are the set its id names."""
    if hashlib.sha256(body).hexdigest() != set_id_:
        raise PromptSetError(f"prompt set {set_id_} does not match its content")
    texts = json.loads(body)
    if not isinstance(texts, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in texts.items()
    ):
        raise PromptSetError(f"prompt set {set_id_} is not a set of named texts")
    return texts


def _no_reader(set_id_: str) -> bytes:
    raise LookupError(f"no reader of stored prompt sets is installed to read {set_id_}")


# What reads a stored set's bytes by id (`prompts/sets/<id>.json`, `key`): the core layer
# reads no bucket itself, so a runtime installs one (adapters); a test sets another.
reader: Callable[[str], bytes] = _no_reader


def install_reader(read: Callable[[str], bytes]) -> None:
    """The runtime's reader of stored sets, unless one is installed already (a test's)."""
    global reader
    if reader is _no_reader:
        reader = read


@cache
def _stored(set_id_: str) -> Mapping[str, str]:
    try:
        return decoded(set_id_, reader(set_id_))
    except PromptSetError:
        raise
    except Exception as error:
        if set_id_ == bundled_id():
            # The same bytes are in the package: the bucket's outage is no reason to fail.
            log.warning("prompts.bucket_unread set=%s error=%s", set_id_, type(error).__name__)
            return bundled()
        raise PromptSetError(f"prompt set {set_id_} could not be read") from error


def pinned_id() -> str:
    """The set the deployment was pinned to: the repository's files of its commit."""
    return os.environ.get(PINNED, "") or bundled_id()


@dataclass(frozen=True)
class Activation:
    """The set a person applied on the prompt screen (`set_id`), over the deployment
    pinned to `base`. A deploy pins another set, and the activation made over the
    one before it no longer applies: a deploy brings the repository's prompts back."""

    set_id: str
    base: str


def _no_activation() -> Activation | None:
    return None


# What reads the current activation (adapters/persistence/prompt_sets); a test sets another.
activation: Callable[[], Activation | None] = _no_activation
# How long a process keeps the activation it read: an applied set reaches every
# function within this long, with one read a function per period.
FRESH_SECONDS = 30.0
_read_at = -math.inf
_applied: Activation | None = None


def install_activation(read: Callable[[], Activation | None]) -> None:
    """The runtime's reader of the activation, unless one is installed already."""
    global activation
    if activation is _no_activation:
        activation = read


def forget_activation() -> None:
    """Read the activation again on the next use (after one is written here)."""
    global _read_at
    _read_at = -math.inf


def live_id() -> str:
    """The set questions run now: the one applied over this deployment, else its pin."""
    global _read_at, _applied
    now = time.monotonic()
    if now - _read_at >= FRESH_SECONDS:
        try:
            _applied = activation()
        except Exception as error:  # the pin answers until the activation can be read
            log.warning("prompts.activation_unread error=%s", type(error).__name__)
            _applied = None
        _read_at = now
    pinned = pinned_id()
    if _applied is not None and _applied.base == pinned and _applied.set_id != pinned:
        try:
            available(_applied.set_id)
        except PromptSetError:
            log.warning("prompts.applied_unread set=%s", _applied.set_id)
            return pinned
        return _applied.set_id
    return pinned


_chosen: str | None = None


def use(set_id_: str | None) -> None:
    """Run another stored set from now on in this process (an evaluation's set), or the
    live one again (None). Read at once, so a set that is not there fails here."""
    global _chosen
    if set_id_ is not None:
        available(set_id_)
    _chosen = set_id_


def available(set_id_: str) -> None:
    """Fails unless the set `set_id_` can be read and holds what its id says."""
    _texts(set_id_)


def stored_texts(set_id_: str) -> Mapping[str, str]:
    """The prompts of the set `set_id_` as written (their includes not expanded)."""
    return _texts(set_id_)


def active_id() -> str:
    return _chosen or live_id()


def _texts(set_id_: str) -> Mapping[str, str]:
    if set_id_ == bundled_id() and not os.environ.get(PINNED):
        return bundled()
    return _stored(set_id_)


# A passage another prompt holds as its own: `{{> query/semantics/sticky}}` stands for
# that prompt's text, so a rule several prompts share is written once.
INCLUDE = re.compile(r"\{\{> ([a-z0-9/_-]+)\}\}")
_DEEPEST = 4


def text(name: str) -> str:
    """The prompt `name` of the set this process runs, its included passages in place."""
    return _expanded(_texts(active_id()), name, 0)


def _expanded(texts: Mapping[str, str], name: str, depth: int) -> str:
    if name not in texts:
        raise PromptSetError(f"prompt {name!r} is not in set {active_id()}")
    if depth > _DEEPEST:
        raise PromptSetError(f"prompt {name!r} includes past {_DEEPEST} levels")
    return INCLUDE.sub(lambda m: _expanded(texts, m.group(1), depth + 1), texts[name])


def without(name: str, *parts: str) -> str:
    """Prompt `name` with each named part (a passage it holds) taken out once: the
    variant of a prompt for a catalog that has no use for those passages."""
    body = text(name)
    for part in parts:
        passage = text(part)
        if passage not in body:
            raise PromptSetError(f"prompt {name!r} does not hold {part!r}")
        body = body.replace(passage, "", 1)
    return body


def describe() -> dict[str, Any]:
    """What a run records of its prompts."""
    return {"prompt_set": active_id(), "bundled": active_id() == bundled_id()}


# The prompts a person may change on the prompt screen: an agent's own instructions,
# its manner and conduct, which no code parses or fills (user, 2026-11-19). The rest
# hold the engine's logic (a writer's rules, an output's shape, a template's
# placeholders): those change through the repository, or a stored set an operator
# applies (scripts/ops/prompts.py), and are measured first.
SCREEN = frozenset({"question/agent/system", "knowledge/steward/system", "mcp/server/instructions"})


# A placeholder a template is filled in by (str.format: "{language}"), not a literal brace.
PLACEHOLDER = re.compile(r"(?<!\{)\{([a-z_]+)\}(?!\})")


def checked_edit(base: Mapping[str, str], name: str, body: str) -> str | None:
    """Why a prompt's new text cannot replace `base`'s, or None: a name the set does not
    hold, an empty text, or other placeholders or included passages than it had, which
    the code that fills or expands them would not find."""
    if name not in base:
        return "unknown"
    if name not in SCREEN:
        return "locked"
    if not body.strip():
        return "empty"
    if set(PLACEHOLDER.findall(body)) != set(PLACEHOLDER.findall(base[name])):
        return "placeholders"
    if set(INCLUDE.findall(body)) != set(INCLUDE.findall(base[name])):
        return "includes"
    return None
