"""A rule about what a catalog may show is sent only when it shows it (d5, 2026-10-04):
the lifecycle rule (STICKY) where a column shows `dynamics`, the code sets' rule where the
catalog lists a set. On v30, which has no dynamics measured, 7 lifecycle questions were
asked a reading of a column that has none (reading_unneeded), and live would retry them
until a project is measured, and forever on one never measured. A project that shows
neither is sent each path's prompt as it was before both, byte for byte."""

import hashlib

import pytest
from test_plan_code_set import KNOWN as CODED
from test_plan_entered import KNOWN as DYNAMIC
from test_query_semantics import column, snapshot, table

from core.knowledge.semantics import STICKY, shows_dynamics
from core.query import direct, intent, sparql

PLAIN = snapshot(
    [
        table(
            "dw.users",
            [column("user_id", "string", "identifier"), column("status", "string", "code")],
        )
    ]
)
# Each path's prompt on main before the lifecycle and the code sets' rules (aaf21c14);
# direct's with step 5's rule of who each row is (a column with `who`), measured with it;
# sparql's and direct's with the stated periods' rule (2026-10-04, prompt-ab N=3); intent's
# writing the period asked, quoted, a range without its year named (2026-10-05, N=3); direct's
# with the rule that a period past the newest day is answered for the days held (2026-10-05);
# intent's with a population picked first (rows_in.period, rows_in.having, from_day; prompt-ab
# N=5 on the customer questions it is for and ten answered right, N=3 and N=8 on the fixture);
# intent's with the top percents of subjects (over.top_share; prompt-ab N=5 on the customer
# question it is for, N=3 on it and nine others with their gold, N=5 on the fixture).
BEFORE = {
    intent: "a21ad46ee548f85c3367b3c91c80eae496804dbdba3a5972ffe8eb1e8b613f13",
    sparql: "c6def535f2665209d17e94cab9da2d02b027acf7451446a6a632d83a105f7be3",
    direct: "712b6d4e840dfc0b8b1d288f63d3c9f9d0cfae8b6d638f97b32bfbe1e5379926",
}
PATHS = [intent, sparql, direct]


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.__name__.rsplit(".", 1)[-1])
def test_knowledge_showing_neither_is_sent_the_prompt_as_it_was(path):
    assert not shows_dynamics(PLAIN)
    sent = path.system_for(PLAIN)
    assert sent == path.SYSTEM
    assert hashlib.sha256(sent.encode()).hexdigest() == BEFORE[path]
    assert STICKY not in sent


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.__name__.rsplit(".", 1)[-1])
def test_a_column_showing_dynamics_brings_the_lifecycle_rule_and_the_path_s_own_lines(path):
    assert shows_dynamics(DYNAMIC)
    sent = path.system_for(DYNAMIC)
    assert STICKY in sent
    if path is not intent:
        assert path.LIFECYCLE in sent  # how this path writes entries, after the rule
    assert sent != path.SYSTEM


@pytest.mark.parametrize("path", [intent, direct], ids=["intent", "direct"])
def test_a_catalog_listing_a_code_set_brings_its_rule_alone(path):
    sent = path.system_for(CODED)
    assert path.CODE_SETS in sent
    assert (STICKY in sent) == shows_dynamics(CODED)


def test_every_rule_shown_is_every_rule_written():
    for path in PATHS:
        everything = path.SYSTEM_ALL
        assert STICKY in everything
        assert len(everything) > len(path.SYSTEM)
