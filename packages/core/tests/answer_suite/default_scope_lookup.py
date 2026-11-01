"""An entity looked up by its identifier, under a person's default filter.

2026-10-28 (a device-security eval): a serial hash the person typed belonged to one other
customer; the answer held to the asker's customer (the project's default filter) came
back empty and said only that no path answered within the default. Here a synthetic
device table holds one serial of another customer and one of the asker's: the first is
asked back with what each reading finds (0 and 1), never answered empty nor with the
other customer's row unasked; picked "all", it is answered without that default only,
the row rule still applied; the second is answered as found.
"""

from datetime import UTC, date, datetime

from core.knowledge.model import TermKnowledge, TermRef
from core.query.spec import Condition, Dimension, RecordSource

from .builders import column, knowledge, read, table
from .model import World

DEVICES = table(
    "demo.devices",
    [
        column("serial", "string", "identifier", label="시리얼"),
        column("customer_id", "string", "identifier", label="고객사"),
        column("model", "string", "dimension", label="모델"),
        column("test_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["serial"],
    key_verified=True,
)
OURS = TermKnowledge(
    term="우리 회사",
    meaning="이 프로젝트를 쓰는 고객사",
    refers=[TermRef(table=DEVICES.id, column="customer_id", values=["cust-a"])],
    default_filter=True,
    source="answer-suite",
    added_by="answer-suite",
    added_at=datetime(2026, 10, 1, tzinfo=UTC),
)
KNOWN = knowledge([DEVICES]).model_copy(update={"terms": [OURS]})
TODAY = date(2026, 10, 28)


def question(serial: str) -> str:
    return f"{serial} 단말의 모델을 알려줘"


def reading(serial: str):
    return read(
        "serial_lookup",
        records_from=RecordSource(table=DEVICES.id),
        dimensions=[
            Dimension(table=DEVICES.id, column="serial", label="시리얼"),
            Dimension(table=DEVICES.id, column="model", label="모델"),
        ],
        filters=[Condition(table=DEVICES.id, column="serial", op="=", value=serial)],
    )


# Hand-written gold: the row as the person may read it, with and without the default.
GOLD_OURS = (
    "SELECT serial, model FROM demo.devices "
    "WHERE serial = '{serial}' AND customer_id = 'cust-a' AND test_yn <> 'Y'"
)
GOLD_ALL = "SELECT serial, model FROM demo.devices WHERE serial = '{serial}' AND test_yn <> 'Y'"
ROWS = [
    ("SN-ELSEWHERE-01", "cust-b", "M-100", "N"),
    ("SN-OURS-000002", "cust-a", "M-200", "N"),
    ("SN-ELSEWHERE-03", "cust-b", "M-300", "Y"),  # a test device the row rule leaves out
]
WORLD = World("one_device_each", {DEVICES.id: ROWS}, (), "serials of two customers")
