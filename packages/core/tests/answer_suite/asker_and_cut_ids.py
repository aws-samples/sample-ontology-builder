"""Two lookups an agent turn sends as a person asked them (2026-10-28, synthetic):

- `persona_count`: "I am <user>. …" counts devices. The person's default filter holds
  the count to their own customer; who they said they are is asked back ("우리 회사" or
  every customer), each reading with its figure, never widened silently (ruling No 16:
  a self-declared identity grants nothing). The agent's calculation leaves the words out
  (no asked_as on the spec); the conversation keeps them (query/asker.py).
- `cut_serial`: a serial hash the person cut with "…" read as the values it begins: one
  value matched is said with the value, several are asked back.

Gold rows are written by hand and checked against independent SQL; the product SQL runs
on DuckDB, the model is scripted.
"""

from datetime import UTC, date, datetime

from core.knowledge.model import JoinKnowledge, TermKnowledge, TermRef
from core.query.spec import Condition, Dimension, Measure, RecordSource

from .builders import column, knowledge, read, table
from .model import Case, World

DEVICES = table(
    "demo.devices",
    [
        column("device_id", "string", "identifier"),
        column("customer_id", "string", "identifier", label="고객사", values=["c-001", "c-002"]),
        column("state", "string", "code", label="상태"),
    ],
    role="dimension",
    key_columns=["device_id"],
    key_verified=True,
)
SERIALS = table(
    "demo.device_serials",
    [
        column("device_id", "string", "identifier"),
        column("serial_hash", "string", "identifier", label="시리얼 해시"),
    ],
    key_columns=["serial_hash"],
    key_verified=True,
)
OURS = TermKnowledge(
    term="우리 회사",
    meaning="이 프로젝트를 쓰는 고객사",
    refers=[TermRef(table=DEVICES.id, column="customer_id", values=["c-001"])],
    default_filter=True,
    source="synthetic",
    added_by="suite",
    added_at=datetime(2026, 10, 1, tzinfo=UTC),
)
KNOWN = knowledge(
    [DEVICES, SERIALS],
    joins=[
        JoinKnowledge(
            id="serials->devices",
            child_table=SERIALS.id,
            parent_table=DEVICES.id,
            pairs=[("device_id", "device_id")],
            cardinality="N:1",
            inner_safe=True,
            parent_unique=True,
        )
    ],
).model_copy(update={"terms": [OURS]})
ASKER = "user-0042"

DEVICE_ROWS = [
    ("d1", "c-001", "ACTIVE"),
    ("d2", "c-001", "LOST"),
    ("d3", "c-002", "ACTIVE"),
    ("d4", "c-002", "ACTIVE"),
    ("d5", "c-003", "ACTIVE"),
]

# Persona: devices of c-001 by hand d1, d2 -> 2; of every customer d1..d5 -> 5.
PERSONA_GOLD = {
    "ours": "SELECT count(*) FROM demo.devices WHERE customer_id = 'c-001'",
    "all": "SELECT count(*) FROM demo.devices",
}
PERSONA = Case(
    "persona_count",
    f"I am {ASKER}. How many devices are there?",
    "asker_scope",
    "2026-10-28 agent turn: the persona never reached the scope question",
    KNOWN,
    (read("device_count", Measure(table=DEVICES.id, aggregation="count", label="단말 수")),),
    (World("five_devices", {DEVICES.id: DEVICE_ROWS}, ((2,), (5,)), "ours 2 of every 5"),),
    PERSONA_GOLD["ours"],
    (),
    ("number",),
    today=date(2026, 10, 28),
)

# Cut serial: rows read are the hash, the device and its state. By hand, "Qx7pLm…":
# one world holds it on d1 alone; the other on d1 and d2 (two values: asked back).
CUT = "Qx7pLm"
CUT_GOLD = f"""SELECT s.serial_hash, d.device_id, d.state
FROM demo.device_serials s JOIN demo.devices d ON s.device_id = d.device_id
WHERE s.serial_hash LIKE '{CUT}%' AND d.customer_id = 'c-001'"""
CUT_READING = read(
    "serial_prefix",
    # This lookup enumerates matching hash records, then their owning device's state.
    records_from=RecordSource(table=SERIALS.id),
    dimensions=[
        Dimension(table=SERIALS.id, column="serial_hash", label="시리얼 해시"),
        Dimension(table=DEVICES.id, column="device_id", label="단말 ID"),
        Dimension(table=DEVICES.id, column="state", label="상태"),
    ],
    filters=[Condition(table=SERIALS.id, column="serial_hash", op="like", value=f"{CUT}%")],
)
ONE = World(
    "one_value",
    {
        DEVICES.id: DEVICE_ROWS,
        SERIALS.id: [("d1", f"{CUT}A1b2"), ("d2", "Zz00Yy99"), ("d3", "Ww11Vv22")],
    },
    ((f"{CUT}A1b2", "d1", "ACTIVE"),),
    "one hash begins with what was written",
)
TWO = World(
    "two_values",
    {
        DEVICES.id: DEVICE_ROWS,
        SERIALS.id: [("d1", f"{CUT}A1b2"), ("d2", f"{CUT}C3d4"), ("d3", "Ww11Vv22")],
    },
    ((f"{CUT}A1b2", "d1", "ACTIVE"), (f"{CUT}C3d4", "d2", "LOST")),
    "two hashes begin with it: which one is the person's",
)
CUT_SERIAL = Case(
    "cut_serial",
    f"시리얼 해시가 {CUT}…인 단말의 상태는?",
    "identifier_lookup",
    "2026-10-28 agent turn: an ellipsis read as a prefix, nothing said",
    KNOWN,
    (CUT_READING,),
    (ONE, TWO),
    CUT_GOLD,
    (),
    ("text", "text", "text"),
    today=date(2026, 10, 28),
)
