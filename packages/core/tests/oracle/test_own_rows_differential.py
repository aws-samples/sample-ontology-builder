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
from oracle.own_rows_generator import (
    ASKS,
    DATED,
    KNOWN_OF,
    NAMES,
    NOTED,
    NUMBERED,
    ONE_EACH,
    PLACES,
    THREE_DATES,
    of_a_named_date_draws,
    of_a_note_draws,
    of_two_dates_draws,
    own_rows_draws,
)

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


def test_stays_of_two_dates_asked_of_no_period_answer_as_the_interpreter_counts():
    """Kept in a partition for each day and holding two dates more: asked of no period, no date is
    read, and none is asked about (they were refused, time.ambiguous)."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    for seed, numbered, ask, ex in of_two_dates_draws(OWN_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(numbered, ask, out.kind)] += 1
        if out.kind == "match":
            features.update(ex.features)
        elif out.kind != "refused_both":
            wrong.append((numbered, ask, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("of two dates:", dict(kinds))
    assert not wrong, wrong[:5]
    for numbered in DATED:
        for ask in ("having", "later", "range"):
            assert kinds[(numbered, ask, "match")] >= 0.2 * OWN_DRAWS, (numbered, ask)
    assert all(features[f"own.in.{place}"] for place in PLACES)


def test_stays_of_several_dates_in_a_period_of_one_answer_as_the_interpreter_counts():
    """In a period named on one of a stay's two or three dates, or by its months: whose stays they
    are is asked of the stays of that date, unless what is asked says days of another (they were
    refused, time.ambiguous, or read by another date than the one named where that is the
    partition's). A daily state is of its day, in whichever period of its own it is asked."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    for seed, numbered, ask, ex in of_a_named_date_draws(OWN_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(numbered, ask, out.kind)] += 1
        left = (out.kind, out.undefined, numbered) == ("unplanned", "rows_in.time", "daily")
        sent_back = (out.kind, out.refusal.split(":")[0]) == ("unsupported", SENT_BACK)
        # Days its data has none of are neither's to answer (days.said).
        past = (out.kind, out.undefined) == ("uncovered", "days.said_past") and bool(out.refusal)
        if out.kind == "match":
            features.update(ex.features)
        elif out.kind != "refused_both" and not (left or sent_back or past):
            wrong.append((numbered, ask, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("of a named date:", dict(kinds))
    print("of a named date, features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    for numbered in NUMBERED:
        for ask in ("having", "own"):
            assert kinds[(numbered, ask, "match")] >= 0.2 * OWN_DRAWS, (numbered, ask)
    for name in (
        *(f"own.in.{x}" for x in PLACES),
        *(f"own.{x}.{on}" for on in THREE_DATES for x in ("read.period", "read.month")),
        *(f"own.{x}.{on}" for on in THREE_DATES for x in ("days", "period")),
        *(f"own.dates.{n}" for n in (2, 3)),
    ):
        assert features[name] > 0, name


def test_notes_asked_whether_another_stay_took_the_place_of_theirs_answer_as_the_interpreter():
    """Rows of another table that belong to a stay are asked it of the stay each is of (definition
    table rows_in.naming). Read as whether that stay is there, every note was left out."""
    kinds: Counter = Counter()
    codes: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    for seed, numbered, ex in of_a_note_draws(4 * OWN_DRAWS, SEED):
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        kinds[(numbered, out.kind)] += 1
        if out.kind == "match":
            features.update(ex.features)
        # Of nobody said, and known to be of nobody: no reading of the definitions' to answer.
        elif out.kind == "refused_both" or (out.kind == "uncovered" and out.refusal):
            codes[out.refusal.split(":")[0]] += 1
        else:
            wrong.append((numbered, seed, out.kind, out.detail[:200], out.refusal[:200]))
    print("of a note:", dict(kinds))
    print("of a note, refused:", dict(codes))
    print("of a note, features:", dict(sorted(features.items())))
    assert not wrong, wrong[:5]
    for numbered in ONE_EACH:
        assert kinds[(numbered, "match")] >= 2 * OWN_DRAWS, numbered
    assert codes["rows_in.tie"] > 0
    for name in (
        *(f"note.of.{'+'.join(x)}" for x in NOTED),
        *(f"note.in.{x}" for x in PLACES),
        *(f"note.states.{x}" for x in ("no one", "itself")),
        "note.of the one moved",
        "note.beside the stays",
    ):
        assert features[name] > 0, name
