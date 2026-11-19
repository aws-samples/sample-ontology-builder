"""The prompts the models are sent, read from their files as one set (core.prompts): what a
set is, which one a process runs, and that every prompt the code names is in it."""

import re
from pathlib import Path

import pytest

from core import prompts
from core.prompts import PromptSetError

PACKAGES = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(prompts.PINNED, raising=False)
    prompts._stored.cache_clear()
    yield
    prompts.use(None)
    prompts._stored.cache_clear()


def test_a_file_is_its_text_and_one_final_newline(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.md").write_text("line one\nline two\n\n", encoding="utf-8")
    assert prompts.read_folder(tmp_path) == {"a/b": "line one\nline two\n"}
    (tmp_path / "c.md").write_text("no newline", encoding="utf-8")
    with pytest.raises(PromptSetError, match="newline"):
        prompts.read_folder(tmp_path)


def test_a_set_is_named_by_its_content_whatever_its_order():
    one = prompts.set_id({"a": "x", "b": "y"})
    assert one == prompts.set_id({"b": "y", "a": "x"})
    assert one != prompts.set_id({"a": "x", "b": "y "})
    assert prompts.bundled_id() == prompts.set_id(prompts.bundled())


def test_stored_bytes_must_be_the_set_their_id_names():
    body = prompts.encoded({"a": "x"})
    assert prompts.decoded(prompts.set_id({"a": "x"}), body) == {"a": "x"}
    with pytest.raises(PromptSetError, match="does not match"):
        prompts.decoded(prompts.set_id({"a": "y"}), body)


def test_a_part_left_out_must_be_in_the_prompt(monkeypatch):
    texts = {"whole": "A\nB\nC\n", "part": "B\n", "other": "Z\n"}
    candidate = prompts.set_id(texts)
    monkeypatch.setattr(prompts, "reader", lambda _: prompts.encoded(texts))
    prompts.use(candidate)
    assert prompts.without("whole", "part") == "A\nC\n"
    with pytest.raises(PromptSetError, match="does not hold"):
        prompts.without("whole", "other")


def test_an_included_prompt_stands_in_its_place(monkeypatch):
    texts = {"rule": "shared rule", "a": "before {{> rule}} after", "loop": "{{> loop}}"}
    monkeypatch.setattr(prompts, "reader", lambda _: prompts.encoded(texts))
    prompts.use(prompts.set_id(texts))
    assert prompts.text("a") == "before shared rule after"
    with pytest.raises(PromptSetError, match="levels"):
        prompts.text("loop")
    with pytest.raises(PromptSetError, match="not in set"):
        prompts.text("missing")


def test_another_set_runs_only_once_read_and_the_pinned_one_after(monkeypatch):
    texts = {"query/review/system": "candidate"}
    candidate = prompts.set_id(texts)
    monkeypatch.setattr(prompts, "reader", lambda _: prompts.encoded(texts))
    prompts.use(candidate)
    assert prompts.active_id() == candidate
    assert prompts.text("query/review/system") == "candidate"
    prompts.use(None)
    assert prompts.active_id() == prompts.bundled_id()
    assert prompts.text("query/review/system") == prompts.bundled()["query/review/system"]


def test_a_set_that_is_not_there_fails_when_chosen(monkeypatch):
    def missing(_):
        raise OSError("NoSuchKey")

    monkeypatch.setattr(prompts, "reader", missing)
    with pytest.raises(PromptSetError, match="could not be read"):
        prompts.use("0" * 64)
    assert prompts.active_id() == prompts.bundled_id()


def test_the_bucket_unread_falls_back_only_for_the_set_the_package_holds(monkeypatch):
    def unread(_):
        raise OSError("throttled")

    monkeypatch.setattr(prompts, "reader", unread)
    monkeypatch.setenv(prompts.PINNED, prompts.bundled_id())
    assert prompts.text("query/review/system") == prompts.bundled()["query/review/system"]
    monkeypatch.setenv(prompts.PINNED, "1" * 64)
    with pytest.raises(PromptSetError, match="could not be read"):
        prompts.text("query/review/system")


def test_a_pinned_set_is_read_from_the_bucket_not_the_package(monkeypatch):
    texts = {**prompts.bundled(), "query/review/system": "stored"}
    stored = prompts.set_id(texts)
    read = []
    monkeypatch.setattr(prompts, "reader", lambda i: read.append(i) or prompts.encoded(texts))
    monkeypatch.setenv(prompts.PINNED, stored)
    assert prompts.text("query/review/system") == "stored"
    assert read == [stored]


AREAS = "query|question|documents|knowledge|analysis|evaluation|mcp"
LISTED = re.compile(rf'"((?:{AREAS})/[a-z0-9/_-]+)"')


def test_every_prompt_the_code_names_is_in_the_set():
    named = set()
    for path in PACKAGES.rglob("*.py"):
        if {"tests", "cdk.out", "mutants", ".venv", "node_modules"} & set(path.parts):
            continue
        source = path.read_text(encoding="utf-8")
        if "core.prompts" not in source and "from core import prompts" not in source:
            continue
        named |= set(LISTED.findall(source))
    bundled = prompts.bundled()
    assert named, "no prompt named"
    assert named <= set(bundled), sorted(named - set(bundled))
    included = {m for t in bundled.values() for m in prompts.INCLUDE.findall(t)}
    assert included <= set(bundled), sorted(included - set(bundled))
    # Every file is a prompt some code sends or some prompt includes.
    assert set(bundled) <= named | included, sorted(set(bundled) - named - included)


def test_every_bundled_prompt_expands():
    for name in prompts.bundled():
        assert prompts.text(name)


def test_an_applied_set_is_run_over_its_deployment_only_and_read_again_after_a_while(
    monkeypatch,
):
    from core import prompts

    texts = {**prompts.bundled(), "test/applied": "applied"}
    body, applied = prompts.encoded(texts), prompts.set_id(texts)
    monkeypatch.setattr(prompts, "reader", lambda i: body)
    monkeypatch.delenv(prompts.PINNED, raising=False)
    prompts._stored.cache_clear()
    seen = []

    def read():
        seen.append(1)
        return prompts.Activation(set_id=applied, base=prompts.pinned_id())

    monkeypatch.setattr(prompts, "activation", read)
    prompts.forget_activation()
    try:
        assert prompts.live_id() == applied and prompts.text("test/applied") == "applied"
        prompts.live_id()
        assert len(seen) == 1  # kept FRESH_SECONDS, not read on every prompt
        # Made over another deployment's pin: this one runs its own.
        monkeypatch.setattr(
            prompts, "activation", lambda: prompts.Activation(set_id=applied, base="0" * 64)
        )
        prompts.forget_activation()
        assert prompts.live_id() == prompts.pinned_id()
    finally:
        prompts.forget_activation()
        prompts._stored.cache_clear()


def test_an_activation_or_applied_set_that_cannot_be_read_leaves_the_pin(monkeypatch):
    from core import prompts

    monkeypatch.delenv(prompts.PINNED, raising=False)

    def broken():
        raise RuntimeError("table unreachable")

    monkeypatch.setattr(prompts, "activation", broken)
    prompts.forget_activation()
    assert prompts.live_id() == prompts.pinned_id()

    def missing(set_id):
        raise KeyError(set_id)

    monkeypatch.setattr(prompts, "reader", missing)
    monkeypatch.setattr(
        prompts, "activation", lambda: prompts.Activation(set_id="1" * 64, base=prompts.pinned_id())
    )
    prompts._stored.cache_clear()
    prompts.forget_activation()
    try:
        assert prompts.live_id() == prompts.pinned_id()
    finally:
        prompts.forget_activation()
        prompts._stored.cache_clear()
