"""A later path begun beside the one that answered is billed on the answer: its scan and
its tokens are counted before QuestionRunner.ask keeps them (363ff596b review 5: the
answer said 300 bytes of the 1,000 its paths scanned)."""

import sys
import threading
import time
from pathlib import Path

from application.questions.question_runner import QuestionRunner
from application.questions.scoped_sql import Billed
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query import PATH_DAY, SHAPE, SNAPSHOT, FakeModel, result_rows


def test_a_path_that_ends_after_the_answer_is_read_is_billed_on_it():
    billed = Billed()
    ontop_done = threading.Event()

    def ontop(*_):
        billed.add(300)
        ontop_done.set()
        return PathAnswer(
            status="answered",
            sql="SELECT 1",
            columns=["n"],
            column_types=["bigint"],
            rows=[["1"]],
            tokens={"input": 30, "output": 3},
        )

    def direct(*_):
        ontop_done.wait(timeout=5)
        time.sleep(0.05)  # still scanning when Ontop's answer is read
        billed.add(700)
        return PathAnswer(
            status="answered",
            sql="SELECT 2",
            columns=["n"],
            rows=[["2"]],
            tokens={"input": 70, "output": 7},
        )

    model = FakeModel(SHAPE)
    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=None,
        model_id="m",
        model_client=lambda: model,
        query_factory=lambda *_: None,
        review=False,
    )
    runner._kept_newest = lambda *_: {}
    runner._measured_beside = lambda *_: None
    runner.sql_runner = lambda *_: lambda *_: result_rows()

    got = runner.ask(
        "p",
        "질문",
        SNAPSHOT,
        today=PATH_DAY,
        later=[AnswerPath("ontop", ontop), AnswerPath("direct", direct)],
        billed=billed,
    )

    assert got.engine == "ontop"
    assert got.billed_bytes == billed.bytes == 1000
    assert got.tokens["input"] >= 100 and got.tokens["output"] >= 10
