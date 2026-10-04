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

from knoria_core.knowledge.semantics import STICKY, shows_dynamics
from knoria_core.query import direct, intent, sparql

PLAIN = snapshot(
    [
        table(
            "dw.users",
            [column("user_id", "string", "identifier"), column("status", "string", "code")],
        )
    ]
)
# Each path's prompt on main before the lifecycle and the code sets' rules (aaf21c14);
# direct's with step 5's rule of who each row is (a column with `who`), measured with it.
BEFORE = {
    intent: "0f349751d278c9a5caadb3f94555896fdfd9c7346a5c2be4eb13ce756fc08424",
    sparql: "3c717a88c3d367f7983ed7051d4007e5998d9b1d429361b3a0d97502b33342d9",
    direct: "4a01ee2bd9eb210bdc74a35666e23a1754cb4d147d99c12e62b814681e11e599",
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
