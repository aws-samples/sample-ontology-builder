"""A record table named for figures computed on it says nothing more than they do: the spec is
read without it, not sent back to be written again. One their figures do not read is."""

import json
import sys
from copy import deepcopy
from datetime import date
from pathlib import Path as File

import pytest

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, MetricKnowledge
from core.query.answer import answer
from core.query.execution_trace import Trace, tracing
from core.query.intent import IntentError, to_spec
from core.query.record_source import FORBIDDEN, REQUIRED

sys.path.insert(0, str(File(__file__).parent))
from test_record_source_contract import knowledge

TODAY = date(2026, 12, 23)


def ledger_and_uploads() -> KnowledgeSnapshot:
    snapshot = knowledge()
    ledger, uploads = snapshot.tables
    # Every record sampled holds both: none has a sum to count as left out.
    more = [
        ColumnKnowledge(name=n, type="bigint", role="measure", empty_share=0.0)
        for n in ("price", "fee")
    ]
    size = ColumnKnowledge(name="bytes", type="bigint", role="measure")
    return snapshot.model_copy(
        update={
            "tables": [
                ledger.model_copy(update={"columns": [*ledger.columns, *more]}),
                uploads.model_copy(update={"columns": [*uploads.columns, size]}),
            ],
            "metrics": [
                MetricKnowledge(
                    id="dw.ledger.price_total",
                    name="price_total",
                    label="Total",
                    table="dw.ledger",
                    aggregation="sum",
                    target_column="price",
                    time_column=None,
                )
            ],
        }
    )


KNOWLEDGE = ledger_and_uploads()


def cell(name, of="dw.ledger"):
    return {"column": {"table": of, "column": name}}


# Each record's price with its fee: one row a record, a figure computed on it.
FULL = {"left": cell("price"), "op": "+", "right": cell("fee")}
WRITTEN = {
    "answerable": True,
    "records_from": {"table": "dw.ledger"},
    "dimensions": [{"table": "dw.ledger", "column": "id", "label": "ID"}],
    "measures": [
        {"table": "dw.ledger", "aggregation": "max", "expression": FULL, "label": "With fee"}
    ],
}


class Writer:
    """Writes the same tool input each time it is asked."""

    def __init__(self, written):
        self.written, self.asked = written, []

    def converse(self, **request):
        self.asked.append(request)
        block = {"toolUse": {"name": "record_query", "input": deepcopy(self.written)}}
        return {"output": {"message": {"content": [block]}}, "usage": {}}


def read(written):
    spec, _ = to_spec("Each record's price with its fee", KNOWLEDGE, Writer(written), "m", TODAY)
    return spec


def with_measures(*measures, **changed):
    return {**WRITTEN, "measures": list(measures), **changed}


COUNTED = {"table": "dw.ledger", "aggregation": "count", "label": "Records"}
OF_METRIC = {"metric": "dw.ledger.price_total", "label": "Total"}
# Made from the figures before it: it names no table of its own.
SHARE = {"derive": {"op": "share", "of": 0}, "label": "Share"}


@pytest.mark.parametrize(
    "written",
    [
        WRITTEN,
        with_measures(COUNTED, dimensions=[]),
        with_measures(OF_METRIC),
        with_measures(WRITTEN["measures"][0], COUNTED, OF_METRIC),
        with_measures(COUNTED, SHARE),
    ],
)
def test_a_record_table_its_figures_are_computed_on_is_read_past(written):
    spec = read(written)
    without = {k: v for k, v in written.items() if k != "records_from"}
    # The rest is what the model wrote, to the letter: what it reads without the field.
    assert spec.records_from is None and spec == read(without)


UPLOADED = {"table": "dw.uploads", "aggregation": "sum", "column": "bytes", "label": "Bytes"}
# A metric of the ledger, written with the other table beside it: computed on the ledger.
MISNAMED = {**OF_METRIC, "table": "dw.uploads"}


def test_a_metric_is_on_its_own_table_whatever_it_is_written_with():
    assert read(with_measures(MISNAMED)).records_from is None


@pytest.mark.parametrize(
    "written",
    [
        # Whether records with no upload are listed is the model's to say.
        with_measures(UPLOADED),
        with_measures(COUNTED, UPLOADED),
        # The uploads named for a figure of the ledger: records with none would be lost.
        with_measures(MISNAMED, records_from={"table": "dw.uploads"}),
    ],
)
def test_one_a_figure_is_not_computed_on_is_sent_back(written):
    with pytest.raises(IntentError) as refused:
        read(written)
    assert (refused.value.code, str(refused.value)) == (REQUIRED, FORBIDDEN)


@pytest.mark.parametrize(
    "written",
    [
        with_measures({**COUNTED, "table": {"table": "dw.ledger"}}),
        with_measures({**COUNTED, "table": ["dw.ledger"]}),
        with_measures({**OF_METRIC, "metric": {"id": "dw.ledger.price_total"}}),
        with_measures(COUNTED, records_from={"table": ["dw.ledger"]}),
        with_measures(COUNTED, "Records"),
        with_measures({**OF_METRIC, "metric": "dw.ledger.unknown"}),
    ],
)
def test_one_written_out_of_shape_is_refused_as_any_other_answer(written):
    with pytest.raises(IntentError):
        read(written)


def test_a_list_of_records_keeps_its_table():
    assert read(with_measures()).records_from.table == "dw.ledger"


def test_a_spec_the_model_cannot_answer_keeps_the_records_it_names():
    clarify = {"kind": "term", "term": "recent", "question": "What counts as recent?"}
    spec = read({**WRITTEN, "answerable": False, "clarify": clarify})
    assert spec.records_from is not None and spec.records_from.table == "dw.ledger"


def test_the_question_is_answered_with_one_writing():
    from core.analysis.athena import QueryResult

    writer, ran = Writer(WRITTEN), []

    def run(_, sql, *__):
        ran.append(sql)
        return QueryResult(columns=["d0", "m0"], rows=[["1", "12"], ["2", "9"]], scanned_bytes=0)

    with tracing(Trace({})) as trace:
        got = answer(
            "Each record's price with its fee", KNOWLEDGE, client=writer, model_id="m",
            run_sql=run, today=TODAY,
        )  # fmt: skip
    assert got.status == "answered" and len(writer.asked) == 1
    # Both terms of the figure it wrote are computed.
    [sql] = ran
    assert "price" in sql and "fee" in sql
    assert [s["kind"] for s in trace.spans].count("record_source.dropped") == 1
    assert "records_from" not in json.dumps(got.spec.model_dump(exclude_none=True))
