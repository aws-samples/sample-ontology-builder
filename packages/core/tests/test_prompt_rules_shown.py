"""A rule about what a catalog may show is sent only when it shows it: the lifecycle rule
(STICKY) where a column shows `dynamics`, the code sets' rule where the catalog lists a
set. Sent to knowledge with no dynamics measured, the lifecycle rule had questions asked a
reading of a column that has none (reading_unneeded), and live would retry them until a
project is measured, and forever on one never measured. A project that shows neither is
sent each path's prompt as it was before both, byte for byte."""

import hashlib

import pytest
from test_plan_code_set import KNOWN as CODED
from test_plan_entered import KNOWN as DYNAMIC
from test_query_semantics import column, snapshot, table

from core.knowledge.semantics import shows_dynamics
from core.prompts import text
from core.query import direct, intent, sparql
from core.query.asked_outputs import AskedOutput

PLAIN = snapshot(
    [
        table(
            "dw.users",
            [column("user_id", "string", "identifier"), column("status", "string", "code")],
        )
    ]
)
# Each path's prompt for a catalog showing neither dynamics nor code sets, with the rules
# that hold whatever the catalog shows: direct's rule of who each row is (a column with
# `who`); sparql's and direct's stated periods; intent's period asked, quoted, a range
# without its year named; direct's period past the newest day, answered for the days held;
# intent's population picked first (rows_in.period, rows_in.having, from_day); intent's top
# percents of subjects (over.top_share); all three paths' calendar reference day; intent's
# ask-back option saying the words it leaves unread; intent's words saying who asks, which
# set no condition and are written in asked_as; intent's and direct's fiscal or other
# defined calendar, read from the data, never a known convention; intent's source of record
# lists and explicit denominator_scope; direct's and sparql's default result windows and
# explicit temporal axes; the prompts' numbered sections, their examples placeholders; all
# three paths' words to the reader in the question's language, not Korean alone; sparql's
# and direct's undefined figure asked back, never made up.
# Intent's words of a whole kind (every one, one left out, a service named) are written in
# `scopes` with their quote, read by the code instead of lists of words (stated_scopes);
# a number compared with a metric's column is listed once in `stated` (kind number, with
# its comparison and side) and held by its measure's place in that list (Measure.stated).
# Intent's word asked back said with what it reads as (`reads_as`: a stored field offered
# its columns, a computed figure asked its formula, a condition offered conditions), and a
# computed word answered without its formula, never asked for it, asked for it once more
# (computed_terms; 2026-12-04, BIRD-Interact lite refused after "which column?").
# Sparql's and direct's population (each row of the table the answer reports on stays,
# another table's figures joined to it from outside, 0 for none) and rates' grain (each
# rate over the group, then the formula, never the formula per row averaged): both
# passages shared (query/semantics/population, query/semantics/rates), sent whatever the
# catalog shows. Repinned 2026-12-04 at their merge with intent's reads_as.
# Repinned 2026-12-04: intent's order asked (top.measure, sort: the figure ranked or
# sorted by, the measures in the question's column order) and direct's entity grouped
# by its table's measured key and a figure of an entity computed per entity first;
# again at their merge with main's output shape and refusal fall-through units.
# Intent's reference-level join-ID rule is checked by synthetic catalog/schema tests in
# test_intent_join_catalog; it has no live-model prompt-ab comparison. All three paths' rule
# that what a reason claims of the query, the data or the rows is said in `said`, quoted
# (query/semantics/said.md; repinned 2026-12-03, hardcoding audit B18-B23): the code holds
# each claim to the SQL, the measured days and the rows instead of reading the words.
# Repinned 2026-12-04 at the merges of that rule with the undefined-figure rule and with
# intent's stated scopes and quantities.
# Repinned 2026-12-03 (audit A25/A28): periods listed in stated, a two-digit year in
# year_said; no word list reads them.
# Repinned 2026-12-04 (audit A26/A27/A29/A30/A31/B24): a period's length, a month's last
# week, a defined calendar, ages and numbers are written as fields and listed in stated; no
# word list reads them. Repinned again 2026-12-04 at their merge with intent's scopes.
# Repinned 2026-12-04: a measure's threshold numbers and the numbered conditions were two
# lists of the same quoted numbers (Measure.quantities beside stated kind number); one
# list now (stated, its op and of), the measure holding its places. Repinned again
# 2026-12-04 at its merge with intent's reads_as (a computed word asked its formula).
# Repinned 2026-12-04 for sparql and direct: both carry the rule of `outputs`, what the
# question asks the result to show and in which form (query/asked_outputs.py); again at
# its merge with main's told parts, population and rates rules.
# Repinned 2026-12-04 for direct: the entity rules narrowed. A figure whose inputs are
# columns of the entity's own row (unique key) is that row's value, rows asked about each
# are not grouped again; a figure is aggregated over many rows only when the question or a
# definition puts its inputs there (a trader's ratio over its transactions, then averaged).
# Repinned 2026-12-04 for all three: each carries the rule of `restricting`, the
# question's words narrowing its rows by a quality, a state or a kind, recorded with what
# keeps them and held by the code to the query's conditions (query/restricting_words.py):
# a word nothing given defines is asked back, never guessed nor dropped. Direct's again
# at its merge with the narrowed entity rules.
# Repinned 2026-12-05 for intent: a refusal for want of data names each missing value in
# `lacks` (table.column, a JSON field as table.column.path); the code looks each up
# (query/catalog_lacks.py), and a refusal naming nothing or something held goes on.
# Repinned 2026-12-05 for intent: `outputs`, what the question asks to be shown, its
# result held to it (query/asked_outputs.py); one no field shows is passed on.
# Repinned 2026-12-05 for intent and direct: a ranked subset asked with no size, none
# given earlier, is asked back (how many), never sized by the writer nor shown whole.
# Repinned 2026-12-05 for intent: a number computed on each row from a given formula is a
# measure's `expression` (columns, numbers, a column's values read as numbers, + - * /),
# written whole (plan/expression.py; definition_choice reads which formula it computes).
# Repinned 2026-12-05 for intent: an inner query `over` is a question of its own (tables
# met on the subject, a figure of two or a share, its own compare and top), and a figure
# beside the same figure over every row of the question is a measure with `overall`.
# Repinned 2026-12-05 for intent, sparql and direct: a number a calculation reads each
# value of a column as is never assumed (query/semantics/mappings.md): asked with
# concrete proposals, an agreed one this analysis's assumption, one taken none of left
# out and named with what it needs (query/value_mappings.py, query/proposals.py).
# Repinned 2026-12-05 for intent: conditions joined by or or not, and numbers computed on
# each row compared, are a condition tree; a number chosen by conditions is a `case`; a
# label of each row is a dimension's `labels`, of each group by its figures a measure's
# (plan/conditions.py); a label or a line is the question's own.
# Repinned 2026-12-06 for intent, sparql and direct: a figure is left out only after its
# formula or mapping was asked in this conversation and not given; before that, asked
# (query/semantics/mappings.md; proposals.left_unasked).
# Repinned 2026-12-06 for intent: every word the answer still needs is asked in one
# question back (`also`), never one a turn; a choice is asked alone.
# Repinned 2026-12-06 for intent: the latest, earliest, top or offset rows of a table are
# picked by its key, ties broken by the key (`top.rows`, plan/row_pick.py).
# Repinned 2026-12-06 for intent: where each group stands among the others by a figure
# (rank, dense_rank, percent_rank, cume_dist, ntile) is a place `derive`, its direction
# written, counted before compare and top; a rank of each row is no longer passed on.
# Repinned 2026-12-07 for intent: an identifier asked where the catalog holds more than one
# the words could mean, none singled out, is asked back with those columns, never picked.
# Repinned 2026-12-09 for direct: a list asked is one JSON array cell (CAST(ARRAY_AGG(...)
# AS JSON)), an engine's array sent back (asked_outputs: its cell text loses each value's
# edges).
# Repinned 2026-12-10 for all three: values asked joined into one text are `joined`, the
# separator the person names in `separator` as written between values (direct:
# ARRAY_JOIN, never JSON; intent: a list measure by that separator; sparql: passed on, a
# GROUP_CONCAT in no set order), an array or a JSON array asked stays `list`, and "list"
# alone asks for no cell (asked_outputs, joined_text; 2026-12-10 museum_6).
# Repinned 2026-12-10 for all three: the separator said in one shared passage
# (query/semantics/separator), the characters between values with `separator_exact`: a
# mark named alone as running text writes it (', '), held with at most one space on
# either side; characters fixed (quoted, no spaces, a tab, a line break, none between)
# exactly; none named, the default ', '; CSV's quoting neither written nor checked
# (asked_outputs.joins_as_asked; the decision after BIRD-Interact lf1/lf2). Direct's
# tab and line break as CHR(9) and CHR(10).
# Ranking repairs distinguish the peer population from the groups selecting winners.
# Repinned 2026-12-24 for intent: every registered one of a breakdown, those no row is
# counted for too, is a dimension's `fill` (plan/roster.py).
# Repinned 2026-12-24 for intent: a figure a document calls unknown while one of its values
# is missing is `when_missing` (measure.when_missing).
# Repinned 2026-12-25 for sparql: the rows left out of the graph are the ones a table's
# `left_out` names, and nothing else is: told only that excluded rows were not in the graph,
# the writer took the rows a document's rule excludes for gone already and counted them.
# Repinned 2026-12-25 for intent: a word is assumed only when the question says it and no
# label says it in any language or form (`assumed_terms`).
# Repinned 2026-12-25 for intent: rows of another table within days of this row's own date
# are `rows_in` with `start_days` and `end_days`.
# Repinned 2026-12-25 for intent: `sort` orders the rows by several things in turn.
# Repinned 2026-12-25 for intent: of each word read by a guess, whether it needs a rule and
# what else it could be (`needs_rule`, `could_be`).
# Repinned 2026-12-25 for all three: what the question says of one figure is no condition of
# the others (semantics/one-figure).
# Repinned 2026-12-26 for intent: a number brought to a unit on each row, before the rows are
# added up, is the expression `rounded`.
BEFORE = {
    intent: "e23b122cec23b275512e15aa900176bba6a0f0ef5fad2e3a79401aad8cdba3da",
    sparql: "508a0845efdfc624c3c4b585993317dee2d6584a0d7c0f217c6e88e5d763df30",
    direct: "e48d605ec1e710964e65ee762c33fb429eaebf5d3195561494cee3936b727657",
}
PATHS = [intent, sparql, direct]
STICKY = text("query/semantics/sticky")
SEPARATOR = text("query/semantics/separator")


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


