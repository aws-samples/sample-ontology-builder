"""Questions that ask of the counted table's own rows (definition table rows_in.own, D66) answer as
the interpreter counts, and are refused where nobody is told whose they are: each way the rows are
numbered with each thing asked (own_rows_generator.py), drawn OWN_DRAWS times. Asked of the row
alone, by its own number counted or by the table itself stated, all of them were answered 0.

    KNORIA_ORACLE=1 mise exec -- uv run pytest \
        packages/core/tests/oracle/test_own_rows_differential.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from oracle.engine import differ
from oracle.own_rows_generator import ASKS, KNOWN_OF, NAMES, NUMBERED, PLACES, own_rows_draws

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))
OWN_DRAWS = max(20, min(120, N // 40))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]

# What the compiler sends back that the definition tables answer: a day, a week or a month after
# the asked ones that the data does not reach yet.
SENT_BACK = "rows_in.not_yet"


def test_every_question_of_a_table_s_own_rows_answers_as_the_interpreter_counts():
    kinds: Counter = Counter()
    codes: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    for seed, numbered, ask, ex in own_rows_draws(OWN_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        code = out.refusal.split(":")[0]
        kinds[(numbered, ask, out.kind)] += 1
        if out.kind == "match":
            features.update(ex.features)
        elif out.kind == "refused_both":
            codes[code] += 1
        elif (out.kind, code) != ("unsupported", SENT_BACK):
            wrong.append((numbered, ask, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("own rows draws:", dict(kinds))
    print("own rows refused:", dict(codes))
    print("own rows features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    for numbered in NUMBERED:
        for ask in ASKS[:-1]:  # of no day and no number, a row is always one of its own
            assert kinds[(numbered, ask, "match")] >= 0.2 * OWN_DRAWS, (numbered, ask)
    assert set(codes) >= {"rows_in.tie", "rows_in.subject"}
    for name in (
        *(f"own.numbered.{x}" for x in NUMBERED),
        *(f"own.of.{'+'.join(x) or 'nobody'}" for x in KNOWN_OF),
        *(f"own.asks.{x}" for x in ASKS),
        *(f"own.in.{x}" for x in PLACES),
        *(f"own.states.{x}" for x in ("no one", "itself", "another")),
        *(f"own.counts.{x}" for x in ("count", "sum", "stay_id", *NAMES)),
        *(f"own.by.{x}" for x in ("paid", "stay_id", *NAMES)),
    ):
        assert features[name] > 0, name
