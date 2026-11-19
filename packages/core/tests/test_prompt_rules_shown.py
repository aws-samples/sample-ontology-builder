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

from core.knowledge.semantics import shows_dynamics
from core.prompts import text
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
# question it is for, N=3 on it and nine others with their gold, N=5 on the fixture);
# all three with the calendar reference day (2026-10-11, prompt-ab; intent's final schema
# measured N=3 on the fixture); intent's with an ask-back option saying the words it leaves
# unread (2026-10-22, prompt-ab N=3 on the fixture); intent's with words saying who asks
# setting no condition (2026-10-22, prompt-ab N=3 on the fixture: asked 3 -> 0); intent's
# writing those words in asked_as (2026-10-23, prompt-ab N=2 on the fixture: OK); intent's
# and direct's with a fiscal or other defined calendar read from the data, never a known
# convention (2026-10-27, prompt-ab N=5 on the fixture: OK; N=6 on fiscal questions of a
# date-table warehouse: intent asked back 36/36 unjoined (base guessed), filtered on the
# fiscal column 36/36 joined; direct read the fiscal column 36/36, base 26).
# Intent also declares the source of record lists (2026-11-01): two synthetic
# ledger/upload-history questions through author, compile/fallback and review;
# the optional-history case retains a ledger record with no history.
# Intent now names denominator_scope explicitly: tested against hand-counted NULL,
# equality/membership and distinct-entity worlds through the compiler and answer path.
# Its reference-level join-ID rule is checked by synthetic catalog/schema tests in
# test_intent_join_catalog; a live-model prompt-ab comparison has not been run for it.
# Direct and SPARQL's default result windows and explicit temporal axes were measured
# with wide synthetic A/B and actual generated queries over fixed data (2026-11-07).
# Per-path receipts and preserved failures: docs/evals/common-ordering-model-summary.json.
# Restructured 2026-11-19 into numbered sections with the same rules, its examples taken
# from evaluation questions and prompt-ab fixtures written as placeholders: prompt-ab on
# the fixture N=3 equal on every count; compound N=9 refused 6->7, compile_error 2->0,
# split 57/57; multilingual N=2 equal (docs/local/review/prompt-rewrite).
BEFORE = {
    intent: "a48924e7aa0a39a43cd75800c73c2e50a723869178dfa2ed55bbfc553f80bf72",
    sparql: "b277a47d04d6ccdf36907b2a2212505efaff76c0f10d1ead2b6167ca37695fd7",
    direct: "2b0eb8a03917df7bc35ccbd48babd09857e84a7aa2ab1a381ac95ddbfce811ab",
}
PATHS = [intent, sparql, direct]
STICKY = text("query/semantics/sticky")


def rule(path, name):
    return text(f"query/{path.__name__.rsplit('.', 1)[-1]}/{name}")


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.__name__.rsplit(".", 1)[-1])
def test_knowledge_showing_neither_is_sent_the_prompt_as_it_was(path):
    assert not shows_dynamics(PLAIN)
    sent = path.system_for(PLAIN)
    assert sent == path.system()
    assert hashlib.sha256(sent.encode()).hexdigest() == BEFORE[path]
    assert STICKY not in sent


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.__name__.rsplit(".", 1)[-1])
def test_a_column_showing_dynamics_brings_the_lifecycle_rule_and_the_path_s_own_lines(path):
    assert shows_dynamics(DYNAMIC)
    sent = path.system_for(DYNAMIC)
    assert STICKY in sent
    if path is not intent:
        assert rule(path, "lifecycle") in sent  # how this path writes entries, after the rule
    assert sent != path.system()


@pytest.mark.parametrize("path", [intent, direct], ids=["intent", "direct"])
def test_a_catalog_listing_a_code_set_brings_its_rule_alone(path):
    sent = path.system_for(CODED)
    assert rule(path, "code-sets") in sent
    assert (STICKY in sent) == shows_dynamics(CODED)


def test_every_rule_shown_is_every_rule_written():
    for path in PATHS:
        everything = path.system_all()
        assert STICKY in everything
        assert len(everything) > len(path.system())