@pytest.mark.parametrize("path", PATHS, ids=lambda p: p.__name__.rsplit(".", 1)[-1])
def test_each_writer_is_told_the_separator_in_the_same_words(path):
    # One passage (query/semantics/separator), whatever the catalog shows: the
    # characters between values, a mark named alone as running text writes it, those
    # the person fixes exactly (the 2026-12-10 decision after lf1/lf2).
    assert SEPARATOR in path.system()


def test_rank_peer_population_is_shared_by_the_query_authors():
    passage = text("query/semantics/rank-population")
    for path in (intent, direct):
        assert passage in path.system_for(PLAIN)
    assert "what remains open" in intent.system_for(PLAIN)


def test_a_mark_named_alone_is_exemplified_as_running_text_writes_it():
    # "(',', ';')" given as the separators moved the writers from ', ' to the bare mark
    # (2026-12-10, BIRD-Interact lf1/lf2): the passage and the schema show the mark with
    # the space after it, the bare comma only where no spaces are asked.
    described = AskedOutput.model_fields["separator"].description or ""
    for said in (SEPARATOR, described):
        assert "(', ', '; ')" in said and "(',', ';')" not in said


def test_every_rule_shown_is_every_rule_written():
    for path in PATHS:
        everything = path.system_all()
        assert STICKY in everything
        assert len(everything) > len(path.system())
