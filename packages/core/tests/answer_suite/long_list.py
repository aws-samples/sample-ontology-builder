"""A list asked as "which ones", longer than the rows an answer shows.

2026-10-28 (a device-inventory eval): devices not seen since a day were listed, cut at
the 1,000 rows shown, and the answer said "1,000건입니다" of 14,181. Here a synthetic
device table holds more rows than are shown; the answer shows ROWS_SHOWN of them and
says how many there are, counted over the same rows (never the number shown), or, the
count not run, that there are more than shown.
"""

from datetime import date, datetime, timedelta

from core.query.spec import Condition, Dimension, RecordSource

from .builders import column, knowledge, read, table
from .model import Case, World

DEVICES = table(
    "demo.devices",
    [
        column("device_id", "string", "identifier"),
        column("last_seen", "timestamp", "time"),
    ],
    role="dimension",
    key_columns=["device_id"],
    key_verified=True,
)
KNOWN = knowledge([DEVICES])
READING = read(
    "unseen_since",
    records_from=RecordSource(table=DEVICES.id),
    dimensions=[
        Dimension(table=DEVICES.id, column="device_id", label="단말 ID"),
        Dimension(table=DEVICES.id, column="last_seen", label="최종 접속 일시"),
    ],
    filters=[Condition(table=DEVICES.id, column="last_seen", op="<", value="2026-09-01 00:00:00")],
)
GOLD = """SELECT count(*) FROM demo.devices WHERE last_seen < TIMESTAMP '2026-09-01 00:00:00'"""


def world(name: str, unseen: int, seen: int) -> World:
    old, new = datetime(2026, 8, 1), datetime(2026, 9, 15)
    rows = [(f"d{i:05d}", old - timedelta(minutes=i)) for i in range(unseen)] + [
        (f"d{unseen + i:05d}", new + timedelta(minutes=i)) for i in range(seen)
    ]
    return World(name, {DEVICES.id: rows}, ((unseen,),), "more unseen devices than shown")


WORLDS = (world("unseen_1437", 1437, 300), world("unseen_2604", 2604, 11))
CASE = Case(
    "long_list_count",
    "9월에 한 번도 접속하지 않은 단말을 찾아줘",
    "row_count",
    "2026-10-28 eval: 1,000 rows shown said as the count of 14,181",
    KNOWN,
    (READING,),
    WORLDS,
    GOLD,
    (),
    ("number",),
    today=date(2026, 10, 28),
)
