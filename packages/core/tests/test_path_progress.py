"""Only the current work reaches the reader of parallel answer paths."""

from concurrent.futures import Future
from threading import Event, get_ident

import pytest

from core.query import path_progress
from core.query.answer import _Begun
from core.query.path import Path, PathAnswer
from core.stopping import Cancelled


def test_while_the_first_path_runs_no_other_path_can_change_the_step():
    ready, read = Event(), Event()
    seen = []
    reader = get_ident()

    def tell(step):
        seen.append((get_ident(), step))
        if step == "direct_run:1":
            read.set()

    def first(*_):
        path_progress.doing("ontop_write")
        assert ready.wait(3)
        path_progress.doing("ontop_translate")
        return PathAnswer(status="not_answerable")

    def second(*_):
        path_progress.doing("direct_write")
        path_progress.doing("direct_explore", running=1)
        path_progress.doing("direct_run", read=1)
        ready.set()
        assert read.wait(3)
        return PathAnswer(status="answered", rows=[["1"]])

    paths = [Path("ontop", first), Path("direct", second)]
    with _Begun(paths, "count", None, (), None, observer=tell) as begun:
        assert begun.read(0)[0].status == "not_answerable"
        assert seen == [(reader, "ontop_write"), (reader, "ontop_translate")]
        assert begun.read(1)[0].status == "answered"
        assert seen[-1] == (reader, "direct_run:1")
        assert len(seen) == 3


def test_a_path_already_finished_is_never_replayed_as_work_in_progress():
    seen = []
    pending = path_progress.Beside(seen.append)
    pending.record("direct_write")
    pending.record("direct_run")
    finished = Future()
    finished.set_result("answer")
    assert pending.wait(finished) == "answer"
    assert not seen
    failed = Future()
    failed.set_exception(Cancelled())
    with pytest.raises(Cancelled):
        pending.wait(failed)
    assert not seen


def test_a_broken_progress_observer_cannot_change_the_answer_or_follow_another_run():
    seen = []

    def broken(step):
        seen.append(step)
        raise RuntimeError

    def write(*_):
        path_progress.doing("direct_write")
        return PathAnswer(status="answered", rows=[["1"]])

    path = Path("direct", write)
    with _Begun([path], "count", None, (), None, observer=broken) as begun:
        assert begun.read(0)[0].rows == [["1"]]
        begun.add(path)
        assert begun.read(1)[0].rows == [["1"]]
    path_progress.doing("direct_write")
    assert seen == ["direct_write", "direct_write"]
