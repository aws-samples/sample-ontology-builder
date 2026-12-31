"""The spec interpreter: a QuerySpec's answer counted by definition, with no plan and no SQL.

query-compiler.md. It reads the QuerySpec contract (query/spec.py), the knowledge
MODEL fields (roles, keys, joins, exclusion columns, partitions) and the rows, and counts:
rows are enumerated per group, table rules and row conditions are applied first, the
calendar is walked bucket by bucket, gaps are taken per subject by sorting, funnel chains
are followed per subject, snapshot days are chosen per definition and N:1 parents are
looked up in dictionaries.

Independence: pure standard library. Nothing from core.query's compiler, from
core.knowledge.sql or from any other helper that computes rules, paths or dates is
imported; only the pydantic models are. Where the doc defines a meaning (`!=` keeps NULL
rows, rules before gaps) this module follows the doc even where the compiler differs.
Where neither the doc nor spec.py says, the choice is made once, in DEFINITIONS below.

M0 reads QuerySpec + KnowledgeSnapshot; M1 moves it onto BoundSpec (the rules stay).

A definition the person gave in the conversation, held (core.query.held), is read by this
module's own substitution (`substituted`), not by plan/held: each `{"definition": id}` is
the figure or the condition it names, written in its place, before anything is counted; a
document's calculation over many rows its measures, on the rows its reference says. The
classes a document puts rows in are the labels of a breakdown; the rows of one of them are
those the labels, read in their order, call by its name, whatever the condition it is held by
(core.query.class_rows) says.
"""

import hashlib
import itertools
import json
import math
import re
import struct
import sys
from calendar import monthrange
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from fractions import Fraction
from functools import cache, cmp_to_key
from typing import Any, NamedTuple

from pydantic import BaseModel

import core.query.spec as contract
from core.analysis.interpret import Filter
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermRef,
)
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
)

# ======================================================================================
# DEFINITIONS: what the doc and spec.py leave open, chosen once and only here.
# ======================================================================================

# Decided on the compiler branch, cited where they replace an earlier choice of this
# module: F2, F3, T3, H4, R1 (funnel repeats), P1 (Period.column), B1 (per-measure date).
# The decided definition wins over the doc's silence and over this module's earlier choice.
#
# D1 (§2.1 note) A week starts on Monday: a week bucket is its Monday.
WEEK_START = 0
# D2 (§2.3, decided) The predicates whose complement keeps the NULL rows. A value list
# with no value (`in []`, `not in []`, `= []`, `!= []`) is refused (EMPTY_LIST_OPS).
NULL_KEPT = frozenset({"!=", "not in", "not like"})
EMPTY_LIST_OPS = frozenset({"=", "!=", "in", "not in"})
# D3 (§2.3.1) Table rules: a row holding a column's `excludes_rows_when` value is out; a
# NULL is not that value. An entity rule (a test account: `exclusion_scope`, else a
# master's attribute, no event table's) is inherited through N:1 references,
# transitively, along every path: a row referring to an excluded entity is out. A row
# rule (a refund) stays with its table. Rules pass down N:1 only (many rows to one); a
# reference unique on both sides (a user's top character) is an attribute and carries
# none; tables joined key to key 1:1 are one entity. A join to what is not the parent's
# key (a character to the user whose top character it is) is no reference. A row with no parent
# row (an orphan) keeps. Rules come before gaps, windows and ranks (decided). The compiler
# reads tables joined key to key as one entity in one check (cost, 1.1): a reference to
# it by the same columns through two of its tables is one path there, the same rows.
# D4 A table with temporal partition keys is read on its newest partition
# (`latest_partition`, else the newest value present) unless the question has a period
# (on whichever date: pruning partitions is an optimisation and never changes a value,
# §2.3.3), a time bucket groups by the key, or (event tables) any time bucket groups
# the table's rows: a series of events is read in full; or its conditions say the days of
# what happened (D61, D71). A snapshot bucketed by another
# date (a signup month) describes its newest day (phase 1). A table of a partition key and
# one event date is counted by the event date; the key only prunes (§2.1, decided C3b).
# D4b (definition table days.period) With no period, and no days said that stand to those of each
# row, of another table's rows or of a step (a window, during, a funnel), the conditions every row
# of a question holds may say all the days from one to another of one date of its rows: a day, those
# between two, from one on and up to one or before one, each end a day or its midnight (or, asked of
# a text, its last second, D64). They are then the question's period on that date, and all that is
# said here of a period is said of them: what a figure looks back at comes before the first (D9),
# days of no data are no value (D6), a calendar runs from the first to the last, and rows elsewhere
# of the question's days are of those. The rows are of one table, what a figure is divided by
# among them, and a metric of them is of that date or of none.
# They stay conditions where a period says otherwise of them. Of any date but the one the first and
# the last day of the table's data are told of (its partition's, or the time of its metrics, or with
# none its first), as no data of June is no reason that nobody was born in 1950. Of a day said of
# another date of the rows, or inside a tree, and of days of no first or no last, or named one by
# one. Of one figure's own conditions, which leave a group it counts nothing of (§2.3 rule 1). Of
# rows of which one of each thing is kept in the order of that date: a span of it has two readings
# (D60). Of the days a definition the question refers to is made of: they say whose rows are
# counted, before the first of its days too. And of the rows of an inner question laid out along
# another date (`fill`). Of a daily
# snapshot, and of any table but events that is cut by day, the date is that day alone: another is
# of the things it holds now (D4: those who joined in June, of the members there are).
# D5 (§2.2 DaySelection, I8, §3) A snapshot measure whose time is the snapshot's day:
#   count reads ONE day per bucket (the newest day the table has rows in bucket ∩ period,
#   the same day for every group): a count is not added over days (I8). sum, avg, min,
#   max and count_distinct read every day of the range: a sum adds up over days while
#   carry-over is unknown (§3's default), a subject of any day counts once.
LAST_DAY_AGGREGATIONS = frozenset({"count"})
# D27 (definition table sense.snapshot_period) The question's sense of time (time_sense) of a
#   figure of a table's own rows: an event table's is over the period, a daily snapshot's
#   is the day's state (a condition read as entries: over the period). The figure's own
#   sense asked is read; another refused (sense.event_period, sense.snapshot_state), and
#   a sense asked of figures none of which has one is refused (sense.no_time), but a
#   period over what happened stated on a figure table's own date is read (D29). Over a
#   period, a snapshot's figure is read when (a) a time bucket of a day splits it by its
#   day (its table's day, or another figure table's time), (b) it counts distinct values,
#   or (c) it is a count along another of its dates (D28). A sense read is counted as the
#   spec of no sense.
# D28 (definition table snap.as_of) A snapshot's count or count_distinct along another of its own
#   dates (Period.column, or a time bucket of that date: the day a subject first did
#   something), with a period: the rows of the snapshot's days in the period are the
#   question's, and the figure counts those of ONE day, the newest the table was taken
#   on in the period (its rows before the rules), for every bucket of its own date. No
#   day taken in the period: no rows. No period: the newest partition (D4).
AS_OF_AGGREGATIONS = frozenset({"count", "count_distinct"})
# D29 (definition table sense.event_day) The day's state (time_sense day_state) asked of a figure
#   of what happened (an event table's own figure, a daily snapshot's entries): read when
#   the question's grain is a day, a period of one day or a time bucket of a day
#   splitting it by its date (its table's own, a snapshot's day for its entries, or
#   another figure table's time). Each day's events are that day's; the answer is the one
#   of no sense. With no day grain refused (sense.event_period): a total running to a
#   day is no definition's. A state of the subject read from another daily snapshot is
#   that same day's (a join meeting each row on its own day, D30; one that does not is
#   refused, sense.state_newest). Beside a figure that is such a state, what happened from a
#   first day to a last is read over those days, as with no sense: the days of the question's
#   period, or those conditions of its own keep of one date of its rows, or of an event they
#   are parts of (D71).
#   Such a state is a snapshot's own figure of one day: the day a condition
#   holds it to, or the period; the newest with no period (a dated partition); the one a count
#   of a period is of (D5); the first or the last row's by the day, of a period or of days said
#   to begin or to end; or of a snapshot of one row a thing, as it is now. Days a figure's own
#   conditions say and the question's period does not hold are neither's (a day a condition of
#   the question fixes on a dated partition is its period, D4a). Where a snapshot's figure is
#   of several days, or none is one's, what happened is refused as it is by itself.
#   Rows listed with no figure are of the sense a figure of all of them would be: of an event
#   table, what happened; of a snapshot, a day's state where they are all of one day. Read so,
#   which rows are listed is as with no sense; any other sense of a listing is not covered.
# D30 (definition table join.snapshot_day) A parent row with a dated partition reached by an N:1
#   join is the one of the child row's own day when the join is aligned by day
#   (`aligned_on`: the two days equal as text, as each writes its day), else the one of
#   the parent's newest partition (`latest_partition`, D4: now). A condition, a breakdown
#   or a figure's column read from a daily snapshot (a snapshot with a dated partition)
#   through a join not aligned, in a question of a period: the counted rows have days of
#   their own and the snapshot would be read on another day, refused
#   (join.day_unmatched). So have rows whose conditions say their days (D71). A table rule
#   inherited through one is read on the newest day.
# D6 = F2 (decided: "missing data is not 0"), one rule for a time bucket a figure has no
# rows in, whichever way the figures meet (one table, drill-across, a figure's own
# filter, a bucket read back): where the table's data covers the bucket, sum, count and
# count_distinct are 0 and avg, min, max are NULL; where it does not, NULL. Coverage
# ends at the knowledge's newest day (`latest_partition`, else `newest_date`), and only
# when the question has a period; a snapshot read along its day covers only the buckets
# holding one of its days (a partition). Coverage starts at the first partition the
# knowledge holds (`earliest_partition`, else `earliest_date`): a bucket ending before
# it is not covered, a period asked or not (decided; an exception with no period would
# only be for a first day not known, and it is known). A group of no time bucket (a
# country beside another table's figure, a figure's own filter, a total) is read by the
# same rule, the question's period its bucket (no period: covered), decided (§2.3, empty
# values and zero). So is a bucket of another date of the counted rows than the one the
# period is on (the visits of March by the month they were booked in): the rows of the
# period are all there, whichever bucket they are of. Under a period of another table's
# date (D54) a bucket of their own is read by the bucket: how far their own data goes is
# said of that date; where rows of the period are of it, a figure whose own conditions
# keep none of them counts 0, measured or not (as in D59). A sum over rows whose values
# are all NULL is NULL on every path (decided, C5). Open, and the only loose cells: with
# no period, a bucket before the first bucket with rows (outside the calendar) is BEFORE
# (0 or NULL). A derived figure over a loose cell is computed both ways and either is
# accepted.
ADDING = frozenset({"sum", "count", "count_distinct"})
# D7 = R1 (decided) A funnel step is reached by the first row, at or after (>=) the time
# of the row that reached the step before, that no step before picked (row identity); and
# a step whose normalised condition set equals an earlier step's (same table; `=` of a
# list and `in` alike, values sorted) is reached only STRICTLY after that step's row ("a
# repeat means again"). Rows are ordered by time, then by what the steps read of them
# (subject, time, the steps' conditions' columns) in the table's column order, each by its
# type, NULL last: never by the key or a column the question does not read, so an answer
# is of the columns it reads (decided; oracle seed 7944). Rows with a NULL
# subject or time take no step. A step may read another table (its table, time, subject);
# a row one step took is no later step's of the same table. A question condition narrows
# the rows of its step table (O4); on no step table it is refused. A step written as a day
# (a DATE) is reached on the day of the step before, not before it, whatever that step is
# written as; a repeat of it needs another day (decided, §2.3, C9). A list of values is
# the set of them (`= [buy, gift, buy]` is `in [gift, buy]`).
# Two steps whose subjects are known to name one table's rows by different columns of it, its
# code and its id, follow nobody from one to the next (definition table funnel.subject):
# refused, unless the two columns were measured to hold the same values.
# D8 rows_in: the counted row and the other table's rows are tied by the key of their
# common N:1 parent (the subject), by a relation of every row: one under a condition on the
# parent says of none whose it is. A counted row whose key has a NULL is neither present
# nor absent (decided): `present=false` does not keep it; as a breakdown it is in no
# group (decided, §2.3, C8: no NULL group; the compiler says so). A rows_in with no
# period reads the other table's newest partition, the question's own scope (C4).
# within="ever" reads every row of every day, a snapshot's too (decided).
# In a period the other rows are of the date a period of their own names (`rows_in.period.column`;
# that of the row each of them is of is not covered), else of a snapshot's day, else of the one the
# question reads that table by (§2.1), so that the rows asked of are those that are counted: the
# one its period is named on, or its time bucket is of, or the table's one date (C3b). Where their
# own conditions say days (D71) of another of the table's own dates and none of that one, which
# rows they are is said by those days: they are read as in a question of no period.
# The counted table may be the other one too: whose its own rows are is D66's.
# D8a (definition table rows_in.qualifying) A sum over the rows of a table, or over rows that
# each name one of those by its entire key, can ask which subjects have a related record
# passing a test. Each input contributes once if any one related record satisfies all the
# tests together. The tests must fail on an absent row, as both an inclusive range and a
# non-null test do. Two equal inputs both contribute. Whatever else the answer reads (its
# breakdown in any unit, a period, a figure's own condition) is one value of each input: its
# own, or that of a row it reaches by the key of another table. The groups then add up to the
# total, and a share, a rank, a running total or a condition on the sum is made from inputs
# added once. A distinct count, a minimum and a maximum can stand beside the sum. A count of
# matches, an average over them and a breakdown of the related records retain their joins.
# test_qualifying_differential compares against a loop over all those records, including
# repeated references that an N:1 dictionary would collapse.
# D9 (decided, §2.3 coverage and buckets) The calendar of a time bucket dimension, with
# fill or not: every bucket of the question's period; with no period, every bucket of
# the range the figures' tables cover (earliest_partition to the newest day; not known:
# from the first to the last bucket with rows of the question, whichever of them a figure's own
# conditions keep). The days a snapshot was taken on are no range of its other dates, such as the
# day each subject signed up: by one of those the calendar is of the rows as well. A bucket the
# data covers holds 0 for sum, count and count_distinct and NULL otherwise (D6); a bucket of the
# period the data does not cover is NULL (and a note). With other dimensions, each of their
# groups (those with rows in the period) has every bucket. A figure read along time reads that
# calendar. Its answer rows (empty.zero, 2026-12-08 user ruling, news_7) are the
# buckets each group has rows in, as GROUP BY keeps them, cut after the figures read
# along time; with fill, every bucket of it. A calendar walked because a derived figure
# reads back (previous, moving_average, change_rate with no other) adds no row before
# the period. A group only the lookback holds is no answer row (the compiler names it in
# a note). A bucket none of whose days the question's conditions on that date keep is no
# bucket (spine.kept_days: no row can be of it; a day left out by `!=` was a 0 no row
# was counted for); a condition on a time, or on a text date compared in another form,
# keeps every bucket. That date is the one the rows are bucketed by, a metric's own where
# the bucket names another (D12), and with several of them every bucket stays.
READ_BACK_OPS = frozenset({"previous", "moving_average"})
# D43: the places (Derived.op), read by name here.
RANK_OPS = frozenset({"rank", "dense_rank", "percent_rank", "cume_dist", "ntile"})
# D10 Lookback (§2.3.2): previous, moving_average and change_rate (no other) read calendar
# buckets before the period in full; a bucket inside the period reads bucket ∩ period.
# A moving average (decided) has a value only when all its n buckets are covered (D6),
# else NULL; over a count or sum an empty covered bucket is 0 and counted. Strict
# (decided): a window holding a NULL bucket (an average's empty one) is NULL,
# and previous or a change against a NULL is NULL. running_total adds up the answer's rows up to
# each, in time order: it starts at the first answer row, never at a bucket read back
# (phase 1's test: "starts with February"), and a row bucketed before the period's start on
# another date than the period's is an answer row like any.
# D11 = T3 (decided) Ranking: by measures[0], highest first (lowest with top.lowest), NULL
# last; offset skips by rank; top n is not a cut. Rows are shown in time order when there
# is a time bucket dimension, otherwise in rank order. Without top, at most ROWS_SHOWN
# rows: the newest buckets for a series, the first by rank otherwise. share totals every
# group before top cuts. After the aggregate (decided), in this order: every
# derived figure over every group (lookbacks, shares, derivations), compare keeps groups,
# the first n per group of those kept, top/offset, the rows shown; a group whose best row
# fails a compare keeps its best row that holds (plan check I16).
# A sort asked by a place counted within a breakdown shows the breakdown's groups in its
# order, each group's rows together by the place (definition table order.asked).
# D12 = B1 (decided, design §2.3; O1) A time bucket dimension on a time column of a
# measured table is the time axis. A figure whose metric has its own date
# (metric.time_column) receives the period AND is bucketed on that date; an ad-hoc
# figure without one is bucketed on the dimension's column when it is of its table
# (the period on its §2.1 time, which may be Period.column: "a count whose period is
# named on one date keeps the breakdown's own date"), else on its §2.1 time (the date
# another table's axis meets it on). A same-table denominator of another date is
# counted on its own date. On a parent table's date (a signup month) it is that column,
# joined, and no axis.
# D13 A gap measure's time is resolved as any figure's (§2.1): its `by` column is not the
# period's date where the table has two (asked, as phase 1 does, C7); the previous row is
# the subject's previous
# row among the rows the rules and conditions keep, before the period (lookback) and
# before the breakdown. A row of NULL subject has no previous row. count counts the gaps.
# A figure's own conditions are among those: a row they leave out is no row before and has no
# gap. It is still a row of the question, so its group is a group (an average of no gap is NULL,
# their count and sum 0) and a figure beside this one counts it.
# D14 = P1 (decided) Period.column must name a time column of a measured table, or of one
# whose row the counted rows belong to (D54; a date only a rows_in reads is refused), and
# some figure must take its time from it (a metric of its own date does not); otherwise the
# spec is refused (I1, M6). The period means the figures' dates; the partitions are read in
# full (the compiler's same-range pruning of another date is a pending definition, a reading).
# D15 A question condition on a table a measure cannot reach through N:1 joins: not
# covered (the doc does not say whether it applies to the other measures only), but of rows that
# each belong to one of those the measure counts (D80).
# D16 = H4 (decided) Snapshot additivity (§3): a running total along the snapshot's day of
# a count or count_distinct, and a share whose groups add up several of its days, are
# refused; a period of one day is one day.
# D17 (O6, compiler/fields.py) A derived figure takes no filters, rows_in or window of
# its own in phase 1 (they belong on the figure it derives from): refused. Its base's
# own fields written again on it (the base's metric on its running total) are the same
# words twice, read once (as phase 1 answers them).
# D19 (definition table rows_in.range) rows_in over a range of days: the other table's rows whose
# `date` is from start_days (in) to end_days (out) days after the counted row's `of` (its
# own date or a parent's it reaches N:1), every row of that table read; a row whose `of`
# or key is NULL is neither with nor without (D8).
# D21 (definition table cond.code_set) A condition on a code set: the row's code is in the set when
# the set's dictionary, at its newest partition, has a row under the set's key, kept by
# its rules, of that code, whose valid days hold the counted row's own day: its dated
# partition's, else its one time column's, else the dictionary's newest day. Not in the
# set: no such row, a row of no code included (D2). Only `in` and `not in`, of no value,
# on a column the set is of.
# D22 (definition table id.per_group) Who a row is: where its table knows another identifier for a
# column (row_identities) and the column holds that identity's marker, the row is the
# other column's value, kept apart from the column's own values ("other|value"); a count of
# distinct values of the column, a breakdown by it (an over's inner one too) and a tie of a
# subject's rows elsewhere read who the row is. A condition on the column reads it as is.
# D20 (definition table over.inner) A question over an inner one: the inner query counted first by
# these definitions (its rules, conditions and period: over.period, else the question's;
# two different periods are refused), its rows a table of columns d0… (its dimensions)
# and m0… (its measures) the outer question counts again, with no period of its own. It is a
# question of its own: its conditions and a figure's may be a tree of them, its breakdowns labels
# or ranges, its groups labelled by their figures (D36-D39), and what those say is read again as
# the text it is. Its rows are the subjects its figures count (over.population): when each figure
# has conditions of its own, those of a row some figure's conditions keep; and every one of the
# things its breakdown is by where it asks them all (D45). An
# inner cell of two readings (Loose) or an inner period the data does not cover is not
# covered here.
# D21 (definition table condition.entries, C1) A condition on a value held day after
# day read as its entries: the counted row holds it, and no row of the same entity (the
# table's key beyond its dated partition) on the day before, kept by the table's rules,
# holds it; an entity with no row that day is one entering. Holders are the condition as
# any. Entries of another table's column than the counted row's: refused (strict).
# D29 (definition table rows_in.period, rows_in.having) A population picked first: a rows_in's other
# rows read in days of their own (`period`: the other table's own day, its snapshot's day
# or its one date, within those days, whatever the question's period; none of them held
# by the data: refused, whom they held is not known), and of each subject (the tie's key,
# not NULL) the figure its kept rows come to (`having`: sum, count, count_distinct, avg,
# min, max) compared with a number: a subject of no kept rows has no figure and is not
# in (present=false keeps it), a NULL figure compares true with nothing. A snapshot's
# rows of several days summed, counted or averaged per subject are its state once a day
# (I8): refused. Neither with a period later or a range of days; its own period not with
# within="ever".
# D31 (definition table over.top_share) The top percents of an inner query's rows: each percent p a
# row of the answer, beside the outer breakdown (its value p). An outer figure ranked by an
# inner figure counts, of its outer group, only the inner rows in the top ⌈n·p/100⌉ by it,
# highest first: n the group's rows its own conditions keep whose figure is above 0 (one of
# 0 or none is no one's top), ties ordered by the inner dimensions in order, ascending,
# NULL last. Figures not ranked count every row. An outer breakdown on an inner time bucket
# by its own grain again is that bucket. Not defined, and refused: no inner query,
# a ranking with no percents or percents with none, a ranking by no inner figure or by
# one not a number, percents not in (0, 100] or twice, an outer breakdown bucketed, an
# outer condition (it would be read after the ranking), a share or running total.
# D18 = C7 (decided) The interpreter refuses strictly what phase 1 refuses of the fields
# it reads: two measures a query writes alike but for their labels, a rows_in condition on
# another table than its own. Alike is of each query as it is written (the question, the one
# inside it, the one of each thing a definition is made over), after what is read as a
# definition's own said again is left out and before any is placed: a word beside the sum it
# is, two words of one number and two numbers made of one figure are each asked for once, and
# each is answered.
# D33 (definition table measure.expression) A number computed on each counted row, then
# aggregated (sum, avg, min, max) as a column's values are: a column (the row's own or one
# it reaches N:1; an orphan's parent column is NULL) of a number type, a number exact as it
# was written, a column's values each read as a number (one the column was measured to
# hold: its profile's listed values or its code list's; none measured, or a value it does
# not hold, is refused), any other value and none read as `otherwise` (else NULL), and two
# combined by + - * /. Typed as SQL types it: integers stay integers, a decimal anywhere
# makes the result a decimal (a sum's digits after the point the larger, a product's the
# two added; past 38 refused), a double anywhere a double; a quotient is always a double,
# its operands taken as doubles, NULL when the divisor is 0. NULL in, NULL out. An
# average of a decimal result averages its values as doubles. Refused beside a metric, a
# column, a gap, a between, a by, a denominator, and with any other aggregation.
# D34 (definition table json.field) A field of a JSON column's text (its json_fields, a list
# none) is a column of its table, after its own, named by its column and its path: the
# column's name, then each step, a key `.key` (no dot before a key opening the name or
# following `->`), or `["key"]` as JSON quotes it when the key is empty or holds `.`, `[`,
# `]`, `"` or `->`; a position `[n]`; a text read as JSON `->`. A name the table holds
# already, or two fields share, is none of theirs. Each row's value: the text parsed as
# JSON, read step by step from the root, a key of an object only, a position (from 0) of
# a list only, a text read as JSON only of a text that parses. None where the text is no
# JSON, a key is missing, a position is past the list's end, a step meets what it does not
# read (a key of a list, a position of an object, a text of anything else, a text that is
# no JSON), or the value is JSON null, an object or a list. A boolean is the text 'true'
# or 'false', a number its JSON text, a text itself. A number or a number written as text
# (kind number, or text marked numeric_text) is that text read as a number: digits with an
# optional sign, fraction and exponent, spaces around it allowed; None where it is none
# (n/a, '', 1,000).
# D35 (definition table measure.overall) A figure over every row of the question, or over
# those alike in the dimensions it keeps (`within`, NULL alike), is counted afresh over those
# rows, never from the groups' figures, its own conditions within them. It stands beside each
# group and makes none: the groups are those the other figures make (D9), and where the
# question asks no other, those of every row it reads, no figure's own conditions choosing.
# D41 (definition table top.rows) A top or an offset over the groups of one table's question
# picks rows of it when its breakdown holds the table's whole key (key_columns counted
# unique), each a dimension of the table's own column as it is (no join, bucket, range, unit,
# label or presence); `top.rows` adds the key's columns missing after the asked ones. A
# table with no key adds instead every column of it the figures read (each figure's column,
# its `by`, its expression's columns in order, a case's conditions' too, and for a parent's
# column the columns its first join leaves from), after the dimensions; rows alike in all
# of them are one group. Rows tied on the ranked figure are ordered by the key's columns,
# else by every dimension, in the ranking's direction (highest first unless top.lowest),
# NULL last, then the other dimensions ascending, NULL last: the cut is the same every
# time. Groups that are no rows keep D11's ties (any of the tied is right). Not defined over
# an inner query, across tables or a funnel (the plan does not plan it).
# D42 (definition table cond.stored_value) A value an exact comparison writes (=, !=, in, not
# in; a mapped value, D33) of a text column whose knowledge lists the values it holds
# (`values`), not a time column, names each listed value equal to it once both lose their
# trailing spaces (the pad of fixed-length text: no other character, none in front); one,
# several (a value stored with different padding: each), or none (the value as written).
# A row holds the condition when its value is exactly one of those named. A column of no
# listing, of another type or of time compares the value as written.
# D43 (definition table derive.rank) A row's place among the answer's rows by one of its
# figures (a base one, or one made of others but not a place), in the direction written
# (lowest: the lowest first, else the highest), among every group the question's rows
# make (D11: before compare, the first n per group, top and the rows shown) or those alike
# in the `within` dimension (NULL alike). A row whose figure has no value has no place,
# and is none of the others' n (the rows of a value). rank: 1 + the rows before it; dense
# rank: 1 + the distinct values before it; percent rank: (rank - 1) / (n - 1), 0 when n is
# 1; cumulative share: the rows before it or tied with it, over n; ntile of b buckets: the
# rows in order, those tied by the dimensions in order (ascending, NULL last), cut in b
# runs, the first n mod b one row longer than n // b (b > n: one row each). Two values are
# one, or one before the other, as D72 has it. Refused: no direction, a place of a place,
# of a text or a truth, an ntile of no buckets or buckets of another place, a place within
# the only dimension. An inner query's places are among its own rows (D20).
# D44 (definition table measure.decimals) A figure asked in so many decimal places is shown
# rounded to them, after every other definition read its value (the order, the first n,
# the places, compare, the figures made of it): rounded half away from zero as the decimal
# it stands for (held_rounded: a DOUBLE as the decimal its 15 significant digits write,
# 0.285 to 0.29; a DECIMAL exactly). A figure read as a share of a whole (shown_as_percent;
# a column read by its name, the first figure of that label) is shown as a percentage, its
# places two more of the fraction (one its writer names a percentage too, where what it divides
# makes it one: core/query/named_percentages; no figure here is named so). Refused: an inner
# query's figure (read again, never shown), a figure of text, a day or a time (a first, last,
# least or most of one, or the bucket before of one), a label (D39).

# D45 (definition table roster.every) A breakdown not by time asked to fill shows every one
# of the things it is by: the rows of the table that registers them, which is the
# breakdown's own table where its column is that table's one key; else the one table
# whose row an N:1 join on that column alone names (two such tables: refused); else the
# breakdown's own table, whatever its column holds in any row a thing, but for a column
# that names rows of another table (an identifier, part of a relation's key) and tells no
# row of its own: those there are is in no list it holds (refused). Of that table are
# kept the rows its rules keep and each question condition about them holds on: one on its
# columns or on those of a row it refers to in turn, reached as the breakdown reaches it, or
# on the column of the referring rows that names it; of the counted rows' own table without a
# key of it, only one on the breakdown's own columns. Two references are reached alike where
# some chain is one either may be read by: the one it names, and for one that names none each
# of those that are one relationship (D50); so two that each name another are not, whatever
# rows they reach. Several breakdowns asked for every one are by the things all of them may
# be read to be of. The period, a figure's own conditions and those of the counted rows say
# nothing of which things there are. Every other breakdown is read on the same row. A thing
# no counted row is of holds what a group of no row of a figure does (D6), or, asked to be
# left empty, a value in none of its figures (one that some figure counts a row of holds what
# D6 says in every other); a row of the table of no value in any breakdown is no thing, and a
# group of no registered thing stays, but one of no value (or an empty text) in every breakdown
# whose counted figures have none: it is no row, of what is made of the groups either. A row of
# the table whose own column holds a kind the
# breakdown leaves unlisted is no thing either; it says nothing of the counted rows.
# Over an inner query (D20) the outer breakdown is the inner one it takes, the inner
# conditions the question's; an inner query asked every one has a row of each, which the outer
# question reads again as any other. Not defined: beside a time bucket or a breakdown of anything
# else, a condition partly about the things, or on any other column of the counted rows
# where the things are their own values (the servers of one game, or the logins of it?), a
# rows_in tying them, no figure; by a date with no time bucket (refused: D13's calendar).

# D46 (definition table measure.when_missing) A figure asked to be unknown where a value is
# missing: of the rows it counts (its own conditions, period and rows_in on them), one
# whose column holds no value, or whose number computed on the row has none, leaves the
# group without a figure, as none of its rows holding a value does (D6). No row at all is
# not a missing value: a sum of none is as D6 says. A share and a running total of it are
# refused (one group unknown leaves the whole unknown); a ratio, a difference or a sum of
# two figures of a group is empty where it is. Of a sum, an average, a least, a most, a
# middle (D70) or how far apart (D52) of one column or one computed number. A count of rows
# reads no value of theirs, so none of them is missing: it is the count it is. A count of a
# column's values or of its different ones, a figure with a denominator and an average over
# every row are not covered.

# D47 (definition table derive.formula) A figure computed from several of its group's: each a
# base one (an aggregate or a metric, over the group's rows, over every row or moved in
# time), a number, or two of these combined by + - * /, as the formula writes them, each read
# as a fraction. It has no value where one it reads has none (D6: an empty cell either way),
# nor where a divisor comes to 0. No figure is added up again over groups, so an average or a
# count of different subjects is read as any. Refused: a formula of a text, a day or a time. A
# figure made of others is read as D58 says. With no order asked the rows are first by it, as by
# a figure of two; an inner query's is read outside as a number (D20).

# D48 (definition table expression.elapsed) The time from one moment of the row to another is
# a number of the row (D33), below 0 where the end is first: a whole number of days, of the two
# dates, whatever the hours; of months or of years, of the two dates too: the most of them that
# can be put on the earlier without passing the later, one from a 31st ending in a shorter month
# on its last day, one from a 29th of February on a 28th (back from the later, as many below 0);
# hours, minutes or seconds by the clock with the part of one left over (90 minutes are 1.5
# hours), or `whole`, that part dropped either side of 0. A moment is a column's (the row's own,
# or a parent's it reaches N:1), one day, the day the question is asked of (TODAY here, the same
# for every row), or one of several: the first in their order that has a value, the latest or
# the earliest, which is none where one of them has none. No value at either end, no number.
# Refused: a column that is no date and no time, a unit under a day of what holds no time of day
# (a DATE, a day), and one moment as both ends.

# D49 (definition table agg.first_last) A first or last value is one row's. Where the order is
# part of the table's counted key, every row alike in it differs in the rest of the key: a group
# holding several of those (who the rows are of, a time beside the order left out of it) has no
# one value, refused. A group holds one of them where what it is alike in is it: a breakdown by
# it, a condition picking one, its row read N:1, or a name of it. What nothing says divides
# them, or not, is read as any value there (D22's ties).

# D50 (definition table path.same_rows) Several shortest chains of N:1 joins from one table to
# another are one relationship where the knowledge says they reach one row (same_rows). A fact
# of it names chains between its two tables, by their joins' ids, each with what it read (its
# joins' columns, the parents' conditions and the days, as one digest): a chain whose joins
# read something else now is none of the fact's. A chain that holds one of them, its joins in
# a row, is one with the chain that holds another of them there, and so on from one to the
# next. A chain that meets a table's rows of a condition alone is one with no other, unless the
# table is a dictionary, whose condition names the group of codes. A question that names no
# relationship is read by any of the shortest where they are all one: here by the last found,
# by the plan as it chooses, so a fact that is not true of the rows makes the two differ. Else
# it is ambiguous, whatever the rows hold. What it is read by never says which was meant, so
# where a definition asks whether two references follow one relationship (D45), one that names
# none follows each of them.
# Rows elsewhere (D8, definition table rows_in.tie): where several joins of a table hold their
# subject's own key, its rows are tied by the one of them the question names, wherever a `via`
# of it starts so, else by any of them (here the last), where they are all one relationship and
# every row the fact was read over reached its subject: one that did not is still of whom its
# key says, and the fact says nothing of the keys of rows that reach none. Where a fact does not
# say over how many rows it was read (0: whoever asks sees a part of the data), whether each did
# is not known. Not so, or two of them named: whose rows are asked about is not known, refused.
# The two tables name their subject by the same columns of it, whichever those are: what one
# holds is compared with what the other does, and its code is never its id, so by different
# columns nothing says whose rows they are, refused; as is a date picked among such rows (D23,
# definition table point.pick). But two columns, one of each table, measured to hold the same
# values are compared as they are: there its code is its id (as of a funnel's steps, D7).
JOIN_CONTRACT = "raw-equality-v1"  # how the values of two columns meet, said in the digest

# D51 (definition table held.things) A definition held may be of the many rows each thing has.
# A condition on the things is that each has, or has not, such rows elsewhere (D8, D29), and
# the thing's own condition where it has one. Said where all that is said has to hold (of the
# question, of one figure, in an all_of there), it keeps those things; alone in a none_of,
# where it is of one such table's rows and nothing else, it keeps the others, those of no row
# among them. Anywhere else (of several of which one is enough, left out with another, a
# branch's) a question has no words for it: refused. Which days the rows are of, where the
# definition leaves it open, is all of them in a question that names no day; in one that does,
# what it says beside the id (`within`), and refused where it says nothing. The question's days
# are its period's, and every one where only a breakdown by time tells them apart: said by
# anything else (a condition, a window, the days of other rows), they are not covered. A number
# made of each thing's own is, in each of the question's groups, each thing's own number over the
# rows the question asks of (its conditions, its days, its rows elsewhere and what is said beside
# the id) and then the number of those. Beside it stands only what is computed of it.

# D52 (definition table agg.spread) How far apart the values of a figure lie: the square of how far
# each is from their average, added up and divided by how many values there are (var_pop) or by
# one less (var_samp), or the square root of that (stddev_pop, stddev_samp). The values are those
# an average reads (D33, D46): a column's or one computed on each row, of a number type, a row
# of none left out. No value, no spread; one value alone lies 0 from itself, and tells nothing of
# the values it would be a sample of: no var_samp and no stddev_samp. No group's is made of its
# parts' (D11, I5): each is of the rows it counts.
SPREADS = frozenset({"var_pop", "var_samp", "stddev_pop", "stddev_samp"})

# D55 (definition table order.asked) A question may order its rows by several things: by the
# first; those alike in it by the next; those alike in every one of them as the breakdown's keys
# put them (D11). A measure is highest first (`lowest`: the other way); a dimension by its values
# as SQL orders their type, the ranges and labels of a breakdown by their places (D21, D38)
# (`descending`: the other way), the labels the groups' figures give them (D39) by theirs, as they
# are written (`lowest`: the other way). No value is last either way. A place counted within a
# breakdown is asked after that breakdown (D11) unless the question orders by the breakdown itself,
# before or after it. A figure another follows is compared as the answer shows it (D44): of rows
# showing one value the next decides; the last is compared by its value before it is rounded. The
# first n (top, offset, n per group) are the ones of the ranked figure's values before; the rows it
# finds tied are taken as the question orders them after that figure, where it orders by it the same
# way, and only then as D11 and D41 say.

# D53 (definition table expression.rounded) A number of the row may be brought to a multiple of a
# unit before anything is made of it: down (what is over it dropped, whichever side of 0), up
# (what is over it counted as a whole one, away from 0) or to the nearest (half of one away from
# 0). It is read as the decimal it stands for first: of a DOUBLE its 15 significant digits, and
# of any 12 places after the point, half away from 0. What comes of it is exact, a DECIMAL of the
# places its unit has. No number, or one of more digits than a DECIMAL holds, no value.

# D73 (definition table expression.applied) A number of the row may be put through a function: its
# logarithm to base e, 10 or 2, e to it, its size without its sign, or it to a power, a number or
# one of the row's own. There is no number where the function has none (the logarithm of 0 or of a
# number below it, a number below 0 to a power that is no whole one, 0 to a power below 0), where
# it comes past every double, and where it is of no number. Without its sign a number is of the
# kind it was (a whole one, a decimal of its places); any other function's is a double.

# D54 (definition table period.parent) A period may be named on a date of another table, one whose
# row each counted row belongs to (N:1, by the one relationship there is (D50) or the one written:
# the lines of the orders paid in June). A counted row's day is then that row's: one that belongs
# to no row, or to one of no date, has no day and is in no period. Every partition of the counted
# table is read, as for a period on any date (D4). Its own dates still group its rows (D12): a
# bucket of one is of its own column, and the calendar of no period on another date. Beside a
# figure of the table the date is of, a table is counted by its own date (D12), and by that one
# only where it has no one date of its own (none, or several and none of them said) and one way
# there, or where the way there is written for it: the way named with the period's date is said of
# the rows of the table it starts from, whatever dates they have, and of no other's. A bucket of
# that date then groups them by it too, a group like any other and the calendar of no period; one
# of another date is of none that both are read by: not covered. A group no counted row is of is
# read as D6 says, covered where the data of both tables, the counted one's and the date's, holds a
# day of the period. Refused: a metric or a denominator of its own date (D18), a table no way leads
# to, two ways and none written, the rows of a daily snapshot (a day's state), a funnel's steps, and
# a table on the way that is read on its newest partition alone (D30), unless that holds every row
# of it there is (a dimension's or a dictionary's) and the date is not the partition's own, one
# value there.

# D56 (definition table rows_in.made) What a subject's rows elsewhere come to (D29) may, in a
# definition held, be made of figures: each an aggregate as a measure's is (D33, D52: of a column,
# or of a number computed on each row) of those of the subject's rows its own conditions keep. A sum
# or a count of none of them is 0, for the subject has rows there (D6); any other figure of none has
# no value. The number is made of them as a formula makes one (D47), so there is none where a figure
# has no value or a divisor is 0, and none compares so with anything. It is compared at the 15
# digits a double holds (D72): 7 of 100, times 100, is not above 7. A subject of no
# rows there is none of them, whatever the limit (present=false keeps it). Whose a row is may be
# said by the row it belongs to (`by`: the lines of an order, by the order's customer): a column of
# that row which is the subject's own key, or which a relation to that key is by. A row that
# belongs to none, or to one that holds none there, is no one's. Refused: a `by` that says no
# subject's own key; over several days of a snapshot any figure but the least, the most and how many
# different ones (its state once a day, I8); a column or a `by` read from a daily snapshot on its
# newest day, where the rows are read in days of their own (D30).

# D57 (definition table across.via) Of figures of several tables the question's breakdowns and
# conditions are each read from each table's own rows (D12). A way named to one of them (via) is
# said of the rows of the table it starts from. Where that is another counted table, whose rows
# would be read so with no way named (it is the one relationship they have there, D50), it says
# nothing of these: they reach the column by the one relationship they have to it, refused where
# they have several or none. Where it had to be named, because they have several there or a nearer
# one, it says whose the column is, and of a row that belongs to one of theirs it is that one's: by
# the country of the client who sent a parcel, a scan is of the client who sent its parcel, whoever
# scanned it. What is left of the way is read from these rows' own table where it is on the way,
# else from the first table on it they lead to by one relationship. It says nothing of them where
# there is none, where they lead to it only by way of the row of the column's table they have
# themselves (a client's visits, whose last parcel is another matter), or where the column is of
# their own table. Whatever other way these rows have, a way that goes by a code the question itself
# breaks its rows down by, or keeps them by, says of these what that code says of them, where one
# relationship leads them to it: the depot that took an order, by its code and by its name, is of a
# shipment the depot that took its order, wherever the shipment goes. What is left of the way from
# there is theirs. It says nothing new of rows that come to the same row of the column's table
# without it, by the same values: their own row (by an order and the kind of its receipt, a receipt
# of an order no row holds is still of its own kind), or the one a code of theirs names that is that
# code already. A way from a table no figure counts comes after the one relationship the rows
# have to that table (definition table path.from_elsewhere): the branch of a customer is, of an
# order, its customer's branch. It is refused as ambiguous where they have several, and as no
# row's where they have none. So does each way of a definition placed (held), which is of its own
# table's things whichever rows are counted; of one a person chose from another counted table's
# rows, these read what is left of it from the first table they lead to. A figure's own conditions
# and the numbers it is made of are read from its own table's rows, by the ways they name; the ways
# of the period's date (D54), of a window and of rows elsewhere are asked of every table counted,
# refused where one of them has no such way.
# A column that names a thing for the rows of its table (the one column of their N:1 relationship
# to it) is, of the rows of another that do not reach that table, the code they name the same thing
# by: the column of the row the thing is reached from, their own where that is one step. It is read
# as it is written: a code the thing's table has no row of is that code still, for the rows of every
# table counted, and never no code (the thing's own key, asked by its name, is its row's: none where
# there is no row). Where they name the thing in several ways that are one relationship (D50) it is
# the thing's own key, read through them; in several that are not it is refused. The codes of one
# thing in two tables, asked to be two values, are one column of each table's rows asked to be both:
# refused, as two of one table are.
# A default filter (definition table scope.default_filter: the asker's own scope, such as their
# company, said by a column of each of several tables; `defaulted`) is one scope with a share of it
# on each table. Rows of a table with a share of its own are held to that one alone: read through a
# relationship, another table's would keep only those of theirs that lead to a row of it in scope.
# Rows of a table with none are held to every share they reach. Where they reach none of them,
# whose they are is not known: refused. The rows of one table asked about alone are held to all.

# D58 (definition table derive.chain) A figure made of others reads any figure of its row but a
# label (D39), and so one made of others in its turn: each is made before what reads it and read as
# the row holds it. The difference, the sum, the ratio or the change of two, and a formula (D47),
# have no value where a figure they read has none or a divisor comes to 0, whatever those are made
# of: a share, a place (D43), the bucket before. An amount is a counted figure that adds up (§3),
# the sum or the difference of two amounts, the bucket before of one or its running total; a sum
# reads two amounts. A share and a running total add their figure up over other rows too: it is an
# amount made of counted ones by sums and differences alone (what the bucket before held of a group
# with no row now is in no row's total). No ratio, change, formula, share, place or moving average
# is an amount. Along time (D10) is read a counted figure or one computed of its row's counted ones
# (their difference, sum, ratio, change or formula, one on another): in each bucket read, a
# lookback's too, what it comes to of the counted figures of that bucket, which is covered for it
# (D6) where it is for every one of them. One made of another read along time, of a share or of a
# place is read along time no more: refused. With no order asked the rows are first by the first
# figure of two or of a formula that no other such figure is made of (the ratio, not the sums it is
# made of). Where there is none and the first figure is a column's greatest or least value over
# every row of its group, they are first by the first number worked out on each row, by an
# operation, a case, a root, a rounding or a time between two moments, and taken over every row
# the same way (definition table order.computed). A difference, a ratio, a change and a moving
# average are computed of numbers, as a formula is (D47): of a text, a day or a time each is
# refused. Refused too: a figure that comes to
# itself, by however many others, and one made by more than DERIVE_STEPS of them one on another.

# D59 (definition table spine.beyond) With no period the calendar is of the days the figures'
# tables were measured to hold (D9), whichever of their dates the buckets are of, and a row may be
# of a bucket outside it: dated by another column than the one measured, or written since. It
# keeps its bucket. What is read along time (D10) is, from any row, the bucket just before (a day,
# a week, a month or a year), never the nearest row before: outside the calendar the figures of the
# group's rows in that bucket, and where the group has none there, nothing (no 0, and no part of a
# moving average). A bucket outside the calendar that rows are of is covered (D6) for the tables
# the calendar begins with: their data begins before the day measured. A figure whose own
# conditions keep none of its table's rows in a bucket counts 0 there, measured or not. A metric's
# own filters are such conditions, and take no bucket away. A running total is of the rows up to
# its own, on the calendar or not: a bucket outside it that no row of the group is of is none of
# them, and adds no 0 where nothing before it holds a value. The buckets the question's conditions
# leave out are none anywhere (D9): what is read back passes over them.

# D60 (definition table cond.one_row) A condition may keep one row of each thing: of a table's
# rows alike in every column that says the thing (`each`), the one latest by a column (`by`), or
# the earliest. It is picked among the rows the table is counted by: its rules come first (D3), and
# of those left only the ones that hold the condition's own conditions (`among`) can be it. What
# the question asks of a row, its conditions, its period and a figure's own conditions, is read of
# the row once it is picked, and never changes which it is: the bookings of March are those whose
# last version is of March. A row of no value in `by` is picked only where none that can be the
# thing's has one. Rows alike in it are put in order by each next column (`then`), its own way, a
# row of no value last, and then by the columns the table was counted to hold one row of each of
# (its key, else the first other such set), the way of `by`. Those still alike are each as right,
# one for the whole answer (D22's ties).
# Where nothing says which row it is (no `by`), any of them is: the condition says that a thing
# counts once, and the row is picked last. It holds of every row that can be a thing's, so a column
# `among` holds to one value is asked for no other of the same row: refused, as two conditions are.
# A count of rows is then one of things: of the rows that hold all the question asks of a row (its
# conditions, its period) and all the figure does, each group of the breakdown counts those alike in
# `each` once, and a count of a column's values the things with a row that holds one. A thing with
# rows in two groups is counted in both, so the groups may come to more than the whole. Such a count
# adds up over groups (D58, a share, a running total) only where every column of the breakdown says
# the same of all a thing's rows, and with another of its group (a sum) only where all the figure
# asks by itself does, that the value it counts is there included (a window of its own is taken not
# to). Several such conditions of things said by the same columns are one, whose rows hold the
# `among` of each.
# Any other figure is of a value of the one row. So is a count under a condition that a row need not
# hold (an alternative, a complement, a case, a label), which asks whether a row is the one. Both
# are told only where all that is asked of a row besides (what a case or a label chooses by and
# whether the value counted is there, too) says the same of every row that can be a thing's: a
# column of `each`, one that `among` holds to one value, or one of the row such columns lead to. The
# row is then the one of the least key, one for the whole answer, and of a table counted to hold
# none, refused. Where something tells a thing's rows apart there is no such number, nor is there a
# count under conditions of several things at once, nor where the row is one that the counted one
# reaches: left to another path. Of the rows a subject has in another table (D8) the same, a subject
# a group of them.
# A span of time read along a column the rows are put in order by has two readings, the state at
# its end (the last of the rows up to it) and the things whose last row is in it: the question's
# period, a time bucket, a window or a rows_in's own days on it are refused, never read as one of
# the two. A row of no value in a column of `each` is of no thing.
# Its second reading is asked for by name (`as_of`): the state of a day. The rows that can be the
# thing's are then those of a day in `by` no later than the last of the question's period (a row of
# no day is not known to be); the period is asked of nothing else, and its first day is not read.
# With no period every row can be, as without the word. The question has one period and it is of
# the state alone: every row its figures count is one kept so, and then any other row may be asked
# for so as well. A day's state asked for besides (`time_sense`, D29) is that of a period of one
# day, where it is not D83's. A time bucket is of several ends: refused as above. Not covered: a
# state asked where a row counted need not be it (but what things are graded by, D83), a figure of
# other rows beside it, or anything else the period is read by.
# It is a condition on a row as any is (D36), of the row's own table or of one it reaches N:1, and
# has three values: a row that is not picked is another row of its thing, one of no thing is
# neither, and no more is one that reaches no row of the table, or one its rules leave out. A
# group holds by Kleene's AND, OR and NOT, every other condition as true or false as it is, and a
# row it is not known of is not kept, by a none_of neither. Not covered: a table of dated
# partitions (which of its days the thing's rows are of, D4 leaves to the question), and a
# condition of `among` on another table's column.
ONE_ROW_WAYS = 64  # how many ways of taking rows alike are tried

# D61 (definition table date.part) A part of a date is a column of its table, beside the date
# itself. Each date or time of a table (a DATE, a TIMESTAMP, a text of the time role) has `date`
# (its day, written YYYY-MM-DD), `year_month` (YYYY-MM), `year`, `quarter_of_year` (1 to 4),
# `month_of_year` (1 to 12), `day_of_month` (1 to 31), `days_left_in_month` (0 on its last day) and
# `day_of_week` (1 Monday to 7 Sunday), each named by the date's column, a dot and the part; one
# that writes a time of day has `hour_of_day` (0 to 23) and `time_of_day` (HH:MM, what is past the
# minute dropped) too. A name the table holds already is its own column's. The day is the one its
# time buckets are of (D1), as its rows write it: no zone is moved. The hour of a time that says its
# zone (a `Z`, an offset, a TIMESTAMP WITH TIME ZONE) is not the hour people there say: not covered.
# A row of no date, or whose text writes none, has no part, and is read as any column's row of no
# value (D2). A text writes a time of day in the two forms of a time alone, by a clock of 24 hours
# (0 to 23): a day with nothing after it, with a zone or with words after it has no hour, and never
# midnight's. A part is compared with what it can be and nothing else: an hour 24, a day of the week
# 0, a month written 2026-3, two ends of which the first is the later (22 to 6), are refused.
# A part that is not of the time of day tells days apart, and what is asked of the days of a table
# is asked of all of them (D4): with no period every partition is read, as where a time bucket is of
# them, where the days are asked by a part of the table's dated partition, or of any own date of an
# event table: a condition compares it with what is written (the question's, a figure's own, one a
# number is chosen by), a breakdown is by it, or a figure counts how many different ones there are.
# So is every partition of the rows elsewhere (C4) asked so, by a condition of theirs or by what
# they come to for each subject (three different days). A part that says something of the row
# asks no day, and is read of the rows it is of: one shown in a list, compared with another date of
# the row, or added up as a number. A daily snapshot holds the same things again each day, and is
# read so only where the days are asked by the question's own conditions (of nothing else in the
# same one, but that day), by its breakdown or by every figure: asked in part, not covered. Nor is
# a part of the day of a parent met on its newest partition (D4), which is of that day alone.
# A daily snapshot's count is of one day (D5, D28): the newest taken, of the days that hold those
# conditions on the snapshot's day, the question's and the figure's own. Of a breakdown by a part of
# that day (but beside a bucket of the day itself), or of a condition that reads one beside
# something else, no one day is told: not covered. A subject is counted once whichever of its days
# are read, so of several days (D16) its groups are not added up. A bucket of the snapshot's day it
# was taken in only on days those conditions do not hold on is one of no data (D6).
# A bucket none of whose days hold the conditions on the parts of its date is none (D9), as of those
# on the date. Beside a breakdown by a part of the bucketed date, no figure is read along time and
# no bucket is filled: not covered.

# D62 (definition table cond.thing_rows) Among the conditions on a row may be one that asks of the
# thing the row is of, its subject, what a rows_in asks (D8): that it has, or has not
# (present=false), such rows in a table, or rows there that come to so much (D29, D56). It stands
# wherever a condition on a row does (D36): as one of several of which one is enough, in a none_of,
# of one figure alone, and in a breakdown's labels (D38), which so put each row in the class its
# thing is in. What a thing's rows come to is of all of them that the condition itself reads (by its
# own conditions and its days), never of those the question keeps besides, and whose rows they are,
# where it does not say, the two tables alone tell (D8: the nearest thing the rows of both are of),
# never the columns the question counts or lists: the class of a thing is the same whatever is asked
# of its rows. The limit is on the number D56 makes, of one aggregate of a column too. A thing of no
# rows there has a count of 0 and no other figure, so that present=false of so many or more is what
# keeps those of fewer, and it is in no class told by another figure. Of a row of no thing (a key
# with a NULL, D8) nothing of the kind is known: a group holds by Kleene's AND, OR and NOT, as with
# the one row kept of each thing (D60), every other condition as true or false as it is, and a row
# it is not known of is kept by none, a none_of neither. It has no label where no branch holds of
# it: `otherwise` is of the rows every branch is known not to hold of. Not covered: of the rows of
# an inner query (D20), of those another table's rows are chosen by (a rows_in's, a picked date's),
# in the steps of a funnel, in a case a number is chosen by, or beside every one of the things of a
# list (D45).
# D63 (definition table thing_rows.bucket) What it asks may be of one day, week or month of the
# thing at a time: of its rows there whose `date` is in the bucket (`grain`) that is `after` buckets
# after the one of the counted row's own date (`of`), the same one with 0. What they come to is then
# of those alone: a thing is in one class in March and may be in another in April, and a row is in
# the one of its own month. Every row there is read, whatever period is asked: a period keeps the
# rows counted, and a month it begins or ends inside is a whole month still. A row there of no date
# is in no bucket, and of a counted row of none it is not known. A daily snapshot's state would be
# added up once for each day of the bucket (I8): refused, but for the bucket of its one day. Not
# covered: a range of days (D19).

# D64 (definition table cond.moment) A condition may write a time of day beside its day (from
# 2026-07-31 09:00 to 18:00). It asks a TIMESTAMP, or a text of the time role, for the moment it
# says, and what the row writes is read as one too: they are never compared as text.
# What it writes is the time the column's own clock shows, with a blank or a T between, to the
# minute, the second or below (what is below a microsecond is dropped, of both); or without marks
# (20260731090000, a day 20260731). An hour 24 is the next day's midnight. A day beside a time in
# a range is a whole one (§2.3): the range starts at its first moment, or ends with its last. In a
# list of times one is not covered. A Z says UTC's, as which a time of no zone is read. One with
# an offset from UTC is another clock's: moved to UTC where the column's times say their zone (its
# type, or a value it was seen to hold), and refused where they say none, for no one can tell how
# far apart the two are. What no calendar or clock has is refused.
# A text is read in the one form its values were seen to be written in, with marks or without: a
# day and a time by a clock of 24 hours (0 to 23), a blank around them or a Z after. A row's text
# that is none (a day alone, one with a blank, a T, a zone or words after it, a time with an offset)
# is a row of no value: neither before a moment nor after one, and one of those a complement keeps
# (D2). Asked of a text, a range each end of which is its day's first moment (00:00:00, where it
# starts or where it ends before) or last (23:59:59, or that in nines, where it ends with it) is one
# of whole days (§2.3). Any other is refused of a text of days alone, and is not covered of one seen
# to write several forms, another or none.
# Days are asked of a text for the day it writes first, whatever comes after: a text of a day alone
# is of it too, and one of no day is a row of no value, which a complement keeps (D2). A question of
# no period that writes them once with their times (between a day, or its 00:00, and a day, or its
# 23:59:59; the times with marks and no offset) asks them as its period, as it does a key's day
# (D4a): days of no data are no value and never 0 (D6).

# D65 (definition table held.anew) What a definition held asks of each thing may stand as one of
# several conditions, in a complement, or in the classes it names (D62), and it may be told anew of
# each day, week or month of the thing (D63: graded anew each month). Of which of them a counted
# row asks it such a definition does not say (`of` is not written). Where the rows counted are the
# very ones the thing is told by, it is that of the row's own day there (`date`), by whichever date
# the question reads them. Of the rows of another table it is that of the date the question reads
# them by: its period's (D54: of the row each belongs to, too), a metric's own (D12), else the one
# date they have. Whose month is asked is not told, and it is not covered, where they have none,
# where the question reads them by two dates or groups them by a bucket of another than it reads
# them by, and of the things themselves: the day a machine was bought is no month it was graded in.
# A question that names no day and tells none apart (D51) says of no month which is asked: refused.
# Where a definition says no days of the rows it asks of, those are said beside its id as beside a
# condition held (D51: `within`), beside a breakdown by its classes too, and what another definition
# is told by it says of none: not covered. The rows of one class it names are those that meet that
# class's condition and are known to meet none before it: of the rows of no thing, on which nothing
# asked of one is known, none.

# D66 (definition table rows_in.own) Rows of the counted table itself (D8) are asked of someone who
# can have several there, never of the row alone: a column that names one row each names nobody
# with another, and asked by it whether there is a row a month later, or are two or more, every
# table answers 0 (decided). Such a column was counted to be one over the whole table: its verified
# key alone, or one counted unique. Of a table read by its newest partition, where a key is counted
# in that one alone, it is an event's own number: its key less its day, the one column the analysis
# says a row is told by. Whose the rows are, in turn:
# - the table the question states (`subject`), where it is another (D8);
# - whom the identifiers of the row name that the question counts or breaks down by, but for the
#   columns above: each by its value, whether or not a table of them is known, and by all the
#   columns of a relation it is only a part of (a bunk's number in its hut);
# - where the question names nobody so, the only one the rows are known to be of: the one parent
#   an identifier of theirs refers to (a code they hold, of a region or a kind, is many rows' and
#   says of none whose it is), or whom the key of a daily snapshot, less its day, names.
# Two, or none, are nobody told: refused. The table itself stated is whom that key of a daily
# snapshot names, else whom an identifier does that a figure counts, else one the answer is broken
# down by. A relation of the table to itself says of nobody whose the rows are: alone, whether the
# rows meant are those that refer to the counted one or those that refer to the same one as it
# does is not said, and it is refused as well; beside another, the other says it.

# D67 (definition table moment.counted) The day a question is asked of (D48's `today`) may be
# counted from by the calendar: the first day of the week (a Monday), the month, the quarter or the
# year it is in, and from there so many months on, or back where they are below zero: the same day
# of that month, or its last where it has no such day. "In the last three full months" is from the
# first of the month three before this one to before the first of this one. It is one day, the same
# for every row, wherever a moment is one. Nothing else is counted from: refused as it is written.

# D70 (definition table agg.median) A median is the middle of the values its rows hold, a row of
# no value left out and equal values each counted: of an odd count the middle value, of an even
# count the mean of the two middle values; of no value, none (D6: over no rows, none). Exact of
# whole numbers and decimals (a decimal of one place more than its values at most); of a double
# the one nearest the mean of the two, at every size (the smallest above 0, the largest). Never
# one value estimated. It is one wherever a figure stands: along time, over every row, of a day's
# state, of an inner query's rows (D20), of a subject's rows elsewhere (D56), of the time between
# two dates, and unknown where a value is missing (D46). A percentile (p90, p95, p99) is not
# covered.

# D71 (definition table days.said) With no period, conditions may say the days of what happened as
# a period does, and the rows are then read as over one: on every partition of an event table, never
# on its newest alone, where those of other days are not. Pruning changes no value (D4). A condition
# says a day where it compares one date of the row, or a part of it that tells its days apart (D61),
# with what is written: a day, one of several, those from a first to a last, from one on, up to one,
# any but one; in an alternative or a complement too. The date is the row's own, or that of what
# happened that it is a part of (the order a line is of, D54); the day a member joined is no time of
# what the member did. Whether there is a date (NULL, or a blank text for none), and two dates of a
# row compared, say no day.
# Those the question asks of all its rows say it for every figure of the table, and so does a
# breakdown's label. Else each figure says its own, by its conditions or by one its number is chosen
# by. The groups of a breakdown are then of the rows that hold, for any of the figures, its
# conditions of such dates and nothing else (§2.3 rule 1's exception), where each has one; else of
# all the question's rows. Rows elsewhere (C4) are read so by their own conditions, or by those of
# what they come to for each subject: of the days of any of these alone. A daily snapshot is read
# beside rows of such days as over a period (D30). A table that holds its things whole in each
# partition (a dimension, a dictionary, any that is no event's), and a daily snapshot, stay on the
# newest whatever days a condition keeps: each thing would be counted once for each of its days.
# Not covered: a figure that says no day, of the newest partition (D4), beside one of the same table
# that does; so too rows elsewhere, or a funnel's step table, of one day's rows (any partitioned
# table but a dimension or a dictionary), beside rows whose days are said; rows elsewhere of a table
# with a date (but a dimension or a dictionary), asked of the question's days (C4) and of none of
# their own, beside a condition of the counted rows that says a day, whatever partitions either has;
# the date of a parent met on its newest partition alone (D30); a gap (D13); and a figure, or rows
# elsewhere, of days that such a table's data has none of, every one after its last or before its
# first (of a date measured from its partition, as far beyond them): nothing of them was counted,
# which is no 0 (D6), and a period of them says so.

# D72 (definition table compare.digits) Two numbers compare as what they come to, never by the last
# binary digits their steps left. A number worked out in doubles is, wherever it is compared, the
# decimal its 15 significant digits write (what a double holds of any decimal), and so is the number
# beside it: 0.1 + 0.2 is 0.3, tied with it and not above it. So read, no two numbers change places
# (they are apart as they were, or one), and what is one with another is one with all it is one
# with, as no margin allowed would have it.
# Worked out so is an average, a sum or a median of doubles, an average of decimals (read as
# doubles), a spread, a formula of figures, a quotient, and a sum, a difference or a product, of
# which a part is no whole number (of decimals alone these three are decimals), a root, a power, a
# logarithm. Compared as they are: whole numbers and decimals, exactly, at every size; a double the
# data holds, and the least, the most, the first, the last or the one before of some; and what one
# quotient of two whole numbers is (a ratio of counts, a share of a count, an average of whole
# numbers, a percent rank), or the root of one, the double nearest to it: one number is one double.
# It is so of a place (D43), of the first n asked and of what the rows are ordered by next where
# two are tied (D11, D55), of a compare and the condition of a label (D39), of a number of the row
# compared (D36), of an inner query's figure where the outer question asks it (D20, D31), and of
# what a subject's rows elsewhere come to (D29, D56). What is shown is the number as it was. Rows
# of which no first n was asked stand in the order of their numbers as they are: two that are one
# here may be shown either way round.
# What is lost is not made up: of two near numbers taken one from the other fewer than 15 digits
# are left (1 - 0.9999 is 0.00009999999999998899), and it is compared as that. So is one amount
# added up of a thousand rows in one order and in another, whose steps may leave more than the 15th
# digit, and a number of no end (3/7) of which that digit is written either way.

# D74 (definition table date.chosen) A date may be chosen among two to eight of a row's own, named
# where a column of their table is: `first_of(a,b)`, the first of them in that order that has a
# value; `latest_of(a,b)` and `earliest_of(a,b)`, the latest and the earliest, none where one of
# them has none (as D48 chooses a moment). It is a column of that table then, of the time role: a
# time where all of them are of one TIMESTAMP type, and else the day, each read as its rows write it
# (D1). What is said of a date of the table is said of it: a period, a bucket, a condition, an
# order. It is none of the dates the table holds: where none is named, one of those is meant (C3b).

# D75 (definition table measure.given_in) A column of numbers may be kept in one unit and given to
# readers in another, one so many of the other whatever they are of (the cents of a till, given in
# dollars). A figure said to read a column so reads each row's value of it as it is given wherever
# the number of the row is made of that value: exactly, of a whole number or a decimal where the
# one unit is a power of ten of the other (12345 cents are 123.45 dollars), else as D33 divides.
# What only chooses rows or puts them in order reads the value as it is kept: a condition, the
# figure's own or a case's, and what a first or a last is told by. A breakdown said so is by the
# values as they are given, and the edges of its ranges (D21) are in that unit. Not covered: a
# figure that reads no such number (a count), one whose values are a text (a list), a column it
# does not read.

# D76 (definition table rows_in.naming) A row may name another row of its own table: the slip a slip
# takes the place of, the person somebody reports to. Rows of the counted table asked for (D8, D66)
# of no days, no period of their own and nothing they come to, of the row itself (the table stated),
# or of nobody and on no condition of them (each row would be such a one itself), are then the rows
# that name the counted one: by the one relation of the table with itself, of one column, every
# row's, to a key that names one row (D66). A row that names itself names no other. They are read of
# every day, whatever is said of the question's period (`within`), and by the conditions asked of
# them. Two such relations, or one of several columns, do not say by which: refused, as where there
# is none. A table some of whose rows are never counted (D3) is not covered: whether one of those
# still says that another was replaced, its rule does not say. Asked so (the table stated) of rows
# of another table, each of which belongs to one of it (D8: the lines of a slip), it is of the row
# each belongs to: the lines of the slips a later one took the place of. A line that says no slip
# is of neither (D8). Where no row of the table names another, it is whether that slip is there.

# D77 (definition table across.of_parent) A bucket of a counted table's date reads each other figure
# by a date of its own table (D12). A table that has no date, each of whose rows belongs to one row
# of the table the bucket is of by the one way there, is read by the date of that row: the fees of
# the orders by the month their order was paid, beside the orders of each month, as they are where
# they are asked by themselves. A fee of no order, or of an order never paid, is of no month. A
# table of several dates, none of them said, is not read so (which of them is meant is not known),
# nor one whose way goes to a table kept by the day (it is met on its newest day alone). A calendar
# over it (a fill, a figure read back or added up along the bucket) is not covered.

# D78 (definition table path.of_many) A join under a condition may lead back to the rows that belong
# to one of its own: from a driver to the driver's trips, by the columns each trip names its driver
# by, among which the express one is single. It reaches one of many, and which the condition says.
# A path not named (the shortest there is, D50) takes no such join: what is asked of the trips of a
# driver is asked of them all, by a condition on rows elsewhere (D8) or of the trips themselves.
# Named (via), it is followed, for what it is. One under a condition to a table that names nothing
# back (the places that are depots, a group of codes) is a reference as any other.

# D79 (definition table shift.period, `opening`) What a period opens with is what stood at the close
# of the day before its first: the members a month began with, the stock a season began with. A
# figure moved so is counted over that one day, whatever the period's length, and meets the others
# as any moved figure does (D26). It is of the day by the figure's own date. A day of which the
# table has no row is read as D26 has it for a group without one.

# D80 (definition table across.belonging) Of figures of several tables, a condition of the question
# may be on rows that each belong to one row of another of those tables: the claims over a limit,
# asked of the drivers beside the claims. No column of a driver says it. A driver is counted where
# one of the claims that belong to it meets every condition a driver cannot hold, one such claim all
# of them, among the claims their own table counts (I10); once, however many of them do. The rows
# are those of the one table named in these conditions whose rows are each of one of the counted
# ones, by the one relationship there is (D50), and read every column of them as they do where they
# are counted (D57). Not covered, as D15: with no such table, or two; where a condition gives to
# choose between something those rows hold and something the counted row holds by itself (the
# drivers of a claim over a limit or in good standing: one with no claim is of them, or is not); of
# one row kept of each thing, of what the rows of a thing come to, of entries (D21); and in a
# question that says when, or asks of rows elsewhere besides (a period, a window, time buckets,
# every registered thing, rows_in, periods of their own), whose tables a default gives a scope each,
# or of tables of dated partitions.

# D81 (definition table labels.of_things) What a thing is graded by may be one row of it: each label
# asks of a row whether it is the latest finished survey of its ship (cond.one_row, D60), and
# what that one says. The label is then the ship's, and the ship's other rows have none. Where every
# figure of a table's rows is how many of those things there are (count_distinct of the one column
# that says the thing, or two such numbers divided), a thing that has the one row is counted by it
# alone: its other rows are not counted, so that it is in the answer once, under what that row says,
# and what else the question asks is asked of that row, as it is of any row kept (D60). A thing none
# of whose rows can be the one (no survey of the ship is finished) is counted as it would be,
# and no label holds its rows; a row of no thing is not. So with the one row that every label asks
# for, in whatever it asks besides, of the rows counted themselves and in an order that is said; not
# with a choice among several, with two such rows, nor beside a figure of another kind (the
# surveys of a grade are rows, and stay as they are).

# D82 (definition table expression.distinct) A count_distinct whose number of each row is one column
# alone, no arithmetic, is of that column's values as they are, of whatever type: how many different
# ones the counted rows have, a NULL none. Of the row's own column it is that column's figure; of a
# row it reaches N:1 (the donor of each gift), the value there, as who that row is (D22), none for
# an orphan. Such values may be alike in two groups, so they are never added up.

# D83 (definition table sense.state_row) A day's state (time_sense day_state) asked of a question
# whose rows of one of each thing (D60) are all picked as the newest by a day of the table it
# counts, one table's own rows, is the state of that day (D60's `as_of`, as if each were named so),
# and no figure is asked to be a state (D29). So where which day it is can be told: the last of the
# question's period (of days its conditions say as one too, D4b), or with no period the last day
# that its own conditions keep of a date of those rows, each condition one of every row and all of
# them of the same last day; or none said, where the question lists no period (`stated`), and every
# row can be the one. Of a last day told otherwise (two of them, one inside a choice, part of a day,
# a day of one figure's own) the question is as it was, and a state that is named is not covered.
# What things are graded by (D81) may be asked so alone, the same row in every label. The rows of
# after that day, and of no day, are then not there: a thing none of whose rows is of a day up to it
# is not counted, and one that has some, none of which can be the one, is with those of no label.
# Not covered where D81 grades nothing (what is counted is not the things), nor where the rows are
# an inner question's that has a period of its own, one its conditions say from one day to another
# (D4b) too.

# DIAGNOSIS ONLY. Named departures from the definitions above, each the reading of a
# known compiler defect, passed as `interpret(..., readings=...)`. The verdict never
# passes any (no module state): causes.py passes one or two at a time to name the root
# cause of a difference (the difference vanishes under that reading).
NO_READINGS: frozenset[str] = frozenset()

# The day every question is asked of (D48), the compiled side's too (engine.py).
TODAY = date(2026, 9, 27)


class Loose:
    """A value two readings give (D6): an empty cell read as 0 or as NULL."""

    def __init__(self, options: tuple):
        self.options = options

    def __repr__(self) -> str:
        return "EMPTY" if self is EMPTY else f"Loose{self.options}"


EMPTY = Loose((0, None))
# A bucket before the first one with rows, with no period (nothing was asked of it): 0 or
# NULL, and a time-ordered figure over it may read it either way.
BEFORE = Loose((0, None))


class Undefined(Exception):
    """The interpreter gives no answer.

    strict: the spec is wrong or asks what the definitions refuse; the compiler must refuse
    it too (a coded refusal). not strict: the interpreter does not cover it yet.
    """

    def __init__(self, code: str, detail: str = "", *, strict: bool = True):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.strict = strict


def uncovered(code: str, detail: str = "") -> Undefined:
    return Undefined(code, detail, strict=False)


@dataclass
class Row:
    values: tuple
    required: bool = True


@dataclass(frozen=True)
class Asked:
    """D55: one of what the question orders its rows by: a column of the answer, and its way."""

    column: int
    descending: bool
    figure: bool = False
    come_by: int = 0  # D72: how the figure is come by
    among: tuple[str, ...] = ()  # a breakdown of labels: their order (D38)
    bins: bool = False  # a breakdown of ranges: theirs (D21)
    of_groups: bool = False  # the labels are the groups' own, a measure's (D39)


@dataclass
class Answer:
    labels: list[str]
    keys: int  # leading key columns (the breakdown, or the funnel's step)
    rows: list[Row]
    order: str | None = None  # "time" | "rank" | "steps" | "bins" | "labels" | None
    time_key: int | None = None  # which key column is the time order
    # D38: a breakdown's labels in the order written, otherwise last ("labels" order).
    among: tuple[str, ...] = ()
    # Which measure (after the keys) a "rank" order is by: top.measure, or sort's.
    ranked: int = 0
    descending: bool = True
    # D11, definition table order.asked: a "rank" order by a place counted within a
    # breakdown (derive.within) is by that breakdown first: its key columns, each group's
    # rows together in their order (within_place), the place's within each.
    within: tuple[int, ...] = ()
    within_among: tuple[str, ...] = ()  # a breakdown of labels: their order (D38)
    within_bins: bool = False  # a breakdown of ranges: theirs (D21)
    # D55: what an "asked" order is by, the first first.
    asked: tuple[Asked, ...] = ()
    # A top/offset/per-group cut falls inside tied values: several row sets are right.
    tied_cut: bool = False
    # The ranked values the cut kept, and every row it chose among (for a tied cut).
    candidates: list[Row] = field(default_factory=list)
    count_bounds: tuple[int, int] | None = None
    shape: str = ""
    # With no period, what a time bucket's calendar covers (D9): the partitions'
    # ("partitions"), the time column's measured first day to newest ("earliest_date"), or
    # the first to the last bucket with rows ("rows"); "" when there is no calendar.
    cover: str = ""
    # More rows than shown: the rows kept are the newest buckets (D11), a cut said, never
    # silent.
    truncated: bool = False
    # The same question read another way the definitions leave open (a gap over rows of
    # one moment, D13): an answer is right when it is this one or one of these.
    either: list[Answer] = field(default_factory=list)
    come_by: tuple[int, ...] = ()  # D72: how each measure is come by


# ======================================================================================
# Knowledge and rows (model fields only)
# ======================================================================================


_NUMERIC = ("double", "bigint", "int", "integer", "decimal", "float", "real", "smallint")


def _numeric(type_: str) -> bool:
    return type_.lower().startswith(_NUMERIC)


def _stored_float(column: ColumnKnowledge, value: Any) -> Any:
    """A declared float is rounded on storage, before grouping or aggregation."""
    if value is None:
        return None
    kind = column.type.lower()
    if kind.startswith("double"):
        return float(value)
    if kind.startswith(("float", "real")):
        return struct.unpack("!f", struct.pack("!f", float(value)))[0]
    return value


_FIELD_NUMBER = re.compile(r"\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*")


_D34_SYNTAX = (".", "[", "]", '"', "->")


def _field_name(column: str, path: list[Any]) -> str:
    """D34: a field's name, its column's then its steps'."""
    written, parsed = column, False
    for step in path:
        if isinstance(step, str):
            if step == "" or any(mark in step for mark in _D34_SYNTAX):
                written += "[" + json.dumps(step, ensure_ascii=False) + "]"
            else:
                written += ("" if parsed else ".") + step
        elif isinstance(step, int):
            written += f"[{step}]"
        else:
            written += "->"
        parsed = not isinstance(step, str | int)
    return written


def _field_value(text: Any, path: list[Any], number: bool) -> Any:
    """D34: a row's value of a JSON field."""
    if not isinstance(text, str):
        return None
    try:
        node = json.loads(text)
    except ValueError:
        return None
    for step in path:
        if isinstance(step, str):
            if not isinstance(node, dict) or step not in node:
                return None
            node = node[step]
        elif isinstance(step, int):
            if not isinstance(node, list) or step >= len(node):
                return None
            node = node[step]
        else:  # a text read as the JSON it holds
            if not isinstance(node, str):
                return None
            try:
                node = json.loads(node)
            except ValueError:
                return None
    if node is None or isinstance(node, dict | list):
        return None
    if isinstance(node, bool):
        written = "true" if node else "false"
    elif isinstance(node, int | float):
        written = json.dumps(node)
    else:
        written = str(node)
    if not number:
        return written
    return float(written) if _FIELD_NUMBER.fullmatch(written) else None


def _with_json_fields(
    snapshot: KnowledgeSnapshot, rows: dict[str, list[tuple]]
) -> tuple[KnowledgeSnapshot, dict[str, list[tuple]]]:
    """D34: each JSON field a column of its table, its value read in every row."""
    tables, read = [], dict(rows)
    for t in snapshot.tables:
        names = {c.name for c in t.columns}
        every = [
            (i, _field_name(c.name, list(f.path)), f)
            for i, c in enumerate(t.columns)
            for f in c.json_fields
        ]
        shared = Counter(n for _, n, _ in every)
        fields = [
            (i, n, f)
            for i, n, f in every
            if f.kind != "array" and n not in names and shared[n] == 1
        ]
        if not fields:
            tables.append(t)
            continue
        number = {
            n: f.kind == "number" or (f.kind == "text" and f.numeric_text) for _, n, f in fields
        }
        added = [
            ColumnKnowledge(
                name=n,
                type="double" if number[n] else "string",
                role="measure" if number[n] else "dimension",
            )
            for _, n, _ in fields
        ]
        tables.append(t.model_copy(update={"columns": [*t.columns, *added]}))
        read[t.id] = [
            (*r, *(_field_value(r[i], f.path, number[n]) for i, n, f in fields))
            for r in rows.get(t.id, [])
        ]
    if read == rows:
        return snapshot, rows  # no table holds a field
    return snapshot.model_copy(update={"tables": tables}), read


# D61: the parts of a day, and those of a time of day.
_DAY_PARTS: dict[str, Callable[[date], Any]] = {
    "date": lambda d: d.isoformat(),
    "year_month": lambda d: d.isoformat()[:7],
    "year": lambda d: d.year,
    "quarter_of_year": lambda d: (d.month + 2) // 3,
    "month_of_year": lambda d: d.month,
    "day_of_month": lambda d: d.day,
    "days_left_in_month": lambda d: monthrange(d.year, d.month)[1] - d.day,
    "day_of_week": lambda d: d.isoweekday(),
}
_TIME_PARTS: dict[str, Callable[[datetime], Any]] = {
    "hour_of_day": lambda t: t.hour,
    "time_of_day": lambda t: f"{t:%H:%M}",
}
# D61: what each can be: a number from its least to its most, or a text of one form.
_PART_RANGE = {
    "year": (1, 9999),
    "quarter_of_year": (1, 4),
    "month_of_year": (1, 12),
    "day_of_month": (1, 31),
    "days_left_in_month": (0, 30),
    "day_of_week": (1, 7),
    "hour_of_day": (0, 23),
}
_PART_FORM = {
    "date": re.compile(r"\d{4}-\d{2}-\d{2}"),
    "year_month": re.compile(r"\d{4}-(0[1-9]|1[0-2])"),
    "time_of_day": re.compile(r"([01]\d|2[0-3]):[0-5]\d"),
}
_PART_OF = "a part of a date (D61)"  # marks the column of one


def _parts_named(node: Any, table: str | None = None) -> Iterator[tuple[str | None, str, str]]:
    """D61: each (table, date's column, part) a spec writes as a column's name, the table the one
    said nearest around it."""
    if isinstance(node, BaseModel):
        node = node.model_dump(mode="json")
    if isinstance(node, dict):
        table = node.get("table") or table
        for value in node.values():
            yield from _parts_named(value, table)
    elif isinstance(node, list):
        for value in node:
            yield from _parts_named(value, table)
    elif isinstance(node, str):
        of, dot, part = node.rpartition(".")
        if dot and of and part in {**_DAY_PARTS, **_TIME_PARTS}:
            yield table, of, part


def _writes_time(t: TableKnowledge, c: ColumnKnowledge) -> bool | None:
    """D61: whether a date's column writes a time of day; None: one that says its zone."""
    kind = c.type.lower()
    if kind.startswith("timestamp"):
        return None if "zone" in kind else True
    if kind.startswith("date"):
        return False
    newest = t.latest_partition.get(c.name)
    seen = [newest] if newest else [v for v in c.values if v]
    if not seen:
        return False
    if all(re.match(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", v) for v in seen):
        return None if any(re.search(r"(Z|[+-]\d{2}:?\d{2})$", v[10:]) for v in seen) else True
    return all(_COMPACT_TIME.match(v) for v in seen)


def _with_date_parts(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]
) -> tuple[KnowledgeSnapshot, dict[str, list[tuple]]]:
    """D61: the parts of dates `spec` names, each a column of its table, its value read in every
    row."""
    named = {(of, part) for _, of, part in _parts_named(spec)}
    if not named:
        return snapshot, rows
    tables, read = [], dict(rows)
    for t in snapshot.tables:
        at = {c.name: i for i, c in enumerate(t.columns)}
        added, values = [], []
        for of, part in sorted(named):
            c = t.columns[at[of]] if of in at else None
            if c is None or f"{of}.{part}" in at or not _dated(c):
                continue
            timed = _writes_time(t, c) if part in _TIME_PARTS else True
            if timed is None:
                raise uncovered("date.part_zone", f"{t.id}.{of}")
            if not timed:
                continue
            number = part in _PART_RANGE
            added.append(
                ColumnKnowledge(
                    name=f"{of}.{part}",
                    type="bigint" if number else "string",
                    role="dimension",
                    description=_PART_OF,
                )
            )
            values.append((at[of], part))
        if not added:
            tables.append(t)
            continue
        tables.append(t.model_copy(update={"columns": [*t.columns, *added]}))
        read[t.id] = [(*r, *(_part(r[i], part) for i, part in values)) for r in rows.get(t.id, [])]
    return snapshot.model_copy(update={"tables": tables}), read


_CHOSEN = "a date chosen among others (D74)"  # marks the column of one


def _every_text(node: Any) -> Iterator[str]:
    if isinstance(node, BaseModel):
        node = node.model_dump(mode="json")
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict | list):
        for value in node.values() if isinstance(node, dict) else node:
            yield from _every_text(value)


def _with_chosen_dates(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]
) -> tuple[KnowledgeSnapshot, dict[str, list[tuple]]]:
    """D74: the dates `spec` names as chosen among others, each a column of their table, its value
    read in every row."""
    named = sorted(
        {
            (m[0], m[1], tuple(m[2].split(",")))
            for text in _every_text(spec)
            if (m := re.fullmatch(r"(first|latest|earliest)_of\(([\w,]+)\)", text))
        }
    )
    tables, read = [], dict(rows)
    for t in snapshot.tables:
        at = {c.name: i for i, c in enumerate(t.columns)}
        for name, kind, among in named:
            if not (2 <= len({*among}) == len(among) <= 8) or name in at:
                continue
            of = [t.columns[at[x]] for x in among if x in at and _dated(t.columns[at[x]])]
            if len(of) < len(among):
                continue
            types = {c.type.lower() for c in of}
            timed = len(types) == 1 and min(types).startswith("timestamp")
            chosen = ColumnKnowledge(
                name=name, type=of[0].type if timed else "date", role="time", description=_CHOSEN
            )
            held = [
                (*r, _chosen_of(kind, [(instant if timed else day)(r[at[x]]) for x in among]))
                for r in read.get(t.id, [])
            ]
            t = t.model_copy(update={"columns": [*t.columns, chosen]})
            read[t.id] = held
        tables.append(t)
    return snapshot.model_copy(update={"tables": tables}), read


def _chosen_of(kind: str, each: list[Any]) -> Any:
    """D74: the one of a row's dates that is chosen."""
    there = [x for x in each if x is not None]
    if kind == "first":
        return there[0] if there else None
    if len(there) < len(each):
        return None
    return max(there) if kind == "latest" else min(there)


def _dated(c: ColumnKnowledge) -> bool:
    return c.role == "time" or c.type.lower().startswith(("date", "timestamp"))


def _part(value: Any, part: str) -> Any:
    """D61: the part of a row's date, none of no date."""
    if part not in _TIME_PARTS:
        d = day(value)
        return _DAY_PARTS[part](d) if d is not None else None
    moment = instant(value)
    if moment is None:
        return None
    if isinstance(value, str):
        written = value.strip()
        if _ISO_DAY.match(written) or _COMPACT_DAY.match(written) or written[11:13] == "24":
            return None  # a day alone writes no time, and no clock an hour 24
        if written.endswith("Z"):
            return None  # an hour that says its zone is not the one people there say
    return _TIME_PARTS[part](moment)


def _part_read(t: TableKnowledge, name: str) -> tuple[str, str] | None:
    """D61: the date's column and the part that a column of `t` is, None of any other."""
    if not any(c.name == name and c.description == _PART_OF for c in t.columns):
        return None
    of, _, part = name.rpartition(".")
    return of, part


def _day_told(t: TableKnowledge, name: str) -> str | None:
    """D61: the date's column whose days a column of `t` tells apart as a part of it."""
    read = _part_read(t, name)
    return read[0] if read is not None and read[1] in _DAY_PARTS else None


def _refuse_no_part(data: Data, conditions: Iterable[Condition]) -> None:
    """D61: a part compared with what it can never be."""
    for c in conditions:
        t = next((x for x in data.snapshot.tables if x.id == c.table), None)
        read = _part_read(t, c.column) if t is not None else None
        if read is None or c.op in ("is null", "is not null", "like", "not like"):
            continue
        written = [str(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
        for v in written:
            if read[1] in _PART_RANGE:
                least, most = _PART_RANGE[read[1]]
                can_be = re.fullmatch(r"\s*[+-]?\d+(\.0*)?\s*", v) and least <= float(v) <= most
            else:
                can_be = _PART_FORM[read[1]].fullmatch(v) and (read[1] != "date" or day(v))
            if not can_be:
                raise Undefined("filter.value_type", f"{c.column}: {v!r}")
        if c.op == "between" and len(written) == 2:
            low, high = written
            if (float(low) > float(high)) if read[1] in _PART_RANGE else low > high:
                raise Undefined("filter.between_order", f"{c.column}: {low} to {high}")


def _leaf_columns(leaf: Any) -> list[tuple[str, str, tuple[str, ...]]]:
    """D61: the (table, column, path) a condition that is no group reads."""
    if isinstance(leaf, contract.ColumnsCompared):
        leaf = contract.ConditionTree(columns=leaf)
    elif isinstance(leaf, contract.NumbersCompared):
        leaf = contract.ConditionTree(compared=leaf)
    elif isinstance(leaf, contract.OneRow):
        leaf = contract.ConditionTree(one_row=leaf)
    elif isinstance(leaf, contract.MeasureCompare):
        return []
    return [(table, name, tuple(via)) for table, name, via in _condition_columns(leaf)]


def _asks_a_day(t: TableKnowledge, c: Any, on: Collection[str]) -> bool:
    """D61: whether a condition, or one in it, asks which day: it compares parts of one of the dates
    `on` of `t` that tell its days apart with what is written, not with another date of the row."""
    for leaf in _leaves(c):
        read = _leaf_columns(leaf)
        of = {_day_told(t, name) or name for _, name, _ in read}
        if (
            len(of) == 1
            and of <= set(on)
            and all(table == t.id and not via for table, _, via in read)
            and any(_day_told(t, name) for _, name, _ in read)
        ):
            return True
    return False


def _of_days(t: TableKnowledge, c: Any, on: Collection[str]) -> bool:
    """D61: whether a condition asks which day and reads nothing else of the row but those
    dates, nor asks anything of its thing (D62)."""
    alone = _asks_a_day(t, c, on) and not any(True for _ in _leaves_of_things(c))
    return alone and all(
        table == t.id and not via and (name in on or _day_told(t, name) in on)
        for leaf in _leaves(c)
        for table, name, via in _leaf_columns(leaf)
    )


def _days_of(t: TableKnowledge) -> list[str]:
    """D61: the dates the days of a table's partitions are told by: a snapshot's day; of an event
    table any date of its own."""
    if not t.temporal_partition_keys:
        return []
    key = t.temporal_partition_keys[0]
    if t.role == "snapshot":
        return [key]
    return list(dict.fromkeys([key, *(c.name for c in t.columns if _dated(c))]))


def _broken_by_days(t: TableKnowledge, d: Dimension, on: Collection[str]) -> bool:
    """D61: whether a breakdown is by a part of those dates that tells days apart."""
    if d.labels is not None:
        return any(_asks_a_day(t, b.when, on) for b in d.labels.branches)
    return d.table == t.id and not d.via and _day_told(t, d.column or "") in on


def _asks_days(data: Data, spec: QuerySpec, table: str, figures: Iterable[Figure]) -> bool:
    """D61: whether the question asks its rows of the days of `table`."""
    t = data.table(table)
    if not (on := _days_of(t)):
        return False
    asking = [_figure_asks(t, f, on) for f in figures if f.table == table]
    if any(_broken_by_days(t, d, on) for d in spec.dimensions) or all(asking):
        return True
    if any(_of_days(t, c, on) for c in spec.filters):
        return True
    asked = any(asking) or any(_asks_a_day(t, c, on) for c in spec.filters)
    if asked and t.role == "snapshot" and spec.period is None and not _in_series(t, spec):
        raise uncovered("date.part_newest", f"{t.id}: the days of some of it alone")
    return asked


def _date_said(data: Data, counted: str, leaf: Any) -> Ref | None:
    """D71: the one date whose days a condition that is no group says, itself or by a part."""
    if isinstance(leaf, contract.MeasureCompare | contract.OneRow):
        return None
    if isinstance(leaf, Condition):
        values = leaf.value if isinstance(leaf.value, list) else [leaf.value]
        whether = leaf.op in ("is null", "is not null") or not any(str(v).strip() for v in values)
        if whether or leaf.code_set:
            return None
    of = {_when(data, counted, ref) for ref in _leaf_columns(leaf)}
    return next(iter(of)) if len(of) == 1 else None


def _when(data: Data, counted: str, ref: Ref) -> Ref | None:
    """D71: the date a column is, or is a part of, where it says when a row of `counted` was: its
    own, or that of what happened that the row is a part of."""
    table, name, via = ref
    t = data.table(table)
    of = _day_told(t, name) or name
    dated = of in t.temporal_partition_keys or any(c.name == of and _dated(c) for c in t.columns)
    return (table, of, via) if dated and (table == counted or t.role == "event") else None


def _dates_said(data: Data, counted: str, conditions: Iterable[Any]) -> list[Ref]:
    """D71: the dates whose days the conditions, or any in them, say."""
    leaves = (leaf for c in conditions for leaf in _leaves(c))
    return [ref for leaf in leaves if (ref := _date_said(data, counted, leaf)) is not None]


def _days_are_said(
    data: Data, table: str, asked: list[Any], figures: list[list[Any]], every: bool = False
) -> bool:
    """D71: whether the conditions of a question of no period say the days of the rows of `table`:
    those `asked` of them all, or else each figure's own. `every`: all its days are read anyway."""
    t = data.table(table)
    if t.role != "event":
        return False
    for ref in _dates_said(data, table, [*asked, *(c for own in figures for c in own)]):
        _refuse_one_day_met(data, table, ref)
    if every or not t.temporal_partition_keys:
        return False
    if _dates_said(data, table, asked):
        return True
    saying = {bool(_dates_said(data, table, own)) for own in figures}
    if len(saying) > 1:
        raise uncovered("days.said_some", f"{table}: a figure of the newest day beside others")
    return saying == {True}


def _refuse_past_the_data(data: Data, table: str, counted: Iterable[list[Any]]) -> None:
    """D71: days that all of `counted`'s conditions keep, every one past what the data holds."""
    t = data.table(table)
    if t.role != "event" or not t.temporal_partition_keys:
        return
    key = t.temporal_partition_keys[0]
    ends = (t.earliest_partition.get(key), t.latest_partition.get(key))
    for conditions in counted:
        [days] = _ranges_said(data, table, [conditions]) or [[]]
        for name in _days_of(t) if days else ():
            lag = t.partition_lag.get(name) if name != key else None
            more = (lag.min_days, lag.max_days) if lag else (0, 0)
            first, last = (
                None if (d := day(end)) is None else d + timedelta(days=n)
                for end, n in zip(ends, more, strict=True)
            )
            told = [
                d for leaf in (x for c in days for x in _leaves(c)) for d in _days_written(leaf)
            ]
            near = {d + timedelta(days=n) for d in told for n in (-1, 0, 1)}
            some = any(all(_day_held(table, name, c, d) for c in days) for d in near)
            # Days kept go from one written to another: one is among those held where one of
            # these is, or the first or the last held, each as far as it is known.
            within = {
                d
                for d in near | ({first, last} - {None})
                if (first is None or first <= d) and (last is None or d <= last)
            }
            if some and not any(all(_day_held(table, name, c, d) for c in days) for d in within):
                raise uncovered("days.said_past", f"{table}.{name}: {first} ~ {last}")


def _days_written(leaf: Any) -> list[date]:
    """D71: the days a condition writes, a month as its first and its last."""
    values = getattr(leaf, "value", None)
    found = []
    for v in values if isinstance(values, list) else [values]:
        if (d := day(v)) is not None:
            found.append(d)
        elif isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}", v):
            first = date.fromisoformat(f"{v}-01")
            found += [first, shift(first, "month", 1) - timedelta(days=1)]
    return found


def _day_held(table: str, name: str, c: Any, d: date) -> bool:
    """D71: whether a row whose date `name` is `d` can meet a condition of its dates: of another
    date of it, or of one that leaves days out, it can."""
    if isinstance(c, contract.ConditionTree):
        if c.all_of:
            return all(_day_held(table, name, x, d) for x in c.all_of)
        return not c.any_of or any(_day_held(table, name, x, d) for x in c.any_of)
    if not isinstance(c, Condition) or c.table != table or c.via:
        return True
    if c.column == name:
        at, read = d, day
    elif c.column == f"{name}.year_month" and c.op in ("=", "in", "between"):
        at, read = f"{d:%Y-%m}", str
    else:
        return True
    written = [read(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
    if None in written:
        return True
    timed = c.column == name and re.search(r"[1-9]", str(c.value)[10:]) is not None
    match c.op:
        case "=" | "in":
            return at in written
        case "between":
            return written[0] <= at <= written[1]
        case ">=" | ">":
            return at >= written[0] if c.op == ">=" or timed else at > written[0]
        case "<=" | "<":
            return at <= written[0] if c.op == "<=" or timed else at < written[0]
    return True


def _refuse_one_day_met(data: Data, counted: str, ref: Ref) -> None:
    """D71: the date of a parent met on its newest partition alone is of that partition's rows."""
    table, name, via = ref
    try:
        way = data.path(counted, table, via) or []
    except Undefined:
        return  # two ways there: refused where it is read
    for join in way:
        p = data.table(join.parent_table)
        if join.aligned_on or snapshot_day(p) or not p.latest_partition:
            continue
        if p.role not in ("dimension", "dictionary") or name in p.temporal_partition_keys:
            raise uncovered("days.said_parent", f"{counted} -> {p.id}: {name}")


def _ranges_said(data: Data, table: str, figures: list[list[Any]]) -> list[list[Any]]:
    """D71: the conditions of each figure that say a day and read such dates alone, asking nothing
    of the row's thing (D62); none where one has none."""

    def opened(conditions: Iterable[Any]) -> Iterator[Any]:
        for c in conditions:
            whole = isinstance(c, contract.ConditionTree) and c.all_of
            yield from opened(c.all_of) if whole else [c]

    def of_days(c: Any) -> bool:
        if any(True for _ in _leaves_of_things(c)):
            return False
        read = [ref for leaf in _leaves(c) for ref in _leaf_columns(leaf)]
        return bool(_dates_said(data, table, [c])) and all(_when(data, table, r) for r in read)

    ranges = [[c for c in opened(own) if of_days(c)] for own in figures]
    return ranges if all(ranges) else []


def _one_day_alone(t: TableKnowledge) -> bool:
    """D71: whether the newest partition of a table is one day's rows of many, and not its things
    kept whole."""
    return bool(t.temporal_partition_keys) and t.role not in ("dimension", "dictionary")


def _chosen_by(node: Any) -> Iterator[Any]:
    """The conditions the cases of a number are chosen by, wherever in it."""
    if isinstance(node, contract.Case):
        yield from (b.when for b in node.branches)
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _chosen_by(getattr(node, name))
    elif isinstance(node, list):
        for value in node:
            yield from _chosen_by(value)


def _in_series(t: TableKnowledge, spec: QuerySpec) -> bool:
    """D4: whether a time bucket of a table's days reads every partition of it."""
    key = t.temporal_partition_keys[0]
    return any(
        d.time_grain and d.table == t.id and (t.role != "snapshot" or d.column == key)
        for d in spec.dimensions
    )


def _figure_asks(t: TableKnowledge, f: Any, on: Collection[str]) -> bool:
    """D61: whether a figure (or one of what rows elsewhere come to) asks of the days: how many
    different ones there are, or by a condition of its own or one its number is chosen by."""
    agg = f.agg if isinstance(f, Figure) else f.aggregation
    own = f.conditions if isinstance(f, Figure) else f.filters
    if agg == "count_distinct" and _day_told(t, f.column or "") in on:
        return True
    return any(_asks_a_day(t, c, on) for c in (*own, *_chosen_by(f.expression)))


def _refuse_parents_day(data: Data, spec: QuerySpec, tables: Collection[str]) -> None:
    """D61: a part of the day of a parent met on its newest partition is of that one day: not
    covered."""
    for table, of, part in _parts_named(spec):
        t = next((x for x in data.snapshot.tables if x.id == table), None)
        if t is None or t.id in tables or part not in _DAY_PARTS:
            continue
        met = [j for j in data.joins if j.parent_table == t.id]
        if of in t.temporal_partition_keys and not all(j.aligned_on for j in met):
            raise uncovered("date.part_newest", f"{t.id}.{of}.{part}")


def _day_conditions(data: Data, spec: QuerySpec, f: Figure, daily: bool = False) -> list[Any]:
    """D61: the conditions on the parts of a snapshot's day its one day is chosen among (the
    question's, the figure's own); one that reads something else beside them tells no day, but
    where each bucket is one day (`daily`)."""
    t = data.table(f.table)
    on = [t.temporal_partition_keys[0]]
    kept = []
    for c in (*spec.filters, *f.conditions):
        if _of_days(t, c, on):
            kept.append(c)
        elif not daily and _asks_a_day(t, c, on):
            raise uncovered("snapshot.day_part", "a part of the day beside something else")
    return kept


class Data:
    """The rows of each table as dicts, and N:1 parents by dictionary."""

    def __init__(
        self,
        snapshot: KnowledgeSnapshot,
        rows: dict[str, list[tuple]],
        readings: frozenset[str] = NO_READINGS,
    ):
        self.snapshot = snapshot
        self.readings = readings
        # D60: each condition of one row of each thing, and what its table's rows are of it.
        self.kept_one: dict[str, dict[int, bool | None]] = {}
        # D57: the tables the figures of the question asked of these rows count.
        self.among: frozenset[str] = frozenset()
        # D62: the question whose rows are read.
        self.asking: Any = None
        # D72: how each figure of an inner query's rows is come by, by its column.
        self.come_by: dict[str, int] = {}
        self.tables: dict[str, TableKnowledge] = {t.id: t for t in snapshot.tables}
        self.rows: dict[str, list[dict]] = {}
        for t in snapshot.tables:
            self.rows[t.id] = [
                {
                    column.name: _stored_float(column, value)
                    for column, value in zip(t.columns, row, strict=True)
                }
                for row in rows.get(t.id, [])
            ]
        self.joins = [j for j in snapshot.joins if j.cardinality in ("N:1", "1:1")]
        back = {
            (j.parent_table, j.child_table, frozenset((p, c) for c, p in j.pairs))
            for j in self.joins
            if not j.parent_conditions and not (j.parent_unique is False and not j.parent_repeats)
        }
        self.of_many = {  # D78
            j.id
            for j in self.joins
            if j.parent_conditions and (j.child_table, j.parent_table, frozenset(j.pairs)) in back
        }
        self._index: dict[str, dict[tuple, dict]] = {}
        for j in self.joins:
            index: dict[tuple, dict] = {}
            for parent in self._parents_read(j):
                key = tuple(parent[p] for _, p in j.pairs)
                if None not in key:
                    index.setdefault((*key, *self._day_of(j, parent, 1)), parent)
            self._index[j.id] = index

    def _parents_read(self, join: JoinKnowledge) -> list[dict]:
        """D30: a parent of a dated partition is read on its newest one unless the join
        is aligned by day (each child row meets its own day's). A parent met under a
        condition is read by the rows of it."""
        rows = [
            row
            for row in self.rows.get(join.parent_table, [])
            if all(str(row.get(column)) == value for column, value in join.parent_conditions)
        ]
        latest = self.tables[join.parent_table].latest_partition
        if join.aligned_on or not latest:
            return rows
        return [r for r in rows if all(day(r.get(k)) == day(v) for k, v in latest.items())]

    @staticmethod
    def _day_of(join: JoinKnowledge, row: dict, side: int) -> tuple:
        """D30: the day a row meets the other side's on, as text (both write it alike)."""
        return (str(row.get(join.aligned_on[side])),) if join.aligned_on else ()

    def table(self, table_id: str) -> TableKnowledge:
        if table_id not in self.tables:
            raise Undefined("table.unknown", table_id)
        return self.tables[table_id]

    def column(self, table_id: str, name: str) -> ColumnKnowledge:
        for c in self.table(table_id).columns:
            if c.name == name:
                return c
        raise Undefined("column.unknown", f"{table_id}.{name}")

    def parent_row(self, join: JoinKnowledge, row: dict) -> dict | None:
        key = tuple(row.get(c) for c, _ in join.pairs)
        if None in key:
            return None
        return self._index[join.id].get((*key, *self._day_of(join, row, 0)))

    def parents(self, table_id: str) -> list[JoinKnowledge]:
        return [j for j in self.joins if j.child_table == table_id]

    def path(self, start: str, goal: str, via: Iterable[str] = ()) -> list[JoinKnowledge] | None:
        """The N:1 chain from start to goal: the shortest; two shortest ones are
        ambiguous (§2.1, I6) unless they are one relationship (D50). Explicit references
        follow the named relationship chain, from another table's rows after the way there (D57)."""
        selected = list(via)
        if selected:
            by_id = {j.id: j for j in self.joins}
            here = by_id[selected[0]].child_table if selected[0] in by_id else start
            chain = self.path(start, here)
            if chain is None:
                raise Undefined("path.invalid", f"{start} -> {goal}: {selected}")
            chain = [*chain]
            for name in selected:
                join = by_id.get(name)
                if (
                    join is None
                    or join.child_table != here
                    or (join.parent_unique is False and not join.parent_repeats)
                ):
                    raise Undefined("path.invalid", f"{start} -> {goal}: {selected}")
                chain.append(join)
                here = join.parent_table
            if here != goal:
                raise Undefined("path.invalid", f"{start} -> {goal}: {selected}")
            return chain
        if start == goal:
            return []
        found = self.shortest(start, goal)
        if found and not self.one_relationship(found):
            raise Undefined("path.ambiguous", f"{start} -> {goal}")
        return found[-1] if found else None

    def same_thing(self, table_id: str, target: str, column: str) -> Ref | None:
        """D57: where the rows of `table_id`, which do not reach `target`, hold the thing its rows
        name by `column`: the table, the column and the joins to it. None where that names no
        thing they come to."""
        try:
            if self.path(table_id, target) is not None:
                return None
        except Undefined:
            return None
        found: set[Ref] = set()
        for named in self.parents(target):
            if [c for c, _ in named.pairs] != [column]:
                continue
            [(_, key)] = named.pairs
            if named.parent_table == table_id:
                found.add((table_id, key, ()))
                continue
            ways = self.shortest(table_id, named.parent_table, named.parent_conditions)
            if not ways:
                continue
            if not self.one_relationship(ways):
                raise Undefined("path.ambiguous", f"{table_id} -> {named.parent_table}")
            *before, last = ways[-1]
            code = next((c for c, k in last.pairs if k == key), None)
            if len(ways) > 1 or code is None:
                found.add((named.parent_table, key, tuple(j.id for j in ways[-1])))
            else:
                found.add((last.child_table, code, tuple(j.id for j in before)))
        if len(found) > 1:
            raise Undefined("path.ambiguous", f"{table_id} -> {target}.{column}")
        return next(iter(found), None)

    def shortest(
        self, start: str, goal: str, group: list[tuple[str, str]] | None = None
    ) -> list[list[JoinKnowledge]]:
        """The chains of as few N:1 joins as lead from start to goal (`group`: to the rows of
        it that are of one group of codes)."""
        frontier: list[list[JoinKnowledge]] = [[]]
        seen = {start}
        while frontier:
            found = []
            nxt = []
            for chain in frontier:
                here = chain[-1].parent_table if chain else start
                for j in self.parents(here):
                    if j.id in self.of_many:
                        continue
                    if j.parent_table == goal and group in (None, j.parent_conditions):
                        found.append([*chain, j])
                    elif j.parent_table != goal and j.parent_table not in seen:
                        nxt.append([*chain, j])
            if found:
                return found
            for chain in nxt:
                seen.add(chain[-1].parent_table)
            frontier = nxt
        return []

    def one_relationship(self, chains: list[list[JoinKnowledge]]) -> bool:
        """D50: whether the chains are one, each come to from the first by exchanging paths
        of a fact for one another."""
        met_in_part = {
            j.id
            for j in self.joins
            if j.parent_conditions and self.tables[j.parent_table].role != "dictionary"
        }
        if len(chains) > 1 and met_in_part & {j.id for chain in chains for j in chain}:
            return False
        facts = []
        by_id = {j.id: j for j in self.joins}
        for fact in self.snapshot.same_rows:
            told = zip(fact.paths, fact.read, strict=True)
            facts.append(
                [
                    tuple(path)
                    for path, read in told
                    if all(i in by_id for i in path) and _read_by([by_id[i] for i in path]) == read
                ]
            )
        every = {tuple(j.id for j in chain) for chain in chains}
        first = tuple(j.id for j in chains[0])
        reached, todo = {first}, [first]
        while todo:
            here = todo.pop()
            for paths in facts:
                for at, path in itertools.product(range(len(here)), paths):
                    if here[at : at + len(path)] == path:
                        there = {here[:at] + other + here[at + len(path) :] for other in paths}
                        todo += (there & every) - reached
                        reached |= there & every
        return reached == every

    def value(
        self, table_id: str, row: dict, target: str, column: str, via: Iterable[str] = ()
    ) -> Any:
        """A column of the row's table or of a parent reached through N:1 joins; an
        orphan's parent columns are NULL."""
        if target == table_id and not via:
            return row.get(column)
        if not via and _DURING in row and target in row[_DURING]:
            # Definition table during (each): the period row the counted row fell in, beside it.
            return row[_DURING][target].get(column)
        chain = self.path(table_id, target, via)
        if chain is None:
            raise uncovered("condition.unreachable", f"{table_id} -> {target}")
        here: dict | None = row
        for j in chain:
            here = self.parent_row(j, here)
            if here is None:
                return None
        return here.get(column)

    def reaches(self, table_id: str, target: str, via: Iterable[str] = ()) -> bool:
        try:
            return self.path(table_id, target, via) is not None
        except Undefined:
            return False


def _read_by(chain: list[JoinKnowledge]) -> str:
    """D50: what a chain of joins reads, as a fact says it (SameRows.read)."""

    def digest(said: Any) -> str:
        return hashlib.sha256(json.dumps(said).encode()).hexdigest()

    columns = [digest([JOIN_CONTRACT, j.pairs, j.parent_conditions]) for j in chain]
    return digest([[c, j.aligned_on] for c, j in zip(columns, chain, strict=True)])[:16]


# ======================================================================================
# §2.3 order 1: table rules (scope="rule")
# ======================================================================================


def kept_by_rules(data: Data, table_id: str, row: dict, seen: frozenset = frozenset()) -> bool:
    """§2.3 order 1 and D3: the table's own exclusion columns, then the entity rules of
    what it refers to (inherited)."""
    for c in data.table(table_id).columns:
        if _marked(c, row):
            return False
    return _refers_kept(data, table_id, row, seen | {table_id})


def _marked(c: ColumnKnowledge, row: dict) -> bool:
    when = c.excludes_rows_when
    return when is not None and row.get(c.name) is not None and str(row[c.name]) == when


def _keys(t: TableKnowledge) -> list[set]:
    key = set(t.key_columns) - set(t.temporal_partition_keys)
    return [k for k in [key, *(set(u) for u in t.unique_sets)] if k]


def entity_scope(t: TableKnowledge, c: ColumnKnowledge) -> bool:
    """D3: whether the rule is about what the row is (passes down) or about the row."""
    if c.exclusion_scope is not None:
        return c.exclusion_scope == "entity"
    return t.role != "event" and not any(c.name in k for k in _keys(t))


def _inherits_a_rule(data: Data, table_id: str, seen: frozenset = frozenset()) -> bool:
    """D3: whether a table's rows may be left out by what they refer to."""
    seen |= {table_id}
    for j in data.parents(table_id):
        parent = data.table(j.parent_table)
        if j.parent_table in seen:
            continue
        if any(
            c.excludes_rows_when is not None and entity_scope(parent, c) for c in parent.columns
        ):
            return True
        if _inherits_a_rule(data, j.parent_table, seen):
            return True
    return False


def _refers_kept(data: Data, table_id: str, row: dict, seen: frozenset) -> bool:
    for j in data.parents(table_id):
        parent_t = data.table(j.parent_table)
        keys = _keys(parent_t)
        if j.parent_table in seen or (keys and not any(k <= {p for _, p in j.pairs} for k in keys)):
            continue  # a table already on the way, or no reference to the parent's rows
        own = _keys(data.table(table_id))
        one_entity = any(k <= {c for c, _ in j.pairs} for k in own)
        if j.cardinality == "1:1" and not one_entity:
            continue  # unique on both sides: an attribute pointing elsewhere, no rule
        parent = data.parent_row(j, row)
        if parent is None:
            continue
        if any(_marked(c, parent) and entity_scope(parent_t, c) for c in parent_t.columns):
            return False
        if not _refers_kept(data, j.parent_table, parent, seen | {j.parent_table}):
            return False
    return True


# ======================================================================================
# Dates (§2.1): text forms iso/compact, buckets, the calendar
# ======================================================================================

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?Z?$")
_COMPACT_DAY = re.compile(r"^\d{8}$")
_DAY_FIRST = re.compile(r"^(\d{4})(-?)(\d{2})\2(\d{2})")
_COMPACT_TIME = re.compile(r"^\d{14}$")


def instant(value: Any) -> datetime | None:
    """A time value as an instant: DATE, TIMESTAMP, or text in the four forms of §3
    (iso_date, iso_time, compact_date, compact_time); a Z after one says UTC's, as which a time
    of no zone is read (D64)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    try:
        if _ISO_DAY.match(text):
            return datetime.fromisoformat(text)
        if _ISO_TIME.match(text):
            return datetime.fromisoformat(text.replace(" ", "T")).replace(tzinfo=None)
        if _COMPACT_DAY.match(text):
            return datetime(int(text[:4]), int(text[4:6]), int(text[6:]))
        if _COMPACT_TIME.match(text):
            return datetime.strptime(text, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return None


def day(value: Any) -> date | None:
    """The day a time value is of; a text's, the one it writes first, whatever comes after."""
    if isinstance(value, str):
        m = _DAY_FIRST.match(value)
        try:
            return date(int(m[1]), int(m[3]), int(m[4])) if m is not None else None
        except ValueError:
            return None
    moment = instant(value)
    return moment.date() if moment else None


def bucket(d: date, grain: str) -> date:
    """§2.1 grains: day, week (Monday, D1), month (its 1st), year (Jan 1)."""
    if grain == "day":
        return d
    if grain == "week":
        return d - timedelta(days=(d.weekday() - WEEK_START) % 7)
    if grain == "month":
        return d.replace(day=1)
    if grain == "year":
        return d.replace(month=1, day=1)
    raise Undefined("time.grain", grain)


def shift(b: date, grain: str, n: int) -> date:
    """The bucket n buckets after b (n < 0: before)."""
    if grain == "day":
        return b + timedelta(days=n)
    if grain == "week":
        return b + timedelta(days=7 * n)
    if grain == "month":
        months = b.year * 12 + (b.month - 1) + n
        return date(months // 12, months % 12 + 1, 1)
    if grain == "year":
        return date(b.year + n, 1, 1)
    raise Undefined("time.grain", grain)


def bucket_end(b: date, grain: str) -> date:
    return shift(b, grain, 1) - timedelta(days=1)


def buckets(start: date, end: date, grain: str) -> list[date]:
    out, b = [], bucket(start, grain)
    while b <= end:
        out.append(b)
        b = shift(b, grain, 1)
    return out


@dataclass(frozen=True)
class Range:
    start: date | None
    end: date | None

    def holds(self, d: date | None) -> bool:
        if self.start is None and self.end is None:
            return True
        if d is None:
            return False
        return (self.start is None or d >= self.start) and (self.end is None or d <= self.end)

    def meet(self, other: Range) -> Range:
        start = max((d for d in (self.start, other.start) if d), default=None)
        end = min((d for d in (self.end, other.end) if d), default=None)
        return Range(start, end)


EVERYTHING = Range(None, None)


# ======================================================================================
# §2.3: predicates
# ======================================================================================


def _literal(col: ColumnKnowledge, text: Any) -> Any:
    if isinstance(text, list):
        raise Undefined("filter.value", "a list where one value is asked")
    try:
        if _numeric(col.type):
            if col.type.lower().startswith(("float", "real")):
                # SQL may compare a REAL with a REAL or a DOUBLE literal. Support
                # only values equal under both promotions, without sharing a renderer.
                double = float(text)
                try:
                    real = _numeric_value(col, text)
                except OverflowError as error:
                    raise uncovered("filter.real_literal_coercion", col.name) from error
                if not math.isfinite(double) or real != double:
                    raise uncovered("filter.real_literal_coercion", col.name)
                return real
            return _numeric_value(col, text)
        if col.type.lower().startswith("boolean"):
            # §2.3: a boolean's literal is true or false, in any case.
            if str(text).lower() not in ("true", "false"):
                raise ValueError(text)
            return str(text).lower() == "true"
        if col.type == "date":
            return date.fromisoformat(str(text))
        if col.type.startswith("timestamp"):
            return datetime.fromisoformat(str(text))
    except (ValueError, InvalidOperation) as error:
        raise Undefined("filter.literal", f"{col.name}={text!r}") from error
    return str(text)


def _numeric_value(col: ColumnKnowledge, value: Any) -> float | Decimal:
    if col.type.lower().startswith(("double", "float", "real")):
        return float(_stored_float(col, value))
    return Decimal(str(value))


def _comparable(col: ColumnKnowledge, value: Any) -> Any:
    if value is None:
        return None
    if _numeric(col.type):
        return _numeric_value(col, value)
    if col.type.lower().startswith("boolean"):
        return bool(value)
    if col.type == "date":
        return day(value)
    if col.type.startswith("timestamp"):
        return instant(value)
    return str(value)


def _like(pattern: str) -> re.Pattern:
    out = []
    for ch in pattern:
        out.append(".*" if ch == "%" else "." if ch == "_" else re.escape(ch))
    return re.compile("^" + "".join(out) + "$", re.DOTALL)


def _day_holds(op: str, col: ColumnKnowledge, value: Any, literal: Any) -> bool | None:
    """§2.3: days (YYYY-MM-DD) on a time-of-day column, or a text time column, are whole
    days: the row's day is compared with them (`<= d` holds all of day d, `= d` every
    instant of it). None: not such a condition."""
    instants = col.type.lower().startswith(("timestamp", "datetime"))
    # A text time column: each row's day as its text writes it, ISO or compact, with a
    # time of day or without; a value of no day form, as text.
    text_time = not instants and col.type.lower().startswith(("string", "varchar", "char"))
    if not instants and not (text_time and col.role == "time"):
        return None
    if op not in ("=", "in", "between", "<", "<=", ">", ">="):
        return None
    texts = literal if isinstance(literal, list) else [literal]
    if not texts or not all(isinstance(t, str) and _ISO_DAY.fullmatch(t) for t in texts):
        return None
    days = [date.fromisoformat(t) for t in texts]
    if value is None:
        return False
    d = day(value)
    if d is None:
        return None if text_time else False
    if op in ("=", "in"):
        return d in days
    if op == "between":
        if len(days) != 2:
            raise Undefined("filter.between", "between takes [low, high]")
        return days[0] <= d <= days[1]
    ops = {"<": d < days[0], "<=": d <= days[0], ">": d > days[0], ">=": d >= days[0]}
    return ops[op]


def _named(col: ColumnKnowledge, values: list) -> list:
    """D42: the values of the column each written value names, in order."""
    kind = col.type.lower()
    if not col.values or col.role == "time" or not kind.startswith(("string", "varchar", "char")):
        return values
    named = []
    for x in values:
        letters = str(x).rstrip(" ")
        named += [v for v in col.values if v.rstrip(" ") == letters] or [x]
    return named


def holds(
    op: str, col: ColumnKnowledge, value: Any, literal: Any, readings: frozenset = NO_READINGS
) -> bool:
    """§2.3 table. `=`, in, like and comparisons are SQL's (a NULL row is out); `!=`,
    `not in` and `not like` are their complements (a NULL row is IN, D2); is null as is."""
    if op in NULL_KEPT:
        if value is None and "sql_null_complement" in readings:
            return False
        positive = {"!=": "=", "not in": "in", "not like": "like"}[op]
        return not holds(positive, col, value, literal)
    if op == "is null":
        return value is None
    if op == "is not null":
        return value is not None
    if (whole := _day_holds(op, col, value, literal)) is not None:
        return whole
    if op in ("=", "in"):
        values = literal if isinstance(literal, list) else [literal]
        if value is None:
            return False
        v = _comparable(col, value)
        return any(v == _literal(col, x) for x in _named(col, values))
    if value is None:
        return False
    v = _comparable(col, value)
    if op == "between":
        if not isinstance(literal, list) or len(literal) != 2:
            raise Undefined("filter.between", "between takes [low, high]")
        return _literal(col, literal[0]) <= v <= _literal(col, literal[1])
    if op == "like":
        if isinstance(literal, list):
            raise Undefined("filter.value", "like takes one pattern")
        # Containment whatever the letters' case (lower on both sides, as the plan); one
        # term contained (%term%) as a word of the text (query/words.py).
        from core.query.words import by_pattern, contained_term, is_word_of

        term = contained_term(str(literal))
        if term is not None and by_pattern(term):
            return is_word_of(term, str(value))
        return bool(_like(str(literal).lower()).match(str(value).lower()))
    target = _literal(col, literal)
    if op == ">":
        return v > target
    if op == ">=":
        return v >= target
    if op == "<":
        return v < target
    if op == "<=":
        return v <= target
    raise Undefined("filter.op", op)


# D64: a day, or a day and a time, as a condition writes one: with marks, or without.
_SAID = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?"
    r"(?:Z|([+-])(\d{2})(?::?(\d{2}))?)?)?$"
)
_SAID_BARE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:(\d{2})(\d{2})(\d{2}))?$")
# D64: a text that writes a time, in each of the two forms, and one that says the zone it is of.
_ROW_WRITES = {
    "marked": re.compile(
        r"^\s*(\d{4})-(\d{2})-(\d{2})[ T]([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.(\d+))?)?Z?\s*$"
    ),
    "bare": re.compile(r"^\s*(\d{4})(\d{2})(\d{2})([01]\d|2[0-3])([0-5]\d)([0-5]\d)\s*$"),
}
_SAYS_ZONE = re.compile(r"\d:\d{2}(:\d{2}(\.\d+)?)?\s*(Z|UTC|[+-]\d{2}(:?\d{2})?)$")
_ASKED_AS = {"!=": "=", "not in": "in"}  # a complement is of what the other op asks


@dataclass(frozen=True)
class Said:
    """D64: what a condition writes of one end: the moment, at UTC where it is by another clock
    (None: no calendar or clock has it), whether it is a time and of another clock, and whether
    it is the last moment of its day."""

    at: datetime | None
    timed: bool = False
    elsewhere: bool = False
    last: bool = False


def _clock_time(parts: Sequence[str | None]) -> datetime | None:
    """D64: the moment that a year, a month, a day, an hour, a minute, a second and what is below it
    make; None where no calendar or clock has it."""
    year, month, on, hour, minute, second = (int(x or 0) for x in parts[:6])
    micro = int((parts[6] or "").ljust(6, "0")[:6])
    spent = timedelta(hours=hour, minutes=minute, seconds=second, microseconds=micro)
    if minute > 59 or second > 59 or spent > timedelta(days=1):
        return None
    try:
        return datetime(year, month, on) + spent
    except ValueError, OverflowError:
        return None


def _said(text: str) -> Said | None:
    """D64: None: it writes no day."""
    m = _SAID.match(text)
    if m is None:
        bare = _SAID_BARE.match(text)
        parts = [*bare.groups(), None] if bare is not None else []
        return Said(_clock_time(parts), parts[3] is not None, False, _last(parts)) if bare else None
    at, sign = _clock_time(m.groups()[:7]), m.group(8)
    ahead = timedelta(hours=int(m.group(9) or 0), minutes=int(m.group(10) or 0))
    if at is not None and sign is not None:
        try:
            at = None if ahead >= timedelta(days=1) else at - ahead if sign == "+" else at + ahead
        except OverflowError:
            at = None
    return Said(at, m.group(4) is not None, bool(ahead), _last(m.groups()))


def _last(parts: Sequence[str | None]) -> bool:
    return tuple(parts[3:6]) == ("23", "59", "59") and set(parts[6] or "9") == {"9"}


def _seen_writing(t: TableKnowledge, c: ColumnKnowledge) -> tuple[str, bool]:
    """D64: the one form a text's values were seen to be written in ("marked", "bare": a time;
    "days", "bare_days": days alone; "another", of a partition; "": several or none seen), and
    whether any says its zone."""
    newest = t.latest_partition.get(c.name)
    seen = [newest] if newest else [v for v in c.values if v]
    forms = {**_ROW_WRITES, "days": _ISO_DAY, "bare_days": _COMPACT_DAY}
    form = next((f for f, p in forms.items() if seen and all(p.match(v) for v in seen)), "")
    return form or ("another" if newest else ""), any(_SAYS_ZONE.search(v) for v in seen)


def _text_time(c: ColumnKnowledge) -> bool:
    return c.role == "time" and c.type.lower().startswith(("string", "varchar", "char"))


def _texts(literal: Any) -> list[str]:
    return [str(v) for v in (literal if isinstance(literal, list) else [literal])]


def _times_asked(
    t: TableKnowledge, c: ColumnKnowledge, op: str, literal: Any
) -> tuple[Any, list[datetime]]:
    """D64: what a condition asks of a column of times: its values, those of whole days as days
    (YYYY-MM-DD), and the moments they are where one of them is a time of day (none: none is)."""
    op, kind = _ASKED_AS.get(op, op), c.type.lower()
    held, texts = kind.startswith("timestamp"), _texts(literal)
    if not (held or _text_time(c)) or op in ("is null", "is not null", "like", "not like"):
        return literal, []
    if op == "between" and len(texts) != 2:
        return literal, []
    said = [_said(v) for v in texts]
    form, zoned = ("", "zone" in kind) if held else _seen_writing(t, c)

    def as_days(days: list[date]) -> Any:
        written = [d.isoformat() for d in days]
        return written if isinstance(literal, list) else written[0]

    if not all(said) or not any(s.timed for s in said):
        # No time of day. Days are read of every text (§2.3); what else a text is asked, as text.
        days = [s.at.date() for s in said if s is not None and s.at is not None]
        if len(days) == len(said) and form not in ("bare_days", "another"):
            return as_days(days), []
        if held:
            raise Undefined("filter.value_type", f"{c.name}: {texts}")
        return literal, []
    if any(s.at is None for s in said):
        raise Undefined("filter.value_type", f"{c.name}: {texts}")
    if any(s.elsewhere for s in said) and not zoned:
        raise Undefined("filter.value_zone", f"{c.name}: {texts}")
    moments = [s.at for s in said]
    if op == "in" and not all(s.timed for s in said):
        raise uncovered("time.days_among_times", f"{c.name}: {texts}")
    if op == "between" and not said[1].timed:
        moments[1] = datetime.combine(moments[1], time.max)
    if held:
        return literal, moments
    firsts = {"between": [True, False], ">=": [True], "<": [True], "<=": [False], ">": [False]}
    if op in firsts and all(
        not s.elsewhere and (not s.timed or (s.at.time() == time.min if first else s.last))
        for s, first in zip(said, firsts[op], strict=True)
    ):
        return as_days([m.date() for m in moments]), []
    if form in ("days", "bare_days"):
        raise Undefined("filter.value_type", f"{c.name}: {texts}")
    if form not in _ROW_WRITES:
        raise uncovered("time.text_form", f"{t.id}.{c.name}")
    return literal, moments


def _column_asked(
    snapshot: KnowledgeSnapshot, c: Condition
) -> tuple[TableKnowledge, ColumnKnowledge] | None:
    known = (t for t in snapshot.tables if t.id == c.table)
    return next(((t, x) for t in known for x in t.columns if x.name == c.column), None)


def _with_marks(day: re.Match[str]) -> str:
    return f"{day[0][:4]}-{day[0][4:6]}-{day[0][6:]}"


def _with_period_of_times(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """D64: the days a question of no period writes once with their times, on a text, as its
    period."""

    def times(c: Written) -> list[re.Match[str] | None]:
        """What a condition fixing a text to its values writes, where a time is among it."""
        if not isinstance(c, Condition) or c.op not in ("=", "in", "between"):
            return []
        values = [_COMPACT_DAY.sub(_with_marks, v) for v in _texts(c.value)]
        of, said = _column_asked(snapshot, c), [_SAID.match(v) for v in values]
        timed = any(m is not None and m[4] for m in said)
        return said if timed and of is not None and _text_time(of[1]) else []

    timed = [(c, said) for c in spec.filters if (said := times(c))]
    if spec.period is not None or len(timed) != 1 or timed[0][0].op != "between":
        return spec
    c, said = timed[0]
    if len(said) != 2 or any(m is None or m[8] for m in said):
        return spec
    (first, last), days = said, [day(m[0]) for m in said]
    opens = {*first.group(4, 5, 6)} <= {None, "00"} and not (first[7] or "").strip("0")
    closes = last[4] is None or _last(last.groups())
    if not (opens and closes) or None in days or days[0] > days[1]:
        return spec
    of = ColumnRef(table=c.table, column=c.column, via=c.via)
    return spec.model_copy(
        update={
            "filters": [f for f in spec.filters if f is not c],
            "period": Period(start=days[0], end=days[1], column=of),
        }
    )


def _with_days_said(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """The days a question's conditions say as its period: of a partition's key (D4a), of a text
    with their times (D64), from one to another (D4b). An inner question's are its own rows'."""
    if spec.over is None:
        return _with_period_of_days(
            snapshot, _with_period_of_times(snapshot, _key_day(snapshot, spec))
        )
    over = _with_period_of_times(snapshot, _key_day(snapshot, spec.over))
    if not (spec.period or spec.period_relative or spec.windows):
        read = _with_period_of_days(snapshot, over)
        on = read.period.column if read.period else None
        if not any(
            d.fill and d.column != on.column for d in over.dimensions if on and d.time_grain
        ):
            over = read
    spec = spec.model_copy(update={"over": over})
    return _with_period_of_times(snapshot, _key_day(snapshot, spec))


_TIMES = ("date", "timestamp")


def _says_days_apart(spec: QuerySpec | contract.InnerQuery) -> bool:
    """D4b, D83: whether a question says its days otherwise than by conditions."""
    otherwise = ("period", "period_relative", "windows", "during", "funnel")
    return any(getattr(spec, x, None) for x in otherwise) or any(m.window for m in spec.measures)


def _rows_counted(
    snapshot: KnowledgeSnapshot, spec: QuerySpec | contract.InnerQuery
) -> tuple[TableKnowledge | None, set[str]]:
    """D4b, D83: the one table whose rows a question counts, and the dates its metrics are of."""
    counted, dates_of = set(), set()
    for m in spec.measures:
        if m.derive is not None or m.labels is not None:
            continue
        metric = _metric(snapshot, m.metric) if m.metric else None
        below = m.divide_by or (metric.divide_by if metric else None)
        if metric is None:
            counted.add(m.table)
        for one in (metric, _metric(snapshot, below) if below else None):
            if one is not None:
                counted.add(one.table)
                dates_of |= {one.time_column} - {None}
    if not spec.measures:
        source = getattr(spec, "records_from", None)
        counted = {source.table} if source else {d.table for d in spec.dimensions}
    return next((t for t in snapshot.tables if {t.id} == counted), None), dates_of


def _timed(t: TableKnowledge) -> dict[str, ColumnKnowledge]:
    """The dates and times of a table, its texts of one too."""
    return {c.name: c for c in t.columns if _text_time(c) or c.type.lower()[:4] in ("date", "time")}


def _says_a_day_of(t: TableKnowledge, timed: Collection[str], c: Any) -> bool:
    ours = isinstance(c, Condition) and c.table == t.id and not c.via and c.column in timed
    return ours and any(day(v) is not None for v in _texts(c.value))


def _with_period_of_days(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """D4b: the days from one to another that the conditions of a question keep of one date of the
    rows it counts, as its period."""
    if _says_days_apart(spec):
        return spec
    t, dates_of = _rows_counted(snapshot, spec)
    if t is None:
        return spec
    timed = _timed(t)

    def says(c: Any) -> bool:
        return _says_a_day_of(t, timed, c)

    every = list(_every_held(spec.filters))
    held = [c for c in every if says(c) and not _of_a_definition(c)]
    if len({c.column for c in held}) != 1 or len(list(filter(says, _own_leaves(every)))) > len(
        held
    ):
        return spec
    on = timed[held[0].column]
    if not dates_of <= {on.name} or on.name not in _dates_of_its_data(snapshot, t):
        return spec
    if any(
        x.table == t.id and on.name in (x.by, *(n.column for n in x.then))
        for x in _one_rows(spec)
        if not x.as_of
    ):
        return spec  # D60: a span of the order has two readings, a condition on the row one
    if t.temporal_partition_keys and t.role != "event":
        own = [c for m in spec.measures for c in _column_leaves(m.filters) if says(c)]
        if own or on.name != t.temporal_partition_keys[0]:
            return spec
    ends = [_first_and_last(t, on, c) for c in held]
    if None in ends:
        return spec
    first, last = max(a for a, _ in ends), min(b for _, b in ends)
    if first == date.min or last == date.max or first > last:
        return spec
    return spec.model_copy(
        update={
            "filters": [c for c in every if not says(c) or _of_a_definition(c)],
            "period": Period(start=first, end=last, column=ColumnRef(table=t.id, column=on.name)),
        }
    )


def _dates_of_its_data(snapshot: KnowledgeSnapshot, t: TableKnowledge) -> set[str]:
    """D4b: the dates the first and the last day of a table's data are of: its partitions', and
    the one its valid metrics count by (the last of them), or with none its first date."""
    own = {c.name for c in t.columns if c.role == "time" and c.time_sense != "record_keeping"}
    kept = {c.name for c in t.columns if c.time_sense == "record_keeping"}
    by = [
        m.time_column
        for m in snapshot.metrics
        if m.table == t.id and m.status == "valid" and m.time_column and m.time_column not in kept
    ]
    first = [c.name for c in t.columns if c.name in own]
    return {*t.temporal_partition_keys[:1], *(by[-1:] or first[:1])}


def _of_a_definition(c: Written) -> bool:
    """D4b: whether a condition is one a definition the question refers to is made of."""
    return getattr(c, "held", None) is not None


def _every_held(items: Iterable[Written]) -> Iterator[Written]:
    """D36: a list's conditions, those of an all_of in it each its own, but a definition's."""
    for c in items:
        if isinstance(c, contract.ConditionTree) and c.all_of and not _of_a_definition(c):
            yield from _every_held(c.all_of)
        else:
            yield c


def _own_leaves(items: Iterable[Written]) -> Iterator[Written]:
    """D4b: the conditions on a column in a list and in its trees, but those of a definition."""
    for c in items:
        if _of_a_definition(c):
            continue
        if isinstance(c, Condition):
            yield c
        else:
            yield from _own_leaves([*c.all_of, *c.any_of, *c.none_of])


def _first_and_last(
    t: TableKnowledge, of: ColumnKnowledge, c: Condition
) -> tuple[date, date] | None:
    """D4b: the first and the last day a condition keeps every row of (date.min, date.max: none);
    None where it keeps part of a day, or days that are not one after another."""
    values = [_COMPACT_DAY.sub(_with_marks, v) for v in _texts(c.value)]
    said = [_SAID.match(v) for v in values]
    if any(m is None or m[8] or day(m[0]) is None for m in said):
        return None
    if _text_time(of) and _seen_writing(t, of)[0] == "another":
        return None
    days, one = [day(v) for v in values], timedelta(days=1)
    alone = [m[4] is None for m in said]
    opens = [
        m[4] is None or ({m[4], m[5], m[6] or "00"} == {"00"} and not (m[7] or "").strip("0"))
        for m in said
    ]
    closes = [m[4] is None or (_text_time(of) and _last(m.groups())) for m in said]
    if c.op in ("=", "in"):
        return (days[0], days[0]) if all(alone) and len(set(days)) == 1 else None
    if c.op == "between" and len(days) == 2:
        return (days[0], days[1]) if opens[0] and closes[1] else None
    if len(days) != 1:
        return None
    if c.op in (">=", "<"):
        found = (days[0], date.max) if c.op == ">=" else (date.min, days[0] - one)
        return found if opens[0] else None
    if c.op in (">", "<="):
        found = (days[0] + one, date.max) if c.op == ">" else (date.min, days[0])
        return found if closes[0] else None
    return None


def _of_its_day(t: TableKnowledge, c: ColumnKnowledge, literal: Any) -> bool:
    """D64: whether a condition asks days of a text that writes more than days."""
    days = all(map(_ISO_DAY.match, _texts(literal)))
    return days and _text_time(c) and _seen_writing(t, c)[0] in ("", *_ROW_WRITES)


def _own_moment(t: TableKnowledge, c: ColumnKnowledge, value: Any) -> datetime | None:
    """D64: the moment a row's time is; None of no value and of a text that writes none."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    m = _ROW_WRITES[_seen_writing(t, c)[0]].match(value) if value is not None else None
    return _clock_time([*m.groups(), None][:7]) if m is not None else None


def column_holds(
    data: Data, table_id: str, col: ColumnKnowledge, op: str, value: Any, literal: Any
) -> bool:
    """A condition on a column, its times of day as D64 reads them, else as `holds` does."""
    t = data.table(table_id)
    literal, moments = _times_asked(t, col, op, literal)
    if not moments:
        if _of_its_day(t, col, literal) and day(value) is None:
            value = None
        return holds(op, col, value, literal, data.readings)
    if op in _ASKED_AS:
        return not column_holds(data, table_id, col, _ASKED_AS[op], value, literal)
    at = _own_moment(t, col, value)
    if at is None:
        return False
    first, last = moments[0], moments[-1]
    return {
        "=": at in moments,
        "in": at in moments,
        "between": first <= at <= last,
        "<": at < first,
        "<=": at <= first,
        ">": at > first,
        ">=": at >= first,
    }[op]


def _conditions_in(node: Any) -> Iterator[Condition]:
    """Every condition on a column a spec writes, wherever it stands."""
    if isinstance(node, Condition):
        yield node
    elif isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _conditions_in(getattr(node, name))
    elif isinstance(node, list):
        for value in node:
            yield from _conditions_in(value)


def _with_days_asked(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """D64: the spec with its conditions of whole days written in days, as whatever else reads
    them does (D9); one a column of times can not be asked is refused wherever it is written."""
    spec = spec.model_copy(deep=True)
    for c in _conditions_in(spec):
        of = _column_asked(snapshot, c)
        if of is not None and c.code_set is None:
            c.value = _times_asked(*of, c.op, c.value)[0]
    return spec


def condition_holds(data: Data, table_id: str, row: dict, cond: Written) -> bool | None:
    """None: not known of the row, only where one row is kept of each thing (D60)."""
    if isinstance(cond, contract.ConditionTree):
        return _tree_holds(data, table_id, row, cond)
    if cond.code_set is not None:
        return in_code_set(data, table_id, row, cond)
    col = data.column(cond.table, cond.column)
    if cond.op in ("is null", "is not null"):
        literal: Any = None
    else:
        literal = cond.value
        if isinstance(literal, list) and cond.op not in ("=", "!=", "in", "not in", "between"):
            raise Undefined("filter.value", f"{cond.op} takes one value")
        if cond.op in (">", ">=", "<", "<=", "like", "not like") and literal == "":
            raise Undefined("filter.value", "empty")
    value = data.value(table_id, row, cond.table, cond.column, cond.via)
    value = at_digits(value, _of_column(data, cond.table, cond.column))
    held = column_holds(data, cond.table, col, cond.op, value, literal)
    if not held or getattr(cond, "reading", None) != "entries":
        return held
    # D21: none of the entity's rows of the day before holds it.
    table = data.table(table_id)
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    entity = [k for k in table.key_columns if k != key]
    if cond.table != table_id or key is None or not entity:
        raise Undefined("condition.entries_where", cond.column)
    today = _as_date(row[key])
    if today is None:
        return False
    before = today - timedelta(days=1)
    return not any(
        _as_date(other[key]) == before
        and all(other[k] == row[k] for k in entity)
        and kept_by_rules(data, table_id, other)
        and column_holds(data, cond.table, col, cond.op, other[cond.column], literal)
        for other in data.rows[table_id]
    )


# D36 (cond.tree): a condition is a column's, or a tree of them and of numbers compared.
Written = Condition | contract.ConditionTree


def _tree_holds(data: Data, table_id: str, row: dict, tree: contract.ConditionTree) -> bool | None:
    """D36 (cond.tree), two-valued but for one row kept of each thing (D60): a group's
    conditions each read on the row as one alone is (a column's complement keeps its NULL
    rows, §2.3), then every one (all_of), any (any_of) or none (none_of); a number compared
    holds where both sides are a number. Every condition of a group is read, so that one the
    definitions refuse is refused wherever it is written. A group's figure compared is no
    condition on a row."""
    if tree.compared is not None:
        return _compared_holds(data, table_id, row, tree.compared)
    if tree.columns is not None:
        return _columns_holds(data, table_id, row, tree.columns)
    if tree.figure is not None:
        raise Undefined("condition.grain", "a group's figure where rows are chosen")
    if tree.one_row is not None:
        return _one_row_holds(data, table_id, row, tree.one_row)
    if tree.thing_rows is not None:
        return _thing_rows_hold(data, table_id, row, tree.thing_rows)
    held = [condition_holds(data, table_id, row, x) for x in tree.items]
    if tree.all_of:
        return False if False in held else None if None in held else True
    either = True if True in held else None if None in held else False
    return either if tree.any_of or either is None else not either


def _one_row_holds(data: Data, table_id: str, row: dict, x: contract.OneRow) -> bool | None:
    """D60: whether the row (of its table, or the one a row reaches there) is the one picked
    of its thing; None where that is not known."""
    here: dict | None = row
    if x.table != table_id or x.via:
        chain = data.path(table_id, x.table, x.via)
        if chain is None:
            raise uncovered("condition.unreachable", f"{table_id} -> {x.table}")
        for join in chain:
            here = data.parent_row(join, here) if here is not None else None
    return _kept_of_each(data, x)[id(here)] if here is not None else None


def _in_order(table: TableKnowledge, x: contract.OneRow) -> list[tuple[str, bool]]:
    """D60: the columns the rows are put in order by, and whether from the least: those said,
    then the counted key."""
    said = [(x.by, x.earliest)] if x.by is not None else []
    said += [(n.column, n.earliest) for n in x.then]
    counted = table.key_columns if table.key_verified else next(iter(table.unique_sets), [])
    return [*said, *((k, x.earliest or x.by is None) for k in counted)]


# D60: a figure of rows one of each thing is kept of in no order, where something asked of them
# tells a thing's rows apart: no number.
APART = "one_row.apart"

# A column as a condition writes it: its table, its name, and the joins to it.
Ref = tuple[str, str, Sequence[str]]


def _any_row(c: Written) -> bool:
    """D60: a condition of one row of each thing where nothing says which."""
    return isinstance(c, contract.ConditionTree) and c.one_row is not None and c.one_row.by is None


def _holds_picked_last(data: Data, table: str, row: dict, c: Written) -> bool | None:
    """D60: a condition as a count of things asks it: a row kept of its thing in no order is any
    that can be the thing's."""
    if not _any_row(c):
        return condition_holds(data, table, row, c)
    x = c.one_row
    its = all(row[name] is not None for name in x.each) and kept_by_rules(data, x.table, row)
    return its and _can_be_kept(data, x, row)


def _counted_once(
    data: Data,
    table: str,
    asked: Sequence[Written],
    chosen: Sequence[Written],
    beside: Iterable[Ref],
    counts: bool,
) -> list[contract.OneRow]:
    """D60: of a figure of the rows of `table` that hold each of `asked` (`counts`: their number),
    the conditions of no order whose things it counts each once; none where the figure is of the
    row picked, as it is where what a case or a label chooses by (`chosen`), or an alternative,
    asks whether a row is. `beside`: the other columns asked of a row. Refused where there is no
    such number."""
    asked = _flat(asked)
    once = [c.one_row for c in asked if _any_row(c)]
    every = [x for x in _one_rows([*asked, *chosen]) if x.by is None]
    if any(x.table != table or x.via for x in every):
        raise Undefined(APART, "of a row the counted one reaches")
    if counts and len(once) == len(every):
        if len({frozenset(x.each) for x in once}) > 1:
            raise Undefined(APART, "of several things at once")
        return once
    beside = list(beside)
    for x in every:
        read = [ref for c in (*asked, *chosen) for ref in _asked_beside(data, c, x)]
        if not _of_the_thing(data, [x], [*read, *beside]):
            raise Undefined(APART, "a row picked where another of its thing is asked otherwise")
        if not _in_order(data.table(x.table), x):
            raise Undefined("condition.one_row_order", x.table)
    return []


def _asked_beside(data: Data, c: Written, x: contract.OneRow | None = None) -> Iterator[Ref]:
    """D60: the columns a condition reads, but for those of the one row `x` itself."""
    if isinstance(c, contract.ConditionTree) and c.one_row is not None:
        y = c.one_row
        if y == x:
            return
        order = [name for name, _ in _in_order(data.table(y.table), y)]
        yield from ((y.table, name, y.via) for name in (*y.each, *order))
        for inner in y.among:
            yield from ((t, name, y.via) for t, name, _ in _asked_beside(data, inner))
    elif isinstance(c, contract.ConditionTree) and c.items:
        for inner in c.items:
            yield from _asked_beside(data, inner, x)
    else:
        yield from _condition_columns(c)


def _of_the_thing(data: Data, those: Sequence[contract.OneRow], read: Iterable[Ref]) -> bool:
    """D60: whether every row that can be a thing's (of each of `those`, one thing) says the same
    in each of these columns: one of `each`, one `among` holds to one value, or one of the row that
    such columns lead to."""
    alike = {name for x in those for name in x.each}
    for c in _flat([c for x in those for c in x.among]):
        equal = isinstance(c, Condition) and c.op in ("=", "in") and c.code_set is None
        if equal and (not isinstance(c.value, list) or len(c.value) == 1):
            alike.add(c.column)
    for table, column, via in read:
        chain = data.path(those[0].table, table, via)
        if chain is None:
            return False
        first = {column}
        if chain:
            first = {mine for mine, _ in chain[0].pairs} | {*(chain[0].aligned_on or ())[:1]}
        if not first <= alike:
            return False
    return True


def _refuse_dated_by_order(asked: Any, read: Collection[tuple[str, str]]) -> None:
    """D60: a span of time read along a column (`read`: table and name) the rows `asked`
    keeps one of each thing of are put in order by."""
    for x in _one_rows(asked):
        said = [x.by, *(n.column for n in x.then)] if x.by is not None else []
        if any((x.table, c) in read for c in said):
            raise Undefined("condition.one_row_period", f"{x.table}.{x.by}")


def _kept_of_each(data: Data, x: contract.OneRow) -> dict[int, bool | None]:
    """D60: of each row of the table, whether it is the one picked of its thing."""
    said = x.model_dump_json(exclude={"via"})
    if not _in_order(data.table(x.table), x):
        raise Undefined("condition.one_row_order", x.table)
    if said not in data.kept_one:
        found: dict[int, bool | None] = {id(r): None for r in data.rows[x.table]}
        can_be: dict[tuple, list[dict]] = {}
        for r in data.rows[x.table]:
            thing = tuple(r[c] for c in x.each)
            if None in thing or not kept_by_rules(data, x.table, r):
                continue
            found[id(r)] = False
            if _can_be_kept(data, x, r):
                can_be.setdefault(thing, []).append(r)
        for thing, those in can_be.items():
            alike = _first_of(data.table(x.table), x, those)
            taken = _taken(data.readings).get(_tied(said, thing), 0)
            found[id(alike[taken])] = True
        data.kept_one[said] = found
    return data.kept_one[said]


STATE_OF = "the state of "
GRADES_THINGS = "a state that things are graded by"


def _state_by_sense(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """D83: a question of a day's state asked of the newest row of each thing, as one that names
    the state of that day (D60)."""
    asked = spec.over if spec.over is not None else spec
    ones = list(_one_rows(spec))
    if spec.time_sense != "day_state" or not ones:
        return spec
    t, _ = _rows_counted(snapshot, asked)
    if t is None or t.temporal_partition_keys:
        return spec
    days = {c.name for c in t.columns if c.type.lower()[:4] in ("date", "time")}
    if any(x.table != t.id or x.via or x.earliest or x.by not in days for x in ones):
        return spec

    def named(node: Any) -> Any:
        if isinstance(node, list):
            return [named(x) for x in node]
        if isinstance(node, contract.OneRow):
            return node.model_copy(update={"as_of": True})
        if not isinstance(node, BaseModel):
            return node
        held = {name: getattr(node, name) for name in type(node).model_fields}
        return node.model_copy(update={name: named(x) for name, x in held.items()})

    state = named(spec).model_copy(update={"time_sense": "unstated"})
    if _says_days_apart(spec) or _says_days_apart(asked):
        return state
    last = _last_said(t, asked)
    if last is None or len(last) > 1 or (not last and any(x.kind == "period" for x in spec.stated)):
        return spec
    return state


def _last_said(t: TableKnowledge, asked: QuerySpec | contract.InnerQuery) -> set[date] | None:
    """D83: the last days that a question's own conditions keep of the dates of its rows; None where
    one says a day in another way."""
    timed = _timed(t)
    every = list(_every_held(asked.filters))
    said = [c for c in _own_leaves(every) if _says_a_day_of(t, timed, c)]
    apart = [c for m in asked.measures for c in _own_leaves(m.filters)]
    if any(c not in every for c in said) or any(_says_a_day_of(t, timed, c) for c in apart):
        return None
    ends = [_first_and_last(t, timed[c.column], c) for c in said]
    if None in ends:
        return None
    return {last for _, last in ends} - {date.max}


def _state_asked(
    snapshot: KnowledgeSnapshot, spec: QuerySpec
) -> tuple[QuerySpec, date | None, bool]:
    """D60: a question of the state of a day, as one of no period, and that day. And whether it is
    what things are graded by (D83), whose rows after that day are not there."""
    asked = spec.over if spec.over is not None else spec

    def whole(conditions: Iterable[Written]) -> list[contract.OneRow]:
        found = []
        for c in conditions:
            if isinstance(c, contract.ConditionTree):
                found += whole(c.all_of)
                found += [c.one_row] if c.one_row is not None and c.one_row.as_of else []
        return found

    counted = [m for m in asked.measures if m.derive is None and m.labels is None]
    apart = [len(whole(m.filters)) for m in counted]
    states = [x for x in _one_rows(spec) if x.as_of]
    grades = [x for d in asked.dimensions if d.labels for x in _one_rows(d.labels) if x.as_of]
    by_grade = False
    if not whole(asked.filters) and (not apart or 0 in apart):
        same = len(grades) == len(states) and all(x == states[0] for x in states)
        by_grade = same and bool(counted)
        if not by_grade:
            raise uncovered("plan.unplanned", "the state of a day of a row that need not be it")
    groups = [*spec.dimensions, *(asked.dimensions if asked is not spec else [])]
    if any(d.time_grain for d in groups):
        raise Undefined("condition.one_row_period", "a state of several days")
    others = [spec.rows_in, spec.windows, spec.during, spec.near, spec.funnel, spec.parts]
    others += [x for m in asked.measures for x in (m.rows_in, m.window, m.between, m.gap)]
    others += [m.period_shift or m.opening for m in asked.measures] + [d.rows_in for d in groups]
    if spec.over is not None:  # days of its own, said as a period or as from one to another (D4b)
        others += [spec.over.period, spec.over.windows, spec.over.rows_in]
    if any(others):
        raise uncovered("plan.unplanned", "the period of a state read by more than it")
    last = spec.period.end if spec.period else None
    t, _ = _rows_counted(snapshot, asked)
    if last is None and t is not None and t.id == states[0].table:
        told = _last_said(t, asked)
        if told is None or len(told) > 1:
            raise uncovered("plan.unplanned", "the last day of a state told otherwise")
        last = next(iter(told), None)
    if by_grade and last is not None:
        x, after = states[0], (last + timedelta(days=1)).isoformat()
        there = Condition(table=x.table, column=x.by, op="<", value=after)
        kept = asked.model_copy(update={"filters": [*asked.filters, there]})
        spec = kept if asked is spec else spec.model_copy(update={"over": kept})
    return spec.model_copy(update={"period": None}), last, by_grade


def _can_be_kept(data: Data, x: contract.OneRow, r: dict) -> bool:
    """D60: whether the row can be the one of its thing: it holds the condition's own conditions
    and, of the state of a day, is of a day no later than it."""
    if x.as_of:
        last = next(y.removeprefix(STATE_OF) for y in data.readings if y.startswith(STATE_OF))
        on = day(r[x.by])
        if last != "None" and (on is None or on.isoformat() > last):
            return False
    return all(condition_holds(data, x.table, r, c) for c in x.among)


def _first_of(table: TableKnowledge, x: contract.OneRow, rows: list[dict]) -> list[dict]:
    """D60: the rows no other is before: of those of a value the ones of the latest (or the
    earliest), column after column."""
    for column, earliest in _in_order(table, x):
        held = [_order_value(r[column]) for r in rows if r[column] is not None]
        if held:
            first = min(held) if earliest else max(held)
            rows = [r for r in rows if r[column] is not None and _order_value(r[column]) == first]
    return rows


def _tied(said: str, thing: tuple) -> str:
    return f"{said} {thing!r}"


ONE_ROW_TAKEN = "one row taken "


def _taken(readings: frozenset[str]) -> dict[str, int]:
    """D60: which of the rows alike in every order is taken of each thing (said of the first
    where nothing says)."""
    said = next((r for r in readings if r.startswith(ONE_ROW_TAKEN)), None)
    return json.loads(said.removeprefix(ONE_ROW_TAKEN)) if said is not None else {}


def _one_rows(node: Any) -> Iterator[contract.OneRow]:
    """D60: every such condition a question writes, wherever it does."""
    if isinstance(node, contract.OneRow):
        yield node
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _one_rows(getattr(node, name))
    elif isinstance(node, (list, tuple)):
        for inner in node:
            yield from _one_rows(inner)


def _ways_taken(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    readings: frozenset[str],
) -> list[str]:
    """D60: each way of taking one of the rows alike of every thing that has several, as a
    reading: none where no thing has."""
    asked = {x.model_dump_json(exclude={"via"}): x for x in _one_rows(spec)}
    data = Data(snapshot, rows, readings)
    several: dict[str, int] = {}
    for said, x in asked.items():
        _one_row_checked(data, x)  # wherever it is asked, whether or not any row is read
        table = data.table(x.table)
        if not _in_order(table, x):
            continue  # none is picked: its things are counted once, or it is refused
        can_be: dict[tuple, list[dict]] = {}
        for r in data.rows[x.table]:
            if kept_by_rules(data, x.table, r) and _can_be_kept(data, x, r):
                can_be.setdefault(tuple(r[c] for c in x.each), []).append(r)
        for thing, those in can_be.items():
            if None not in thing and len(alike := _first_of(table, x, those)) > 1:
                several[_tied(said, thing)] = len(alike)
    if math.prod(several.values()) > ONE_ROW_WAYS:
        raise uncovered("one_row.ways", f"{len(several)} things of rows alike")
    ways = itertools.product(*(range(n) for n in several.values()))
    return [
        ONE_ROW_TAKEN + json.dumps(dict(zip(several, way, strict=True))) for way in ways if several
    ]


def _one_row_checked(data: Data, x: contract.OneRow) -> None:
    """D60: whose columns are the table's own, read whatever rows there are."""
    table = data.table(x.table)
    for name in (*x.each, *(n for n, _ in _in_order(table, x))):
        data.column(x.table, name)
    if table.temporal_partition_keys:
        raise uncovered("plan.unplanned", "one row of each thing of dated partitions")
    for c in x.among:
        _on_rows(c)
        if any(t != x.table or via for t, _, via in _condition_columns(c)):
            raise uncovered("plan.unplanned", "one row of each thing among another table's")
        if any(isinstance(leaf, contract.OneRow) for leaf in _leaves(c)):
            raise uncovered("plan.unplanned", "one row of each thing among those kept so")
    _columns_kinds(data, x.among)


def _compared_holds(data: Data, table: str, row: dict, x: contract.NumbersCompared) -> bool:
    """D36: the row's number (D33) compared with a number as written or with another of the
    row's; no number on either side, no comparison (`!=` too). Exact unless a side is a
    double (SQL compares a decimal with a double as doubles), one worked out by D72."""
    other = x.other or contract.Expression(number=x.value)
    with localcontext() as context:
        context.prec = 120
        a, b = _row_value(data, table, row, x.expression), _row_value(data, table, row, other)
    if a is None or b is None:
        return False
    ways = [_row_come_by(data, table, e) for e in (x.expression, other)]
    return _COMPARED[x.op](*_compared_as(a, b, *ways))


def _kind(type_: str) -> str:
    """D36b: the kind two columns compared share: a number of any numeric type, a text, a
    date, a timestamp, a truth value; any other type its own."""
    t = type_.lower().replace(" ", "")
    if _numeric(t):
        return "number"
    if t.startswith(("varchar", "char", "string")):
        return "text"
    if t.startswith("timestamp"):
        return "timestamp"
    if t.startswith("date"):
        return "date"
    return "boolean" if t.startswith("boolean") else t


_DAY_FORMS = {
    "iso day": _ISO_DAY,
    "iso time": _ISO_TIME,
    "compact day": _COMPACT_DAY,
    "compact time": _COMPACT_TIME,
}
_TIME_FORMS = ("timestamp", "iso time", "compact time")


def _day_form(data: Data, ref: contract.ColumnRef) -> str | None:
    """D36b: how a column writes the days or times it holds: its type, or a text date's
    form as its newest partition or its samples show it ("day": not measured, read as
    days). None: it holds neither."""
    t, c = data.table(ref.table), data.column(ref.table, ref.column)
    if (kind := _kind(c.type)) in ("date", "timestamp"):
        return kind
    if kind != "text" or c.role != "time":
        return None
    newest = t.latest_partition.get(c.name)
    seen = [newest] if newest else [v for v in c.values if v]
    for name, form in _DAY_FORMS.items():
        if seen and all(form.match(v) for v in seen):
            return name
    return None if newest else "day"


def _by_day(data: Data, x: contract.ColumnsCompared) -> bool:
    """D36b: whether two columns compared are read by the day each falls on: a time and a
    day, or days written in two ways. Refused (compare.unlike): two times written in two
    ways, or columns of two kinds."""
    a, b = _day_form(data, x.column), _day_form(data, x.other)
    if a and b and (a in _TIME_FORMS) != (b in _TIME_FORMS):
        return True
    if a and b and a != b and a not in _TIME_FORMS:
        return True
    left, right = (data.column(r.table, r.column).type for r in (x.column, x.other))
    if _kind(left) != _kind(right) or (a and b and a != b):
        raise Undefined("compare.unlike", f"{left} with {right}")
    return False


def _columns_kinds(data: Data, items: Iterable[Written]) -> None:
    """D36b: two columns compared can be, wherever they are written, whether or not any row
    is read (refused, compare.unlike)."""
    for c in items:
        for x in _leaves(c):
            if isinstance(x, contract.ColumnsCompared):
                _by_day(data, x)
            elif isinstance(x, contract.OneRow):
                _one_row_checked(data, x)


def _columns_holds(data: Data, table: str, row: dict, x: contract.ColumnsCompared) -> bool:
    """D36b (cond.columns): the row's value of one column compared with its value of
    another, as stored, both of one kind (else refused, compare.unlike), or by the day each
    falls on (_by_day); no value on either side, no comparison (`!=` too). Numbers exact
    unless one is a double."""
    a_col = data.column(x.column.table, x.column.column)
    b_col = data.column(x.other.table, x.other.column)
    a = data.value(table, row, x.column.table, x.column.column, x.column.via)
    b = data.value(table, row, x.other.table, x.other.column, x.other.via)
    if _by_day(data, x):
        a, b = day(a), day(b)
    else:
        a, b = _comparable(a_col, a), _comparable(b_col, b)
    if a is None or b is None:
        return False
    if isinstance(a, float) or isinstance(b, float):
        a, b = float(a), float(b)
    return _COMPARED[x.op](a, b)


_COMPARED: dict[str, Callable[[Any, Any], bool]] = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


class _Told(contract.Condition):
    """A condition of a definition placed: read from the definition's own table's rows (D57)."""

    held: str | None = None


def _flat(
    conditions: Iterable[contract.Condition | contract.ConditionTree], held: str | None = None
) -> list[contract.Condition | contract.ConditionTree]:
    """D36: a list of conditions keeps a row that holds each; an all_of in it is the same
    list written once more, read as its conditions, each its own. `held`:
    the definition they are of, which each stays one of (D57)."""
    found: list[contract.Condition | contract.ConditionTree] = []
    for c in conditions:
        tag = getattr(c, "held", None) or held
        if isinstance(c, contract.ConditionTree) and c.all_of:
            found += _flat(c.all_of, tag)
        elif tag is None:
            found.append(c)
        elif isinstance(c, contract.ConditionTree):
            found.append(c.model_copy(update={"held": tag}))
        else:
            said = {name: getattr(c, name) for name in type(c).model_fields}
            found.append(_Told.model_construct(**{**said, "held": tag}))
    return found


def _leaves(
    c: Written,
) -> Iterator[
    Condition
    | contract.NumbersCompared
    | contract.ColumnsCompared
    | contract.MeasureCompare
    | contract.OneRow
]:
    if isinstance(c, Condition):
        yield c
    elif c.compared is not None:
        yield c.compared
    elif c.columns is not None:
        yield c.columns
    elif c.figure is not None:
        yield c.figure
    elif c.one_row is not None:
        yield c.one_row
    else:
        for x in c.items:
            yield from _leaves(x)


def _column_leaves(items: Iterable[Written]) -> list[Condition]:
    return [x for c in items for x in _leaves(c) if isinstance(x, Condition)]


def _required(items: Iterable[Written]) -> list[Condition]:
    """D36: the conditions on a column every row a list keeps holds: each of the list, and
    those of an all_of in it, or of an any_of of one; never one of an alternative or a
    complement. A column compared with a number is the condition on it (D36), and a row kept in
    no order is one of those its `among` holds of (D60), of the row it is read of."""
    found: list[Condition] = []
    for c in items:
        if isinstance(c, Condition):
            found.append(c)
        elif c.all_of or len(c.any_of) == 1:
            found += _required(c.all_of or c.any_of)
        elif c.compared is not None:
            one, other = c.compared.expression, c.compared.other
            given = other.number if other is not None else c.compared.value
            if one.column is None and other is not None:
                one, given = other, one.number
            if one.column is not None and given is not None:
                of = {"table": one.column.table, "column": one.column.column, "via": one.column.via}
                found.append(Condition(**of, op=c.compared.op, value=str(given)))
        elif c.one_row is not None and c.one_row.by is None:
            of_it = {"via": c.one_row.via}
            found += [x.model_copy(update=of_it) for x in _required(c.one_row.among)]
    return found


def _expression_reads(e: contract.Expression) -> Iterator[tuple[str, tuple[str, ...]]]:
    """(table, via) of each column a number of the row reads, its case's conditions' too."""
    if e.column is not None:
        yield e.column.table, tuple(e.column.via)
    if e.mapped is not None:
        yield e.mapped.table, tuple(e.mapped.via)
    for column in _moment_columns(e):
        yield column.table, tuple(column.via)
    if e.case is not None:
        for b in e.case.branches:
            yield from _reads([b.when])
            yield from _expression_reads(b.then)
        if e.case.otherwise is not None:
            yield from _expression_reads(e.case.otherwise)
    for x in (e.left, e.right, e.sqrt, _rounded_of(e), *_applied_to(e)):
        if x is not None:
            yield from _expression_reads(x)


def _rounded_of(e: contract.Expression) -> contract.Expression | None:
    """D53: the number one brings to a multiple of its unit."""
    return e.rounded.of if e.rounded is not None else None


def _applied_to(e: contract.Expression) -> list[contract.Expression]:
    """D73: the numbers a function is of: one, and the power after it."""
    if e.applied is None:
        return []
    return [x for x in (e.applied.of, e.applied.by) if x is not None]


def _chosen_among(m: contract.Moment) -> list[contract.Moment]:
    """D48: the moments one is chosen among, in their order (none: it is one of its own)."""
    return [*m.first_of, *m.latest_of, *m.earliest_of]


def _moment_columns(e: contract.Expression) -> Iterator[contract.ColumnRef]:
    """D48: the columns the two ends of a time between are read from, in order."""
    left = [e.elapsed.end, e.elapsed.start] if e.elapsed is not None else []
    while left:
        m = left.pop()
        if m.column is not None:
            yield m.column
        left += reversed(_chosen_among(m))


def _reads(items: Iterable[Written]) -> list[tuple[str, tuple[str, ...]]]:
    """(table, via) of each column the conditions read, the numbers they compare too."""
    return [read for c in items for x in _leaves(c) for read in _leaf_reads(x)]


def _leaf_reads(x: Any) -> list[tuple[str, tuple[str, ...]]]:
    """The same of one of their leaves."""
    if isinstance(x, Condition | contract.OneRow):
        return [(x.table, tuple(x.via))]
    if isinstance(x, contract.ColumnsCompared):
        return [(r.table, tuple(r.via)) for r in (x.column, x.other)]
    if isinstance(x, contract.NumbersCompared):
        compared = [x.expression, *([x.other] if x.other is not None else [])]
        return [read for e in compared for read in _expression_reads(e)]
    return []


def _shape(c: Written) -> tuple[int, int]:
    """D36: a condition's nodes (groups and leaves) and the groups nested along its deepest
    path (a leaf: one node, no depth)."""
    if isinstance(c, Condition) or not c.items:
        return 1, 0
    shapes = [_shape(x) for x in c.items]
    return 1 + sum(n for n, _ in shapes), 1 + max(d for _, d in shapes)


def _shaped(c: Written) -> None:
    nodes, depth = _shape(c)
    if depth > contract.CONDITION_DEPTH:
        raise Undefined("condition.too_deep", f"{depth} groups nested")
    if nodes > contract.CONDITION_NODES:
        raise Undefined("condition.too_many", f"{nodes} nodes")


def _on_rows(c: Written) -> None:
    """D36: a condition on the row, within its limits, of no group's figure."""
    _shaped(c)
    if any(isinstance(x, contract.MeasureCompare) for x in _leaves(c)):
        raise Undefined("condition.grain", "a group's figure where rows are chosen")


def _cases(e: contract.Expression | None) -> Iterator[contract.Case]:
    if e is None:
        return
    if e.case is not None:
        yield e.case
        for b in e.case.branches:
            yield from _cases(b.then)
        yield from _cases(e.case.otherwise)
    yield from _cases(e.sqrt)
    yield from _cases(_rounded_of(e))
    for x in _applied_to(e):
        yield from _cases(x)
    yield from _cases(e.left)
    yield from _cases(e.right)


def _treed(measures: Iterable[Measure], filters: Iterable[Written], *, cases: bool = True) -> bool:
    """D36-D39: a tree, a case or labels written anywhere among these."""
    return any(not isinstance(c, Condition) for c in filters) or any(
        m.labels is not None
        or (cases and any(True for _ in _cases(m.expression)))
        or any(not isinstance(c, Condition) for c in m.filters)
        for m in measures
    )


# The fields a measure of labels (D39) and a breakdown by labels (D38) take none of.
_NOT_LABELLED = (
    "metric",
    "aggregation",
    "table",
    "column",
    "by",
    "filters",
    "rows_in",
    "gap",
    "between",
    "expression",
    "window",
    "period_shift",
    "opening",
    "divide_by",
    "denominator_scope",
    "ranked_by",
    "derive",
    "overall",
    "reading",
    "given_in",
)
_NOT_LABELLED_ROW = ("column", "via", "rows_in", "bins", "time_grain", "fill", "given_in")


def _with_trees(spec: QuerySpec) -> QuerySpec:
    """D36-D39 read before anything else reads the spec's conditions: the refusals they
    define, the shapes the definitions do not cover with them yet (not covered), and each
    list's all_of read as its conditions (D36). An inner query's are its own question's (D20)."""
    if spec.over is not None:
        asked = _as_question(spec.over).model_copy(update={"top": spec.over.top})
        own = _with_trees(asked)
        said = {"measures": own.measures, "filters": own.filters}
        spec = spec.model_copy(update={"over": spec.over.model_copy(update=said)})
    _thing_rows_placed(spec)
    if not _treed(spec.measures, spec.filters) and not any(d.labels for d in spec.dimensions):
        return spec
    for d in spec.dimensions:
        if d.labels is not None:
            taken = [n for n in _NOT_LABELLED_ROW if getattr(d, n)]
            if taken:
                raise Undefined("labels.fields", f"{d.label}: {taken}")
    labelled = {i for i, m in enumerate(spec.measures) if m.labels is not None}
    for i in sorted(labelled):
        m = spec.measures[i]
        taken = [n for n in _NOT_LABELLED if getattr(m, n)]
        if m.decimals is not None:
            taken.append("decimals")  # a label has no places (D44), 0 none
        if taken:
            raise Undefined("labels.fields", f"{m.label}: {taken}")
    used = [
        *([spec.top.measure] if spec.top else []),
        *([spec.top_per_group.measure] if spec.top_per_group else []),
        *(x for c in spec.compare for x in (c.measure, c.other) if x is not None),
        *(x for m in spec.measures if m.derive for x in _derived_from(m.derive)),
        *(
            x
            for m in spec.measures
            if m.labels is not None
            for b in m.labels.branches
            for f in _leaves(b.when)
            if isinstance(f, contract.MeasureCompare)
            for x in (f.measure, f.other)
        ),
    ]
    if any(x in labelled for x in used if x is not None):
        raise Undefined("labels.as_figure", "a label is no figure")
    # An outer question reads the inner result as it reads a table: its trees, cases and
    # labels are of those rows.
    if (
        spec.funnel is not None
        or spec.during is not None
        or spec.top_share is not None
        or any(d.membership is not None for d in spec.dimensions)
    ):
        raise uncovered("plan.unplanned", "a tree, a case or labels in this shape")
    written: list[Written] = [*spec.filters, *(c for m in spec.measures for c in m.filters)]
    for c in _flat(written):
        if isinstance(c, contract.ConditionTree):
            _on_rows(c)
            if any(isinstance(x, Condition) and x.reading == "entries" for x in _leaves(c)):
                raise Undefined("condition.entries_alternative", "entries in an alternative")
    for m in spec.measures:
        for case in _cases(m.expression):
            for b in case.branches:
                _on_rows(b.when)
    for d in spec.dimensions:
        for b in d.labels.branches if d.labels else []:
            if any(isinstance(x, contract.MeasureCompare) for x in _leaves(b.when)):
                raise Undefined("labels.figure_on_row", d.label)
            _shaped(b.when)
    for m in spec.measures:
        for b in m.labels.branches if m.labels else []:
            _shaped(b.when)
            if any(not isinstance(x, contract.MeasureCompare) for x in _leaves(b.when)):
                raise Undefined("labels.row_on_group", m.label)
            for f in _leaves(b.when):
                assert isinstance(f, contract.MeasureCompare)
                if any(
                    x is not None and not 0 <= x < len(spec.measures) for x in (f.measure, f.other)
                ):
                    raise Undefined("compare.index")
                if (f.other is None) == (f.value is None):
                    raise Undefined("compare.value")
    return spec.model_copy(
        update={
            "filters": _flat(spec.filters),
            "measures": [m.model_copy(update={"filters": _flat(m.filters)}) for m in spec.measures],
        }
    )


def _as_date(value: Any) -> date | None:
    """A partition's day, however it is written (a date, 2026-07-28, 20260728)."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    text = str(value)
    try:
        return (
            date.fromisoformat(text[:10])
            if "-" in text
            else date(int(text[:4]), int(text[4:6]), int(text[6:8]))
        )
    except ValueError:
        return None


def in_code_set(data: Data, table_id: str, row: dict, cond: Condition) -> bool:
    """D21."""
    found = next((s for s in data.snapshot.code_sets if s.id == cond.code_set), None)
    if found is None:
        raise Undefined("filter.code_set_unknown", str(cond.code_set))
    if cond.op not in ("in", "not in") or cond.value not in ("", []):
        raise Undefined("filter.code_set_op", cond.op)
    if f"{cond.table}.{cond.column}" not in found.columns:
        raise Undefined("filter.code_set_column", f"{cond.table}.{cond.column}")
    code = data.value(table_id, row, cond.table, cond.column, cond.via)
    dictionary = data.table(found.table)
    counted = data.table(table_id)
    times = [c.name for c in counted.columns if c.role == "time"]
    own = next(iter(counted.temporal_partition_keys), None) or (
        times[0] if len(times) == 1 else None
    )
    newest = day(next(iter(dictionary.latest_partition.values()), None))
    if found.valid is not None and own is None and newest is None:
        raise Undefined("filter.code_set_day", found.id)
    on = day(row[own]) if own else newest
    member = False
    for entry in data.rows[found.table]:
        if any(str(entry[k]) != v for k, v in dictionary.latest_partition.items()):
            continue
        if any(entry[k] != v for k, v in found.key) or entry[found.code_column] != code:
            continue
        if code is None or not kept_by_rules(data, found.table, entry):
            continue
        if found.valid is not None:
            first, last = (day(entry[c]) for c in found.valid)
            if on is None or first is None or last is None or not first <= on <= last:
                continue
        member = True
        break
    return member if cond.op == "in" else not member


# ======================================================================================
# Measures and their time (§2.1 resolve) and additivity (§3)
# ======================================================================================


@dataclass(frozen=True)
class ParentDate:
    """D54: the date of the row of `table` a counted row belongs to."""

    table: str
    column: str
    via: tuple[str, ...] = ()


@dataclass
class Figure:
    """A base measure as the definitions read it."""

    index: int
    label: str
    table: str
    agg: str
    column: str | None
    conditions: list[Written]
    rows_in: list[RowsIn]
    # The aggregation time (§2.1): a column of its table, or that of the row each of its rows
    # belongs to (D54). None: timeless.
    time: str | ParentDate | None
    time_ambiguous: list[str] = field(default_factory=list)
    # The date of its own table a time bucket meets it on (D12); another only by D54.
    grouped_on: str | None = None
    divide_by: Figure | None = None
    gap: contract.Gap | None = None
    key_target: bool = False  # count_distinct over a verified one-column key
    who: Any = None  # D22: the table's row identity of `column`, if it has one
    own_date: str | None = None  # the metric's time_column (D12)
    by: str | None = None  # first/last: the column rows are ordered by (D22); list: its order
    descending: bool = False  # list: from the largest `by` (definition table agg.list)
    separator: str = ", "  # list: what its values are joined with
    between: contract.Between | None = None  # D24
    window: contract.Window | None = None  # D25, the figure's own
    shift: str | None = None  # D26
    # AVG's DECIMAL input is read as binary64 before adding; SUM remains exact.
    decimal_average: bool = False
    expression: contract.Expression | None = None  # D33
    count_all_inputs: bool = False
    unknown_if_missing: bool = False  # D46: no figure where a counted row has no value
    expression_kind: str = ""  # D33: integer, decimal or double
    # D60: the columns that say the things it counts each once (none: it counts rows). `spread`:
    # several groups may hold one; `mixed`: so may its rows and those its own conditions leave out.
    once: tuple[str, ...] = ()
    spread: bool = False
    mixed: bool = False


@dataclass
class LabelFigure:
    """D39 (measure.labels): the label each group's figures choose."""

    index: int
    label: str
    labels: contract.Labels


@dataclass
class DerivedFigure:
    index: int
    label: str
    derive: contract.Derived


def _metric(snapshot: KnowledgeSnapshot, metric_id: str) -> MetricKnowledge:
    for m in snapshot.metrics:
        if m.id == metric_id and m.status == "valid":
            return m
    raise Undefined("metric.unknown", metric_id)


def time_columns(t: TableKnowledge) -> list[str]:
    return [c.name for c in t.columns if c.role == "time"]


def dated_columns(t: TableKnowledge) -> list[str]:
    """§2.1's time dimension of a table: a column of the time role, or one typed as a date
    or a time whatever its role (a breakdown by its month is along time). An inner
    query's result has none: a bucket of its values is a breakdown of its rows (D9)."""
    if t.id == "over":
        return []
    return [
        c.name
        for c in t.columns
        if c.role == "time" or c.type.lower().startswith(("date", "timestamp"))
    ]


def _partition_range(data: Data, f: Figure) -> list[Condition]:
    """A figure's own conditions on a partition key: its period (§2.3 rule 1's exception)."""
    found = []
    for c in f.conditions:
        if not isinstance(c, Condition):
            continue  # D36: an alternative or a complement is no range
        t = data.table(c.table)
        keys = {*t.temporal_partition_keys, *(x.name for x in t.columns if x.partition_key)}
        if c.column in keys:
            found.append(c)
    return found


def snapshot_day(t: TableKnowledge) -> str | None:
    if t.role == "snapshot" and t.temporal_partition_keys:
        return t.temporal_partition_keys[0]
    return None


def _as_conditions(table: str, filters: Iterable[Filter]) -> list[Condition]:
    return [Condition(table=table, column=f.column, op=f.op, value=f.value) for f in filters]


def resolve_time(
    data: Data, spec: QuerySpec, table_id: str, *, metric_time: str | None
) -> tuple[str | None, list[str]]:
    """§2.1: metric time_column -> Period.column -> the time bucket dimension of the same
    table -> the snapshot's day -> the table's only time column (a gap's `by` is not one:
    of two dates, which the period is on is asked, D13, C7). Returns (column, candidates
    when ambiguous)."""
    t = data.table(table_id)
    if metric_time:
        data.column(table_id, metric_time)
        return metric_time, []
    period = spec.period
    if period is not None and period.column is not None and period.column.table == table_id:
        return period.column.column, []
    # A time bucket of the table's own is the period's time, whatever its column's role
    # (§2.1, a time dimension of the same table); with none, the table's one date is of the
    # time role.
    own = sorted(
        {
            d.column
            for d in spec.dimensions
            if d.time_grain and d.table == table_id and d.column and not d.via
        }
        & set(dated_columns(t))
    )
    if len(own) == 1:
        return own[0], []
    if len(own) > 1:
        return None, own
    if snapshot_day(t):
        return snapshot_day(t), []
    return meant_date(t)


def counted_tables(data: Data, spec: QuerySpec | contract.InnerQuery) -> set[str]:
    """The tables whose rows the question's figures count, its denominators' too."""
    found = set()
    for m in spec.measures:
        if m.derive is not None or m.labels is not None:
            continue
        metric = _metric(data.snapshot, m.metric) if m.metric else None
        found.add(metric.table if metric else m.table or "")
        below = m.divide_by or (metric.divide_by if metric else None)
        if below:
            found.add(_metric(data.snapshot, below).table)
    return found


def _of_one(data: Data, table_id: str, goal: str) -> list[tuple[tuple[str, ...], set[str]]]:
    """The chains of the one relationship the rows of a table have to another (D50), an empty one
    to their own, each with the tables it passes; none where they have several there, or none."""
    if table_id == goal:
        return [((), set())]
    ways = data.shortest(table_id, goal)
    if not ways or not data.one_relationship(ways):
        return []
    return [(tuple(j.id for j in way), {j.child_table for j in way[1:]}) for way in ways]


def said_via(
    data: Data,
    among: Collection[str],
    table_id: str,
    via: Iterable[str],
    told: bool = False,
    codes: Collection[Ref] = (),
) -> tuple[str, ...]:
    """D57: the way named to a column, as far as it is said of the rows of `table_id`: one that
    starts from another of the tables counted (`among`) says nothing of them where it is how that
    table's rows would be read with none named. Any other is theirs from their own table on it, or
    from the first they lead to by one relationship that does not pass the column's table. A
    definition's (`told`) comes after their way there, or what is left of it from the first table
    they lead to is theirs. One that goes by one of `codes`, a column the question reads itself
    where they lead to its row by one relationship, is theirs from the last of those on."""
    named = tuple(via)
    joins = {j.id: j for j in data.snapshot.joins}
    start = joins[named[0]].child_table if named and named[0] in joins else table_id
    if start == table_id or start not in among:
        return named
    on = [joins[i].child_table if i in joins else None for i in named]
    goal = joins[named[-1]].parent_table if named[-1] in joins else None
    if told:
        led = [
            k for k, at in enumerate(on) if at and (at == table_id or data.shortest(table_id, at))
        ]
        return named[led[0] :] if led else ()
    by_code = [
        k
        for k, at in enumerate(on)
        if at
        and len(joins[named[k]].pairs) == 1
        and any(
            (table, column) == (at, joins[named[k]].pairs[0][0]) and way in ((), named[:k])
            for table, column, way in codes
        )
        and _of_one(data, table_id, at)
    ]
    plain = _as_named(data, table_id, named, on, goal, start)
    if by_code and None not in on:
        left = named[by_code[-1] :]
        if not _rows_led_to(data, table_id, goal, left) & _rows_led_to(data, table_id, goal, plain):
            return left
    return plain


def _as_named(
    data: Data,
    table_id: str,
    named: tuple[str, ...],
    on: list[str | None],
    goal: str | None,
    start: str,
) -> tuple[str, ...]:
    """D57: a way named from another table's rows as it is said of those of `table_id`, whatever
    code it goes by."""
    if goal is None or named in [ids for ids, _ in _of_one(data, start, goal)]:
        return ()
    for k, at in enumerate(on):
        if at == table_id:
            return named[k:]
    if goal == table_id:
        return ()
    for k, at in enumerate(on):
        if at and any(goal not in passed for _, passed in _of_one(data, table_id, at)):
            return named[k:]
    return ()


# A row by the table it is of, what it is found by (its column, and the row and the column that
# holds the same value first) and the group of codes it is one of; the counted row by nothing.
Found = tuple[str, frozenset, tuple]


def _rows_led_to(data: Data, table_id: str, goal: str | None, way: tuple[str, ...]) -> set[Found]:
    """D57: the row of `goal` that a row of `table_id` is led to by `way`, named from a table it
    has one relationship to, or by the one it has to `goal` where the way is empty: one for each
    chain that is that relationship. A row found by the values of its own columns is itself."""
    joins = {j.id: j for j in data.snapshot.joins}
    first = joins[way[0]].child_table if way else goal
    led = set()
    for ids, _ in _of_one(data, table_id, first) if first else []:
        row: Found = (table_id, frozenset(), ())
        for j in (joins[i] for i in (*ids, *way)):
            held = dict(row[1])
            pairs = [*j.pairs, *([j.aligned_on] if j.aligned_on else [])]
            by = {to: held.get(column, (row, column)) for column, to in pairs}
            whose = {at for at, _ in by.values()}
            itself = len(whose) == 1 and all(column == to for to, (_, column) in by.items())
            if itself and next(iter(whose))[0] == j.parent_table:
                row = whose.pop()
            else:
                row = (j.parent_table, frozenset(by.items()), tuple(sorted(j.parent_conditions)))
        led.add(row)
    return led


def _codes_read(dims: Iterable[Dimension], filters: Iterable[Written]) -> list[Ref]:
    """D57: the columns a question breaks its rows down by, or keeps every one of them by."""

    def kept(items: Iterable[Written]) -> Iterable[Condition]:
        for c in items:
            if isinstance(c, Condition):
                yield c
            elif c.all_of:
                yield from kept(c.all_of)

    plain = [d for d in dims if not (d.time_grain or d.rows_in or d.labels)]
    return [(x.table, x.column, tuple(x.via)) for x in (*plain, *kept(filters))]


def _share_of(c: Condition, ref: TermRef) -> bool:
    """Whether a condition holds the column a term names there to the values it names."""
    values = [*c.value] if isinstance(c.value, list) else [c.value]
    return (
        (c.table, c.column) == (ref.table, ref.column)
        and c.op in ("=", "in")
        and c.code_set is None
        and sorted(values) == sorted(ref.values)
    )


def _shares_elsewhere(
    data: Data, spec: QuerySpec, table_id: str, heard: Callable[[Any], Any]
) -> set[int]:
    """D57: the places of the question's conditions that are a default filter's share on another
    table, none of the rows of `table_id`. `heard`: a condition as it is said of those rows."""
    elsewhere: set[int] = set()
    for term in data.snapshot.terms:
        if term.term not in spec.defaulted:
            continue
        shares = {
            i: c
            for i, c in enumerate(spec.filters)
            if isinstance(c, Condition) and any(_share_of(c, ref) for ref in term.refers)
        }
        held = {i for i, c in shares.items() if c.table == table_id}
        if not held:
            said = {i: heard(c) for i, c in shares.items()}
            held = {i for i, x in said.items() if data.path(table_id, x.table, x.via) is not None}
        if held:
            elsewhere |= shares.keys() - held
    return elsewhere


def _hears(data: Data, spec: QuerySpec, table_id: str) -> Callable[[Any], Any]:
    """D57: how what the question says of a column is said of the rows of a table."""

    def heard(x: Any, told: bool = False) -> Any:
        if isinstance(x, list):
            return [heard(y, told) for y in x]
        if not isinstance(x, BaseModel):
            return x
        told = told or getattr(x, "held", None) is not None
        if isinstance(x, contract.OneRow):
            said = {}  # one of the rows of its own table, among those that table's columns say
        else:
            said = {n: heard(getattr(x, n), told) for n in type(x).model_fields}
        if x_via := list(getattr(x, "via", [])):
            said["via"] = list(said_via(data, data.among, table_id, x_via, told, codes))
        named = getattr(x, "table", None) and getattr(x, "column", None)
        if named and "via" in said and not said["via"]:
            found = data.same_thing(table_id, x.table, x.column)
            if found is not None:
                said |= {"table": found[0], "column": found[1], "via": list(found[2])}
        return x.model_copy(update=said)

    codes = _codes_read(spec.dimensions, spec.filters)
    return heard


def said_of(data: Data, spec: QuerySpec, table_id: str) -> QuerySpec:
    """D57: the question's breakdowns and conditions as they are said of the rows of a table."""
    if not data.among - {table_id}:
        return spec
    heard = _hears(data, spec, table_id)
    # Whose rows elsewhere a breakdown is by is asked of every table.
    dims = [d if d.rows_in is not None else heard(d) for d in spec.dimensions]
    elsewhere = _shares_elsewhere(data, spec, table_id, heard)
    filters = [heard(c) for i, c in enumerate(spec.filters) if i not in elsewhere]
    return spec.model_copy(update={"dimensions": dims, "filters": filters})


def _counted_by(data: Data, x: contract.OneRow, row: dict) -> bool:
    """D81: whether a row is the one its thing is graded by, or of a thing that has none."""
    [thing] = x.each
    if row[thing] is None:
        return False
    kept = _kept_of_each(data, x)
    graded = any(kept[id(r)] for r in data.rows[x.table] if r[thing] == row[thing])
    return bool(kept[id(row)]) if graded else True


def _graded(spec: QuerySpec, table_id: str, figures: Sequence[Figure]) -> contract.OneRow | None:
    """D81: the one row of each thing that every label asks for."""

    def every(c: Written) -> list[Written]:
        """What a condition asks of each row it holds on."""
        if isinstance(c, contract.ConditionTree) and c.all_of:
            return [x for part in c.all_of for x in every(part)]
        return [c]

    asked: dict[str, contract.OneRow] = {}
    for d in spec.dimensions:
        if d.labels is None:
            continue
        told = [
            {
                x.one_row.model_dump_json(): x.one_row
                for x in every(b.when)
                if isinstance(x, contract.ConditionTree) and x.one_row is not None
            }
            for b in d.labels.branches
        ]
        asked |= {k: x for k, x in told[0].items() if all(k in other for other in told)}
    one = [
        x
        for x in asked.values()
        if x.table == table_id and not x.via and x.by is not None and len(x.each) == 1
    ]
    if len(one) != 1:
        return None
    [thing] = one[0].each
    counted = all(
        f.agg == "count_distinct"
        and f.column == thing
        and not (f.expression or f.gap or f.between or f.window)
        for f in figures
    )
    return one[0] if counted and figures else None


def _tells_apart(c: Written, reads: Callable[[Any], bool]) -> bool:
    """D80: whether nothing a condition gives to choose from is of the counted row alone (`reads`:
    whether the row holds all a leaf reads)."""
    if isinstance(c, Condition):
        return True
    if c.all_of:
        return all(_tells_apart(x, reads) for x in c.all_of)
    return not (c.any_of or c.none_of) or not any(map(reads, _leaves(c)))


def rows_belonging(
    data: Data, spec: QuerySpec, table_id: str
) -> tuple[QuerySpec, Callable[[dict], bool] | None]:
    """D80: the question as it is said of a table's rows, and of the conditions they do not hold,
    left out of it, whether one of the rows that belong to a row holds them all. None: they hold
    every one, or it is not covered (D15)."""
    own = said_of(data, spec, table_id)
    if not data.among - {table_id}:
        return own, None
    heard = _hears(data, spec, table_id)
    shares = _shares_elsewhere(data, spec, table_id, heard)
    said = {i: heard(c) for i, c in enumerate(spec.filters) if i not in shares}

    def here(leaf: Any) -> bool:
        return all(data.reaches(table_id, table, via) for table, via in _leaf_reads(leaf))

    apart = [i for i, c in said.items() if not all(map(here, _leaves(c)))]
    asked = [spec.filters[i] for i in apart]
    leaves = [x for c in asked for x in _leaves(c)]
    timed = spec.period or spec.windows or spec.during or spec.near or spec.rows_in
    if (
        not apart
        or timed
        or any(d.time_grain or d.fill or d.rows_in for d in spec.dimensions)
        or any(isinstance(x, contract.OneRow) for x in leaves)
        or any(True for c in asked for _ in _leaves_of_things(c))
        or any(getattr(x, "reading", None) for x in leaves)
        or spec.defaulted
        or not all(_tells_apart(said[i], here) for i in apart)
    ):
        return own, None
    found = []
    for other in {table for table, _ in _reads(asked)} - {table_id}:
        ways = data.shortest(other, table_id)
        if not ways or not data.one_relationship(ways):
            continue
        dated = (data.table(t) for t in (other, *(j.parent_table for j in ways[-1])))
        if any(t.temporal_partition_keys for t in dated):
            continue
        there = [_hears(data, spec, other)(c) for c in asked]
        if all(data.reaches(other, table, via) for table, via in _reads(there)):
            found.append((other, ways[-1], there))
    if len(found) != 1:
        return own, None
    [(other, way, there)] = found
    keys = [key for _, key in way[-1].pairs]
    whose = set()
    for row in data.rows[other]:
        belongs: dict | None = row
        for join in way:
            belongs = data.parent_row(join, belongs) if belongs is not None else None
        if (
            belongs is not None
            and kept_by_rules(data, other, row)
            and all(condition_holds(data, other, row, c) for c in there)
        ):
            whose.add(tuple(belongs.get(k) for k in keys))
    left = [c for i, c in said.items() if i not in apart]
    return (
        own.model_copy(update={"filters": left}),
        lambda row: tuple(row.get(k) for k in keys) in whose,
    )


def _asked_of(data: Data, spec: QuerySpec, table_id: str) -> QuerySpec:
    """D57: the question as it is said of a table's rows, with the figures that count them."""
    metrics = {x.id: x.table for x in data.snapshot.metrics}
    own = [
        m
        for m in spec.measures
        if m.derive is None
        and m.labels is None
        and metrics.get(m.metric or "", m.table) == table_id
    ]
    return said_of(data, spec, table_id).model_copy(update={"measures": own})


def belongs_on(
    data: Data, spec: QuerySpec, table_id: str, own: tuple[str | None, list[str]]
) -> ParentDate | None:
    """D54: the date the period is named on, where it is of the row each row of `table_id`
    belongs to; None where the figure is counted by a date of its own (`own`: D12)."""
    ref = spec.period.column if spec.period is not None else None
    if ref is None or ref.table == table_id:
        return None
    data.column(ref.table, ref.column)
    # Every table the question counts, a part of it moved in time (D26) asked by itself too.
    counted = data.among or counted_tables(data, spec)
    via = tuple(ref.via)
    if ref.table in counted and _way_from(data, via) != table_id:
        if own[0] is not None or not data.reaches(table_id, ref.table):
            return None  # beside the figure the date is of, by its own (D12)
        via = ()  # said of another table's rows, if of any
    chain = data.path(table_id, ref.table, via)
    named = f"{ref.table}.{ref.column}"
    if chain is None or snapshot_day(data.table(table_id)):
        raise Undefined("period.column_elsewhere", named)
    for join in chain:
        parent = data.table(join.parent_table)
        if join.aligned_on or not parent.temporal_partition_keys or not parent.latest_partition:
            continue  # met by its own day, or whole
        if snapshot_day(parent):
            raise Undefined("join.day_unmatched", f"{table_id} -> {parent.id}")  # D30
        its_partition = ref.table == parent.id and ref.column in parent.temporal_partition_keys
        if its_partition or parent.role not in ("dimension", "dictionary"):
            raise Undefined("period.column_one_day", f"{named}: the newest partition alone")
    return ParentDate(ref.table, ref.column, via)


def _way_from(data: Data, via: Sequence[str]) -> str | None:
    """The table whose rows a way named is said of: the one it starts from."""
    return next((j.child_table for j in data.snapshot.joins if via and j.id == via[0]), None)


def row_day(data: Data, f: Figure, row: dict) -> date | None:
    """The day a counted row is of: its own column's, or its parent's (D54)."""
    on = f.time
    if isinstance(on, ParentDate):
        return day(data.value(f.table, row, on.table, on.column, on.via))
    return day(row.get(on)) if on else None


def meant_date(t: TableKnowledge) -> tuple[str | None, list[str]]:
    """§2.1 (C3b): the table's one time column; a partition key and one event date mean
    the event date (the partition key only prunes). Else no date, and the candidates."""
    times = [c.name for c in t.columns if c.role == "time" and c.description != _CHOSEN]  # D74
    if len(times) == 1:
        return times[0], []
    partitions = {*t.temporal_partition_keys, *(c.name for c in t.columns if c.partition_key)}
    events = [c for c in times if c not in partitions]
    if len(events) == 1:
        return events[0], []
    return None, times


def additive(
    data: Data, f: Figure, *, along_time: bool, periodised: bool, in_its_row: bool = False
) -> bool:
    """§3: sum and count add up; count_distinct only over a verified one-column key (on a
    snapshot: the key without its day, on one day); ratios and averages never.
    A snapshot count is semi-additive: it does not add up along its days (I8). A snapshot
    sum adds up (carry-over unknown: the doc's default adds and notes). A count of things
    each once does where no two of what is added up count one (D60)."""
    t = data.table(f.table)
    if f.divide_by is not None or f.gap is not None or (f.mixed if in_its_row else f.spread):
        return False
    snap = snapshot_day(t) is not None
    if f.agg == "sum":
        return True
    if f.agg == "count":
        return not (snap and along_time)
    if f.agg == "count_distinct":
        if not f.key_target:
            return False
        if snap:
            return not along_time and not periodised
        return True
    return False


def _unknown_if_missing(m: Measure, agg: str, column: str | None, divide: str | None) -> bool:
    """D46 (measure.when_missing): of a figure that reads one value of every row it counts. A
    count of rows reads none of them; one of values, a ratio, an average over every row and a
    weighed one are not covered."""
    if m.when_missing is None:
        return False
    read = column is not None or m.expression is not None
    if agg == "count" and not (read or divide or m.denominator_scope or m.repeats):
        return False
    reads_each = agg in ("sum", "avg", "min", "max", "median") or agg in SPREADS
    if not reads_each or not read or divide or m.denominator_scope:
        raise uncovered("plan.unplanned", "a figure left unknown of this kind")
    return True


def _key_target(t: TableKnowledge, column: str | None) -> bool:
    if column is None or not t.key_verified:
        return False
    entity = [c for c in t.key_columns if c not in t.temporal_partition_keys]
    return entity == [column]


def resolve_measures(data: Data, spec: QuerySpec) -> list[Figure | DerivedFigure | LabelFigure]:
    out: list[Figure | DerivedFigure | LabelFigure] = []
    for i, m in enumerate(spec.measures):
        if m.labels is not None:
            out.append(LabelFigure(i, m.label, m.labels))
            continue
        if m.derive is not None:
            # D17: the base's own fields written again on it are the same words twice.
            base = spec.measures[m.derive.of] if 0 <= m.derive.of < len(spec.measures) else None
            fields = (
                *("metric", "aggregation", "period_shift", "opening"),
                *("gap", "between", "expression"),
                "given_in",
            )
            if any(
                getattr(m, f) and (base is None or getattr(base, f) != getattr(m, f))
                for f in fields
            ):
                raise Undefined("derive.fields", "a derived figure with a metric or shift")
            out.append(DerivedFigure(i, m.label, m.derive))
            continue
        out.append(_figure(data, spec, i, m))
    labels_compare = [
        f
        for m in spec.measures
        if m.labels is not None
        for b in m.labels.branches
        for f in _leaves(b.when)
        if isinstance(f, contract.MeasureCompare)
    ]
    for mc in [*spec.compare, *labels_compare]:
        # A number with a number, a date or text with its own kind (Trino: TYPE_MISMATCH).
        kinds = [
            _figure_kind(data, out[i]) if i is not None and 0 <= i < len(out) else "number"
            for i in (mc.measure, mc.other)
        ]
        if kinds[0] != kinds[1]:
            raise Undefined("compare.unlike", f"{kinds[0]} against {kinds[1]}")
    for i, m in enumerate(spec.measures):
        if m.decimals is None:
            continue
        # D44 (measure.decimals): a number's places. The bucket before of a
        # figure is that figure's kind; any other figure made of others is a number.
        before = m.derive.of if m.derive is not None and m.derive.op == "previous" else i
        kind = _figure_kind(data, out[before] if 0 <= before < len(out) else out[i])
        if kind != "number":
            raise Undefined("decimals.not_number", f"{m.label}: {kind}")
    return out


def _figure_kind(data: Data, f: Figure | DerivedFigure | LabelFigure) -> str:
    """`number`, or the type of the row's value a first, last, minimum or maximum picks."""
    if isinstance(f, Figure) and f.agg == "list":
        return "list"  # values joined compare with nothing
    if not isinstance(f, Figure) or f.divide_by or f.gap or f.between or not f.column:
        return "number"
    if f.agg not in ("min", "max", "first", "last"):
        return "number"
    kind = data.column(f.table, f.column).type
    return "number" if _numeric(kind) else kind.lower()


def _figure(data: Data, spec: QuerySpec, i: int, m: Measure) -> Figure:
    if m.gap is not None and m.between is not None:
        raise Undefined("gap.between", "a gap and a between at once")
    if m.between is not None and m.metric:
        raise Undefined("between.metric", "a between on a metric")
    if m.metric and m.expression is not None:
        raise Undefined("expression.metric", "a number of each row on a metric")
    if m.metric:
        if m.gap is not None:
            raise Undefined("gap.metric", "a gap on a metric")
        metric = _metric(data.snapshot, m.metric)
        table = metric.table
        agg, column = metric.aggregation, metric.target_column
        conditions = [*_as_conditions(table, metric.filters), *m.filters]
        metric_time = metric.time_column
        divide = m.divide_by or metric.divide_by
    else:
        if not m.table or not m.aggregation:
            raise Undefined("measure.incomplete", "an ad-hoc figure without table/aggregation")
        table, agg, column = m.table, m.aggregation, m.column
        conditions, metric_time, divide = list[Written](m.filters), None, m.divide_by
        data.table(table)
        if column:
            data.column(table, column)
        elif agg not in ("count",) and m.gap is None and m.between is None and not m.expression:
            raise Undefined("measure.column", f"{agg} needs a column")
    numbers = ("sum", "avg", "median", "p90", "p95", "p99", *SPREADS)
    if agg in numbers and column and not _numeric(data.column(table, column).type):
        # Of numbers only: Trino has no sum, average or percentile of text, a date or a
        # boolean (conformance/trino.json: FUNCTION_NOT_FOUND), and a median (D70) halves its
        # middle values.
        raise Undefined("measure.not_number", f"{agg} of {table}.{column}")
    if agg in ("p90", "p95", "p99"):
        raise uncovered("measure.aggregation", agg)
    if agg in ("first", "last"):
        # D22: the value on the row of the smallest (largest) `by`.
        if not m.by or not column:
            raise Undefined("measure.by", f"{agg} needs a column and by")
        data.column(table, m.by)
        if whom := _whom_apart(data, spec, m, table, conditions):
            raise Undefined("measure.by_shared", f"{agg} by {table}.{m.by}: {whom}")
    if agg == "list":
        # Definition table agg.list: each row's value of one column, joined as text.
        if not column:
            raise Undefined("measure.column", f"{agg} needs a column")
        if not _listed(data.column(table, column).type):
            raise uncovered("measure.list_type", data.column(table, column).type)
        if m.by:
            data.column(table, m.by)
    if m.between is not None and column:
        raise Undefined("between.column", "a between's value is its time")
    if m.gap is not None:
        data.column(table, m.gap.by)
        data.column(table, m.gap.per)
        column = None
    kind = _expression_checked(data, table, m, column, agg) if m.expression is not None else ""
    number = m.expression
    if m.given_in:
        number = _number_given(data, table, m, agg, column)
        kind = _number_typed(data, table, number, agg)
    own, candidates = resolve_time(data, spec, table, metric_time=metric_time)
    time: str | ParentDate | None = own
    if not metric_time and (belongs := belongs_on(data, spec, table, (own, candidates))):
        time = belongs
    figure = Figure(
        index=i,
        label=m.label,
        table=table,
        agg=agg,
        column=column if not m.given_in or agg in ("first", "last") else None,
        conditions=conditions,
        rows_in=list(m.rows_in),
        time=time,
        time_ambiguous=candidates,
        grouped_on=own,
        gap=m.gap,
        key_target=agg == "count_distinct" and _key_target(data.table(table), column),
        who=row_identity(data.table(table), column),
        own_date=metric_time,
        by=m.by if agg in ("first", "last", "list") else None,
        descending=agg == "list" and m.descending,
        separator=m.separator,
        between=m.between,
        window=m.window,
        shift="_".join(x for x in (m.period_shift, "opening" if m.opening else None) if x) or None,
        decimal_average=bool(
            agg == "avg"
            and column
            and data.column(table, column).type.lower().startswith("decimal")
        )
        or (agg == "avg" and kind == "decimal"),
        expression=number,
        count_all_inputs=agg == "avg"
        and m.expression is not None
        and m.denominator_scope == "all_rows",
        unknown_if_missing=_unknown_if_missing(m, agg, column, divide),
        expression_kind=kind,
    )
    if figure.count_all_inputs:
        reads = [*_expression_columns(m.expression)]
        asked = said_of(data, spec, table)
        for condition in (*m.filters, *asked.filters):
            reads.extend(_condition_columns(condition))
        reads.extend((d.table, d.column, d.via) for d in asked.dimensions)
        for other, _, via in reads:
            if any(j.parent_unique is not True for j in data.path(table, other, via) or []):
                raise Undefined("denominator_scope.unsupported", "a joined member may repeat")
    if divide and any(not isinstance(c, Condition) for c in conditions):
        raise uncovered("plan.unplanned", "a tree beside a denominator")
    if (
        m.denominator_scope is not None
        and not divide
        and not (m.aggregation == "avg" and m.expression is not None and not m.metric)
    ):
        raise Undefined("denominator_scope.unsupported", "a population needs a denominator")
    if divide:
        other = _metric(data.snapshot, divide)
        if m.denominator_scope == "defined_rows" and other.table != table:
            raise Undefined(
                "denominator_scope.unsupported",
                "defined values must belong to the denominator's population",
            )
        figure.divide_by = _figure(
            data,
            spec,
            i,
            Measure(
                metric=other.id,
                label=f"{m.label}/",
                filters=_defined(
                    data,
                    table,
                    conditions,
                    other,
                    column if agg == "sum" and metric_time == other.time_column else None,
                    m.denominator_scope,
                ),
            ),
        )
    return figure


# ======================================================================================
# D33: a number computed on each row
# ======================================================================================

_EXPRESSION_AGGREGATIONS = ("sum", "avg", "min", "max", "median", *SPREADS)
# D82: a column's value, no number made of it.
AS_IT_IS = "as it is"
_INTEGERS = ("tinyint", "smallint", "int", "integer", "bigint")


def _written(number: float) -> Decimal:
    """A number exact as it was written: its shortest repr."""
    return Decimal(repr(number))


def _places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _expression_checked(data: Data, table: str, m: Measure, column: str | None, agg: str) -> str:
    """D33's refusals, then the SQL type of the number (integer, decimal, double)."""
    beside = [m.column or column, m.by, m.gap, m.between, m.divide_by]
    if any(beside):
        raise Undefined("expression.fields", "a number of each row beside another value")
    if agg == "count_distinct" and m.expression is not None and m.expression.column is not None:
        data.column(m.expression.column.table, m.expression.column.column)
        return AS_IT_IS  # D82
    if agg not in _EXPRESSION_AGGREGATIONS:
        raise Undefined("expression.aggregation", agg)
    assert m.expression is not None
    return _number_typed(data, table, m.expression, agg)


def _number_typed(data: Data, table: str, e: contract.Expression, agg: str) -> str:
    kind, scale = _expression_type(data, table, e)
    if agg == "median" and kind == "decimal":
        scale += 1  # D70: the mean of two of them has one place more
    if scale > 38:
        raise Undefined("expression.too_precise", str(scale))
    return kind


def _number_given(
    data: Data, table: str, m: Measure, agg: str, column: str | None
) -> contract.Expression:
    """D75: the number of each row the figure is made of, written out with every column said to be
    read as it is given in that unit."""
    number = m.expression
    if number is None and column:
        number = contract.Expression(column=ColumnRef(table=table, column=column))
    named = [(c.table, c.column) for g in m.given_in for c in g.columns]
    if number is None or agg in ("count", "count_distinct", "list"):
        raise uncovered("plan.unplanned", "a unit of a figure that reads no number")
    made_of = set(_made_of(number))
    if len(set(named)) < len(named) or not set(named) <= made_of:
        raise uncovered("plan.unplanned", "a unit of a column the figure does not read")
    if not all(_numeric(data.column(*c).type) for c in named):
        raise uncovered("plan.unplanned", "a unit of no number")
    return _as_given(data, number, m.given_in)


def _made_of(e: contract.Expression) -> Iterator[tuple[str, str]]:
    """The columns whose own values a number of the row is made of."""
    if e.column is not None:
        yield e.column.table, e.column.column
    elif e.case is not None:
        for x in (*(b.then for b in e.case.branches), e.case.otherwise):
            yield from _made_of(x) if x is not None else ()
    elif e.applied is not None:
        yield from _made_of(e.applied.of)
    elif e.rounded is not None:
        yield from _made_of(e.rounded.of)
    else:
        for x in (e.left, e.right, e.sqrt):
            yield from _made_of(x) if x is not None else ()


def _as_given(
    data: Data, e: contract.Expression, given: Sequence[contract.GivenIn]
) -> contract.Expression:
    """D75, of a number of the row: its columns' values, never what a case chooses by."""

    def of(x: contract.Expression | None) -> contract.Expression | None:
        return None if x is None else _as_given(data, x, given)

    if e.column is not None:
        its = (e.column.table, e.column.column)
        turn = next((g for g in given if its in [(c.table, c.column) for c in g.columns]), None)
        return e if turn is None else _in_its_unit(data, e, turn)
    if e.case is not None:
        branches = [b.model_copy(update={"then": of(b.then)}) for b in e.case.branches]
        case = e.case.model_copy(update={"branches": branches, "otherwise": of(e.case.otherwise)})
        return contract.Expression(case=case)
    if e.applied is not None:
        return contract.Expression(applied=e.applied.model_copy(update={"of": of(e.applied.of)}))
    if e.rounded is not None:
        return contract.Expression(rounded=e.rounded.model_copy(update={"of": of(e.rounded.of)}))
    if e.sqrt is not None:
        return contract.Expression(sqrt=of(e.sqrt))
    if e.op is not None:
        return contract.Expression(op=e.op, left=of(e.left), right=of(e.right))
    return e


def _in_its_unit(data: Data, e: contract.Expression, turn: contract.GivenIn) -> contract.Expression:
    """D75, of one column's value: 12345 kept in hundredths is 123.45, exact as it was."""
    assert e.column is not None
    its = ColumnRef(table=e.column.table, column=e.column.column)
    kind, places = _expression_type(data, its.table, contract.Expression(column=its))
    tens = str(turn.by).count("0")
    exact = kind != "double" and str(turn.by) == "1" + "0" * tens and places + tens < 38
    if turn.op == "/" and exact:
        return contract.Expression(
            op="*", left=e, right=contract.Expression(number=float(f"1e-{tens}"))
        )
    return contract.Expression(op=turn.op, left=e, right=contract.Expression(number=turn.by))


def _expression_type(data: Data, table: str, e: contract.Expression) -> tuple[str, int]:
    if e.column is not None:
        if not data.reaches(table, e.column.table, e.column.via):
            raise Undefined("expression.unreachable", f"{table} -> {e.column.table}")
        kind = data.column(e.column.table, e.column.column).type.lower()
        if not _numeric(kind):
            raise Undefined("expression.not_number", e.column.column)
        if kind.startswith("decimal"):
            inside = kind.replace(" ", "")[len("decimal") :].strip("()").split(",")
            return "decimal", int(inside[1]) if len(inside) == 2 else 0
        return ("integer", 0) if kind.startswith(_INTEGERS) else ("double", 0)
    if e.number is not None or e.mapped is not None:
        numbers = [_written(e.number)] if e.number is not None else _mapped_checked(data, table, e)
        if any(len(n.normalize().as_tuple().digits) > 38 for n in numbers):
            raise Undefined("expression.too_precise", "a number of more than 38 digits")
        scale = max(_places(n) for n in numbers)
        return ("decimal", scale) if scale else ("integer", 0)
    if e.case is not None:
        # D37: the numbers its conditions compare are typed (refused as any is), and its
        # own as Trino types a CASE's results: integers while all are, a decimal of the
        # most places once one is, a double once one is.
        for b in e.case.branches:
            _columns_kinds(data, [b.when])
            for x in _leaves(b.when):
                if isinstance(x, contract.NumbersCompared):
                    for side in (x.expression, x.other):
                        if side is not None:
                            _expression_typed(data, table, side)
        thens = [b.then for b in e.case.branches]
        thens += [e.case.otherwise] if e.case.otherwise is not None else []
        kinds = [_expression_type(data, table, x) for x in thens]
        if any(k == "double" for k, _ in kinds):
            return "double", 0
        if all(k == "integer" for k, _ in kinds):
            return "integer", 0
        return "decimal", max(s for _, s in kinds)
    if e.sqrt is not None:
        _expression_type(data, table, e.sqrt)
        return "double", 0
    if e.elapsed is not None:
        _elapsed_checked(data, table, e)
        return "integer" if e.elapsed.whole or e.elapsed.unit in _BY_DATE else "double", 0
    if e.applied is not None:
        kinds = [_expression_type(data, table, x) for x in _applied_to(e)]
        return kinds[0] if e.applied.name == "abs" else ("double", 0)
    if e.rounded is not None:
        _expression_type(data, table, e.rounded.of)
        return "decimal", _places(_written(e.rounded.unit))
    assert e.left is not None and e.right is not None
    left, right = _expression_type(data, table, e.left), _expression_type(data, table, e.right)
    if e.op == "/" or "double" in (left[0], right[0]):
        return "double", 0
    if left[0] == right[0] == "integer":
        return "integer", 0
    return "decimal", left[1] + right[1] if e.op == "*" else max(left[1], right[1])


def _elapsed_checked(data: Data, table: str, e: contract.Expression) -> None:
    """D48's refusals: what each end is read from, and one moment as both."""
    apart = e.elapsed
    assert apart is not None
    for ref in _moment_columns(e):
        if not data.reaches(table, ref.table, ref.via):
            raise Undefined("expression.unreachable", f"{table} -> {ref.table}")
        col = data.column(ref.table, ref.column)
        kind = col.type.lower()
        if not kind.startswith(("date", "timestamp")) and col.role != "time":
            raise Undefined("elapsed.not_time", ref.column)
        if apart.unit not in _BY_DATE and not kind.startswith("timestamp"):
            raise Undefined("elapsed.only_days", ref.column)

    def said(m: contract.Moment) -> tuple:
        """What a moment is, the same for two ways of writing one."""
        if m.column is not None:
            return ("column", m.column.table, m.column.column, tuple(m.column.via))
        if m.day is not None or m.today:
            if apart.unit not in _BY_DATE:
                raise Undefined("elapsed.only_days", str(_one_day(m)))
            return ("day", _one_day(m))
        kind = "first" if m.first_of else "latest" if m.latest_of else "earliest"
        return (kind, *(said(x) for x in _chosen_among(m)))

    if said(apart.start) == said(apart.end):
        raise Undefined("elapsed.same", apart.unit)


def _one_day(m: contract.Moment) -> date:
    """D48, D67: the day a moment is that is the same for every row."""
    if m.day is not None:
        return m.day
    first = {
        None: TODAY,
        "week": TODAY - timedelta(days=TODAY.isoweekday() - 1),
        "month": date(TODAY.year, TODAY.month, 1),
        "quarter": date(TODAY.year, (TODAY.month - 1) // 3 * 3 + 1, 1),
        "year": date(TODAY.year, 1, 1),
    }
    return _put_on(first[m.first_of_its], m.months)


def _moment(data: Data, table: str, row: dict, m: contract.Moment, read: Callable) -> Any:
    """D48: the moment on the row, `read` as a day or as an instant."""
    if m.column is not None:
        return read(data.value(table, row, m.column.table, m.column.column, m.column.via))
    if m.day is not None or m.today:
        return read(_one_day(m))
    each = [_moment(data, table, row, x, read) for x in _chosen_among(m)]
    if m.first_of:
        return next((x for x in each if x is not None), None)
    if None in each:
        return None
    return max(each) if m.latest_of else min(each)


_UNITS = {
    "day": timedelta(days=1),
    "hour": timedelta(hours=1),
    "minute": timedelta(minutes=1),
    "second": timedelta(seconds=1),
}


_BY_DATE = ("day", "month", "year")


def _put_on(d: date, months: int) -> date:
    """D48: the same day so many months on, or that month's last where it has no such day."""
    year, month = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(year, month + 1, min(d.day, monthrange(year, month + 1)[1]))


def _gone_by(start: date, end: date, months: int) -> int:
    """D48: how many times so many months can be put on the start without passing the end."""
    if end < start:
        return -_gone_by(end, start, months)
    times = 0
    while _put_on(start, (times + 1) * months) <= end:
        times += 1
    return times


def _elapsed(data: Data, table: str, row: dict, e: contract.ElapsedTime) -> int | float | None:
    """D48: the units from the start to the end."""
    read = day if e.unit in _BY_DATE else instant
    start, end = (_moment(data, table, row, m, read) for m in (e.start, e.end))
    if start is None or end is None:
        return None
    if e.unit in ("month", "year"):
        return _gone_by(start, end, 12 if e.unit == "year" else 1)
    apart = end - start
    if e.unit != "day" and not e.whole:
        return apart / _UNITS[e.unit]
    return apart // _UNITS[e.unit] if apart >= timedelta(0) else -(-apart // _UNITS[e.unit])


def _expression_typed(data: Data, table: str, e: contract.Expression) -> str:
    """D33's refusals of a number of the row wherever it is (a compared one, D36), its type."""
    kind, scale = _expression_type(data, table, e)
    if scale > 38:
        raise Undefined("expression.too_precise", str(scale))
    return kind


def _mapped_checked(data: Data, table: str, e: contract.Expression) -> list[Decimal]:
    """A mapped column's numbers, each of its values one the column was measured to hold."""
    mapped = e.mapped
    assert mapped is not None
    if not data.reaches(table, mapped.table, mapped.via):
        raise Undefined("expression.unreachable", f"{table} -> {mapped.table}")
    col = data.column(mapped.table, mapped.column)
    domain = next((d for d in data.snapshot.code_domains if d.id == col.code_domain), None)
    held = [*col.values, *(domain.values if domain and len(domain.values) < 500 else ())]
    if not held:
        raise Undefined("expression.values_unmeasured", mapped.column)
    kept = {_literal(col, v) for v in held}
    for n in mapped.numbers:
        if not any(_literal(col, v) in kept for v in _named(col, [n.value])):  # D42
            raise Undefined("expression.value_unheld", f"{mapped.column}={n.value!r}")
    numbers = [_written(n.number) for n in mapped.numbers]
    return numbers + ([_written(mapped.otherwise)] if mapped.otherwise is not None else [])


def row_number(data: Data, table: str, row: dict, e: contract.Expression, kind: str) -> Any:
    """D33: the row's number, of the expression's SQL type."""
    if kind == AS_IT_IS:
        return _value_there(data, table, row, e.column)
    with localcontext() as context:
        context.prec = 120
        value = _row_value(data, table, row, e)
    if value is None:
        return None
    if kind == "double":
        return float(value)
    if kind == "integer":
        return int(value)
    return Decimal(value)


def _value_there(data: Data, table: str, row: dict, c: ColumnRef) -> Any:
    """D82: a column's value on the row, or on the one it reaches there: who that row is (D22)."""
    there: dict | None = row
    for join in data.path(table, c.table, c.via) or []:
        there = data.parent_row(join, there) if there is not None else None
    if there is None:
        return None
    return who_is(row_identity(data.table(c.table), c.column), there, c.column)


def _row_value(data: Data, table: str, row: dict, e: contract.Expression) -> Any:
    if e.column is not None:
        value = data.value(table, row, e.column.table, e.column.column, e.column.via)
        if value is None:
            return None
        kind = data.column(e.column.table, e.column.column).type.lower()
        if kind.startswith(_INTEGERS):
            return int(value)
        return Decimal(str(value)) if kind.startswith("decimal") else float(value)
    if e.number is not None:
        return _written(e.number)
    if e.mapped is not None:
        m = e.mapped
        col = data.column(m.table, m.column)
        value = data.value(table, row, m.table, m.column, m.via)
        held = _comparable(col, value)
        for n in m.numbers:
            if held is not None and any(held == _literal(col, v) for v in _named(col, [n.value])):
                return _written(n.number)
        return _written(m.otherwise) if m.otherwise is not None else None
    if e.case is not None:
        # D37: the first branch whose condition holds on the row, else otherwise (else no
        # number), of the case's type.
        kind = _expression_type(data, table, e)[0]
        then = next(
            (b.then for b in e.case.branches if condition_holds(data, table, row, b.when)),
            e.case.otherwise,
        )
        value = _row_value(data, table, row, then) if then is not None else None
        if value is None:
            return None
        if kind == "double":
            return float(value)
        return int(value) if kind == "integer" else Decimal(value)
    if e.elapsed is not None:
        return _elapsed(data, table, row, e.elapsed)
    if e.sqrt is not None:
        child = _row_value(data, table, row, e.sqrt)
        return math.sqrt(child) if child is not None and child >= 0 else None
    if e.applied is not None:
        of = [_row_value(data, table, row, x) for x in _applied_to(e)]
        return None if None in of else _function(e.applied.name, of)
    if e.rounded is not None:
        child = _row_value(data, table, row, e.rounded.of)
        return None if child is None else _brought(child, e.rounded)
    assert e.left is not None and e.right is not None
    a, b = _row_value(data, table, row, e.left), _row_value(data, table, row, e.right)
    if a is None or b is None:
        return None
    if e.op == "/":
        return None if float(b) == 0 else float(a) / float(b)
    if isinstance(a, float) or isinstance(b, float):
        a, b = float(a), float(b)
    elif isinstance(a, int) and isinstance(b, int):
        pass
    else:
        a, b = Decimal(a), Decimal(b)
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    return a * b


# The largest number e to which is a double: past it none is.
_MOST_EXPONENT = math.log(sys.float_info.max)


def _function(name: str, of: list[Any]) -> Any:
    """D73: a function of a row's numbers, by what each has a number of."""
    if name == "abs":
        return abs(of[0])
    x = float(of[0])
    if name == "power":
        return _raised(x, float(of[1]))
    if name == "exp":
        return math.exp(x) if x <= _MOST_EXPONENT else None
    if not 0 < x < math.inf:
        return None
    return {"ln": math.log, "log10": math.log10, "log2": math.log2}[name](x)


def _raised(x: float, power: float) -> float | None:
    """D73: `x` to a power. (Any number to 0 is 1, one that is none too, as an engine has it.)"""
    if power == 0:
        return 1.0
    if math.isnan(x) or math.isnan(power) or (abs(x) == 1 and math.isinf(power)):
        return None
    if (x == 0 and power < 0) or (x < 0 and math.isfinite(power) and power % 1):
        return None
    try:
        made = math.pow(x, power)
    except OverflowError:
        return None
    return made if math.isfinite(made) else None


def _brought(value: Any, to: contract.Rounded) -> Decimal | None:
    """D53: a row's number at a multiple of the unit."""
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        value = Decimal(f"{value:.14e}")
    read = Fraction(value) * 10**12
    parts = int(abs(read) + Fraction(1, 2))  # in millionths of a millionth, half away from 0
    if parts >= 10**38:  # more digits than a DECIMAL holds
        return None
    unit = Fraction(_written(to.unit))
    whole, over = divmod(Fraction(parts, 10**12), unit)
    if (to.way == "up" and over) or (to.way == "nearest" and 2 * over >= unit):
        whole += 1
    made = whole * unit * (-1 if read < 0 else 1)
    return Decimal(made.numerator) / Decimal(made.denominator)


# D72: a whole number (or a median's half of one), a decimal, a double as it is (the data's own, or
# one quotient of whole numbers), one worked out in doubles.
WHOLE, DECIMAL, AS_IT_IS, WORKED_OUT = range(4)


def at_digits(v: Any, come_by: int) -> Any:
    """D72: a number as it is compared. (A decimal two figures make is worked out in doubles here:
    read so, it is the decimal.)"""
    if isinstance(v, Loose):
        return Loose(tuple(at_digits(x, come_by) for x in v.options))
    if isinstance(v, float) and come_by in (DECIMAL, WORKED_OUT):
        return float(f"{v:.14e}")
    return v


def _compared_as(a: Any, b: Any, of_a: int, of_b: int) -> tuple[Any, Any]:
    """D72: two numbers as one is compared with the other."""
    if WORKED_OUT in (of_a, of_b):
        return float(f"{float(a):.14e}"), float(f"{float(b):.14e}")
    a, b = (
        Decimal(f"{v:.14e}") if isinstance(v, float) and w == DECIMAL and math.isfinite(v) else v
        for v, w in ((a, of_a), (b, of_b))
    )
    if isinstance(a, float) or isinstance(b, float):
        return float(a), float(b)
    return Fraction(a), Fraction(b)


def _of_column(data: Data, table: str, column: str) -> int:
    if table == "over" and column in data.come_by:
        return data.come_by[column]
    kind = data.column(table, column).type.lower()
    if kind.startswith(_INTEGERS):
        return WHOLE
    return DECIMAL if kind.startswith("decimal") else AS_IT_IS


def _quotient(above: int, below: int) -> int:
    return AS_IT_IS if above == below == WHOLE else WORKED_OUT


def _put_together(a: int, b: int) -> int:
    """D72: a sum, a difference or a product of two."""
    return max(a, b) if max(a, b) <= DECIMAL else WORKED_OUT


def _row_come_by(data: Data, table: str, e: contract.Expression) -> int:
    """D72, of a number of the row (D33)."""
    if e.column is not None:
        return _of_column(data, e.column.table, e.column.column)
    if e.number is not None or e.mapped is not None:
        numbers = [e.number]
        if e.mapped is not None:
            numbers = [*(n.number for n in e.mapped.numbers), e.mapped.otherwise]
        return max(DECIMAL if _places(_written(n)) else WHOLE for n in numbers if n is not None)
    if e.case is not None:
        thens = [b.then for b in e.case.branches]
        thens += [e.case.otherwise] if e.case.otherwise is not None else []
        return max(_row_come_by(data, table, x) for x in thens)
    if e.rounded is not None:
        return DECIMAL
    if e.elapsed is not None:
        return WHOLE if e.elapsed.whole or e.elapsed.unit in _BY_DATE else AS_IT_IS
    if e.applied is not None:
        [of, *_] = _applied_to(e)
        return _row_come_by(data, table, of) if e.applied.name == "abs" else WORKED_OUT
    if e.sqrt is not None:
        return AS_IT_IS if _row_come_by(data, table, e.sqrt) == WHOLE else WORKED_OUT
    assert e.left is not None and e.right is not None
    left, right = _row_come_by(data, table, e.left), _row_come_by(data, table, e.right)
    return _quotient(left, right) if e.op == "/" else _put_together(left, right)


def _figure_come_by(data: Data, f: Figure) -> int:
    """D72, of a figure of rows, over its denominator where it has one."""
    if f.agg in ("count", "count_distinct"):
        made = WHOLE
    else:
        if f.expression is not None:
            of = _row_come_by(data, f.table, f.expression)
        elif f.between is not None:
            of = WHOLE
        else:
            # (The time since the row before is so many units and a part of one.)
            of = _of_column(data, f.table, f.column) if f.gap is None and f.column else AS_IT_IS
        exact = of if of <= DECIMAL else WORKED_OUT
        among = {"sum": exact, "median": exact, "avg": _quotient(of, WHOLE)}
        among |= dict.fromkeys(SPREADS, WORKED_OUT)
        made = among.get(f.agg, of)
    return _quotient(made, _figure_come_by(data, f.divide_by)) if f.divide_by else made


def _come_by(data: Data, resolved: Sequence[Any], at: int) -> int:
    """D72, of the question's figure at `at`."""
    f = resolved[at]
    if isinstance(f, LabelFigure):
        return AS_IT_IS
    if isinstance(f, Figure):
        return _figure_come_by(data, f)
    d = f.derive
    if d.op in RANK_OPS:
        return AS_IT_IS if d.op in ("percent_rank", "cume_dist") else WHOLE
    if d.op == "formula":
        return _formula_come_by(d.formula, lambda i: _come_by(data, resolved, i))
    of = _come_by(data, resolved, d.of)
    if d.op == "previous":
        return of
    if d.op == "running_total":
        return of if of <= DECIMAL else WORKED_OUT
    if d.op == "moving_average":
        return _quotient(of, WHOLE)
    beside = _come_by(data, resolved, d.other) if d.other is not None else of
    return (_put_together if d.op in ("difference", "sum") else _quotient)(of, beside)


def _formula_come_by(e: Any, figure: Callable[[int], int]) -> int:
    """D72, of a formula of figures (D47: each a double)."""
    if e.measure is not None:
        return figure(e.measure)
    if e.number is not None:
        return DECIMAL if _places(_written(e.number)) else WHOLE
    left, right = _formula_come_by(e.left, figure), _formula_come_by(e.right, figure)
    return WHOLE if e.op != "/" and left == right == WHOLE else _quotient(left, right)


def _defined(
    data: Data,
    table: str,
    conditions: list,
    other,
    summed: str | None = None,
    scope: str | None = None,
) -> list:
    """D32 ratio.defined: a count dividing a share that compares (or sums) a measure column of the
    counted table counts only the rows where that column holds a value, unless it holds
    the column to a condition itself. An explicit population takes precedence over the
    registered definition (the knowledge's denominator_scope, as the analysis read it). The
    question's prose is not a compiler input. A sum divides by what every row holds of it, and is
    the same of all rows said; of defined rows said, it is what those hold that have a value for
    the numerator to compare or to add."""
    if other.aggregation not in ("count", "count_distinct"):
        if scope is not None and other.aggregation != "sum":
            raise Undefined("denominator_scope.unsupported", "neither a count nor a sum")
        if scope != "defined_rows":
            return []
    if scope == "all_rows":
        return []
    if scope is None and other.denominator_scope == "all_rows":
        return []
    explicit = scope == "defined_rows"
    measures = {c.name for c in data.table(table).columns if c.role == "measure"}
    held = {f.column for f in other.filters}
    columns: list[str] = []
    t = data.table(table)
    one_a_row = (
        set()
        if t.temporal_partition_keys or t.latest_partition
        else {
            *(t.key_columns if t.key_verified and len(t.key_columns) == 1 else []),
            *(u[0] for u in t.unique_sets if len(u) == 1),
        }
    )
    rows = not (t.temporal_partition_keys or t.latest_partition) and (
        (other.target_column is None and other.aggregation == "count")
        or other.target_column in one_a_row
    )
    if (
        summed is not None
        and (explicit or summed in measures)
        and (explicit or summed not in held)
        and (explicit or rows)
    ):
        # A sum of a measure over the table's rows (not an entity's, such as users):
        # those holding it.
        columns.append(summed)
    for c in conditions:
        compares_value = (
            c.op in ("=", "!=", ">", ">=", "<", "<=", "between", "in", "not in", "like", "not like")
            if explicit
            else c.op in (">", ">=", "<", "<=", "between")
        )
        if explicit and compares_value and c.table != table:
            raise Undefined("denominator_scope.unsupported", "comparison on another population")
        if (
            c.table == table
            and compares_value
            and (explicit or c.column in measures)
            and (explicit or c.column not in held)
            and c.column not in columns
        ):
            columns.append(c.column)
    if explicit and not columns:
        raise Undefined("denominator_scope.unsupported", "no measured population was specified")
    return [Condition(table=table, column=c, op="is not null") for c in columns]


def need_time(f: Figure) -> str | ParentDate:
    return f.time if isinstance(f.time, ParentDate) else need_own_time(f)


def need_own_time(f: Figure) -> str:
    """The date of its own table a figure is grouped by, beside a bucket of another's (D12)."""
    if f.grouped_on is None:
        if f.time_ambiguous:
            raise Undefined("time.ambiguous", f"{f.table}: {f.time_ambiguous}")
        raise Undefined("period.no_time", f.table)
    return f.grouped_on


# ======================================================================================
# §2.3 order and §2.2 DaySelection: the rows a figure reads
# ======================================================================================


def coverage_end(t: TableKnowledge) -> date | None:
    """D6: the newest day the knowledge says the table holds."""
    if t.temporal_partition_keys and t.latest_partition.get(t.temporal_partition_keys[0]):
        return day(t.latest_partition[t.temporal_partition_keys[0]])
    return day(t.newest_date) if t.newest_date else None


def coverage_start(t: TableKnowledge) -> date | None:
    """D6: the first day the knowledge says the table holds: its first partition; with no
    partition, its time column's measured first day (`earliest_date`, measured with its
    newest; a knowledge before it has none)."""
    if t.temporal_partition_keys and t.earliest_partition.get(t.temporal_partition_keys[0]):
        return day(t.earliest_partition[t.temporal_partition_keys[0]])
    first = getattr(t, "earliest_date", None)
    return day(first) if first else None


def holds_a_day(data: Data, f: Figure, period: Range) -> bool:
    """D6: whether the data of the figure's table holds a day of the period, as far as the
    knowledge says; of a period on another table's date, that table's too (D54)."""
    assert period.start is not None and period.end is not None
    for table in {f.table, *([f.time.table] if isinstance(f.time, ParentDate) else [])}:
        end, start = coverage_end(data.table(table)), coverage_start(data.table(table))
        if (end is not None and period.start > end) or (start is not None and period.end < start):
            return False
    return True


def pinned_rows(
    data: Data,
    table_id: str,
    period_on: str | ParentDate | None,
    bucketed: frozenset = frozenset(),
) -> list[dict]:
    """D4: the newest partition unless the question has a period or a time bucket
    dimension groups by the key."""
    t = data.table(table_id)
    rows = data.rows[table_id]
    if not t.temporal_partition_keys:
        return rows
    key = t.temporal_partition_keys[0]
    if period_on is not None or key in bucketed:
        return rows
    newest = t.latest_partition.get(key)
    if newest is None:
        present = [day(r.get(key)) for r in rows if day(r.get(key))]
        if not present:
            return []
        newest_day = max(present)
    else:
        newest_day = day(newest)
    return [r for r in rows if day(r.get(key)) == newest_day]


@dataclass
class Context:
    data: Data
    spec: QuerySpec
    period: Range | None
    figure_tables: frozenset = frozenset()
    # D41: the dimensions rows tied on the ranked figure are ordered by (None: groups).
    ties: tuple[int, ...] | None = None
    # D45: every one of the things an outer breakdown is by, read under its inner query.
    things: set[tuple] | None = None
    # D20: only a group some figure counts a row of is one (an inner query's subjects).
    counted_only: bool = False
    # D61: the tables whose days the question asks its rows of.
    of_days: frozenset[str] = frozenset()
    # D65: by table, the dates the question reads its rows by.
    read_on: Mapping[str, frozenset[Any]] = field(default_factory=dict)
    # D71: those whose rows' days its conditions say.
    said: frozenset[str] = frozenset()
    # D57: the table whose rows the question here is said of already.
    rows_of: str | None = None
    # D80: whether one of the rows that belong to a row of it holds the conditions it does not.
    whose: Callable[[dict], bool] | None = None
    # D81: the one row of each thing that every label of the question is told by.
    graded: contract.OneRow | None = None

    def asked_of(self, table_id: str) -> QuerySpec:
        """D57: the question as it is said of a table's rows, said of them once."""
        of_them = self.rows_of == table_id
        return self.spec if of_them else said_of(self.data, self.spec, table_id)


def _any_parent_excluded(data: Data, table_id: str) -> bool:
    """h1_alias reading: a parent rule's NOT EXISTS correlated to itself is false as soon as
    any parent row is excluded, whatever the child row."""
    for j in data.parents(table_id):
        for c in data.table(j.parent_table).columns:
            if c.excludes_rows_when is None:
                continue
            for r in data.rows[j.parent_table]:
                if None not in (r.get(p) for _, p in j.pairs) and (
                    str(r.get(c.name)) == c.excludes_rows_when
                ):
                    return True
    return False


class Points:
    """D23 (definition table point.pick): a date of each counted row, reached N:1, or picked among
    another table's rows of the same subject (its rules and conditions first)."""

    def __init__(self, ctx: Context):
        self.data = ctx.data
        self.picked: dict[tuple, dict[tuple, Any]] = {}

    def tied(
        self,
        counted: str,
        table: str,
        pick: str | None,
        filters: list[Condition],
        per: str | None,
        via: Iterable[str] = (),
    ) -> tuple[str, Callable[[dict], tuple], Callable[[dict], tuple]] | None:
        """Whose rows a date is picked among, and what a row of each of the two tables names
        them by (D8); None where each counted row reaches its date itself. Whether it is known
        is of the question, not of the rows: asked before any is read."""
        data = self.data
        if via:
            if pick is not None or filters:
                raise Undefined("point.via_unsupported", "a selected path cannot also pick rows")
            return None
        if pick is None and not filters and data.reaches(counted, table):
            return None
        for c in filters:
            if not data.reaches(table, c.table, c.via):
                raise Undefined("point.filter_table", c.table)
        subject = per or _subject_of(data, counted, table)
        if table == subject:
            return subject, _tie(data, counted, subject), _key_of(data, counted, subject)
        if counted == subject:
            return subject, _key_of(data, table, subject), _tie(data, table, subject)
        mine, theirs = _tie(data, counted, subject), _tie(data, table, subject)
        ties = [j for t in (counted, table) for j in joins_to(data, t, subject)]
        if not one_named(data, *ties):
            by = [named_by(j) for j in ties]
            raise Undefined("point.tie", f"{counted}, {table} -> {subject}: {by}")
        return subject, mine, theirs

    def value(
        self,
        counted: str,
        row: dict,
        table: str,
        column: str,
        pick: str | None,
        filters: list[Condition],
        per: str | None,
        default: str,
        convert: Callable[[Any], Any],
        via: Iterable[str] = (),
    ) -> Any:
        data = self.data
        data.column(table, column)
        tied = self.tied(counted, table, pick, filters, per, via)
        if tied is None:
            return convert(data.value(counted, row, table, column, via))
        pick = pick or default
        subject, mine, theirs = tied
        slot = (counted, table, column, pick, repr(filters), subject)
        if slot not in self.picked:
            found: dict[tuple, Any] = {}
            for r in data.rows[table]:
                if not kept_by_rules(data, table, r) or not all(
                    condition_holds(data, table, r, c) for c in filters
                ):
                    continue
                k, v = theirs(r), convert(r.get(column))
                if None in k or v is None:
                    continue
                if k not in found or (v < found[k] if pick == "earliest" else v > found[k]):
                    found[k] = v
            self.picked[slot] = found
        k = mine(row)
        return None if None in k else self.picked[slot].get(k)

    def between(self, counted: str, row: dict, between: contract.Between) -> Any:
        """D24: the time from the start date to the end date, in whole units."""
        convert = day if between.unit == "day" else instant
        start, end = (
            self.value(
                counted, row, p.table, p.column, p.pick, p.filters, p.per, "earliest", convert
            )
            for p in (between.start, between.end)
        )
        if start is None or end is None:
            return None
        if between.unit == "day":
            return (end - start).days
        return int((end - start).total_seconds() / _UNIT_SECONDS[between.unit])

    def inside(self, counted: str, row: dict, w: contract.Window) -> bool:
        """D25: the row's date within [start_days, end_days) of its anchor."""
        own = day(self.data.value(counted, row, w.column.table, w.column.column, w.column.via))
        anchor = self.value(
            counted,
            row,
            w.anchor.table,
            w.anchor.column,
            w.anchor_pick,
            w.anchor_filters,
            w.per,
            "latest",
            day,
            w.anchor.via,
        )
        if own is None or anchor is None:
            return False
        low = anchor + timedelta(days=w.start_days)
        return low <= own < anchor + timedelta(days=w.end_days)


def _subject_of(data: Data, counted: str, other: str) -> str:
    """The subject both tables' rows point at (D8, D23)."""
    mine = {j.parent_table for j in data.parents(counted)}
    theirs = {j.parent_table for j in data.parents(other)}
    if counted == other:
        candidates = mine
    else:
        candidates = mine & theirs
        if any(j.parent_table == counted for j in data.parents(other)):
            candidates |= {counted}
        if any(j.parent_table == other for j in data.parents(counted)):
            candidates |= {other}
    if len(candidates) != 1:
        raise uncovered("point.subject", f"{counted} ~ {other}: {sorted(candidates)}")
    return next(iter(candidates))


def joins_to(data: Data, table_id: str, subject: str) -> list[JoinKnowledge]:
    """D8: a table's joins to the subject; of several, the one to the subject's own key
    (its verified key less its day) when it is one: another points at an attribute of it
    (a member's highest character), not at who it is."""
    found = [
        j for j in data.parents(table_id) if j.parent_table == subject and not j.parent_conditions
    ]
    if len(found) > 1:
        t = data.table(subject)
        left = [k for k in t.key_columns if k not in t.temporal_partition_keys]
        key = left[0] if t.key_verified and len(left) == 1 else None
        keyed = [j for j in found if key is not None and [p for _, p in j.pairs] == [key]]
        found = keyed if len(keyed) == 1 else found
    return found


def names_one_row(t: TableKnowledge) -> set[str]:
    """D66: the columns each value of which names one row of a table."""
    key = [k for k in t.key_columns if k not in t.temporal_partition_keys] if t.key_verified else []
    if t.temporal_partition_keys or t.latest_partition:
        alone = len(key) == 1 and t.role == "event" and [*t.grain_columns] == key
        return {*key} if alone else set()
    return {u[0] for u in (key, *t.unique_sets) if len(u) == 1 and u not in t.counted_not_unique}


def named_by(join: JoinKnowledge) -> list[str]:
    """The columns of a subject that a table's rows name it by."""
    return sorted(p for _, p in join.pairs)


def one_named(data: Data, one: JoinKnowledge, other: JoinKnowledge) -> bool:
    """D8, D23: whether what the rows of two tables hold of a subject is one value for each of
    them: they name it by the same columns of it, or by one column each that were measured to
    hold the same values."""
    if named_by(one) == named_by(other):
        return True
    if len(one.pairs) > 1 or len(other.pairs) > 1:
        return False
    mine, theirs = ((j.child_table, j.pairs[0][0]) for j in (one, other))
    return not known_apart(data, mine, theirs)


def _tie(data: Data, table_id: str, subject: str) -> Callable[[dict], tuple]:
    found = joins_to(data, table_id, subject)
    if len(found) != 1:
        raise uncovered("point.tie", f"{table_id} -> {subject}")
    pairs = sorted(found[0].pairs, key=lambda p: p[1])
    return lambda r: tuple(r.get(c) for c, _ in pairs)


def _key_of(data: Data, other: str, subject: str) -> Callable[[dict], tuple]:
    """The subject's own key, ordered as the other table's tie to it."""
    found = joins_to(data, other, subject)
    if len(found) != 1:
        raise uncovered("point.tie", f"{other} -> {subject}")
    parents = [p for _, p in sorted(found[0].pairs, key=lambda p: p[1])]
    return lambda r: tuple(r.get(c) for c in parents)


_DURING = "__during__"


class During:
    """Definition table during: the counted rows inside another table's periods, of the same subject
    (D8's tie): the row's date from the period's start to its end, both in, each read as a
    day; the periods by their own rules, during.filters and the question's conditions on
    that table. A row is kept once when the answer reads nothing of the periods (once),
    and once for each period it is in, the period beside it, when it does (each)."""

    def __init__(self, ctx: Context, counted: str, during: contract.During):
        data, spec = ctx.data, ctx.spec
        self.data, self.counted, self.during = data, counted, during
        periods = during.table
        data.column(periods, during.start)
        data.column(periods, during.end)
        if any(m.table == periods for m in spec.measures):
            raise uncovered("during.measure_of_periods")
        tie = Presence(ctx, counted, RowsIn(table=periods, subject=during.per, within="ever"))
        self.mine = tie.mine
        own = [c for c in spec.filters if c.table == periods]
        for c in during.filters:
            if c.table != periods:
                raise Undefined("during.filter_table", c.table)
        kept = [
            r
            for r in data.rows[periods]
            if kept_by_rules(data, periods, r)
            and all(condition_holds(data, periods, r, c) for c in [*during.filters, *own])
        ]
        self.by_key: dict[tuple, list[dict]] = {}
        theirs = tie._tie(periods, tie.subject)
        for r in kept:
            k = theirs(r)
            if None not in k:
                self.by_key.setdefault(k, []).append(r)
        self.each = any(d.table == periods for d in spec.dimensions)

    def _inside(self, row: dict) -> list[dict]:
        column = self.during.column
        d = day(self.data.value(self.counted, row, column.table, column.column, column.via))
        if d is None:
            return []
        out = []
        for p in self.by_key.get(self.mine(row), []):
            start, end = day(p.get(self.during.start)), day(p.get(self.during.end))
            if start is not None and end is not None and start <= d <= end:
                out.append(p)
        return out

    def rows(self, rows: list[dict]) -> list[dict]:
        if not self.each:
            return [r for r in rows if self._inside(r)]
        return [{**r, _DURING: {self.during.table: p}} for r in rows for p in self._inside(r)]


def _first_joins(asked: Any) -> Iterator[str]:
    """The joins the relationships a question names start by, wherever it names one (a `via`)."""
    if isinstance(asked, list | tuple):
        for one in asked:
            yield from _first_joins(one)
    elif isinstance(asked, BaseModel):
        if via := getattr(asked, "via", None):
            yield via[0]
        for name in type(asked).model_fields:
            yield from _first_joins(getattr(asked, name))


class Presence:
    """rows_in (D8): whether a counted row's subject has rows in another table."""

    def __init__(self, ctx: Context, counted: str, rows_in: RowsIn):
        data = ctx.data
        self.data, self.counted, self.rows_in = data, counted, rows_in
        self.spec = ctx.spec
        other = rows_in.table
        self.ends = (counted, other)
        data.table(other)
        # D66: the columns of a row that say whose it is, and whether by who a row is in them (D22);
        # None where a relation says so (D8).
        self.told_by: tuple[list[str], bool] | None = None
        naming = self.naming = self._naming()
        if naming is not None:
            subject = other
            rows_in = self.rows_in = rows_in.model_copy(update={"within": "ever"})
        elif counted == other and rows_in.subject in (None, counted):
            subject = self._whose_own(bool(rows_in.subject))
        else:
            subject = rows_in.subject or self._subject(counted, other)
        self.subject = subject
        ranged = rows_in.start_days is not None or rows_in.end_days is not None
        population = rows_in.period is not None or rows_in.having is not None
        asks = rows_in.date or ranged or population or naming is not None
        if counted == other == subject and not asks:
            # D8: every counted row is a row of its own table: with no date to read the
            # other rows by, whether it has one asks nothing (D29: its own days, or what
            # its rows come to, ask something).
            raise Undefined("rows_in.tie", f"{counted}: its own rows, no date")
        by = rows_in.having.by if rows_in.having is not None else None
        if naming is not None:
            column, key = naming
            self.mine, theirs = (lambda r: (r.get(key),)), (lambda r: (r.get(column),))
            if counted != other:
                joined = self._joined(counted, other)
                if named_by(joined) != [key] and (
                    len(joined.pairs) > 1
                    or known_apart(data, (counted, joined.pairs[0][0]), (other, column))
                ):
                    raise Undefined("rows_in.tie", f"{counted} -> {other}: not by {key}")
                self.mine = self._tie(counted, other)
        elif by is not None:
            self.mine, theirs = self._told_by(by, subject)
        else:
            self.mine, theirs = self._tie(counted, subject), self._tie(other, subject)
        if by is None and self.told_by is None and subject not in self.ends:
            ties = [self._joined(t, subject) for t in self.ends]
            if not one_named(data, *ties):
                by = [named_by(j) for j in ties]
                raise Undefined("rows_in.tie", f"{counted}, {other} -> {subject}: {by}")
        for c in rows_in.filters:
            # D18 (C7): a rows_in's conditions are on its own table's columns (phase 1).
            if c.table != other:
                raise Undefined("rows_in.filter_table", c.table)
        for c in rows_in.kept:
            _on_rows(c)
            if named := [t for t, _, via in _condition_columns(c) if t != other or via]:
                raise Undefined("rows_in.filter_table", named[0])
        _columns_kinds(data, rows_in.kept)
        self.own = self._own_period(ctx, other)
        on = self._read_along(ctx, other)
        _refuse_dated_by_order([rows_in.kept, rows_in.having], {(other, c) for c in on})
        self.asked = _flat([*rows_in.filters, *rows_in.kept])
        self.beside = [*self.asked_of(other), *((other, c, ()) for c in on if c is not None)]
        if rows_in.having is None and any(True for _ in _one_rows(self.asked)):
            # D60: whether a subject has a row, any of its thing's says.
            _counted_once(data, other, self.asked, [], self.beside, True)
        kept = [
            r
            for r in self._target_rows(ctx, other)
            if kept_by_rules(data, other, r)
            and all(_holds_picked_last(data, other, r, c) for c in self.asked)
        ]
        if naming is not None:
            kept = [r for r in kept if r.get(naming[0]) != r.get(naming[1])]
        if "h1_alias" in data.readings and _any_parent_excluded(data, other):
            kept = []
        if rows_in.having is not None:
            # D29: the subjects whose kept rows come to so much.
            self._having_days(ctx, other)
            self.span, self.later = None, None
            made = rows_in.having.aggregation == "made"
            self.keys = (self._made_to if made else self._come_to)(other, kept, theirs)
            return
        self.span: dict[tuple, list[date]] | None = None
        if rows_in.start_days is not None or rows_in.end_days is not None:
            # D19 (definition table rows_in.range): rows of the other table whose date is from
            # start_days (in) to end_days (out) days after the counted row's `of`, a date
            # of the row or of a parent it reaches; every row of the other table is read.
            if rows_in.start_days is None or rows_in.end_days is None:
                raise Undefined("rows_in.range_fields", "start_days and end_days")
            if not rows_in.date or rows_in.of is None:
                raise Undefined("rows_in.range_fields", "date and of")
            if rows_in.start_days >= rows_in.end_days:
                raise Undefined("rows_in.range_order", f"{rows_in.start_days}..{rows_in.end_days}")
            if rows_in.grain != "month" or rows_in.after != 1:
                raise Undefined("rows_in.range_fields", "a range takes no grain or after")
            data.column(other, rows_in.date)
            data.column(rows_in.of.table, rows_in.of.column)
            if not data.reaches(counted, rows_in.of.table, rows_in.of.via):
                raise Undefined("rows_in.of_unreachable", rows_in.of.table)
            self.span = {}
            for r in kept:
                k, d = theirs(r), day(r.get(rows_in.date))
                if None not in k and d is not None:
                    self.span.setdefault(k, []).append(d)
            self.later = None
            self.keys = set()
            return
        if rows_in.date:
            if rows_in.of is None:
                raise Undefined("rows_in.of", "date without of")
            if not data.reaches(counted, rows_in.of.table, rows_in.of.via):
                raise Undefined("rows_in.of_unreachable", rows_in.of.table)
            data.column(other, rows_in.date)
            data.column(rows_in.of.table, rows_in.of.column)
            self.later: set | None = set()
            for r in kept:
                k, d = theirs(r), day(r.get(rows_in.date))
                if None not in k and d is not None:
                    self.later.add((k, bucket(d, rows_in.grain)))
            self.keys: set = set()
        else:
            self.later = None
            self.keys = {k for k in (theirs(r) for r in kept) if None not in k}

    def _read_along(self, ctx: Context, other: str) -> set[str | None]:
        """D60: the date the other rows are read in time by: their own days', the one a period
        later or a range of days is counted to, or the question's."""
        r, t = self.rows_in, self.data.table(other)
        if self.own is not None:
            return {self.own_on}
        if r.date or r.within == "ever" or ctx.period is None:
            return {r.date}
        on = self._read_by(ctx.spec, t)
        return {None if self._of_another_date(t, on) else on}

    def _read_by(self, spec: QuerySpec, t: TableKnowledge) -> str | None:
        """D8: the date the other rows are of in a period; None where of several none is said."""
        own = self.rows_in.period.column if self.rows_in.period is not None else None
        if own is not None:
            if own.table != t.id:
                if self.data.shortest(t.id, own.table):
                    raise uncovered("rows_in.time", f"{own.table}: of the row each is of")
                raise Undefined("rows_in.filter_table", f"{own.table}, not {t.id}")
            if own.column not in {*dated_columns(t), *t.temporal_partition_keys}:
                raise Undefined("period.column_not_time", own.column)
            if snapshot_day(t) not in (None, own.column):
                raise uncovered("rows_in.time", f"{t.id}: its rows are of its day")
            return own.column
        counted, _ = resolve_time(self.data, spec, t.id, metric_time=None)
        return snapshot_day(t) or counted or meant_date(t)[0]

    def _of_another_date(self, t: TableKnowledge, on: str | None) -> bool:
        """D8: whether the other rows' own conditions say days of another of their table's own
        dates than `on`, and none of that one's."""
        asked = [*self.rows_in.filters, *self.rows_in.kept]
        said = {name for _, name, _ in _dates_said(self.data, t.id, asked)}
        its_own = said - {*t.temporal_partition_keys}
        return snapshot_day(t) is None and on not in said and bool(its_own)

    def _own_period(self, ctx: Context, other: str) -> Range | None:
        """D29: the other rows' own days, when the rows_in has them."""
        r = self.rows_in
        dated = bool(r.date) or r.start_days is not None or r.end_days is not None
        if (r.period is not None and (dated or r.within == "ever")) or (r.having and dated):
            raise Undefined("rows_in.period_with", other)
        if r.period is None:
            return None
        if r.period.start > r.period.end:
            raise Undefined("period.order", f"{r.period.start}..{r.period.end}")
        t = self.data.table(other)
        on = self._read_by(ctx.spec, t)
        if on is None:
            raise Undefined("rows_in.period_no_time", other)
        newest, first = coverage_end(t), coverage_start(t)
        if (newest is not None and r.period.start > newest) or (
            first is not None and r.period.end < first
        ):
            raise Undefined("rows_in.period_no_data", f"{other}: {first}..{newest}")
        self.own_on = on
        return Range(r.period.start, r.period.end)

    def _having_days(self, ctx: Context, other: str) -> None:
        """D29 (I8): a snapshot's state summed, counted or averaged over several of its days
        per subject is refused."""
        h = self.rows_in.having
        assert h is not None
        own, asked = self.own, ctx.period
        dated = own is not None or (asked is not None and self.rows_in.within == "question")
        if asked is None and self.rows_in.within == "question" and not self.rows_in.date:
            dated = dated or self._days_said(other)
        read = [(h.by.table, tuple(h.by.via))] if h.by is not None else []
        read += _reads([x for f in h.figures for x in f.filters])
        for f in h.figures:
            if f.expression is not None:
                read += [(t, tuple(via)) for t, _, via in _expression_columns(f.expression)]
        for parent, via in read if dated else []:
            # D30: a daily snapshot's newest day is not the day of rows of days of their own.
            for j in self.data.path(other, parent, via) or []:
                if not j.aligned_on and snapshot_day(self.data.table(j.parent_table)):
                    raise Undefined("join.day_unmatched", f"{other} -> {j.parent_table}")
        comes_by = {f.aggregation for f in h.figures} or {h.aggregation}
        if snapshot_day(self.data.table(other)) is None or comes_by <= {
            "min",
            "max",
            "count_distinct",
        }:
            return
        several = (
            (own.start != own.end)
            if own is not None
            else self.rows_in.within == "ever" or (asked is not None and asked.start != asked.end)
        )
        if several:
            raise Undefined("rows_in.having_days", other)

    def _come_to(self, other: str, kept: list[dict], theirs: Callable[[dict], tuple]) -> set:
        """D29: the keys of the subjects whose kept rows' figure compares so."""
        h = self.rows_in.having
        assert h is not None
        t = self.data.table(other)
        if h.column is None and h.aggregation != "count":
            raise Undefined("rows_in.having_column", other)
        if h.column is not None:
            col = self.data.column(other, h.column)
            if h.aggregation in ("sum", "avg", "min", "max") and not _numeric(col.type):
                raise Undefined("rows_in.having_number", h.column)
        valued = [(other, h.column, ())] if h.column and not _never_null(t, h.column) else []
        counts = h.aggregation == "count"
        once = self._things([], [], valued if counts else [], counts)
        if not once:
            kept = self._picked(kept)
        rows: dict[tuple, list[dict]] = {}
        for r in kept:
            k = theirs(r)
            if None not in k:
                rows.setdefault(k, []).append(r)
        found = set()
        for k, mine in rows.items():
            if once:
                valid = [r for r in mine if h.column is None or r.get(h.column) is not None]
                figure: Any = len({tuple(r[name] for name in once) for r in valid})
            elif h.column is None:
                figure = len(mine)
            elif h.aggregation == "count":
                figure = sum(r.get(h.column) is not None for r in mine)
            elif h.aggregation == "count_distinct":
                ids = row_identity(t, h.column)
                figure = len({v for v in (who_is(ids, r, h.column) for r in mine) if v is not None})
            else:
                values = [number(r.get(h.column), zero=False) for r in mine]
                present = [v for v in values if v is not None]
                if not present:
                    figure = None
                elif h.aggregation == "sum":
                    figure = sum(present)
                elif h.aggregation == "avg":
                    figure = sum(present) / len(present)
                elif h.aggregation == "min":
                    figure = min(present)
                else:
                    figure = max(present)
                of = _of_column(self.data, other, h.column)
                if h.aggregation == "avg":
                    of = _quotient(of, WHOLE)
                elif h.aggregation == "sum" and of > DECIMAL:
                    of = WORKED_OUT
                figure = at_digits(figure, of)  # D72
            if figure is not None and _HAVING[h.op](figure, h.value):
                found.add(k)
        return found

    def _made_to(self, other: str, kept: list[dict], theirs: Callable[[dict], tuple]) -> set:
        """D56: the keys of the subjects whose kept rows' number, made of figures, compares so."""
        data, h = self.data, self.rows_in.having
        assert h is not None
        figures = []
        for i, f in enumerate(h.figures):
            if f.expression is None and f.column is None and f.aggregation != "count":
                raise Undefined("rows_in.having_column", other)
            of_numbers = f.column is not None and f.aggregation in ("sum", "avg", "min", "max")
            if of_numbers and not _numeric(data.column(other, f.column).type):
                raise Undefined("rows_in.having_number", f.column)
            for table, via in _reads(f.filters):
                if not data.reaches(other, table, list(via)):
                    raise Undefined("measure.filter_table", table)
            _columns_kinds(data, f.filters)
            figure = Measure(
                label=str(i),
                table=other,
                aggregation=f.aggregation,
                column=f.column,
                expression=f.expression,
                filters=f.filters,
            )
            made = _figure(data, QuerySpec(answerable=True), i, figure)
            counts = f.aggregation == "count"
            column = f.column if counts else None
            hold = column is not None and not _never_null(data.table(other), column)
            chosen = [b.when for case in _cases(f.expression) for b in case.branches]
            made.once = self._things(
                f.filters, chosen, [(other, column, ())] if hold else [], counts
            )
            figures.append(made)
        rows: dict[tuple, list[dict]] = {}
        for r in kept:
            k = theirs(r)
            if None not in k:
                rows.setdefault(k, []).append(r)

        def comes_to(figure: Figure, mine: list[dict]) -> float | None:
            holds = _holds_picked_last if figure.once else condition_holds
            rows_read = mine if figure.once else self._picked(mine)
            conditions = figure.conditions
            own = [r for r in rows_read if all(holds(data, other, r, c) for c in conditions)]
            counted = [Counted(r, None) for r in own]
            if figure.expression is not None:
                for c in counted:
                    c.gap = row_number(
                        data, other, c.row, figure.expression, figure.expression_kind
                    )
            return number(aggregate(figure, counted))

        found = set()
        for k, mine in rows.items():
            each = [comes_to(figure, mine) for figure in figures]
            made = each[0] if h.formula is None else _formula_value(h.formula, each.__getitem__)
            if made is not None and _HAVING[h.op](at_digits(made, WORKED_OUT), h.value):
                found.add(k)
        return found

    def _things(
        self, own: Sequence[Written], chosen: Sequence[Written], valued: list[Ref], counts: bool
    ) -> tuple[str, ...]:
        """D60: the columns that say the things a figure of a subject's other rows counts each
        once (Figure.once)."""
        if not any(x.by is None for x in _one_rows([self.asked, own, chosen])):
            return ()
        asked, beside = [*self.asked, *own], [*self.beside, *valued]
        once = _counted_once(self.data, self.rows_in.table, asked, chosen, beside, counts)
        return tuple(once[0].each) if once else ()

    def _picked(self, rows: list[dict]) -> list[dict]:
        """D60: of rows that can be their thing's, the one picked of each."""
        picks = [c for c in self.asked if _any_row(c)]
        other = self.rows_in.table
        return [r for r in rows if all(condition_holds(self.data, other, r, c) for c in picks)]

    def asked_of(self, end: str) -> list[Ref]:
        """D60: the columns a row of the counted table, or of the other, is tied by."""
        r = self.rows_in
        if self.naming is not None and end == r.table:
            return [(end, name, ()) for name in self.naming]
        by = r.having.by if r.having is not None else None
        dated = r.of is not None and end == self.counted
        of: list[Ref] = [(r.of.table, r.of.column, r.of.via)] if dated else []
        if by is not None and end == r.table:
            return [(by.table, by.column, by.via), *of]
        if by is not None and end == self.subject:
            return [(end, self._own_key(end), ()), *of]
        names, told = self._tied_by(end, self.subject)
        ways = [row_identity(self.data.table(end), n) for n in names] if told else []
        return [*((end, n, ()) for n in names), *((end, w.instead, ()) for w in ways if w), *of]

    def _told_by(self, by: ColumnRef, subject: str) -> tuple[Callable, Callable]:
        """D56: who each counted row is and whose each of the other rows is, the other rows'
        by a column of the row each belongs to, both by the subject's own key."""
        data, own, (counted, other) = self.data, self._own_key(subject), self.ends
        data.column(by.table, by.column)
        refers = [
            j
            for j in data.parents(by.table)
            if j.parent_table == subject and [tuple(p) for p in j.pairs] == [(by.column, own)]
        ]
        if own is None or not (refers or (by.table, by.column) == (subject, own)):
            raise Undefined("rows_in.tie", f"{by.table}.{by.column} -> {subject}")
        if row_identity(data.table(by.table), by.column) is not None:
            raise uncovered("rows_in.tie", f"{by.table}.{by.column}")
        if not data.reaches(other, by.table, by.via):
            raise Undefined("rows_in.tie", f"{other} -> {by.table}")

        def theirs(r: dict) -> tuple:
            return (data.value(other, r, by.table, by.column, by.via),)

        if counted == other:
            return theirs, theirs
        if counted == subject:
            return lambda r: (r.get(own),), theirs
        joined = self._joined(counted, subject)
        if named_by(joined) != [own] and (
            len(joined.pairs) > 1
            or known_apart(data, (counted, joined.pairs[0][0]), (by.table, by.column))
        ):
            raise Undefined("rows_in.tie", f"{counted}, {by.table} -> {subject}")
        return self._tie(counted, subject), theirs

    def _subject(self, counted: str, other: str) -> str:
        """D8: the subject the question states (rows_in.subject), else among the tables the
        other table's rows point at and the counted rows reach, the ones the counted
        columns name, then the nearest; two equally near are no subject (undefined)."""
        data = self.data
        far = self._distances(counted)
        near = [
            (far[j.parent_table], j.parent_table)
            for j in data.parents(other)
            if len(j.pairs) == 1 and not j.parent_conditions and j.parent_table in far
        ]
        figures, breakdowns = self._naming_columns(counted)
        columns = figures | breakdowns
        named = {
            j.parent_table for j in data.parents(counted) if any(c in columns for c, _ in j.pairs)
        }
        if set(data.table(counted).key_columns) & columns:
            named.add(counted)
        near = [c for c in near if c[1] in named] or near
        if not near:
            raise uncovered("rows_in.subject", f"{counted} ~ {other}: none")
        nearest = min(d for d, _ in near)
        subjects = sorted({t for d, t in near if d == nearest})
        if len(subjects) > 1:
            raise Undefined("rows_in.subject", f"{counted} ~ {other}: {subjects}")
        return subjects[0]

    def _distances(self, start: str) -> dict[str, int]:
        """Each table the counted rows reach N:1, by its number of joins (itself 0)."""
        found, frontier = {start: 0}, [start]
        while frontier:
            here = frontier.pop(0)
            for j in self.data.parents(here):
                if j.parent_table not in found:
                    found[j.parent_table] = found[here] + 1
                    frontier.append(j.parent_table)
        return found

    def _naming(self) -> tuple[str, str] | None:
        """D76: (the column the rows name another of their table by, the key they name it by)
        where that is what is asked of them; None where it is not, or is not said."""
        r, t = self.rows_in, self.data.table(self.rows_in.table)
        of_days = r.date or r.start_days is not None or r.end_days is not None
        if r.subject not in (None, t.id) or of_days or r.period or r.having:
            return None
        if r.subject is None and (self.counted != t.id or r.filters or r.kept):
            return None
        every = [j for j in self.data.parents(t.id) if j.parent_table == t.id]
        by = {tuple((c, k) for c, k in j.pairs) for j in every if not j.parent_conditions}
        pairs = [*by.pop()] if len(by) == 1 else []
        if len(pairs) != 1 or pairs[0][1] not in names_one_row(t):
            if every and self.counted != t.id:
                raise Undefined("rows_in.tie", f"{t.id}: its rows name others by no one relation")
            return None
        [(column, key)] = pairs
        if any(c.excludes_rows_when is not None for c in t.columns) or _inherits_a_rule(
            self.data, t.id
        ):
            raise uncovered("rows_in.naming", f"{t.id}: some of its rows are never counted")
        return column, key

    def _whose_own(self, stated: bool) -> str:
        """D66: whose the counted table's own rows are, the table itself `stated` or none; by which
        columns of a row, where it is not by its one relation with them, kept in `told_by`."""
        data, t = self.data, self.data.table(self.counted)
        alone, own = names_one_row(t), self._own_key(t.id)
        daily = own if own is not None and own not in alone else None
        if stated and daily is not None:
            self.told_by = [daily], False
            return t.id
        relations = [j for j in data.parents(t.id) if not j.parent_conditions]
        by_itself = {c for j in relations if len(j.pairs) == 1 for c, _ in j.pairs}
        identifiers = {c.name for c in t.columns if c.role == "identifier" and not c.partition_key}
        figures, breakdowns = (x & identifiers - alone for x in self._naming_columns(t.id))
        whose: dict[tuple[str, ...], str] = {}
        for c in sorted(figures or breakdowns if stated else figures | breakdowns):
            refers = [j for j in relations if c in dict(j.pairs)]
            if c in by_itself:
                refers = [j for j in refers if len(j.pairs) == 1]
            for j in refers:
                whose.setdefault(tuple(sorted(x for x, _ in j.pairs)), j.parent_table)
            if not refers:
                whose[c,] = t.id
        if len(whose) == 1:
            [(names, subject)] = whose.items()
            self.told_by = [*names], True  # who each row is by it, as a figure counts it (D22)
            return t.id if stated else subject
        if whose or stated:
            raise Undefined("rows_in.tie", f"{t.id}: whose of {sorted(whose)}")
        held = {j.id: {c for c, _ in j.pairs} for j in relations}
        others = [j for j in relations if j.parent_table != t.id]
        known = [j for j in others if not identifiers or held[j.id] & identifiers]
        subjects = {j.parent_table for j in known}
        if daily is not None and {daily} not in [held[j.id] for j in known]:
            subjects.add(t.id)
        if len(subjects) != 1:
            raise Undefined("rows_in.subject", f"{t.id}: {sorted(subjects)}")
        [subject] = subjects
        if subject == t.id:
            if daily is None:
                raise Undefined("rows_in.tie", f"{t.id}: whose of itself")
            self.told_by = [daily], False
        return subject

    def _naming_columns(self, counted: str) -> tuple[set[str], set[str]]:
        """The counted table's columns the question's figures count, and those it breaks down by."""
        spec = self.spec
        breakdowns = {d.column for d in spec.dimensions if d.table == counted and d.column}
        found: set[str] = set()
        for m in spec.measures:
            if m.metric:
                metric = _metric(self.data.snapshot, m.metric)
                if metric.table == counted and metric.target_column:
                    found.add(metric.target_column)
            elif m.table == counted and m.column:
                found.add(m.column)
        return found, breakdowns

    def _own_key(self, table_id: str) -> str | None:
        """A table's own subject: its verified key less its dated partition key, when one
        column is left (a daily snapshot keyed by its day and its member)."""
        t = self.data.table(table_id)
        left = [k for k in t.key_columns if k not in t.temporal_partition_keys]
        return left[0] if t.key_verified and len(left) == 1 else None

    def _tie(self, table_id: str, subject: str) -> Callable[[dict], tuple]:
        names, told = self._tied_by(table_id, subject)
        if not told:
            return lambda r: tuple(r.get(c) for c in names)
        here = self.data.table(table_id)
        return lambda r: tuple(who_is(row_identity(here, c), r, c) for c in names)

    def _tied_by(self, table_id: str, subject: str) -> tuple[list[str], bool]:
        """The columns a table's rows name their subject by, and whether by who a row is in them
        (D22)."""
        if self.told_by is not None:
            return self.told_by
        if table_id == subject:
            # The subject itself, by the columns the other table's rows hold of it.
            [elsewhere] = [t for t in self.ends if t != subject]
            return named_by(self._joined(elsewhere, subject)), True
        pairs = sorted(self._joined(table_id, subject).pairs, key=lambda p: p[1])
        return [c for c, _ in pairs], True

    def _joined(self, table_id: str, subject: str) -> JoinKnowledge:
        """The join a table's rows name their subject by: the one there is, or the one to its
        own key (joins_to), or of several to that one of them (D50)."""
        data = self.data
        found = joins_to(data, table_id, subject)
        own = self._own_key(subject)
        keyed = [j for j in found if [p for _, p in j.pairs] == [own]]
        if len(found) > 1 and len(keyed) > 1:
            paths = {(j.id,) for j in keyed}
            told = [f for f in data.snapshot.same_rows if len(paths & {*map(tuple, f.paths)}) > 1]
            named = [j for j in keyed if j.id in set(_first_joins(self.spec))]
            if (
                not data.one_relationship([[j] for j in keyed])
                or any(f.rows == 0 or f.met < f.rows for f in told)
                or len(named) > 1
            ):
                raise Undefined("rows_in.tie", f"{table_id} -> {subject}: {sorted(paths)}")
            found = (named or keyed)[-1:]
        if len(found) != 1:
            raise uncovered("rows_in.tie", f"{table_id} -> {subject}")
        return found[0]

    def _target_rows(self, ctx: Context, other: str) -> list[dict]:
        """within='ever': every row of every day. 'question': the question's period on the
        table's own time (none: its newest partition, D4). A next period, or a range of
        days, reads all."""
        data = self.data
        if self.own is not None:
            # D29: its own days, on its own day, whatever the question's period.
            own = self.own
            return [
                r
                for r in pinned_rows(data, other, self.own_on)
                if own.holds(day(r.get(self.own_on)))
            ]
        if self.rows_in.date or self.rows_in.within == "ever":
            self._refuse_past(other)
            if "ever_newest" in data.readings and not self.rows_in.date:
                return pinned_rows(data, other, None)
            return data.rows[other]
        if ctx.period is None and "target_all_partitions" in data.readings:
            return data.rows[other]
        if ctx.period is None:
            # No period (C4): the question's own scope, the newest partition, unless the
            # question reads every one of that table (D4: a series along it, the table's
            # own figures read along the time axis).
            t = data.table(other)
            if self._beside_days(ctx, t):
                raise uncovered("days.said_elsewhere", f"{self.counted}, {other}")
            self._refuse_past(other)
            if self._asks_days(t):
                return data.rows[other]
            if other in ctx.figure_tables:
                time = snapshot_day(t) or meant_date(t)[0]
                by = _bucketed(ctx, other, time)
            else:
                by = frozenset(
                    d.column for d in ctx.spec.dimensions if d.time_grain and d.table == other
                )
            series = bool(by & {*t.temporal_partition_keys})
            if self._days_said(other, every=series):
                asked = [*self.rows_in.filters, *self.rows_in.kept]
                own = [] if _dates_said(data, other, asked) else [f.filters for f in self._comes()]
                within = _ranges_said(data, other, own)
                return [
                    r
                    for r in data.rows[other]
                    if not within or any(all(self._holds(r, c) for c in days) for days in within)
                ]
            if self.counted in ctx.said and _one_day_alone(t) and not series:
                raise uncovered("days.said_elsewhere", f"{self.counted}, {other}")
            return pinned_rows(data, other, None, by)
        t = data.table(other)
        on = self._read_by(ctx.spec, t)
        if on is None:
            raise uncovered("rows_in.time", f"{other}: {time_columns(t)}")
        if self._of_another_date(t, on):
            self._refuse_past(other)
            of_days = self._asks_days(t) or self._days_said(other)
            return data.rows[other] if of_days else pinned_rows(data, other, None)
        return [r for r in pinned_rows(data, other, on) if ctx.period.holds(day(r.get(on)))]

    def _beside_days(self, ctx: Context, t: TableKnowledge) -> bool:
        """D71: whether a condition of the counted rows says a day, and none of the rows elsewhere,
        of a table that has a date, says one of theirs."""
        data, counted = self.data, self.counted
        if t.role in ("dimension", "dictionary") or data.table(counted).role != "event":
            return False
        if not (t.temporal_partition_keys or any(_dated(c) for c in t.columns)):
            return False
        asked = ctx.asked_of(counted)
        said = [
            *asked.filters,
            *(b.when for d in asked.dimensions if d.labels for b in d.labels.branches),
        ]
        for f in resolve_measures(data, ctx.spec):
            for x in (f, getattr(f, "divided_by", None)):
                if isinstance(x, Figure) and x.table == counted:
                    said += [*x.conditions, *_chosen_by(x.expression)]
        own = [*self.rows_in.filters, *self.rows_in.kept]
        own += [c for f in self._comes() for c in (*f.filters, *_chosen_by(f.expression))]
        return bool(_dates_said(data, counted, said)) and not _dates_said(data, t.id, own)

    def _refuse_past(self, other: str) -> None:
        asked = [*self.rows_in.filters, *self.rows_in.kept]
        each = [[*asked, *f.filters] for f in self._comes()] or [asked]
        chosen = [[*asked, *f.filters, c] for f in self._comes() for c in _chosen_by(f.expression)]
        _refuse_past_the_data(self.data, other, [*each, *chosen])

    def _comes(self) -> list[Any]:
        """D56: the figures the rows elsewhere come to for each subject."""
        return self.rows_in.having.figures if self.rows_in.having is not None else []

    def _days_said(self, other: str, every: bool = False) -> bool:
        """D71: whether the rows elsewhere are of days their conditions say, or those of what they
        come to."""
        figures = [[*f.filters, *_chosen_by(f.expression)] for f in self._comes()]
        asked = [*self.rows_in.filters, *self.rows_in.kept]
        return _days_are_said(self.data, other, asked, figures, every)

    def _holds(self, row: dict, c: Any) -> bool | None:
        return condition_holds(self.data, self.rows_in.table, row, c)

    def _asks_days(self, t: TableKnowledge) -> bool:
        """D61: whether the rows elsewhere are asked of the days of their table: by a condition of
        theirs, or by what they come to for each subject."""
        if not (on := _days_of(t)):
            return False
        having = self.rows_in.having
        if having is not None and (
            (having.aggregation == "count_distinct" and _day_told(t, having.column or "") in on)
            or any(_figure_asks(t, f, on) for f in having.figures)
        ):
            return True
        asked = [*self.rows_in.filters, *self.rows_in.kept]
        if any(_of_days(t, c, on) for c in asked):
            return True
        if not any(_asks_a_day(t, c, on) for c in asked):
            return False
        if t.role == "snapshot":
            raise uncovered("date.part_newest", f"{t.id}: a condition of more than its days")
        return True

    def of(self, row: dict) -> bool | None:
        if (
            "rows_in_self_dropped" in self.data.readings
            and self.rows_in.table == self.counted
            and not self.rows_in.date
            and not self.rows_in.filters
            and not self.rows_in.kept
        ):
            return True
        k = self.mine(row)
        if None in k:
            return False if "null_key_absent" in self.data.readings else None
        if self.span is not None:
            of = self.rows_in.of
            assert of is not None and self.rows_in.start_days is not None
            anchor = day(self.data.value(self.counted, row, of.table, of.column, of.via))
            if anchor is None:
                return None  # a subject of no date is neither (definition table rows_in.range)
            low = anchor + timedelta(days=self.rows_in.start_days)
            high = anchor + timedelta(days=self.rows_in.end_days or 0)
            return any(low <= d < high for d in self.span.get(k, []))
        if self.later is not None:
            of = self.rows_in.of
            assert of is not None
            d = day(self.data.value(self.counted, row, of.table, of.column, of.via))
            if d is None:
                return None
            wanted = shift(bucket(d, self.rows_in.grain), self.rows_in.grain, self.rows_in.after)
            return (k, wanted) in self.later
        return k in self.keys


class ThingRows(Presence):
    """D62, D63: what a condition on a row asks of the thing it is of. One aggregate of a column is
    the number made of that one figure (D56), and what the rows come to may be of one bucket of the
    thing's days."""

    def __init__(self, ctx: Context, counted: str, rows_in: RowsIn):
        if rows_in.start_days is not None or rows_in.end_days is not None:
            raise uncovered("plan.unplanned", "a range of days of a thing's rows")
        h = rows_in.having
        if h is not None and h.aggregation != "made":
            one = contract.RowsFigure(aggregation=h.aggregation, column=h.column)
            made = {"aggregation": "made", "column": None, "figures": [one]}
            rows_in = rows_in.model_copy(update={"having": h.model_copy(update=made)})
        if rows_in.date and rows_in.of is None:
            rows_in = rows_in.model_copy(update={"of": _own_day(ctx, counted, rows_in)})
        super().__init__(ctx, counted, rows_in)

    def _naming_columns(self, counted: str) -> tuple[set[str], set[str]]:
        """D62: whose rows they are is not told by what the question counts."""
        return set(), set()

    def _own_period(self, ctx: Context, other: str) -> Range | None:
        r = self.rows_in
        if r.having is None or not r.date or r.period is not None:
            return super()._own_period(ctx, other)
        return None

    def _having_days(self, ctx: Context, other: str) -> None:
        """D63 (I8): the rows of a bucket are of several days, but for a bucket of one."""
        r = self.rows_in
        if r.date:
            one = r.grain == "day" and r.date == snapshot_day(self.data.table(other))
            days = Range(TODAY, TODAY) if one else Range(date.min, date.max)
            ctx = replace(ctx, period=days)
        super()._having_days(ctx, other)

    def _made_to(self, other: str, kept: list[dict], theirs: Callable[[dict], tuple]) -> set:
        r = self.rows_in
        if not r.date:
            return super()._made_to(other, kept, theirs)
        if r.of is None:
            raise Undefined("rows_in.of", "date without of")
        if not self.data.reaches(self.counted, r.of.table, r.of.via):
            raise Undefined("rows_in.of", f"{self.counted} -> {r.of.table}")
        self.data.column(other, r.date)
        self.data.column(r.of.table, r.of.column)

        def in_its_bucket(row: dict) -> tuple:
            d = day(row.get(r.date))
            return (*theirs(row), None if d is None else bucket(d, r.grain))

        return super()._made_to(other, kept, in_its_bucket)

    def of(self, row: dict) -> bool | None:
        r = self.rows_in
        if r.having is None or not r.date:
            return super().of(row)
        of = self.data.value(self.counted, row, r.of.table, r.of.column, r.of.via)
        k, d = self.mine(row), day(of)
        if None in k or d is None:
            return None
        return (*k, shift(bucket(d, r.grain), r.grain, r.after)) in self.keys


def _own_day(ctx: Context, counted: str, r: RowsIn) -> ColumnRef:
    """D65: the date of a counted row that says which of its thing's buckets is asked."""
    if counted == r.table:
        return ColumnRef(table=counted, column=r.date or "")
    if counted == (r.subject or _subject_of(ctx.data, counted, r.table)):
        raise uncovered("plan.unplanned", f"whose {r.grain}: of the things themselves")
    on = ctx.read_on.get(counted, frozenset())
    if len(on) != 1:
        raise uncovered("plan.unplanned", f"whose {r.grain}: {counted} is read by {len(on)} dates")
    [of] = on
    if isinstance(of, ParentDate):
        return ColumnRef(table=of.table, column=of.column, via=list(of.via))
    return ColumnRef(table=counted, column=of)


def _dates_read_by(spec: QuerySpec, figures: Sequence[Figure]) -> dict[str, frozenset[Any]]:
    """D65: by table, the dates the question reads its rows by: those its figures are of, and
    those its time buckets are, but of another table counted (D12: each by its own)."""
    found: dict[str, set[Any]] = {}
    for f in figures:
        found.setdefault(f.table, set()).add(f.time)
    for d in spec.dimensions:
        for table_id, on in found.items() if d.time_grain and d.column else ():
            if d.table == table_id and not d.via:
                on.add(d.column)
            elif d.table not in found:
                on.add(ParentDate(d.table, d.column, tuple(d.via)))
    return {table_id: frozenset(on - {None}) for table_id, on in found.items()}


def _thing_rows(node: Any) -> Iterator[RowsIn]:
    """D62: each such condition anywhere in a spec, or in a part of one."""
    if isinstance(node, contract.ConditionTree) and node.thing_rows is not None:
        yield node.thing_rows
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _thing_rows(getattr(node, name))
    elif isinstance(node, list):
        for x in node:
            yield from _thing_rows(x)


def _thing_rows_placed(spec: QuerySpec) -> None:
    """D62: each stands among the conditions of the question's own rows, of a figure's or of a
    label's (an inner query's are that question's), and not where it is not covered."""
    asked = list(_thing_rows(spec.model_copy(update={"over": None})))
    if not asked:
        return
    whens = [b.when for d in spec.dimensions if d.labels for b in d.labels.branches]
    trees = [*spec.filters, *(c for m in spec.measures for c in m.filters), *whens]
    here = [x for c in trees for x in _leaves_of_things(c)]
    listed = any(d.fill and not d.time_grain for d in spec.dimensions)
    if len(here) != len(asked) or spec.over is not None or listed:
        raise uncovered("plan.unplanned", "a thing's rows asked here")


def _leaves_of_things(c: Written) -> Iterator[RowsIn]:
    if isinstance(c, contract.ConditionTree):
        if c.thing_rows is not None:
            yield c.thing_rows
        for x in c.items:
            yield from _leaves_of_things(x)


def _thing_rows_hold(data: Data, table_id: str, row: dict, r: RowsIn) -> bool | None:
    """D62: whether the row's thing has, or has not, such rows; None of a row of no thing."""
    there = _thing_rows_read(data.asking, table_id, r).of(row)
    return None if there is None else there is r.present


def _thing_rows_read(ctx: Context, table_id: str, r: RowsIn) -> ThingRows:
    read = ctx.__dict__.setdefault("thing_rows", {})
    key = (table_id, r.model_dump_json())
    if key not in read:
        read[key] = ThingRows(ctx, table_id, r)
    return read[key]


def _row_label(ctx: Context, table_id: str, row: dict, labels: contract.Labels) -> str | None:
    """D38: the label of the first branch that holds on the row, else `otherwise`; none where a
    branch asks of the row's thing what is not known of it (D62)."""
    ctx.data.asking = ctx
    held = [condition_holds(ctx.data, table_id, row, b.when) for b in labels.branches]
    if True in held:
        return labels.branches[held.index(True)].label
    of_things = any(True for b in labels.branches for _ in _leaves_of_things(b.when))
    return None if of_things and None in held else labels.otherwise


_HAVING: dict[str, Callable[[Any, float], bool]] = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def _bucketed(ctx: Context, table_id: str, time: str | None) -> frozenset:
    """The columns of a table the question's time buckets group by (D4, D12)."""
    t = ctx.data.table(table_id)
    if (
        t.temporal_partition_keys
        and t.role != "snapshot"
        and any(d.time_grain and d.table == table_id for d in ctx.spec.dimensions)
    ):
        # A series of events over one partition is not a series: any time bucket of an
        # event table reads every partition (D4). A snapshot's other date (a signup
        # month) describes its newest day and stays pinned (phase 1).
        return frozenset(t.temporal_partition_keys)
    along = frozenset(
        time if d.table != table_id else d.column
        for d in ctx.spec.dimensions
        if d.time_grain and d.column and (d.table == table_id or d.table in ctx.figure_tables)
    )
    if along and t.temporal_partition_keys and t.role != "snapshot":
        # An event table's rows bucketed along another figure table's time axis are a
        # series too (D4): read on every partition.
        return along | frozenset(t.temporal_partition_keys)
    return along


@dataclass
class Counted:
    """A row a figure reads, with its day and (gap figures) its gap."""

    row: dict
    day: date | None
    gap: float | None = None
    # It meets the figure's own conditions (metric and measure filters, measure rows_in);
    # a row of the question that does not still makes its group a group (an optional row).
    own: bool = True


def figure_rows(ctx: Context, f: Figure) -> list[Counted]:
    """§2.3 order: partition (D4) -> rules (1) -> question and figure conditions ->
    rows_in -> gaps over what is left (D13). The period (the reporting range, 2) is applied
    later, bucket by bucket, so lookbacks can read before it."""
    data, spec = ctx.data, ctx.asked_of(f.table)
    data.asking = ctx
    period_on = f.time if ctx.period is not None else None
    bucketed = _bucketed(ctx, f.table, f.grouped_on)
    if f.table in ctx.of_days | ctx.said:
        if f.gap is not None and ctx.period is None:
            # The rows a gap is reported of are the newest day's (D4), every one read before them.
            raise uncovered("gap.of_days")
        bucketed |= frozenset(data.table(f.table).temporal_partition_keys)
    rows = pinned_rows(data, f.table, period_on, bucketed)
    if f.gap is not None:
        # §2.3.2: a gap reads the rows before the reporting range; the newest partition
        # is that range here (D4), so every partition is read and the pin applied after.
        report = {id(r) for r in rows}
        rows = data.rows[f.table]
    rows = [r for r in rows if kept_by_rules(data, f.table, r)]
    during = spec.during
    periods_table = during.table if during is not None else None
    question = [c for c in spec.filters if not isinstance(c, Condition) or c.table != periods_table]
    if during is not None:
        rows = During(ctx, f.table, during).rows(rows)
    for table, via in _reads(question):
        if not data.reaches(f.table, table, list(via)):
            raise uncovered("condition.unreachable", f"{f.table} -> {table}")  # D15
    for table, via in _reads(f.conditions):
        if not data.reaches(f.table, table, list(via)):
            raise Undefined("measure.filter_table", table)
    _columns_kinds(data, [*question, *f.conditions])
    holds = _holds_picked_last if f.once else condition_holds
    rows = [r for r in rows if all(holds(data, f.table, r, c) for c in question)]
    if ctx.whose is not None:
        rows = [r for r in rows if ctx.whose(r)]  # D80
    if ctx.graded is not None:
        rows = [r for r in rows if _counted_by(data, ctx.graded, r)]  # D81
    if spec.windows:
        points = Points(ctx)
        for w in spec.windows:
            if not data.reaches(f.table, w.column.table, w.column.via):
                raise Undefined("windows.unreachable", f"{f.table} -> {w.column.table}")
            points.tied(
                f.table, w.anchor.table, w.anchor_pick, w.anchor_filters, w.per, w.anchor.via
            )
        rows = [r for r in rows if all(points.inside(f.table, r, w) for w in spec.windows)]
    for ri in spec.rows_in:
        presence = Presence(ctx, f.table, ri)
        rows = [r for r in rows if presence.of(r) is ri.present]
    own = [all(holds(data, f.table, r, c) for c in f.conditions) for r in rows]
    if f.window is not None:
        points = Points(ctx)
        if not data.reaches(f.table, f.window.column.table, f.window.column.via):
            raise Undefined("window.unreachable", f"{f.table} -> {f.window.column.table}")
        at = f.window
        points.tied(
            f.table, at.anchor.table, at.anchor_pick, at.anchor_filters, at.per, at.anchor.via
        )
        own = [o and points.inside(f.table, r, f.window) for o, r in zip(own, rows, strict=True)]
    for ri in f.rows_in:
        presence = Presence(ctx, f.table, ri)
        own = [o and presence.of(r) is ri.present for o, r in zip(own, rows, strict=True)]
    if "period_on_every_date" in data.readings and ctx.period is not None:
        dates = time_columns(data.table(f.table))
        keep = [all(ctx.period.holds(day(r.get(c))) for c in dates) for r in rows]
        own = [o and k for o, k in zip(own, keep, strict=True)]
    counted = [Counted(r, row_day(data, f, r), own=o) for r, o in zip(rows, own, strict=True)]
    if f.between is not None:
        points = Points(ctx)
        for p in (f.between.start, f.between.end):
            points.tied(f.table, p.table, p.pick, p.filters, p.per)
        for c in counted:
            c.gap = points.between(f.table, c.row, f.between)
    if f.expression is not None:
        for c in counted:
            c.gap = row_number(data, f.table, c.row, f.expression, f.expression_kind)
    if f.gap is not None:
        if "rules_after_gap" in data.readings:
            every = [Counted(r, None) for r in data.rows[f.table]]
            _gaps(f.gap, every, data.readings)
            gaps = {id(c.row): c.gap for c in every}
            for c in counted:
                c.gap = gaps.get(id(c.row))
        else:
            _gaps(f.gap, [c for c in counted if c.own], data.readings)
        counted = [c for c in counted if id(c.row) in report]
    return counted


_UNIT_SECONDS = {"day": 86400, "hour": 3600, "minute": 60}


def _gaps(gap: contract.Gap, counted: list[Counted], readings: frozenset) -> None:
    """D13: each row's time to its subject's previous row, sorted by time."""
    per_subject: dict[Any, list[tuple[datetime, int]]] = {}
    for i, c in enumerate(counted):
        moment, subject = instant(c.row.get(gap.by)), c.row.get(gap.per)
        if moment is None or (subject is None and "gap_null_subject" not in readings):
            continue
        per_subject.setdefault(subject, []).append((moment, i))
    unit = _UNIT_SECONDS[gap.unit]
    # Rows of one subject at one moment are in no order (D13): which one is after the row
    # before is either; interpret() reads both ways and takes either answer.
    reversed_ties = "gap_ties_reversed" in readings
    for seq in per_subject.values():
        seq.sort(key=lambda x: (x[0], -x[1] if reversed_ties else x[1]))
        if max(Counter(moment for moment, _ in seq).values(), default=0) > 2:
            raise uncovered("gap.same_moment", "three rows of one subject at one moment")
        for (before, _), (now, i) in itertools.pairwise(seq):
            counted[i].gap = (now - before).total_seconds() / unit


def as_of(data: Data, f: Figure) -> bool:
    """D28: a count of a daily snapshot along another of its own dates."""
    day_col = snapshot_day(data.table(f.table))
    return (
        day_col is not None
        and f.time is not None
        and f.time != day_col
        and f.agg in AS_OF_AGGREGATIONS
        and f.gap is None
    )


def select_days(
    data: Data,
    f: Figure,
    counted: list[Counted],
    within: Range,
    *,
    own: bool = True,
    pick: bool = True,
    period: Range | None = None,
    spec: QuerySpec | None = None,
) -> list[Counted]:
    """§2.2 DaySelection for one bucket or the whole period (D5, D28); pick=False: every
    day's rows (which groups the question has, D9). `spec`: the question, whose conditions on the
    parts of the day say which days it may be (D61)."""
    inside = [c for c in counted if within.holds(c.day) and (c.own or not own)]
    t = data.table(f.table)
    day_col = snapshot_day(t)
    if as_of(data, f) and period is not None:
        # D28: the snapshot's days in the period are the question's; the figure counts
        # the newest of them the table was taken on, for every bucket of its own date.
        assert day_col is not None
        inside = [c for c in inside if period.holds(day(c.row.get(day_col)))]
        if not pick:
            return inside
        days = _days_held(data, spec, f, day_col)
        taken = [d for d in days if period.holds(d)]
        return [c for c in inside if day(c.row.get(day_col)) == max(taken)] if taken else []
    if not pick:
        return inside
    if day_col is None or f.time != day_col or f.agg not in LAST_DAY_AGGREGATIONS:
        return inside
    daily = within.start is not None and within.start == within.end
    table_days = [d for d in _days_held(data, spec, f, day_col, daily) if within.holds(d)]
    if not table_days:
        return []
    newest = max(table_days)
    return [c for c in inside if c.day == newest]


def _days_held(
    data: Data, spec: QuerySpec | None, f: Figure, day_col: str, daily: bool = False
) -> list[date | None]:
    """The days a snapshot was taken on (its rows before the rules), of them those that hold the
    conditions on the parts of the day (D61)."""
    asked = _day_conditions(data, spec, f, daily) if spec is not None else []
    return [
        day(r.get(day_col))
        for r in data.rows[f.table]
        if all(condition_holds(data, f.table, r, c) for c in asked)
    ]


class Who(NamedTuple):
    """D22: a key of who the rows are, the identifier's value and which identifier."""

    value: Any
    kind: str


def _shown(answer: Answer) -> Answer:
    """D22: a Who key shown as two columns, its value and then which identifier it is."""
    if not answer.rows or not any(isinstance(v, Who) for v in answer.rows[0].values[: answer.keys]):
        return answer
    at = [i for i, v in enumerate(answer.rows[0].values[: answer.keys]) if isinstance(v, Who)]

    def flat(values: tuple) -> tuple:
        out: list[Any] = []
        for i, v in enumerate(values):
            out += [v.value, v.kind] if i in at else [v]
        return tuple(out)

    labels = []
    for i, label in enumerate(answer.labels):
        labels += [label, f"{label} 식별자"] if i in at else [label]
    rows = [replace(r, values=flat(r.values)) for r in answer.rows]
    within: list[int] = []
    for i in answer.within:
        moved = i + sum(1 for j in at if j < i)
        within += [moved, moved + 1] if i in at else [moved]
    return replace(
        answer, labels=labels, keys=answer.keys + len(at), rows=rows, within=tuple(within)
    )


def row_identity(table: TableKnowledge, column: str | None) -> Any:
    """D22: the table's row identity of `column`, if it has one."""
    return next((r for r in table.row_identities if r.column == column), None)


def who_is(identity: Any, row: dict, column: str) -> Any:
    """D22: who the row is by `column`."""
    value = row.get(column)
    if identity is None or value != identity.marker:
        return value
    other = row.get(identity.instead)
    return None if other is None else f"{identity.instead}|{other}"


def aggregate(f: Figure, counted: list[Counted]) -> Any:
    """The figure over its rows. D6 for the empty cases."""
    if f.agg in ("first", "last"):
        return _first_last(f, counted)
    if f.agg == "list":
        return _joined(f, counted)
    if f.gap is not None or f.between is not None or f.expression is not None:
        values = [c.gap for c in counted if c.gap is not None]
    elif f.column is None:
        values = [1 for _ in counted]
    else:
        read = (lambda r: who_is(f.who, r, f.column)) if f.agg == "count_distinct" else None
        read = read or (lambda r: r.get(f.column))
        values = [v for v in (read(c.row) for c in counted) if v is not None]
    if f.once:
        # D60: the things with a row that holds what is counted.
        made = f.between is not None
        held = [c.row for c in counted if (c.gap if made else c.row.get(f.column, 1)) is not None]
        values = list({tuple(r[name] for name in f.once) for r in held})
    agg = f.agg
    if not counted:
        return EMPTY if agg in ("count", "count_distinct", "sum") else None
    if f.unknown_if_missing and len(values) < len(counted):
        return None  # D46: one value not known, and so is what they come to
    if agg == "count":
        return len(values)
    if agg == "count_distinct":
        return len(set(values))
    if not values:
        # D6 (§2.3): rows whose values are all NULL sum to NULL on every path; "no rows"
        # and "values not known" differ.
        return None
    if agg == "sum":
        if any(isinstance(v, Decimal) for v in values):
            # SQL decimals have up to 38 digits. Python's default 28 would round a
            # valid total; leave room for every input, including cancellation.
            with localcontext() as context:
                context.prec = max(context.prec, 38 + len(str(len(values))))
                return sum(values)
        return sum(values)
    if agg == "avg":
        if f.count_all_inputs:
            return sum(float(v) for v in values) / len(counted)
        if f.decimal_average:
            return sum(float(v) for v in values) / len(values)
        if any(isinstance(v, float) for v in values):
            return sum(values) / len(values)
        # An exact input may cancel another beyond float precision. Round only the
        # final average, after both the sum and the division have been computed.
        return float(sum(Fraction(v) for v in values) / len(values))
    if agg == "min":
        return min(values)
    if agg == "max":
        return max(values)
    if agg == "median":
        return median(values)
    if agg in SPREADS:
        return _spread(agg, [Fraction(v) for v in values])
    raise uncovered("measure.aggregation", agg)


def median(values: list[Any]) -> Any:
    """D70: of an odd count the middle value as it is; of an even count the mean of the two in
    the middle, exact of whole numbers and decimals, of doubles their exact mean as a fraction
    rounded once to the double nearest (never the engine's steps; an infinite one as IEEE adds
    it)."""
    ordered = sorted(values)
    low, high = ordered[(len(ordered) - 1) // 2], ordered[len(ordered) // 2]
    if isinstance(low, float) or isinstance(high, float):
        if len(ordered) % 2:
            return low
        low, high = float(low), float(high)
        if not (math.isfinite(low) and math.isfinite(high)):
            return (low + high) / 2
        return float((Fraction(low) + Fraction(high)) / 2)
    with localcontext() as context:
        context.prec = max(context.prec, 80)  # a DECIMAL's 38 digits and one place more
        return (Decimal(low) + Decimal(high)) / 2


def _spread(agg: str, values: list[Fraction]) -> float | None:
    """D52, exact until it is told."""
    among = len(values) - 1 if agg.endswith("_samp") else len(values)
    if not among:
        return None
    average = sum(values) / Fraction(len(values))
    squared = float(sum((v - average) ** 2 for v in values) / among)
    return math.sqrt(squared) if agg.startswith("stddev") else squared


def _order_value(v: Any) -> Any:
    moment = instant(v)
    return moment if moment is not None else v


def _whom_apart(
    data: Data, spec: QuerySpec, m: Measure, table: str, conditions: Sequence[Written]
) -> list[str]:
    """D49: the rest of the table's key a group of the figure holds several of."""
    t = data.table(table)
    if not t.key_verified or m.by not in t.key_columns:
        return []
    kinds = {c.name: c.role for c in t.columns}
    kept = m.overall.within if m.overall is not None else range(len(spec.dimensions))
    alike: list[tuple[str, str, list[str]]] = []
    for i in kept:
        d = spec.dimensions[i]
        if d.labels is not None:
            alike += [c for b in d.labels.branches for c in _condition_columns(b.when)]
        elif not (d.time_grain or d.bins or d.rows_in):
            alike.append((d.table, d.column, list(d.via)))
    for c in [*spec.filters, *conditions]:
        one = isinstance(c, Condition) and (
            c.op in ("=", "like") or (c.op == "in" and len(c.value) == 1)
        )
        if one:
            alike.append((c.table, c.column, list(c.via)))
    found = []
    for key in t.key_columns:
        if key == m.by or kinds[key] == "time" or len(data.column(table, key).values) == 1:
            continue
        if not any(_names_one(data, table, key, *a) for a in alike):
            found.append(key)
    return found


def _names_one(data: Data, table: str, key: str, at: str, column: str, via: Iterable[str]) -> bool:
    """D49: whether rows alike in a column (`at`'s) are of one `key` of the table, or nothing
    says they are not."""
    if data.column(at, column).role in ("time", "measure"):
        return False
    names = {column}
    if chain := data.path(table, at, via) or []:
        [own] = data.table(at).key_columns
        if own != column:
            return _as_many(data, at, column, own)
        if any(j.cardinality == "N:1" for j in chain[1:]):
            return False  # several rows of the table before it each
        names = {mine for mine, _ in chain[0].pairs}
    if key in names:
        return True
    if names <= set(data.table(table).key_columns):
        return False
    [name] = names
    return _as_many(data, table, name, key)


def _as_many(data: Data, table: str, column: str, key: str) -> bool:
    """D49: whether the column may hold a value for each `key`: its values are not listed, or
    are no fewer than the key's."""
    few, many = data.column(table, column).values, data.column(table, key).values
    return not few or bool(many and len(few) >= len(many))


def _first_last(f: Figure, counted: list[Counted]) -> Any:
    """D22: the value on the row of the smallest (largest) `by`; ties are any of theirs."""
    assert f.by is not None and f.column is not None
    ordered = [(_order_value(c.row.get(f.by)), c) for c in counted if c.row.get(f.by) is not None]
    if not ordered:
        return None
    best = (min if f.agg == "first" else max)(o for o, _ in ordered)
    # D75: as it is given, where the figure says so.
    values = list(
        dict.fromkeys(
            c.gap if f.expression is not None else c.row.get(f.column)
            for o, c in ordered
            if o == best
        )
    )
    return values[0] if len(values) == 1 else Loose(tuple(values))


def _listed(kind: str) -> bool:
    """Definition table agg.list: the types whose text both engines write alike (text,
    whole numbers, days, true/false); a fraction's, a decimal's and a time's are not."""
    base = kind.lower().split("(")[0].strip()
    return base.startswith(("varchar", "char")) or base in {
        "string",
        "text",
        "tinyint",
        "smallint",
        "int",
        "integer",
        "bigint",
        "date",
        "boolean",
    }


def _text(v: Any) -> str:
    """A value as Trino's CAST(... AS VARCHAR) writes it."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _joined(f: Figure, counted: list[Counted]) -> Any:
    """Definition table agg.list: every counted row's value (equal ones each time, a row of
    none left out) as text, in the order of `by` (from the largest when descending, NULL
    last), ties and an unsaid order by the value; joined by the separator, NULL when no row
    has a value."""
    assert f.column is not None
    rows = [c.row for c in counted if c.row.get(f.column) is not None]
    if not rows:
        return None
    rows.sort(key=lambda r: r[f.column])
    if f.by is not None:
        known = [r for r in rows if r.get(f.by) is not None]
        known.sort(key=lambda r: _order_value(r[f.by]), reverse=f.descending)
        rows = known + [r for r in rows if r.get(f.by) is None]
    return f.separator.join(_text(r[f.column]) for r in rows)


def number(v: Any, zero: bool = True) -> float | None:
    """A cell as a number; an empty one (D6) read as 0 or as NULL."""
    if isinstance(v, Loose):
        v = v.options[0] if zero else v.options[1]
    if v is None:
        return None
    return float(v)


# ======================================================================================
# Breakdowns
# ======================================================================================


@dataclass
class DimRead:
    dim: Dimension
    kind: str  # plain | bucket | axis | own_time | rows_in
    grain: str | None = None


def _own_bucketed(data: Data, dims: list[DimRead], t_i: int, figures: list[Figure]) -> bool:
    """A breakdown beside the time bucket on the column it buckets a figure's rows by, its
    raw value: each figure on its own date (D12), so any figure's (oracle 4302, 6817)."""
    dr = dims[t_i]
    if dr.kind == "bucket":
        bucketed = {(dr.dim.table, dr.dim.column, tuple(dr.dim.via))}
    else:
        bucketed = {
            _bucketed_by(data, dr, f)
            for f in figures
            if _with_their_rows(data, dr, f)
            or _of_its_rows(data, dr, f)
            or _own_time_column(data, dr, f)
        }
    return any(
        i != t_i and r.kind == "plain" and (r.dim.table, r.dim.column, tuple(r.dim.via)) in bucketed
        for i, r in enumerate(dims)
    )


def read_dims(data: Data, spec: QuerySpec, figures: list[Figure]) -> list[DimRead]:
    tables = {f.table for f in figures}
    out = []
    for d in spec.dimensions:
        if d.given_in is not None and d.labels is None:
            made = d.time_grain or d.rows_in or d.fill or d.membership
            its = [(c.table, c.column) for c in d.given_in.columns]
            if made or its != [(d.table, d.column)] or not _numeric(data.column(*its[0]).type):
                raise uncovered("plan.unplanned", "a unit of no breakdown by a number")
        if d.labels is not None:
            out.append(DimRead(d, "labels"))
            continue
        if d.via:
            if d.rows_in is not None:
                raise Undefined("dimension.via_unsupported", "rows_in is a separate population")
            for figure in figures:
                codes = _codes_read(spec.dimensions, spec.filters)
                via = said_via(data, data.among, figure.table, d.via, codes=codes)
                data.path(figure.table, d.table, via)
        if d.bins is not None:
            # D21: a number's range among the edges.
            if d.time_grain or d.rows_in is not None:
                raise Undefined("dimension.bins", "a range of a time or of rows elsewhere")
            col = data.column(d.table, d.column)
            if not _numeric(col.type):
                raise Undefined("dimension.bins_type", f"{d.table}.{d.column}")
            if d.fill:
                raise Undefined("fill.no_time", "a range of numbers has no registered ones")
            out.append(DimRead(d, "bins"))
            continue
        if d.rows_in is not None:
            out.append(DimRead(d, "rows_in"))
            continue
        data.column(d.table, d.column)
        if d.time_grain:
            col = data.column(d.table, d.column)
            is_time = col.role == "time" or col.type in ("date", "timestamp")
            if not is_time:
                raise Undefined("time.not_time", f"{d.table}.{d.column}")
            # Along the figures' own time: a date of their table of the time role, each
            # figure on its own (D12), or the date a figure is counted on (§2.1: the period
            # on a bucketed date of another role). Any other date is a plain bucket.
            counted_on = any(f.table == d.table and f.time == d.column for f in figures)
            if (
                not d.via
                and d.table in tables
                and (d.column in time_columns(data.table(d.table)) or counted_on)
            ):
                out.append(DimRead(d, "own_time", d.time_grain))
            else:
                out.append(DimRead(d, "bucket", d.time_grain))
        else:
            col = data.column(d.table, d.column)
            if d.fill and (col.role == "time" or col.type in ("date", "timestamp")):
                raise Undefined("fill.no_time", "the days there are, of a calendar's bucket")
            out.append(DimRead(d, "plain"))
    return out


def _registers(data: Data, table_id: str, column: str, referred: bool) -> list[JoinKnowledge]:
    """D45: the join from a breakdown's table to the one registering what its column names;
    none where the table itself does. `referred`: its rows are those the counted ones name."""
    table = data.table(table_id)
    if table.key_columns == [column]:
        return []
    named = [
        j
        for j in data.parents(table_id)
        if [c for c, _ in j.pairs] == [column]
        and not j.parent_conditions
        and (j.parent_unique is not False or j.parent_repeats)
    ]
    if len({j.parent_table for j in named}) > 1:
        raise Undefined("fill.which_table", f"{table_id}.{column}")
    naming = {c for j in data.parents(table_id) for c, _ in j.pairs}
    if data.column(table_id, column).role == "identifier":
        naming.add(column)
    told = [column] in table.unique_sets or (referred and column in table.key_columns)
    if not named and column in naming and not told:
        raise Undefined("fill.unlisted", f"{table_id}.{column}")
    return named[:1]


# D45: a column a thing's row holds, or reaches by the joins named.
Own = tuple[str, str, tuple[str, ...]]


def registered(
    data: Data,
    dims: list[DimRead],
    filters: Iterable[Written],
    counted: set[str],
    tied: Iterable[str] = (),
    made_of: Iterable[ColumnRef] = (),
) -> set[tuple]:
    """D45: the keys of every one of the things the breakdown is by, whether or not a figure
    counts a row of it. `counted`: the tables whose rows the figures count; `tied`: the
    subjects the question asks to have rows elsewhere, or none (D8); `made_of`: the columns
    something a condition is on was made of (a year, a range, a label)."""
    if any(dr.kind != "plain" for dr in dims):
        raise uncovered("fill.beside")
    pairs = {j.id: dict(j.pairs) for j in data.joins}
    filters = list(filters)
    codes = _codes_read((dr.dim for dr in dims), filters)

    def ways(start: str, table: str, via: Iterable[str]) -> list[tuple[str, ...]]:
        """The chains a reference may be read by from a counted row: the one it names, else
        each of those that are one relationship (D50)."""
        via = said_via(data, counted, start, via, codes=codes)
        read = data.path(start, table, via)
        if via or not read:
            return [] if read is None else [tuple(via)]
        return [tuple(j.id for j in chain) for chain in data.shortest(start, table)]

    # The things each breakdown asked for every one is by, and how each counted table's row
    # may be read to name one of them.
    by: list[tuple[str, dict[str, set]]] = []
    for d in (dr.dim for dr in dims if dr.dim.fill):
        joins = _registers(data, d.table, d.column, d.table not in counted)
        named = tuple(j.id for j in joins)
        reached = {t: {(*way, *named) for way in ways(t, d.table, d.via)} for t in counted}
        by.append((joins[0].parent_table if joins else d.table, reached))
    naming = {t: set.intersection(*(reached[t] for _, reached in by)) for t in counted}
    if len({table for table, _ in by}) > 1 or not any(naming.values()):
        raise uncovered("fill.beside")
    things = by[0][0]

    def of_thing(ref: Dimension | Condition | ColumnRef) -> list[Own]:
        """A written column as a thing's row holds it, by each way it may be read, with the
        joins it is then reached by; none: of something else."""
        found: list[Own] = []
        for t in sorted(counted):
            for name, way in itertools.product(sorted(naming[t]), ways(t, ref.table, ref.via)):
                if way[: len(name)] == name:
                    found.append((ref.table, ref.column, way[len(name) :]))
                elif way == name[:-1] and ref.column in pairs[name[-1]]:
                    found.append((things, pairs[name[-1]][ref.column], ()))
        return found

    shown = [of_thing(dr.dim) for dr in dims]
    if not all(shown):
        raise uncovered("fill.beside")
    if data.table(things).temporal_partition_keys:
        raise uncovered("fill.snapshot")
    if things in tied:
        raise uncovered("fill.tied")
    key_columns = data.table(things).key_columns
    held = {own for by_ways in shown for own in by_ways}
    apart = things not in counted or any(
        not rest and key_columns == [column] for _, column, rest in held
    )

    def about(c: Condition | ColumnRef) -> Own | None:
        own = of_thing(c)
        return own[0] if own and (apart or not held.isdisjoint(own)) else None

    made = list(made_of)
    if any(about(ref) for ref in made) or (made and not apart):
        raise uncovered("fill.condition")  # which of the things it keeps is not known
    of_them = []
    for c in filters:
        leaves = list(_leaves(c))
        if any(not isinstance(x, Condition) for x in leaves):
            raise uncovered("fill.condition")
        read = [about(x) for x in leaves]
        if None in read and (any(read) or not apart):
            raise uncovered("fill.condition")
        if any(read):
            of_them.append(_on_things(c, about))
    unlisted = [
        Condition(table=things, column=d.unlisted.column, op="in", value=d.unlisted.values)
        for d in (dr.dim for dr in dims if dr.dim.fill)
        if d.unlisted is not None
    ]
    keys = set()
    for row in data.rows[things]:
        key = tuple(data.value(things, row, *by_ways[0]) for by_ways in shown)
        if all(v is None for v in key) or not kept_by_rules(data, things, row):
            continue
        if any(condition_holds(data, things, row, c) for c in unlisted):
            continue
        if all(condition_holds(data, things, row, c) for c in of_them):
            keys.add(key)
    return keys


def _inner_things(data: Data, over: contract.InnerQuery, spec: QuerySpec) -> set[tuple] | None:
    """D45 over an inner query (D20): the outer breakdown is the inner one it takes, and the
    conditions on it, with the inner query's own, the question's. None: none asked."""
    if not any(d.fill and not d.time_grain for d in spec.dimensions):
        return None
    if over.top is not None or over.windows or over.rows_in or over.compare:
        raise uncovered("fill.inner")

    def inner(column: str) -> Dimension | None:
        found = re.fullmatch(r"d(\d+)", column)
        return over.dimensions[int(found[1])] if found else None

    dims = []
    for d in spec.dimensions:
        own = inner(d.column)
        if own is None or own.time_grain or own.bins or own.labels or own.rows_in or d.time_grain:
            raise uncovered("fill.beside")
        asked = {"fill": d.fill, "unlisted": d.unlisted}
        dims.append(DimRead(own.model_copy(update=asked), "plain"))
    filters: list[Written] = list(over.filters)
    made: list[ColumnRef] = []
    for c in spec.filters:
        if not isinstance(c, Condition):
            raise uncovered("fill.condition")
        own = inner(c.column)
        if own is None:
            continue
        if own.rows_in is not None:
            raise uncovered("fill.condition")
        if own.labels is not None:
            read = [r for b in own.labels.branches for r in _condition_columns(b.when)]
            made += [ColumnRef(table=t, column=name, via=via) for t, name, via in read]
        elif own.time_grain or own.bins:
            made.append(ColumnRef(table=own.table, column=own.column, via=own.via))
        else:
            of_own = {"table": own.table, "column": own.column, "via": own.via}
            filters.append(c.model_copy(update=of_own))
    counted = {
        (_metric(data.snapshot, m.metric).table if m.metric else m.table) or ""
        for m in over.measures
        if m.derive is None and m.labels is None
    }
    return registered(data, dims, filters, counted, made_of=made)


def _on_things(c: Written, about: Callable[[Condition], Own | None]) -> Written:
    """A condition about the things as one on their own rows."""
    if isinstance(c, Condition):
        table, column, rest = about(c) or (c.table, c.column, ())
        return c.model_copy(update={"table": table, "column": column, "via": list(rest)})
    field_ = next(n for n in ("all_of", "any_of", "none_of") if getattr(c, n))
    items = [_on_things(x, about) for x in getattr(c, field_)]
    return c.model_copy(update={field_: items})


def dim_value(ctx: Context, f: Figure, dr: DimRead, c: Counted, presence: dict) -> Any:
    data, d = ctx.data, dr.dim
    if dr.kind == "labels":
        # D38: the label of the first branch whose condition holds on the row, else
        # otherwise (else none: a group of none).
        assert d.labels is not None
        return _row_label(ctx, f.table, c.row, d.labels)
    if dr.kind == "rows_in":
        p = presence[id(dr)].of(c.row)
        return None if p is None else ("있음" if p else "없음")
    if dr.kind == "own_time":
        # D12 (B1): each figure on its own date, or that of the row each of its rows belongs to.
        table, column, via = _bucketed_by(data, dr, f)
        v = day(data.value(f.table, c.row, table, column, via))
        return None if v is None else bucket(v, dr.grain)
    raw = data.value(f.table, c.row, d.table, d.column, d.via)
    if d.given_in is not None:  # D75
        number = _dimension_given(data, d)
        raw = row_number(data, f.table, c.row, number, _expression_type(data, f.table, number)[0])
    found = row_identity(data.table(d.table), d.column) if d.table == f.table else None
    if dr.kind not in ("bins", "bucket") and found is not None:
        # D22: by who the rows are, shown as the identifier's value and which one it is.
        marked = c.row.get(d.column) == found.marker
        return Who(
            c.row.get(found.instead) if marked else raw, found.instead if marked else d.column
        )
    if dr.kind == "bins":
        return bin_label(raw, d.bins or [])
    if dr.kind == "bucket":
        v = day(raw)
        return None if v is None else bucket(v, dr.grain)
    return raw


def _dimension_given(data: Data, d: Dimension) -> contract.Expression:
    """D75: the values a breakdown is by, as they are given."""
    assert d.given_in is not None
    column = contract.Expression(column=ColumnRef(table=d.table, column=d.column, via=d.via))
    return _as_given(data, column, [d.given_in])


def bin_label(value: Any, edges: list[float]) -> str | None:
    """D21: the range a number falls in: '< e1', 'e1~e2', …, '≥ en'."""
    if value is None:
        return None
    v = float(value)
    shown = sorted(set(edges))
    names = [f"{e:g}" for e in shown]
    if v < shown[0]:
        return f"< {names[0]}"
    for i in range(len(shown) - 1):
        if v < shown[i + 1]:
            return f"{names[i]}~{names[i + 1]}"
    return f"≥ {names[-1]}"


def bin_rank(label: Any) -> tuple:
    """The order of D21's ranges (NULL last)."""
    if label is None:
        return (1, 0.0)
    text = str(label)
    if text.startswith("< "):
        return (0, float("-inf"))
    if text.startswith("≥ "):
        return (0, float(text[2:]))
    return (0, float(text.split("~")[0]))


def time_dim(dims: list[DimRead]) -> int | None:
    """The time axis: the first bucket of a figure table's time column (ranges, lookback
    and spine walk it). A parent's date bucketed (a signup month) is not an axis."""
    for i, dr in enumerate(dims):
        if dr.kind == "own_time":
            return i
    return None


def order_dim(dims: list[DimRead]) -> int | None:
    """D11: the first time bucket of any kind orders the rows shown."""
    for i, dr in enumerate(dims):
        if dr.kind in ("own_time", "bucket"):
            return i
    return None


# ======================================================================================
# The answer
# ======================================================================================


def _calculated(measures: list[dict[str, Any]], held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """(decided) `measures` as JSON, each reference to a calculation over many rows written as
    its measures: the definition's number where the reference stands, shown as it says, and
    the figures it is made of after every measure, one that is there already once. The rows
    the reference says beside the id (conditions, rows elsewhere, a window, another period)
    are every one of those figures', beside the definition's own: a rate of tyre repairs
    divides tyre repairs by tyre repairs (what of them is the definition's own, said again,
    left out before: said_rows). Anything else beside the id asks a number the definition does
    not say: Undefined."""

    def counts(m: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in m.items() if k not in ("label", "decimals", "stated") and v}

    def moved(node: Any, places: Sequence[int], at: str = "") -> Any:
        """What a figure is made of, each measure it reads by the place it now stands at."""
        if isinstance(node, dict):
            return {k: moved(v, places, k) for k, v in node.items()}
        return places[node] if at in ("of", "other", "measure") else node

    out = [dict(m) for m in measures]
    for at, m in enumerate(measures):
        if "definition" not in m:
            continue
        d = held.get(m["definition"])
        if d is None or d.kind != "measures":
            raise Undefined("held.unknown", str(m["definition"]))
        figures = [f.model_dump(mode="json", exclude_defaults=True) for f in d.measures]
        rows = {k: m[k] for k in _OF_THE_ROWS if k in m}
        shown = {k: m[k] for k in ("label", "decimals", "when_missing") if k in m}
        if other := m.keys() - rows.keys() - shown.keys() - {"definition", "stated"}:
            raise Undefined("held.altered", ", ".join(sorted(other)))
        places: list[int] = []
        for f in figures:
            if made := f.get("derive"):
                f["derive"] = moved(made, places)
            else:
                for name, value in rows.items():
                    if isinstance(value, list):
                        f[name] = [
                            *f.get(name, []),
                            *(x for x in value if x not in f.get(name, [])),
                        ]
                    elif f.get(name) not in (None, value):
                        raise Undefined("held.altered", f"{name} beside its own")
                    else:
                        f[name] = value
            if f is figures[-1]:
                out[at] = {k: v for k, v in f.items() if k not in ("label", "decimals")} | shown
                continue
            alike = [
                j for j, x in enumerate(out) if "definition" not in x and counts(x) == counts(f)
            ]
            if not alike:
                out.append(f)
            places.append(alike[0] if alike else len(out) - 1)
    return out


# What a reference to a calculation may say of the rows it is counted on.
_OF_THE_ROWS = ("filters", "rows_in", "window", "period_shift", "opening")


def _names_days(value: Any) -> bool:
    """D51: whether what is asked (as JSON) names a day, or days, or tells them apart."""
    if isinstance(value, dict):
        said = {"period", "period_relative", "time_grain", "date"} & value.keys()
        said |= {"period_shift", "opening"} & value.keys()
        apart = {"window", "windows", "during"} & value.keys()
        return bool(said or apart) or any(map(_names_days, value.values()))
    if isinstance(value, list):
        return any(map(_names_days, value))
    return isinstance(value, str) and re.match(r"\d{4}-?\d{2}-?\d{2}\b", value) is not None


def _names_days_otherwise(asked: dict[str, Any]) -> bool:
    """D51: whether a question (as JSON) of no period names days by more than a bucket of them."""
    if any(q.get("period") or q.get("period_relative") for q in (asked, asked.get("over") or {})):
        return False

    def unbucketed(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: unbucketed(v) for k, v in value.items() if k != "time_grain"}
        return [unbucketed(v) for v in value] if isinstance(value, list) else value

    return _names_days(unbucketed(asked))


def _asked_of_things(part: Any) -> Iterator[dict[str, Any]]:
    """D65: what each condition in a part of a definition (as JSON) asks of a row's thing."""
    if isinstance(part, dict):
        if "thing_rows" in part:
            yield part["thing_rows"]
        for x in part.values():
            yield from _asked_of_things(x)
    elif isinstance(part, list):
        for x in part:
            yield from _asked_of_things(x)


def _left_open(r: dict[str, Any]) -> bool:
    """D51, D65: whether such rows (as JSON) are of no days said, nor told anew of each."""
    return r.get("within", "question") == "question" and not r.keys() & {"period", "date"}


def _whose_days(
    d: Any, rows: Sequence[dict[str, Any]], said: dict[str, Any], days: bool, otherwise: bool
) -> None:
    """D51, D65: the rows each thing is told by in a definition (`rows`, as JSON), of the days
    said beside its id (`said`) where it leaves them to a question that names some (`days`;
    `otherwise`: by no period)."""
    left = [r for r in rows if _left_open(r)]
    if "within" in said and not left:
        raise Undefined("held.altered", "within")
    if days and left and "within" not in said:
        raise Undefined("held.rows_undated", d.term)
    if not days and any("date" in r and "of" not in r for r in rows):
        raise Undefined("held.rows_undated", d.term)
    if left and otherwise and said.get("within") == "question":
        raise uncovered("days.said_elsewhere", d.term)
    for r in left:
        r["within"] = said.get("within", "ever")


def _of_its_days(asked: dict[str, Any]) -> bool:
    """D51: whether a question (as JSON) asks of a thing by its rows of the question's days."""
    levels = (asked, asked.get("over") or {})
    rows = [r for q in levels for x in (q, *q.get("measures", [])) for r in x.get("rows_in", [])]
    return any(r.get("within") == "question" for r in (*rows, *_asked_of_things(asked)))


def _each_level(
    a: dict[str, Any], b: dict[str, Any]
) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Two questions (as JSON) each with the other, and what each is over with the other's."""
    yield a, b
    yield a.get("over") or {}, b.get("over") or {}


def _kept_by_rows(
    level: dict[str, Any], held: Mapping[str, Any], days: bool, otherwise: bool
) -> None:
    """D51: each condition of the question or of a figure (`level`, as JSON) that a definition
    decides by the rows of each thing, written as rows elsewhere of whichever says it."""

    def of_rows(x: dict[str, Any]) -> Any:
        found = held.get(x.get("definition", ""))
        return found if found is not None and found.rows_in else None

    def anywhere(x: Any) -> bool:
        if isinstance(x, dict):
            return of_rows(x) is not None or any(map(anywhere, x.values()))
        return isinstance(x, list) and any(map(anywhere, x))

    def apart(x: dict[str, Any]) -> list[dict[str, Any]]:
        """What has to hold, each, for `x` to."""
        return [z for y in x["all_of"] for z in apart(y)] if x.keys() == {"all_of"} else [x]

    for holder in (level, *level.get("measures", [])):
        if not any(map(anywhere, holder.get("filters", []))):
            continue
        kept, rows = [], list(holder.get("rows_in", []))
        for x in (y for c in holder["filters"] for y in apart(c)):
            others = x.keys() == {"none_of"} and len(x["none_of"]) == 1
            said = x["none_of"][0] if others else x
            if (d := of_rows(said)) is None:
                if anywhere(x):
                    raise uncovered("held.things_place", str(d))
                kept.append(x)
                continue
            if others and (d.condition is not None or len(d.rows_in) > 1):
                raise uncovered("held.things_place", "not both of two")
            theirs = [r.model_dump(mode="json", exclude_defaults=True) for r in d.rows_in]
            if d.condition is not None:
                its = d.condition.model_dump(mode="json", exclude_defaults=True)
                kept.append(its | {"held": d.id})  # the definition's own (D4b)
                _whose_days(d, [*theirs, *_asked_of_things(its)], said, days, otherwise)
            else:
                _whose_days(d, theirs, said, days, otherwise)
            rows += [
                row | {"present": r.present != others}
                for r, row in zip(d.rows_in, theirs, strict=True)
            ]
        holder |= {"filters": kept, "rows_in": rows}


def _made_of_each(asked: dict[str, Any], held: Mapping[str, Any]) -> None:
    """D51: the question (as JSON) asking a number made of each thing's own, over the query of
    each: its groups told apart there, beside the thing, and named by their place outside."""

    def of_each(m: dict[str, Any]) -> bool:
        found = held.get(m.get("definition", ""))
        return found is not None and found.over is not None

    if any(map(of_each, asked.get("over", {}).get("measures", []))):
        raise uncovered("held.things_place", "inside a query of each")
    counted = [m for m in asked.get("measures", []) if "derive" not in m]
    if not any(map(of_each, counted)):
        return
    if (
        len(counted) > 1
        or "over" in asked
        or counted[0].keys() & {"when_missing", "period_shift", "opening"}
    ):
        raise uncovered("held.things_place", "beside another number")
    d = held[counted[0]["definition"]]
    _refuse_alike(d.over.measures)
    query = d.over.model_dump(mode="json", exclude_defaults=True)
    said = {k: counted[0].pop(k) for k in _OF_THE_ROWS if k in counted[0]}
    said["windows"] = [said.pop("window")] if "window" in said else []
    for name in ("filters", "rows_in", "windows"):
        query[name] = [*query.get(name, []), *asked.pop(name, []), *said.get(name, [])]
    if any(x.keys() & {"any_of", "none_of", "compared", "columns"} for x in query["filters"]):
        raise uncovered("held.things_place", "a tree of a query of each")
    first, groups = len(query["dimensions"]), asked.pop("dimensions", [])
    query["dimensions"] += groups
    asked["dimensions"] = [
        {"table": "over", "column": f"d{first + i}", "label": x["label"]}
        | {k: x[k] for k in ("time_grain", "fill") if k in x}
        for i, x in enumerate(groups)
    ]
    asked["over"] = query


def substituted(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, Any],
    beside: Mapping[str, Any] | None = None,
    told: Collection[str] = (),
) -> QuerySpec:
    """`spec` with each held definition it refers to (`{"definition": id}`) written in its
    place: a figure's expression where a number stands, a condition where a condition
    stands, one referring to another read through, a calculation over many rows where a
    measure stands (_calculated), on the rows said beside it (said_rows), the labels of the
    classes it names where a breakdown does; one of the many rows of each thing as those rows
    elsewhere, or the query of each, that it is (D51). `held`: id -> a held definition (its
    `kind`, `figure`, `condition`, `rows_in`, `measures`, `over`, `labels`). `beside`: each
    with the conditions of its figures beside them, what is said of its rows read by these where
    `held` writes them in a number. `told`: those the writer was told both readings of. An id
    held nowhere, a cycle, or a kind written where the other stands: Undefined (the spec asks
    what no definition says)."""
    from oracle.said_rows import said_read

    def plain(model: BaseModel) -> dict[str, Any]:
        return model.model_dump(mode="json", exclude_defaults=True)

    def called_so(found: Any) -> dict[str, Any] | None:
        """The rows of one class (its id is its definition's, a "/" and its own): 1 on those
        the labels, read in their order, call by its name and 0 on every other, being 1."""
        of = held.get(found.id.rpartition("/")[0])
        if of is None or of.labels is None:
            return None
        name = found.term.removeprefix(f"{of.term}: ").casefold()
        if any(True for _ in _thing_rows(of.labels)):
            # D65: no number is chosen by what is asked of a thing, and of one not known is not 0.
            whens = [plain(b.when) for b in of.labels.branches]
            names = [b.label for b in of.labels.branches]
            ways = [
                {"all_of": [whens[i], *([{"none_of": whens[:i]}] if i else [])]}
                for i, label in enumerate(names)
                if label is not None and label.casefold() == name
            ]
            if of.labels.otherwise is not None and of.labels.otherwise.casefold() == name:
                ways.append({"none_of": whens})
            return ways[0] if len(ways) == 1 else {"any_of": ways}

        def said(label: str | None) -> dict[str, Any]:
            return {"number": float(label is not None and label.casefold() == name)}

        branches = [{"when": plain(b.when), "then": said(b.label)} for b in of.labels.branches]
        case = {"branches": branches, "otherwise": said(of.labels.otherwise)}
        return {"compared": {"expression": {"case": case}, "op": "=", "value": 1}}

    def written(value: Any, seen: frozenset[str]) -> Any:
        if isinstance(value, dict):
            found = held.get(value.get("definition", ""))
            if "definition" in value and (found is None or found.id in seen):
                raise Undefined("held.unknown", str(value["definition"]))
            if found is not None and found.kind == "classes" and "label" in value:
                kept = {k: v for k, v in value.items() if k not in ("definition", "within")}
                labels = plain(found.labels)
                _whose_days(found, list(_asked_of_things(labels)), value, days, otherwise)
                return kept | {"labels": labels}
            if value.keys() - {"within"} == {"definition"}:
                inner = found.figure if found.kind == "figure" else found.condition
                part = called_so(found) or plain(inner)
                asked = list(_asked_of_things(part))
                if seen and any(map(_left_open, asked)):
                    raise uncovered("held.things_place", "what another definition is told by")
                _whose_days(found, asked, value, days, otherwise)
                whole = written(part, seen | {found.id})
                if found.kind == "figure" or "held" in whole:
                    return whole
                # The definition's own condition of the rows, and none the question says (D4b, D57).
                return ({"all_of": [whole]} if "column" in whole else whole) | {"held": found.id}
            return {k: written(v, seen) for k, v in value.items()}
        if isinstance(value, list):
            return [written(v, seen) for v in value]
        return value

    asked = plain(spec)
    # Days its conditions say as a period does (D4b) are a period's to a definition too.
    of_days = plain(_with_days_said(snapshot, spec)) if _names_days_otherwise(asked) else asked
    days, otherwise = _names_days(asked), _names_days_otherwise(of_days)
    if any(d.rows_in for d in held.values()):
        for level in (asked, *([asked["over"]] if "over" in asked else [])):
            _kept_by_rows(level, held, days, otherwise)
        spec = QuerySpec.model_validate(asked)
    layer = said_read(snapshot, spec.over or spec, dict(beside or held), told)
    spec = spec.model_copy(update={"over": layer}) if spec.over else layer
    _refuse_twice_asked(spec)
    dumped = plain(spec)
    _made_of_each(dumped, held)
    for level in (dumped, dumped.get("over") or {}):
        if any("definition" in m for m in level.get("measures", [])):
            level["measures"] = _calculated(level["measures"], held)
    try:
        spec = QuerySpec.model_validate(written(dumped, frozenset()))
    except ValueError as error:
        raise Undefined("held.unknown", str(error)[:200]) from error
    if of_days is not asked and not otherwise and _of_its_days(plain(spec)):
        # D4b: a definition beside may leave conditions the days another is told by.
        found = plain(_with_days_said(snapshot, spec))
        if any(q.get("period") != p.get("period") for q, p in _each_level(found, of_days)):
            raise uncovered("days.said_elsewhere", "beside another definition")
    return spec


def interpret(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    readings: frozenset[str] = NO_READINGS,
    shown: bool = True,
    held: Mapping[str, Any] | None = None,
    beside: Mapping[str, Any] | None = None,
    told: Collection[str] = (),
    counted_only: bool = False,
) -> Answer:
    """The spec's answer by definition, or Undefined. `readings`: diagnosis only (above).
    A gap over rows of one subject at one moment is read in both orders: either answer.
    `shown`: as the answer shows it (D22's keys in two columns), not as rows read on.
    `held`: the definitions its references name, substituted first (`substituted`, by
    `beside` and `told`). `counted_only`: its rows are the subjects its figures count (D20)."""
    if held:
        spec = substituted(snapshot, spec, held, beside, told)
    else:
        _refuse_twice_asked(spec)
    return _answer_placed(snapshot, spec, rows, readings, shown, counted_only)


def _answer_placed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    readings: frozenset[str],
    shown: bool,
    counted_only: bool,
) -> Answer:
    """`interpret` of a question every definition of which is placed."""
    snapshot, rows = _with_json_fields(snapshot, rows)
    snapshot, rows = _with_date_parts(snapshot, spec, rows)
    snapshot, rows = _with_chosen_dates(snapshot, spec, rows)
    if any(
        dimension.membership is not None
        for dimension in [*spec.dimensions, *(spec.over.dimensions if spec.over else [])]
    ):
        from oracle.membership_interpreter import interpret as membership_answer

        found = membership_answer(snapshot, spec, rows, readings, shown)
        return _decimals_shown(snapshot, spec, found)
    snapshot, rows = _combined(snapshot, spec, rows)
    if not any(r.startswith(STATE_OF) for r in readings):
        spec = _state_by_sense(snapshot, spec)
    if any(x.as_of for x in _one_rows(spec)) and not any(r.startswith(STATE_OF) for r in readings):
        _read_sense(snapshot, spec)  # D29: of the period as written, before the state takes it
        spec = _with_days_said(snapshot, spec)
        spec = spec.model_copy(update={"time_sense": "unstated"})
        spec, last, by_grade = _state_asked(snapshot, spec)
        readings |= {f"{STATE_OF}{last}"} | ({GRADES_THINGS} if by_grade else set())
    if any(True for _ in _one_rows(spec)) and not any(
        r.startswith(ONE_ROW_TAKEN) for r in readings
    ):
        # D60: rows alike in every order, each as right, one for the whole answer.
        ways = _ways_taken(snapshot, spec, rows, readings)
        found = [
            _answer_placed(snapshot, spec, rows, readings | {way}, shown, counted_only)
            for way in ways or [f"{ONE_ROW_TAKEN}{{}}"]
        ]
        first, *others = [x for a in found for x in (a, *a.either)]
        # (the rows a cut inside tied values may show too: those it chose among)
        said = (first.rows, first.candidates)
        return replace(first, either=[x for x in others if (x.rows, x.candidates) != said])
    answer = _interpret(snapshot, spec, rows, readings, counted_only)
    answer = _decimals_shown(snapshot, spec, answer)
    gaps = any(m.gap for m in [*spec.measures, *(spec.over.measures if spec.over else [])])
    if gaps and "gap_ties_reversed" not in readings:
        reversed_ = readings | {"gap_ties_reversed"}
        other = _interpret(snapshot, spec, rows, reversed_, counted_only)
        other = _decimals_shown(snapshot, spec, other)
        if other.rows != answer.rows:
            answer = replace(answer, either=[_shown(other) if shown else other])
    return _shown(answer) if shown else answer


def _combined(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, rows: dict[str, list[tuple]]
) -> tuple[KnowledgeSnapshot, dict[str, list[tuple]]]:
    """Definition table family.combined: a table the spec reads combined is the rows of every member
    of the family a person confirmed it is one population in parts, as its own columns
    hold them (each member's row read by the column's name), whatever reads the table. Its
    days are the members' together: the first any holds to the newest any holds. Members
    whose columns are not the same, or a table of no confirmed family: undefined."""
    if not spec.combined:
        return snapshot, rows
    tables = {t.id: t for t in snapshot.tables}
    rows = dict(rows)
    widened = []
    for table_id in dict.fromkeys(spec.combined):
        family = next(
            (p.members for p in snapshot.partitioned_families if table_id in p.members), None
        )
        if family is None or any(m not in tables for m in family):
            raise Undefined("family.not_partitioned", table_id)
        own = tables[table_id]
        names = [c.name for c in own.columns]
        for m in family:
            if sorted((c.name, c.type) for c in tables[m].columns) != sorted(
                (c.name, c.type) for c in own.columns
            ):
                raise Undefined("family.columns_differ", m)
        together: list[tuple] = []
        for m in family:
            at = [[c.name for c in tables[m].columns].index(n) for n in names]
            together += [tuple(r[i] for i in at) for r in rows.get(m, [])]
        rows[table_id] = together
        members = [tables[m] for m in family]

        def newest(values: list[str | None]) -> str | None:
            return max(values) if all(values) else None  # type: ignore[type-var]

        def first(values: list[str | None]) -> str | None:
            return min(values) if all(values) else None  # type: ignore[type-var]

        latest = {
            k: v
            for k in own.latest_partition
            if (v := newest([t.latest_partition.get(k) for t in members]))
        }
        earliest = {
            k: v
            for k in own.earliest_partition
            if (v := first([t.earliest_partition.get(k) for t in members]))
        }
        widened.append(
            own.model_copy(
                update={
                    "latest_partition": latest,
                    "earliest_partition": earliest,
                    "newest_date": newest([t.newest_date for t in members]),
                    "earliest_date": first([t.earliest_date for t in members]),
                }
            )
        )
    by_id = {t.id: t for t in widened}
    return snapshot.model_copy(
        update={"tables": [by_id.get(t.id, t) for t in snapshot.tables]}
    ), rows


def _key_day(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """D4a (decided): a dated partition key's day written as a condition on the
    key (= one day, between two) in a question of no period is the figures' day: those
    partitions are read, never ANDed with the newest one D4 reads otherwise. A figure's
    own such condition is the day only when every figure has it; a list of days, or one
    for some figures: no day the definitions can read, of what happened but those D71 reads
    it on. With a period, an event table's condition narrows the rows as any does; a
    snapshot's meets the one day D5 reads."""

    def happened(c: Condition) -> bool:
        t = next(t for t in snapshot.tables if t.id == c.table)
        values = c.value if isinstance(c.value, list) else [c.value]
        return t.role == "event" and all(day(v) for v in values)

    def keyed(c) -> bool:
        if not isinstance(c, Condition):
            return False  # D36: an alternative or a complement names no day
        t = next((x for x in snapshot.tables if x.id == c.table), None)
        return (
            t is not None
            and bool(t.temporal_partition_keys)
            and c.column == t.temporal_partition_keys[0]
            and c.op in ("=", "in", "between")
        )

    asked = [c for c in spec.filters if keyed(c)]
    own = [[c for c in m.filters if keyed(c)] for m in spec.measures]
    if not asked and not any(own):
        return spec
    if spec.period is not None:
        first = (asked or [c for o in own for c in o])[0]
        if next(t for t in snapshot.tables if t.id == first.table).role == "snapshot":
            raise Undefined("period.key_condition", "a snapshot's day beside a period")
        return spec
    ours = bool(asked) and not any(map(_of_a_definition, asked))
    met = _with_period_of_days(snapshot, spec) if ours else spec
    if met is not spec:
        return met  # D4b: the days all the conditions on the key keep, however many say them
    left = all(happened(c) for c in [*asked, *(c for o in own for c in o)])
    if any(own):
        if not all(own) or len({repr(sorted(c.model_dump_json() for c in o)) for o in own}) > 1:
            if left:
                return spec
            raise Undefined("period.key_condition", "a key's day for some figures")
        asked = asked + own[0]
    if len(asked) != 1:
        if left:
            return spec
        raise Undefined("period.key_condition", "several key days")
    c = asked[0]
    values = c.value if isinstance(c.value, list) else [c.value]
    days = [day(v) for v in values]
    one = c.op in ("=", "in") and len(days) == 1
    span = c.op == "between" and len(days) == 2 and None not in days and days[0] <= days[1]
    if None in days or not (one or span):
        if left:
            return spec
        raise Undefined("period.key_condition", f"{c.op} of {len(days)} values")
    start, end = days[0], days[-1]
    return spec.model_copy(
        update={
            "filters": [f for f in spec.filters if f != c],
            "measures": [
                m.model_copy(update={"filters": [f for f in m.filters if f != c]})
                for m in spec.measures
            ],
            "period": Period(
                start=start, end=end, column=ColumnRef(table=c.table, column=c.column, via=c.via)
            ),
        }
    )


def _interpret(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    rows: dict[str, list[tuple]],
    readings: frozenset[str],
    counted_only: bool = False,
) -> Answer:
    _refuse_unread(spec)
    spec = _with_trees(spec)
    _refuse_empty_lists(spec)
    _refuse_derived_fields(spec)
    _refuse_windows_of_no_rows(spec)
    _read_sense(snapshot, spec)
    if not any(r.startswith(STATE_OF) for r in readings):  # (the one period it has is the state's)
        spec = _with_days_said(snapshot, spec)
    spec = _with_days_asked(snapshot, spec)
    _refuse_contradictions(snapshot, spec)
    data = Data(snapshot, rows, readings)
    data.among = frozenset(counted_tables(data, spec))
    for table_id in sorted(data.among) if len(data.among) > 1 else ():
        _refuse_contradictions(snapshot, _asked_of(data, spec, table_id))  # D57
    _refuse_no_part(data, spec_conditions(spec))
    _refuse_windows_of_one_date(data, spec)
    _refuse_other_days(data, spec)
    if spec.over is not None:
        _refuse_other_days(data, spec.over)
    period = None
    if spec.period is not None:
        if spec.period.start > spec.period.end:
            raise Undefined("period.order", "start after end")
        period = Range(spec.period.start, spec.period.end)
    asked = len(spec.dimensions)
    spec, ties = _rows_picked(data, spec)
    ctx = Context(data, spec, period, ties=ties, counted_only=counted_only)
    if spec.top_share is None and any(m.ranked_by for m in spec.measures):
        raise Undefined("top_share.missing", "a figure ranked with no percents")
    if spec.top_share is not None and spec.over is None:
        raise Undefined("top_share.no_inner", "percents of no inner rows")
    _refuse_overall(spec)
    if spec.over is not None:
        return over_answer(ctx)
    if any(m.period_shift or m.opening for m in spec.measures):
        return _unshown(shifted_answer(ctx), asked)
    if spec.funnel is not None:
        return funnel_answer(ctx)
    if not spec.measures:
        raise Undefined("measures.none")
    return _unshown(aggregated_answer(ctx), asked)


def _unshown(answer: Answer, asked: int) -> Answer:
    """D41: the dimensions a row pick added (after the `asked` ones) order and cut the
    rows, never shown: the answer's columns are the question's."""
    added = answer.keys - asked
    if added <= 0:
        return answer

    def own(row: Row) -> Row:
        return Row((*row.values[:asked], *row.values[answer.keys :]), row.required)

    return replace(
        answer,
        labels=[*answer.labels[:asked], *answer.labels[answer.keys :]],
        keys=asked,
        rows=[own(r) for r in answer.rows],
        candidates=[own(r) for r in answer.candidates],
        asked=tuple(
            replace(x, column=x.column - added) if x.figure or x.of_groups else x
            for x in answer.asked
        ),
    )


def _decimals_shown(snapshot: KnowledgeSnapshot, spec: QuerySpec, answer: Answer) -> Answer:
    """D44 (measure.decimals): each figure asked in so many decimal places shown
    rounded to them, a share's at its percentage's (two places more of the fraction); the
    rows as their values before ordered and cut them, and the rows a tied cut chose among
    alike."""
    asked = {i: m.decimals for i, m in enumerate(spec.measures) if m.decimals is not None}
    if not asked:
        return answer
    if spec.funnel is not None or answer.keys + len(spec.measures) != len(answer.labels):
        raise uncovered("decimals.columns", "the figures are no columns of their own")
    # A column read by its name, as the answer reads its columns: the first figure of it.
    named = {m.label: m for m in reversed(spec.measures)}
    places = {
        answer.keys + i: d + 2
        if shown_as_percent(snapshot, named[spec.measures[i].label], spec)
        else d
        for i, d in asked.items()
    }

    def rounded(row: Row) -> Row:
        values = tuple(
            held_rounded(v, places[i]) if i in places else v for i, v in enumerate(row.values)
        )
        return replace(row, values=values)

    return replace(
        answer,
        rows=[rounded(r) for r in answer.rows],
        candidates=[rounded(r) for r in answer.candidates],
    )


def held_rounded(v: Any, places: int) -> Any:
    """D44 (measure.decimals): a value rounded to `places` decimals, half away from zero, as
    the decimal it stands for. A DOUBLE as the decimal its 15 significant digits write (the
    digits a double holds exactly: '%.14e', then a DECIMAL of `places` decimals), so 0.285,
    held as 0.28499999999999998, rounds to 0.29, 17.474999999999998 (17.475 computed) to
    17.48, 0.125 to 0.13, never to the even 0.12 Python's round gives. One of more digits
    than a double holds at those places (|x| of 10^(15 - places) or more) as the engine
    rounds the double itself, DuckDB 1.5's round mirrored: std::round(x * 10^d) / 10^d, the
    product a double too (its RoundOperatorPrecision; the input as it was where that is no
    number); Trino rounds alike (Math.round of |x| * 10^d: tests/conformance/trino.json
    round.double_binary). A DECIMAL exactly, half away from zero; a whole number as it is;
    an empty cell's readings each (D6)."""
    if isinstance(v, Loose):
        options = tuple(held_rounded(x, places) for x in v.options)
        return v if options == v.options else Loose(options)
    if isinstance(v, Decimal):
        with localcontext() as context:
            context.prec = max(context.prec, abs(v.adjusted()) + places + 3)
            return v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if isinstance(v, Fraction):
        v = float(v)  # the double the engine holds
    if not isinstance(v, float) or not math.isfinite(v):
        return v
    if abs(v) < 10.0 ** (15 - places):
        written = Decimal(f"{v:.14e}")  # its 15 significant digits
        return float(written.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    scaled = v * 10.0**places
    whole = math.trunc(scaled)
    if abs(scaled - whole) >= 0.5:  # std::round: a half away from zero
        whole += 1 if scaled > 0 else -1
    rounded = whole / 10.0**places
    return rounded if math.isfinite(rounded) else v


# Statistics whose value is one of the values or lies among them: of shares, a share.
_AMONG = frozenset({"avg", "min", "max", "median", "p90", "p95", "p99", "first", "last"})
# One subject counted: what (a concept bound to the column alone, else the column), on
# which table, under which conditions.
_Subjects = tuple[str, str, frozenset[str]]


def shown_as_percent(
    snapshot: KnowledgeSnapshot,
    m: Measure,
    spec: QuerySpec | contract.InnerQuery,
    *,
    allow_gap: bool = True,
) -> bool:
    """D44 (measure.decimals), as the answer shows a figure (readings.py's
    definition, read here again): a share of a whole, shown as a percentage, is a figure
    deriving one (a share, a rate of change), a place read as a fraction of the rows (a
    percent rank, a cumulative share), a ratio of two counts of one subject whose
    numerator's rows are some of the denominator's, the average of a number written 1 for
    some rows and 0 for the others (the ones counted over them all), or, over an inner
    query, a figure that is one of an inner share's values or lies among them (their
    average, least, most, median, a percentile, a subject's first or last)."""
    op = m.derive.op if m.derive is not None else None
    # Two independently shown fractions are subtracted before their difference
    # is displayed in points. It keeps two more places on the fractional scale.
    if m.derive is not None and op == "difference":
        return allow_gap and all(
            i is not None
            and 0 <= i < len(spec.measures)
            and shown_as_percent(snapshot, spec.measures[i], spec, allow_gap=False)
            for i in (m.derive.of, m.derive.other)
        )
    if op in ("share", "change_rate", "percent_rank", "cume_dist"):
        return True
    inner = spec.over if isinstance(spec, QuerySpec) else None
    taken = re.fullmatch(r"m(\d+)", m.column or "") if m.table == "over" else None
    if inner is not None and taken is not None and m.derive is None:
        at = int(taken[1])
        return (
            m.aggregation in _AMONG
            and at < len(inner.measures)
            and shown_as_percent(snapshot, inner.measures[at], inner, allow_gap=allow_gap)
        )
    if m.derive is None and m.aggregation == "avg" and _numbers_told(m.expression) == {0, 1}:
        return True
    measures = spec.measures
    if m.derive is not None:
        if m.derive.op != "ratio" or m.derive.other is None:
            return False
        of, other = m.derive.of, m.derive.other
        if not (0 <= of < len(measures) and 0 <= other < len(measures)):
            return False
        return _some_of(
            snapshot,
            _subjects(snapshot, measures[of]),
            _subjects(snapshot, measures[other]),
            _held_to(spec),
        )
    metric = next((x for x in snapshot.metrics if x.id == m.metric), None)
    divided = m.divide_by or (metric.divide_by if metric is not None else None)
    if not divided:
        return False
    below = next((x for x in snapshot.metrics if x.id == divided), None)
    return _some_of(
        snapshot,
        _subjects(snapshot, m, dividing=True),
        _metric_subjects(snapshot, below),
        _held_to(spec),
    )


def _numbers_told(e: Any) -> set[float | None]:
    """The numbers a row's is chosen among by a condition or a value, as written (None: one
    computed). A row of none of them has no number, and an average leaves it out."""
    if e is not None and e.case is not None:
        chosen = [*(b.then for b in e.case.branches), e.case.otherwise]
        return {x.number for x in chosen if x is not None}
    if e is not None and e.mapped is not None:
        rest = e.mapped.otherwise
        return {*(n.number for n in e.mapped.numbers), *([] if rest is None else [rest])}
    return set()


def _subject_named(snapshot: KnowledgeSnapshot, table: str, column: str) -> str:
    for concept in snapshot.concepts:
        if any(b.table == table and b.columns == [column] for b in concept.bindings):
            return f"concept:{concept.name}"
    return f"{table}.{column}"


def _condition_text(table: str, f: Any) -> str:
    via = " ".join(getattr(f, "via", None) or [])
    value = getattr(f, "value", None)
    return f"{table}.{getattr(f, 'column', '')} {getattr(f, 'op', '')} {value!r} {via}"


def _metric_subjects(
    snapshot: KnowledgeSnapshot, metric: MetricKnowledge | None, dividing: bool = False
) -> _Subjects | None:
    if metric is None or not metric.target_column or (metric.divide_by and not dividing):
        return None
    if metric.aggregation == "count_distinct":
        counted = _subject_named(snapshot, metric.table, metric.target_column)
    elif metric.aggregation == "sum":
        counted = f"sum of {metric.table}.{metric.target_column}"
    else:
        return None
    return (
        counted,
        metric.table,
        frozenset(_condition_text(metric.table, f) for f in metric.filters),
    )


def _subjects(snapshot: KnowledgeSnapshot, m: Measure, dividing: bool = False) -> _Subjects | None:
    """What a figure is of, when a part of it is a share: the subjects it counts, each once,
    the rows it counts, or one column it adds up."""
    if m.derive is not None or m.labels is not None or (m.divide_by and not dividing):
        return None
    if m.metric:
        metric = next((x for x in snapshot.metrics if x.id == m.metric), None)
        base = _metric_subjects(snapshot, metric, dividing)
    elif m.aggregation == "count_distinct" and m.table and m.column:
        base = (_subject_named(snapshot, m.table, m.column), m.table, frozenset())
    elif m.aggregation in ("count", "sum") and m.table and (m.column or m.aggregation == "count"):
        of_rows = (
            m.window,
            m.period_shift,
            m.overall,
            m.gap,
            m.between,
            m.expression,
            m.ranked_by,
            m.reading,
        )
        if any(of_rows):
            return None
        base = (f"{m.aggregation} of {m.table}.{m.column or '*'}", m.table, frozenset())
    else:
        base = None
    if base is None:
        return None
    return base[0], base[1], base[2] | _held_to(m)


def _held_to(asked: Measure | QuerySpec | contract.InnerQuery) -> frozenset[str]:
    """The conditions a figure, or a question, holds its rows to, as written."""
    own = {
        _condition_text(f.table, f) if isinstance(f, Condition) else f"tree {f.model_dump_json()}"
        for f in asked.filters
    }
    return frozenset(own | {f"rows_in {r.model_dump_json()}" for r in asked.rows_in})


def _some_of(
    snapshot: KnowledgeSnapshot,
    numerator: _Subjects | None,
    denominator: _Subjects | None,
    both: frozenset[str],
) -> bool:
    """The numerator's subjects are some of the denominator's: the same subjects under
    every condition the denominator has and more; or, of another table, some of the subjects
    the denominator counts (its table the concept's instances), under each of its conditions.
    `both`: the question's own, which hold of either."""
    if numerator is None or denominator is None or numerator[0] != denominator[0]:
        return False
    if denominator[2] - numerator[2] - both:
        return False
    if numerator[1] == denominator[1]:
        return bool(numerator[2] - denominator[2])
    whole = any(
        f"concept:{c.name}" == denominator[0]
        and any(b.table == denominator[1] and b.identity for b in c.bindings)
        for c in snapshot.concepts
    )
    return whole


def _read_sense(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
    """D27 (definition table sense.snapshot_period): the question's sense of time, read for each
    figure of a table's own rows; a sense none of them is, refused. The answer is the
    one of no sense: a sense read changes nothing of how it is counted."""
    asked = spec.time_sense
    if asked == "unstated":
        return
    if spec.over is not None:
        # The figures counted of a question over an inner one are the inner query's (the
        # outer ones have no time): its sense is read on them (D20).
        over = spec.over
        inner = QuerySpec(
            answerable=True,
            measures=over.measures,
            dimensions=over.dimensions,
            filters=over.filters,
            period=over.period or spec.period,
            windows=over.windows,
            rows_in=over.rows_in,
            time_sense=asked,
        )
        return _read_sense(snapshot, inner)
    tables = {t.id: t for t in snapshot.tables}
    if not spec.measures:
        listed = tables.get(spec.records_from.table) if spec.records_from is not None else None
        if listed is not None and listed.role == "event" and asked == "period":
            return
        if listed is not None and asked == "day_state":
            rows = Measure(table=listed.id, aggregation="max", label="")
            if _one_day_s(snapshot, tables, _key_day(snapshot, spec), rows):
                return
        raise uncovered("sense.listed", asked)
    metric_tables = {x.id: x.table for x in snapshot.metrics}
    figures = {m.table or metric_tables.get(m.metric or "") for m in spec.measures}
    read = False
    beside = ""  # D29: what happened over days of its own, read where a state stands beside it
    for place, m in enumerate(spec.measures):
        if m.derive is not None:
            continue
        if m.metric:
            metric = next((x for x in snapshot.metrics if x.id == m.metric), None)
            known = [x for x in snapshot.metrics if x.time_semantics not in (None, "unknown")]
            on = tables.get(metric.table) if metric else None
            if known or (on is not None and snapshot_day(on)):
                raise uncovered("sense.metric", "a metric of a measured or a snapshot's sense")
            read = True
            continue
        t = tables.get(m.table or "")
        if t is None:
            continue
        own = "period" if t.role == "event" else "day_state" if snapshot_day(t) else None
        entries = [c for c in _required([*m.filters, *spec.filters]) if c.reading == "entries"]
        entered = own == "day_state" and bool(m.reading == "entries" or entries)
        if entered:
            own = "period"  # a day's entries are what happened that day
        if own is None:
            # D29 A figure of a table's own rows, over a period the question states on
            # that table's own date: the rows dated in it.
            stated = spec.period or spec.period_relative
            on = stated.column if stated is not None else None
            of = tables.get(on.table) if on is not None else None
            if (
                asked == "period"
                and on is not None
                and of is not None
                and on.column in dated_columns(of)
                # That of the row each belongs to says when as well (D54).
                and (of.id == t.id or _leads(snapshot, t.id, of.id))
            ):
                read = True
            continue
        a_day = (
            own == "period"
            and asked == "day_state"
            and _of_a_day(snapshot, tables, t, spec, m, figures, entered)
        )
        if a_day:
            _states_of_its_day(snapshot, tables, t, spec, m)
        if (
            asked == own
            or a_day
            or (
                own == "day_state"
                and asked == "period"
                and _of_the_days(tables, t, spec, m, figures)
            )
        ):
            read = True
            continue
        if asked == "day_state":
            dated = _key_day(snapshot, spec)
            if _from_day_to_day(snapshot, tables, t, dated, dated.measures[place]):
                read, beside = True, beside or m.label
                continue
        code = "sense.snapshot_state" if own == "day_state" else "sense.event_period"
        raise Undefined(code, f"{m.label}: {asked}")
    if beside:
        dated = _key_day(snapshot, spec)
        if {_one_day_s(snapshot, tables, dated, m) for m in dated.measures} - {None} != {True}:
            raise Undefined("sense.event_period", f"{beside}: {asked}, no figure a day's state")
    if not read and asked != "day_state":
        # A day's state of figures of no time is their current rows.
        raise Undefined("sense.no_time", asked)


_Ends = tuple[date | None, date | None]


def _kept_days(
    tables: dict[str, TableKnowledge], spec: QuerySpec, m: Measure
) -> dict[tuple[str, str], _Ends | None]:
    """D29: the first and the last day that conditions every row of a figure holds keep of each
    date they read (None where none bounds that side), each a condition written by itself; no days
    of a date that one lists several of, or says in an alternative, a complement or another way."""
    after, before, read, otherwise = {}, {}, set(), set()
    for c in [*spec.filters, *m.filters]:
        if not isinstance(c, Condition) or c.via:
            otherwise |= set(contract.condition_columns(c))
            continue
        at = (c.table, c.column)
        if c.table not in tables or c.column not in dated_columns(tables[c.table]):
            continue
        read.add(at)
        days = [day(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
        if c.op == "in" and len(days) > 1:
            otherwise.add(at)
        if None in days or c.op not in ("=", "in", "between", ">", ">=", "<", "<="):
            continue
        if c.op not in ("<", "<="):
            after.setdefault(at, []).append(days[0] + timedelta(days=c.op == ">"))
        if c.op not in (">", ">="):
            before.setdefault(at, []).append(days[-1] - timedelta(days=c.op == "<"))
    return {
        at: None
        if at in otherwise
        else (max(after.get(at, []), default=None), min(before.get(at, []), default=None))
        for at in read | otherwise
    }


def _of_the_period(period: Period, ends: _Ends | None) -> bool:
    """D29: whether the days a figure's own conditions keep of a date are the period's too."""
    if ends == (None, None):
        return True  # none is said (a day left out of them all)
    return (
        ends is not None and None not in ends and period.start <= ends[0] <= ends[1] <= period.end
    )


def _of_the_event(
    snapshot: KnowledgeSnapshot, tables: dict[str, TableKnowledge], t: TableKnowledge, table: str
) -> bool:
    """D29: whether a table's dates are those of a row of what happened: its own table's, or an
    event's it is a part of."""
    if table == t.id:
        return True
    of = tables.get(table)
    return of is not None and of.role == "event" and _leads(snapshot, t.id, table)


def _days_said(
    snapshot: KnowledgeSnapshot,
    tables: dict[str, TableKnowledge],
    t: TableKnowledge,
    spec: QuerySpec,
    m: Measure,
) -> list[_Ends | None]:
    """D29: the days that conditions keep of each date of a figure of what happened."""
    kept = _kept_days(tables, spec, m)
    return [ends for (table, _), ends in kept.items() if _of_the_event(snapshot, tables, t, table)]


def _from_day_to_day(
    snapshot: KnowledgeSnapshot,
    tables: dict[str, TableKnowledge],
    t: TableKnowledge,
    spec: QuerySpec,
    m: Measure,
) -> bool:
    """D29: whether what happened is of the days from a first to a last: those of the question's
    period, unless it is of a date of what its rows belong to that is no event; or those its
    conditions keep of a date of its table, or of an event its rows are parts of (D71)."""
    said = _days_said(snapshot, tables, t, spec, m)
    if spec.period is not None:
        on = spec.period.column
        of_it = on is None or _of_the_event(snapshot, tables, t, on.table)
        if not of_it and _leads(snapshot, t.id, on.table):
            return False
        return all(_of_the_period(spec.period, ends) for ends in said)
    return any(e is not None and None not in e and e[0] <= e[1] for e in said)


def _one_day_s(
    snapshot: KnowledgeSnapshot, tables: dict[str, TableKnowledge], spec: QuerySpec, m: Measure
) -> bool | None:
    """D29: whether a snapshot's own figure is the state of one day; None of any other figure."""
    metric = next((x for x in snapshot.metrics if x.id == m.metric), None)
    t = tables.get((metric.table if metric else m.table) or "")
    entered = [c for c in _required([*m.filters, *spec.filters]) if c.reading == "entries"]
    if m.derive is not None or t is None or t.role != "snapshot":
        return None
    if entered or m.reading == "entries":
        return None
    key = snapshot_day(t)
    dates = {c.name for c in t.columns if c.role == "time" and c.name in t.grain_columns}
    dates = (dates if t.time_character == "periodic" else set()) | ({key} if key else set())
    if not dates:
        return t.time_character == "current_state" and spec.period is None
    kept = _kept_days(tables, spec, m)
    if key is not None and spec.period is None:
        return not any((t.id, c) in kept for c in dates)  # its newest partition (D4)
    ends = {c: kept.get((t.id, c), (None, None)) for c in dates}
    if spec.period is not None:
        on = spec.period.column
        if not all(_of_the_period(spec.period, e) for e in ends.values()):
            return False
        for c in [c for c, e in ends.items() if e == (None, None)]:
            if on is not None and on.table == t.id and on.column != c:
                return False
            ends[c] = (spec.period.start, spec.period.end)
    if None in ends.values():
        return False
    if all(None not in e and e[0] == e[1] for e in ends.values()):
        return True
    if m.aggregation in ("first", "last") and m.by in dates:
        begins, stops = ends[m.by]
        said = begins if m.aggregation == "first" else stops
        return said is not None and (None in (begins, stops) or begins <= stops)
    return key is not None and (metric or m).aggregation in LAST_DAY_AGGREGATIONS


def _leads(snapshot: KnowledgeSnapshot, start: str, goal: str) -> bool:
    """Whether N:1 joins lead from a table's rows to another's, one way or several."""
    try:
        return Data(snapshot, {}).path(start, goal) is not None
    except Undefined:
        return True


def _of_the_days(
    tables: dict[str, TableKnowledge],
    t: TableKnowledge,
    spec: QuerySpec,
    m: Measure,
    figures: set[str | None],
) -> bool:
    """D27: what happened over a period, of a daily snapshot's own figure: (a) split day by
    day by a time bucket of a day on its day (its table's, or another figure table's time),
    (b) a count of distinct values of any day, (c) along another of its dates (D28)."""
    day_col = snapshot_day(t)
    period = spec.period
    if period is not None and period.column is not None and period.column.table == t.id:
        along = {period.column.column}
    else:
        grained = {d.column for d in spec.dimensions if d.time_grain and d.table == t.id}
        along = (grained & set(dated_columns(t))) or {day_col}
    if along != {day_col}:
        return len(along) == 1 and m.aggregation in AS_OF_AGGREGATIONS
    if m.aggregation == "count_distinct":
        return True
    for d in spec.dimensions:
        if d.time_grain != "day" or d.table not in figures:
            continue
        if d.table == t.id and d.column == day_col:
            return True
        if d.table != t.id and d.column in time_columns(tables[d.table]):
            return True  # another figure table's time: met on the days
    return False


def _of_a_day(
    snapshot: KnowledgeSnapshot,
    tables: dict[str, TableKnowledge],
    t: TableKnowledge,
    spec: QuerySpec,
    m: Measure,
    figures: set[str | None],
    entered: bool,
) -> bool:
    """D29: the question's grain is a day for a figure of what happened: a period of one
    day, which its own conditions say no other of, or a time bucket of a day on its date (its
    table's own; a snapshot's day for its entries) or on another figure table's time."""
    period = spec.period
    if period is not None and period.start == period.end:
        # (One row of each thing as it was that day, of all there were: no days of the figure's.)
        asked, of = (
            x.model_copy(
                update={"filters": [c for c in x.filters if isinstance(c, Condition) and not c.via]}
            )
            for x in (spec, m)
        )
        return all(_of_the_period(period, e) for e in _days_said(snapshot, tables, t, asked, of))
    own = {snapshot_day(t)} if entered else set(dated_columns(t))
    for d in spec.dimensions:
        if d.time_grain != "day" or d.table not in figures:
            continue
        if d.table == t.id and d.column in own:
            return True
        if d.table != t.id and d.column in time_columns(tables[d.table]):
            return True
    return False


def _states_of_its_day(
    snapshot: KnowledgeSnapshot,
    tables: dict[str, TableKnowledge],
    t: TableKnowledge,
    spec: QuerySpec,
    m: Measure,
) -> None:
    """D29: a condition or breakdown on another daily snapshot the figure's rows reach is
    that same day's state, met through joins aligned by day (D30); through one that is
    not, it would be the newest day's: refused (sense.state_newest)."""
    data = Data(snapshot, {})
    asked = set(_reads([*spec.filters, *m.filters]))
    asked |= {(d.table, tuple(d.via)) for d in spec.dimensions if d.table and not d.time_grain}
    for other, via in sorted(asked - {(t.id, ())}):
        try:
            codes = _codes_read(spec.dimensions, spec.filters)
            said = said_via(data, counted_tables(data, spec), t.id, via, codes=codes)
            chain = data.path(t.id, other, said) or []
        except Undefined:
            continue
        for j in chain:
            if not j.aligned_on and snapshot_day(tables[j.parent_table]):
                raise Undefined("sense.state_newest", f"{t.id} -> {j.parent_table}")


def _refuse_other_days(
    data: Data, spec: QuerySpec | contract.InnerQuery, said: Collection[str] = ()
) -> None:
    """D30: over a period, a condition, a breakdown or a figure's column read from a daily
    snapshot through a join not aligned by day would be its newest day's state, not the
    counted row's day's: refused. (The period's own date read so: belongs_on.) So of the rows of
    the tables `said` with no period, whose days conditions say (D71)."""
    if spec.period is None and not said:
        return
    metrics = {x.id: x.table for x in data.snapshot.metrics}
    for m in spec.measures:
        if m.derive is not None:
            continue
        counted = m.table or metrics.get(m.metric or "")
        if counted is None or counted not in data.tables:
            continue
        if spec.period is None and counted not in said:
            continue
        labelled = [b.when for d in spec.dimensions if d.labels for b in d.labels.branches]
        read = _reads([*spec.filters, *m.filters, *labelled])
        read += _expression_reads(m.expression) if m.expression is not None else []
        read += [(d.table, tuple(d.via)) for d in spec.dimensions if d.column and d.rows_in is None]
        for other, via in sorted(set(read) - {(counted, ())}):
            try:
                codes = _codes_read(spec.dimensions, spec.filters)
                said = said_via(data, counted_tables(data, spec), counted, via, codes=codes)
                chain = data.path(counted, other, said) or []
            except Undefined:
                continue  # two ways there: refused or uncovered where it is read
            for j in chain:
                if not j.aligned_on and snapshot_day(data.table(j.parent_table)):
                    raise Undefined("join.day_unmatched", f"{counted} -> {j.parent_table}")


def _inner_type(data: Data, over: contract.InnerQuery, column: str) -> str:
    """The type of an inner result's column, as the outer question reads it."""
    index = int(column[1:])
    if column.startswith("d"):
        d = over.dimensions[index]
        if _names_groups(d):
            return "string"
        if d.given_in is not None:
            return _type_given(data, d.table, _dimension_given(data, d))
        return "date" if d.time_grain else data.column(d.table, d.column).type
    m = over.measures[index]
    if m.labels is not None:
        return "string"
    if m.derive is not None:
        # Of two whole numbers' difference or sum, whole; of one type both, that type;
        # else, and any other figure of two or a share, a fraction (as the plan types it).
        d = m.derive
        if d.op in RANK_OPS:
            # D43: a place is a whole number, a percent rank or a cumulative share a fraction.
            return "double" if d.op in ("percent_rank", "cume_dist") else "bigint"
        if d.op in ("difference", "sum") and d.other is not None:
            of, other = (_inner_type(data, over, f"m{i}") for i in (d.of, d.other))
            if of in _WHOLE_TYPES and other in _WHOLE_TYPES:
                return "bigint"
            if of == other:
                return of
        return "double"
    if m.metric:
        metric = _metric(data.snapshot, m.metric)
        agg, table, target = metric.aggregation, metric.table, metric.target_column
    else:
        agg, table, target = m.aggregation, m.table, m.column
    if agg in ("count", "count_distinct"):
        return "bigint"
    if agg == "list":
        return "string"  # its values joined are a text
    if agg in ("min", "max", "first", "last") and table and target:
        if m.given_in:
            return _type_given(data, table, _number_given(data, table, m, agg, target))
        # A row's own value (a first purchase's platform), typed as its column.
        return data.column(table, target).type
    return "double"


def _type_given(data: Data, table: str, number: contract.Expression) -> str:
    """D75: the type of a value as it is given."""
    kind, scale = _expression_type(data, table, number)
    return {"integer": "bigint", "double": "double"}.get(kind, f"decimal(38,{scale})")


def _names_groups(d: Dimension) -> bool:
    """A breakdown whose values are names of its groups (ranges, labels, with rows elsewhere
    and without), never a column's own."""
    return d.bins is not None or d.labels is not None or d.rows_in is not None


_WHOLE_TYPES = frozenset({"tinyint", "smallint", "int", "integer", "bigint"})


def _inner_key(over: contract.InnerQuery, spec: QuerySpec, names: list[str]) -> dict[str, Any]:
    """D20: the inner rows are one per their breakdown, so within the outer groups a column
    of it is the row's key when the outer breakdown keeps the rest: the distinct subjects
    of that column add up across the outer groups (phase 1's _one_row_each)."""
    inner = set(names[: len(over.dimensions)])
    kept = {d.column for d in spec.dimensions}
    counted = {m.column for m in spec.measures if m.aggregation == "count_distinct"}
    keys = sorted(c for c in counted & inner if inner - {c} <= kept)
    return {"key_columns": keys[:1], "key_verified": True} if len(keys) == 1 else {}


def _inner_column(data: Data, over: contract.InnerQuery, column: str) -> ColumnKnowledge:
    """D20: an inner result's column; a date of the counted rows (a breakdown on one, its
    first or last day) is still a date, written as its column writes days."""
    index = int(column[1:])
    if column.startswith("d"):
        d = over.dimensions[index]
        if d.time_grain:
            return ColumnKnowledge(name=column, type="date", role="time")
        source = (None, None) if _names_groups(d) else (d.table, d.column)
    else:
        m = over.measures[index]
        metric = _metric(data.snapshot, m.metric) if m.metric else None
        made = m.derive is not None or m.labels is not None
        agg = None if made else metric.aggregation if metric else m.aggregation
        source = (
            ((metric.table, metric.target_column) if metric else (m.table, m.column))
            if agg in ("min", "max", "first", "last")
            else (None, None)
        )
    table, name = source
    known = data.column(table, name) if table and name else None
    if known is not None and (known.role == "time" or known.type in ("date", "timestamp")):
        return known.model_copy(update={"name": column, "partition_key": False})
    return ColumnKnowledge(name=column, type=_inner_type(data, over, column), role="dimension")


def months_later(d: date, months: int) -> date:
    """The same day `months` later (earlier when negative), a month's last day its last."""
    index = d.year * 12 + d.month - 1 + months
    first = date(index // 12, index % 12 + 1, 1)
    last = bucket_end(first, "month")
    month_last = bucket_end(bucket(d, "month"), "month")
    return last if d == month_last else first.replace(day=min(d.day, last.day))


def shifted_period(period: Range, shift: str) -> Range:
    """D26: a year before; from a month's first day, as many months before; else as many
    days just before. D79: what the period opens with, or the one so found."""
    start, end = period.start, period.end
    assert start is not None and end is not None
    if shift == "year_ago":
        return Range(months_later(start, -12), months_later(end, -12))
    if "opening" in shift:
        of = shift.split("_opening")[0]
        moved = shifted_period(period, of) if of != "opening" else period
        assert moved.start is not None
        eve = date.fromordinal(moved.start.toordinal() - 1)
        return Range(eve, eve)
    if start.day == 1:
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return Range(months_later(start, -months), months_later(end, -months))
    return Range(start - (end - start) - timedelta(days=1), start - timedelta(days=1))


def shifted_answer(ctx: Context) -> Answer:
    """D26: each figure moved in time counted over its own period, the figures met on the
    breakdown; a group a figure has no rows of by the rule of a group of no time bucket
    (0 when the data covers its period)."""
    data, spec = ctx.data, ctx.spec
    if any(d.time_grain for d in spec.dimensions):
        raise Undefined("shift.time_dimension", "moved figures beside a time bucket")
    if ctx.period is None:
        raise Undefined("shift.period", "a period to move")
    resolved = resolve_measures(data, spec)
    base = [f for f in resolved if isinstance(f, Figure)]
    derived = [f for f in resolved if isinstance(f, DerivedFigure)]
    labelled = [f for f in resolved if isinstance(f, LabelFigure)]
    dims = read_dims(data, spec, base)
    for d in derived:
        _check_derived(data, spec, resolved, dims, None, d)
    # The date the question names is of the figures counted by it, moved or not: the rest of
    # them by their own (D12).
    _check_period_column(ctx, base)
    on = spec.period.column if spec.period is not None else None
    shifts = list(dict.fromkeys([None, *(f.shift for f in base)]))
    keys: dict[tuple, bool] = {}
    values: dict[tuple, list[Any]] = {}
    parts: list[tuple[list[Figure], Range, dict[tuple, tuple]]] = []
    for shift in shifts:
        figures = [f for f in base if f.shift == shift]
        if not figures:
            continue
        period = shifted_period(ctx.period, shift) if shift else ctx.period
        asked = spec.model_copy(
            update={
                "measures": [
                    spec.measures[f.index].model_copy(
                        update={"period_shift": None, "opening": False}
                    )
                    for f in figures
                ],
                "period": contract.Period(
                    start=period.start,
                    end=period.end,
                    column=on if on and any(_dated_by(f, on) for f in figures) else None,
                ),
                "top": None,
                "sort": None,
                "offset": 0,
                "top_per_group": None,
                "compare": [],
            }
        )
        moved = Context(data, asked, period, counted_only=ctx.counted_only)
        answer = aggregated_answer(moved)
        found = {}
        for r in answer.rows:
            key = r.values[: answer.keys]
            found[key] = r.values[answer.keys :]
            keys[key] = keys.get(key, False) or r.required
        parts.append((figures, period, found))
    for key in keys:
        values[key] = [None] * len(resolved)
        for figures, period, found in parts:
            for n, f in enumerate(figures):
                if key in found:
                    values[key][f.index] = found[key][n]
                    continue
                covered = holds_a_day(data, f, period)
                values[key][f.index] = 0 if f.agg in ADDING and covered else None
    required = [k for k, req in keys.items() if req]
    come_by = tuple(_come_by(data, resolved, i) for i in range(len(resolved)))
    for d in _made_in_order(derived):
        if d.derive.op in RANK_OPS:
            _place(d, values, keys, come_by[d.derive.of])  # D43: of every group at once
            continue
        for key in keys:
            readings = [
                _derived_value(d, values, key, required, None, None, None, None, ctx, zero)
                for zero in (True, False)
            ]
            values[key][d.index] = _either(*readings)
    _label_groups(labelled, values, come_by)
    rows = [Row(tuple(key) + tuple(values[key]), req) for key, req in keys.items()]
    labels = [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
    # D41: one moving of every figure is one table's question, its rows picked as any.
    ties = ctx.ties if len({f.shift for f in base}) == 1 else None
    answer = Answer(labels, len(dims), rows, come_by=come_by)
    return _cut(answer, spec, dims, order_dim(dims), ties)


def over_answer(ctx: Context) -> Answer:
    """D20: the inner query's rows, counted again by the outer question."""
    data, spec = ctx.data, ctx.spec
    over = spec.over
    assert over is not None
    if not over.measures:
        raise Undefined("over.measures", "an inner query of no figure")
    for m in over.measures:
        # D20 by over.inner_cut: the inner query is a question of its own, one row of each
        # subject read along no time: a figure made of the subject's own, or a share.
        if m.derive is not None and not (
            of_its_group(m.derive) or m.derive.op == "share" or m.derive.op in RANK_OPS
        ):
            raise Undefined("over.inner_along", m.label)
        if m.overall is not None:
            raise uncovered("over.inner_overall", m.label)
        if m.decimals is not None:
            # D44 (measure.decimals): an inner figure is read again, never shown.
            raise Undefined("decimals.unshown", m.label)
    if spec.top_share is not None and over.top is not None:
        raise uncovered("over.top_share_cut", "the top percents of the first n")
    if not spec.measures:
        # The inner rows are only counted again, never shown (definition table over.inner).
        raise Undefined("measures.none", "no figure over the inner rows")
    if any(m.period_shift for m in spec.measures):
        # The inner result has no period to move (definition table shift.period's exception).
        raise Undefined("shift.over_unsupported", "an outer figure moved in time")
    if spec.rows_in or spec.windows or any(d.rows_in for d in spec.dimensions):
        raise uncovered("over.outer_rows_in")
    if any(m.rows_in or m.gap or m.between or m.window for m in spec.measures):
        raise uncovered("over.outer_figure")
    if any(
        m.derive
        and not of_its_group(m.derive)
        and m.derive.op not in ("running_total", "share", *RANK_OPS)
        for m in spec.measures
    ):
        # A figure made after aggregating over an inner result: a share of the group's
        # total, a running total along an inner date and a place (D43) are defined (D20),
        # the others read along time not yet.
        raise uncovered("over.outer_figure")
    if any(d.bins for d in spec.dimensions):
        raise uncovered("dimension.bins")
    if spec.period and over.period and spec.period != over.period:
        raise Undefined("over.period", "two periods")
    # Whose rows are asked of is said of the whole question (scope.default_filter).
    inner_spec = _as_question(over, period=over.period or spec.period).model_copy(
        update={"defaulted": spec.defaulted}
    )
    if over.top is not None and not 0 <= over.top.measure < len(over.measures):
        raise Undefined("order.index", "an inner figure ranked that is not")
    inner = _answer_placed(
        data.snapshot,
        inner_spec,
        _tuples(data),
        data.readings,
        shown=False,
        counted_only=_each_conditioned(data, over),
    )
    if inner.truncated:
        # D20 counts every inner row; an answer here keeps ROWS_SHOWN of them (D11's rows
        # shown, which an inner query has none of). Not covered beyond (draw 4207: an
        # inner day calendar of 1840 rows).
        raise uncovered("over.inner_rows_shown")
    if any(not r.required or any(isinstance(v, Loose) for v in r.values) for r in inner.rows):
        raise uncovered("over.loose")
    if over.top is not None:
        inner = replace(inner, rows=_first_subjects(inner, over.top))
    if inner_spec.period is not None:
        for m in over.measures:
            if m.derive is not None or m.labels is not None:
                continue  # of the others' tables
            table = _metric(data.snapshot, m.metric).table if m.metric else m.table
            on = inner_spec.period.column
            for name in {table or "", *([on.table] if on is not None else [])}:
                t = data.table(name)
                end, start = coverage_end(t), coverage_start(t)
                if (end is not None and inner_spec.period.start > end) or (
                    start is not None and inner_spec.period.end < start
                ):
                    raise uncovered("over.uncovered_period")
    names = [f"d{i}" for i in range(len(over.dimensions))] + [
        f"m{i}" for i in range(len(over.measures))
    ]
    # An outer column is read by its name (definition table over.inner): one named by its inner
    # position is the inner result's, whatever table is written beside it or none.
    spec = _as_inner_columns(spec, set(names))
    for used in [
        *(m.column for m in spec.measures if m.column),
        *(d.column for d in spec.dimensions if d.labels is None),
        *(c for d in spec.dimensions if d.labels for _, c in _columns_named(d.labels)),
        *(c for x in spec.filters for _, c in _columns_named(x)),
        *(
            c
            for m in spec.measures
            for x in (*m.filters, m.expression)
            for _, c in _columns_named(x)
        ),
    ]:
        if used not in names:
            raise Undefined("over.column", used)
    for m in spec.measures:
        if m.derive:
            continue  # D20: of two outer figures in one group, as of a table's (D9)
        if m.metric or not m.aggregation:
            raise Undefined("over.aggregation", m.label)
        read = [t for x in (*m.filters, m.expression) for t, _ in _columns_named(x)]
        if m.table != "over" or any(t != "over" for t in read):
            raise Undefined("over.table", m.label)
    if any(d.table != "over" for d in spec.dimensions) or any(
        t != "over" for x in spec.filters for t, _ in _columns_named(x)
    ):
        raise Undefined("over.table", "a column of another table than the inner result")
    rows_table = TableKnowledge(
        id="over",
        source_id="",
        database="over",
        name="over",
        role="event",
        columns=[_inner_column(data, over, n) for n in names],
        **_inner_key(over, spec, names),
    )
    known = data.snapshot.model_copy(update={"tables": [*data.snapshot.tables, rows_table]})
    rows = {**_tuples(data), "over": [r.values for r in inner.rows]}
    outer = spec.model_copy(update={"over": None, "period": None})
    come_by = {f"m{i}": by for i, by in enumerate(inner.come_by)}

    def read_as() -> Data:
        of = Data(known, rows, data.readings)
        of.come_by = come_by
        return of

    if spec.top_share is not None:
        dimensions = list(over.dimensions)
        known, rows, outer = _top_shares(read_as(), outer, spec.top_share, dimensions)
    things = _inner_things(data, over, outer)
    return aggregated_answer(Context(read_as(), outer, None, things=things))


def _top_shares(
    data: Data,
    spec: QuerySpec,
    share: contract.TopShare,
    over_dimensions: list[Dimension],
) -> tuple[KnowledgeSnapshot, dict[str, list[tuple]], QuerySpec]:
    """D31: the inner rows read once for each percent, a column of the percent and, for each
    ranking (a figure ranked by and the ranked figure's own conditions), whether the row
    is in its top share there; the outer question counting them so."""
    over = data.table("over")
    names = [c.name for c in over.columns]
    percents = [Fraction(repr(p)) for p in share.percents]
    if any(not 0 < p <= 100 for p in percents) or len(set(percents)) < len(percents):
        raise Undefined("top_share.percents", str(share.percents))
    ranked = [i for i, m in enumerate(spec.measures) if m.ranked_by and m.derive is None]
    if not ranked:
        raise Undefined("top_share.unranked", "percents and no figure ranked")
    for i in ranked:
        by = spec.measures[i].ranked_by or ""
        if not by.startswith("m") or by not in names or not _numeric(data.column("over", by).type):
            raise Undefined("top_share.ranked_by", by)
    inner_grains = {f"d{i}": d.time_grain for i, d in enumerate(over_dimensions) if d.time_grain}
    spec = spec.model_copy(
        update={
            "dimensions": [
                d.model_copy(update={"time_grain": None})
                if d.time_grain and inner_grains.get(d.column) == d.time_grain
                else d
                for d in spec.dimensions
            ]
        }
    )
    if any(d.time_grain or d.bins or d.rows_in for d in spec.dimensions):
        raise Undefined("top_share.bucketed", "an outer breakdown bucketed")
    if spec.filters:
        raise Undefined("top_share.outer_filter", "an outer condition after the ranking")
    if any(m.derive and m.derive.op in ("share", "running_total") for m in spec.measures):
        raise Undefined("top_share.along", "a figure of the whole group")
    columns: dict[str, str] = {}
    for i in ranked:
        m = spec.measures[i]
        key = (m.ranked_by, tuple(sorted(c.model_dump_json() for c in m.filters)))
        columns.setdefault(repr(key), f"s{i}")
    rankings = {
        columns[repr((m.ranked_by, tuple(sorted(c.model_dump_json() for c in m.filters))))]: m
        for m in (spec.measures[i] for i in ranked)
    }
    inner = data.rows["over"]
    within = [d.column for d in spec.dimensions]
    order = [n for n in names if n.startswith("d")]
    shares: dict[str, list[set[int]]] = {}
    for column, m in rankings.items():
        assert m.ranked_by is not None
        figure = m.ranked_by
        groups: dict[tuple, list[int]] = {}
        for j, row in enumerate(inner):
            value = number(row[figure], zero=False)
            if value is None or value <= 0:
                continue
            if all(condition_holds(data, "over", row, c) for c in m.filters):
                groups.setdefault(tuple(row[w] for w in within), []).append(j)
        for kept in groups.values():
            kept.sort(
                key=lambda j: (
                    -number(at_digits(inner[j][figure], data.come_by[figure])),  # type: ignore[operator]
                    *((inner[j][d] is None, inner[j][d]) for d in order),
                )
            )
        shares[column] = [
            {j for kept in groups.values() for j in kept[: math.ceil(len(kept) * p / 100)]}
            for p in percents
        ]
    read = [
        (*row.values(), float(p), *(j in shares[c][k] for c in rankings))
        for k, p in enumerate(percents)
        for j, row in enumerate(inner)
    ]
    more = [ColumnKnowledge(name="p", type="double", role="dimension")] + [
        ColumnKnowledge(name=c, type="boolean", role="dimension") for c in rankings
    ]
    table = over.model_copy(update={"columns": [*over.columns, *more]})
    known = data.snapshot.model_copy(
        update={"tables": [t if t.id != "over" else table for t in data.snapshot.tables]}
    )
    measures = [
        m.model_copy(
            update={
                "ranked_by": None,
                "filters": [
                    *m.filters,
                    Condition(
                        table="over",
                        column=next(c for c, r in rankings.items() if _same_ranking(r, m)),
                        op="=",
                        value="true",
                    ),
                ],
            }
        )
        if m.ranked_by and m.derive is None
        else m.model_copy(update={"ranked_by": None})
        for m in spec.measures
    ]
    tier = Dimension(table="over", column="p", label=share.label)
    outer = spec.model_copy(
        update={"measures": measures, "dimensions": [*spec.dimensions, tier], "top_share": None}
    )
    return known, {**_tuples(data), "over": read}, outer


def _same_ranking(a: Measure, b: Measure) -> bool:
    """D31: two figures ranked alike (by one inner figure, of the same own conditions)."""

    def own(m: Measure) -> list[str]:
        return sorted(c.model_dump_json() for c in m.filters)

    return a.ranked_by == b.ranked_by and own(a) == own(b)


def _first_subjects(inner: Answer, top: contract.Top) -> list[Row]:
    """Definition table over.inner_cut: the first n subjects by an inner figure (the
    highest, or the lowest; no value last), ties broken by the subjects themselves in
    order, each key ascending with no value last: the same n every time."""
    keys = inner.keys
    by = keys + top.measure

    def place(r: Row) -> list[tuple[bool, Any]]:
        value = number(at_digits(r.values[by], inner.come_by[top.measure]))
        first = [(value is None, 0 if value is None else (value if top.lowest else -value))]
        return first + [
            (r.values[i] is None, r.values[i] if r.values[i] is not None else 0)
            for i in range(keys)
        ]

    return sorted(inner.rows, key=place)[: top.n]


def _as_question(over: contract.InnerQuery, period: Any = None) -> QuerySpec:
    """D20: an inner query as the question of its own it is."""
    return QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=over.filters,
        period=period,
        windows=over.windows,
        rows_in=over.rows_in,
        compare=over.compare,
    )


def _each_conditioned(data: Data, over: contract.InnerQuery) -> bool:
    """D20: whether each figure of an inner query has conditions of its own (its filters, a
    metric's): a subject none of them counts a row of is then no row. A figure of none counts
    every row; one made of the others is of theirs."""
    figures = [m for m in over.measures if m.derive is None and m.labels is None]
    return all(
        m.filters or (m.metric and _metric(data.snapshot, m.metric).filters) for m in figures
    )


def of_its_group(d) -> bool:
    """A figure made of others of the same group: two's difference, sum, ratio or change
    from one to the other, or a formula of several (D47)."""
    return d.op in ("difference", "sum", "ratio", "formula") or (
        d.op == "change_rate" and d.other is not None
    )


def _derived_from(d) -> list[int | None]:
    """The places of the figures one made of others reads (D47: each its formula names)."""

    def named(e) -> list[int | None]:
        if e.measure is not None:
            return [e.measure]
        return [] if e.op is None else [*named(e.left), *named(e.right)]

    return named(d.formula) if d.op == "formula" else [d.of, d.other]


def _comes_to(spec: QuerySpec, at: int) -> set[int]:
    """D58: the places of the counted figures the one at `at` comes to (itself, where it is
    counted), each figure it is made of read in its turn."""
    d = spec.measures[at].derive if 0 <= at < len(spec.measures) else None
    if d is None:
        return {at}
    return {x for ref in _derived_from(d) if ref is not None for x in _comes_to(spec, ref)}


def _refuse_steps(measures: list[Measure]) -> None:
    """D58: a figure that comes to itself, by however many others; or by too many of them one
    on another."""
    reads = {
        i: [x for x in _derived_from(m.derive) if x is not None]
        for i, m in enumerate(measures)
        if m.derive is not None
    }
    for start in reads:
        seen: set[int] = set()
        ahead = list(reads[start])
        while ahead:
            at = ahead.pop()
            if at == start:
                raise Undefined("derive.cycle", measures[start].label)
            if at not in seen:
                seen.add(at)
                ahead += reads.get(at, [])

    @cache
    def steps(at: int) -> int:
        return 1 + max(map(steps, reads[at])) if at in reads else 0

    for at in reads:
        if steps(at) > contract.DERIVE_STEPS:
            raise Undefined("derive.too_deep", measures[at].label)


def _columns_named(x: Any) -> list[tuple[str | None, str]]:
    """(table, column) of every column a condition, a tree of them, labels or a number of
    the row names (none: of nothing)."""
    if x is None:
        return []
    if isinstance(x, Condition | contract.ColumnRef | contract.Mapped):
        return [(x.table, x.column)]
    if isinstance(x, contract.Labels):
        return [n for b in x.branches for n in _columns_named(b.when)]
    if isinstance(x, contract.NumbersCompared):
        return [*_columns_named(x.expression), *_columns_named(x.other)]
    if isinstance(x, contract.ColumnsCompared):
        return [*_columns_named(x.column), *_columns_named(x.other)]
    if isinstance(x, contract.ConditionTree):
        return [n for inner in (*x.items, x.compared, x.columns) for n in _columns_named(inner)]
    if isinstance(x, contract.Case):
        branches = [n for b in x.branches for y in (b.when, b.then) for n in _columns_named(y)]
        return [*branches, *_columns_named(x.otherwise)]
    assert isinstance(x, contract.Expression)
    inside = (x.column, x.mapped, *_moment_columns(x), x.case, x.left, x.right, x.sqrt)
    return [n for y in (*inside, _rounded_of(x), *_applied_to(x)) for n in _columns_named(y)]


def _as_inner_columns(spec: QuerySpec, names: set[str]) -> QuerySpec:
    """The outer fields whose column is an inner position, on table "over", those a tree,
    labels or a number of the row names too."""

    def own(x):
        if isinstance(x, Condition | contract.ColumnRef | contract.Mapped | Measure):
            return x.model_copy(update={"table": "over"}) if x.column in names else x
        if isinstance(x, Dimension) and x.labels is None:
            return x.model_copy(update={"table": "over"}) if x.column in names else x
        if isinstance(x, Dimension):
            return x.model_copy(update={"table": "over", "labels": own(x.labels)})
        if isinstance(x, list):
            return [own(y) for y in x]
        if isinstance(x, BaseModel):
            return x.model_copy(update={n: own(getattr(x, n)) for n in type(x).model_fields})
        return x

    def counted(m):
        # A count of no column counts the inner rows, whatever table is written.
        if m.metric or m.derive or m.labels:
            return m
        kept = m.model_copy(update={"table": "over"}) if m.column is None else own(m)
        return kept.model_copy(update={"expression": own(m.expression)})

    measures = [
        counted(m).model_copy(update={"filters": [own(c) for c in m.filters]})
        for m in spec.measures
    ]
    return spec.model_copy(
        update={
            "measures": measures,
            "dimensions": [own(d) for d in spec.dimensions],
            "filters": [own(c) for c in spec.filters],
        }
    )


def _tuples(data: Data) -> dict[str, list[tuple]]:
    """The rows as tuples again, each table's in its columns' order."""
    return {
        t.id: [tuple(r[c.name] for c in t.columns) for r in data.rows[t.id]]
        for t in data.snapshot.tables
    }


def _refuse_overall(spec: QuerySpec) -> None:
    """D35 (definition table measure.overall): a figure over every row of the question, or
    over each group of the dimensions it keeps, is an aggregate's or a metric's of the
    question's own period, over fewer groups than the answer's; never what the rows are
    ranked by, and of it only a figure of two is made (a share of it, or it read along
    time, is no group's)."""
    beside = {i for i, m in enumerate(spec.measures) if m.overall is not None}
    if not beside:
        return
    for i in sorted(beside):
        m = spec.measures[i]
        assert m.overall is not None
        if m.derive is not None:
            raise Undefined("overall.derived", m.label)
        if m.period_shift is not None:
            raise Undefined("overall.shift", m.label)
        within = m.overall.within
        if any(not 0 <= w < len(spec.dimensions) for w in within):
            raise Undefined("overall.within", m.label)
        if len(within) == len(spec.dimensions):
            raise Undefined("overall.within_all", m.label)
        if m.gap is not None or m.ranked_by is not None or spec.top_share is not None:
            raise uncovered("overall.unplanned", m.label)
    for ref in [
        *([spec.top.measure] if spec.top else []),
        *(k.measure for k in (spec.sort.by if spec.sort else []) if k.measure is not None),
        *([spec.top_per_group.measure] if spec.top_per_group else []),
    ]:
        if ref in beside:
            raise Undefined("overall.ranked", spec.measures[ref].label)
    for m in spec.measures:
        d = m.derive
        if d is None or of_its_group(d):
            continue
        # D58: a place is among the rows by what it reads; a share, or a figure read along
        # time, is of every counted one that comes to.
        of = {d.of} if d.op in RANK_OPS else _comes_to(spec, d.of)
        if of & beside:
            raise Undefined("overall.along", m.label)


def _refuse_twice_asked(spec: QuerySpec) -> None:
    """D18 (C7): two measures written alike but for their labels are one figure asked twice;
    phase 1 refuses them (a comparison of groups is a breakdown), and so does this: of a
    question no definition of which is placed yet, and of the query inside it. Not of figures
    over that query's rows, of another period or of a membership, nor beside a funnel: each of
    those is read by a rule of its own."""
    asked = spec.over or spec
    if spec.funnel is not None or any(m.period_shift for m in asked.measures):
        return
    if any(d.membership is not None for q in (spec, asked) for d in q.dimensions):
        return
    _refuse_alike(asked.measures)


def _refuse_alike(measures: Iterable[Measure]) -> None:
    """D18, of the measures one query writes."""
    computed = [m.model_dump(exclude={"label"}) for m in measures]
    if any(m in computed[:i] for i, m in enumerate(computed)):
        raise Undefined("measures.twice", "measures equal but for their labels")


def spec_conditions(spec: QuerySpec) -> Iterable[Condition]:
    """Every condition on a column the spec writes (not the knowledge's metric filters),
    those in its trees, cases and labels too (D36-D38)."""
    yield from _column_leaves(spec.filters)
    for d in spec.dimensions:
        yield from _column_leaves(b.when for b in (d.labels.branches if d.labels else []))
    for m in spec.measures:
        yield from _column_leaves(m.filters)
        for case in _cases(m.expression):
            yield from _column_leaves(b.when for b in case.branches)
        for ri in m.rows_in:
            yield from _elsewhere_conditions(ri)
    for ri in spec.rows_in:
        yield from _elsewhere_conditions(ri)
    for d in spec.dimensions:
        if d.rows_in:
            yield from _elsewhere_conditions(d.rows_in)
    if spec.funnel:
        for st in spec.funnel.steps:
            yield from st.filters


def _elsewhere_conditions(rows_in: RowsIn) -> Iterator[Condition]:
    yield from rows_in.filters
    yield from _column_leaves(rows_in.kept)
    for f in rows_in.having.figures if rows_in.having is not None else []:  # D56
        yield from _column_leaves(f.filters)
        for case in _cases(f.expression):
            yield from _column_leaves(b.when for b in case.branches)


def _refuse_contradictions(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
    """(decided) A question that requires one column to equal two values, by
    two of its conditions or by one of its conditions and a figure's own: no row meets it,
    and its figures would be 0 for no reason the question gave. Refused. A value is the
    values of its column it names (D42): 'Overdue' and 'Overdue   ' may be one. The rows of
    another table it asks about (D8) are refused alike: by two conditions of theirs, by two of a
    figure they come to (D56), or by one of each. The rows counted and those are other rows: a
    value asked of the one is none asked of the other."""
    known = {(t.id, c.name): c for t in snapshot.tables for c in t.columns}

    def equals(conditions: list[Condition]) -> dict[tuple[str, str, tuple[str, ...]], set[str]]:
        found: dict[tuple[str, str, tuple[str, ...]], set[str]] = {}
        for c in conditions:
            if c.code_set is not None:
                continue  # a member of a set on the row's day: no one value required
            # `=` or `in` of one value (a list of one, or written alone); a list of more is
            # an `in` of several, no value required.
            if c.op in ("=", "in") and (not isinstance(c.value, list) or len(c.value) == 1):
                value = c.value[0] if isinstance(c.value, list) else c.value
                said = day(value)
                col = known.get((c.table, c.column))
                named = _named(col, [value]) if col is not None else [value]
                if col is not None and _numeric(col.type) and _FIELD_NUMBER.fullmatch(str(value)):
                    named = [Decimal(str(value).strip()).normalize()]  # a number by its value
                found.setdefault((c.table, c.column, tuple(c.via)), set()).add(
                    said.isoformat() if said else "\n".join(map(str, named))
                )
        return found

    asked = equals(_required(spec.filters))
    if any(len(v) > 1 for v in asked.values()):
        raise Undefined("spec.contradiction", "two values of one column asked")
    metrics = {x.id: x for x in snapshot.metrics}
    for m in spec.measures:
        own = _required(m.filters)
        if m.metric in metrics:
            x = metrics[m.metric]
            own += [
                Condition(table=x.table, column=f.column, op=f.op, value=f.value) for f in x.filters
            ]
        for column, values in equals(own).items():
            if len(values) > 1:
                raise Undefined("spec.contradiction", f"{m.label}: two values of {column}")
            if column in asked and not values <= asked[column]:
                raise Undefined("spec.contradiction", f"{m.label}: another value of {column}")
    there = [*spec.rows_in, *(ri for m in spec.measures for ri in m.rows_in)]
    for ri in there + [d.rows_in for d in spec.dimensions if d.rows_in is not None]:
        theirs = equals(_required([*ri.filters, *ri.kept]))
        if any(len(v) > 1 for v in theirs.values()):
            raise Undefined("spec.contradiction", f"two values of one column of {ri.table}")
        for f in ri.having.figures if ri.having is not None else []:
            for column, values in equals(_required(f.filters)).items():
                if len(values) > 1 or not values <= theirs.get(column, values):
                    raise Undefined("spec.contradiction", f"a figure of {ri.table}: {column}")


def _refuse_empty_lists(spec: QuerySpec) -> None:
    """D2: a value list with no value asks nothing and is refused, rows or none."""
    for c in spec_conditions(spec):
        if c.op in EMPTY_LIST_OPS and c.value == []:
            raise Undefined("filter.empty_list", f"{c.op} {c.column}")


def _refuse_derived_fields(spec: QuerySpec) -> None:
    """D17: a derived figure takes no conditions of its own (phase 1: they are written on
    the figure it derives from); refused, not read as nothing. D58: how they are made."""
    _refuse_steps(spec.measures)
    for m in spec.measures:
        if m.derive is not None and (m.filters or m.rows_in or m.window):
            raise Undefined("derive.fields", f"{m.label}: filters/rows_in on a derived figure")
        base = (
            spec.measures[m.derive.of]
            if m.derive and 0 <= m.derive.of < len(spec.measures)
            else None
        )
        if m.derive is not None and m.ranked_by and (base is None or base.ranked_by != m.ranked_by):
            # D31: a derived figure is ranked as its base is (the same words again, read once).
            raise Undefined("derive.fields", f"{m.label}: ranked_by on a derived figure")


def _refuse_windows_of_no_rows(spec: QuerySpec) -> None:
    """D25 (5.1.1): a window tells rows apart. One of no days, or one whose anchor is the
    row's own date with nothing picked (each row against itself: before it none, around
    it every one), is no question: undefined."""
    windows = [*spec.windows, *(m.window for m in spec.measures if m.window)]
    if spec.over is not None:
        windows += [*spec.over.windows, *(m.window for m in spec.over.measures if m.window)]
    for w in windows:
        if w.start_days >= w.end_days:
            raise Undefined("window.empty", f"{w.start_days}..{w.end_days}")
        own = (w.column.table, w.column.column, tuple(w.column.via))
        if w.anchor_pick is None and (w.anchor.table, w.anchor.column, tuple(w.anchor.via)) == own:
            raise Undefined("window.anchor_self", f"{own}")


def _refuse_windows_of_one_date(data: Data, spec: QuerySpec) -> None:
    """D25, D50: the anchor is the row's own date too where one of the two names the
    relationship it is reached by and the other names none, and there is no other to name."""
    for query in (spec, spec.over):
        for m in query.measures if query is not None else ():
            for w in [*query.windows, *([m.window] if m.window else [])]:
                ends = [(w.column.table, w.column.column), (w.anchor.table, w.anchor.column)]
                named = [r.via for r in (w.column, w.anchor) if r.via]
                if ends[0] != ends[1] or len(named) != 1 or w.anchor_pick or not m.table:
                    continue
                ways = data.shortest(m.table, w.column.table)
                if named[0] in [[j.id for j in c] for c in ways] and data.one_relationship(ways):
                    raise Undefined("window.anchor_self", f"{ends[0]} by {named[0]}")


def _refuse_unread(spec: QuerySpec) -> None:
    """Fields this M0 interpreter does not read yet: not covered, never guessed."""
    if not spec.answerable:
        raise Undefined("unanswerable")
    if spec.clarify is not None:
        raise Undefined("spec.clarify_answerable", "asked back and answered at once")


def _dated_by(f: Figure, ref: ColumnRef) -> bool:
    """Whether a figure's rows are counted by the date a period names: its own, or its rows'
    parent's (D54)."""
    named = ParentDate(ref.table, ref.column, tuple(ref.via))
    return f.time == named or (f.table, f.time) == (ref.table, ref.column)


def _check_period_column(ctx: Context, figures: list[Figure]) -> None:
    """D14 (M6): Period.column names a time column a figure takes its time from, its own
    or its rows' parent's (D54)."""
    period = ctx.spec.period
    if period is None or period.column is None:
        return
    ref = period.column
    counted = any(f.table == ref.table for f in figures)
    beside = {f.table for f in figures} - {ref.table}
    if ref.via and counted and _way_from(ctx.data, ref.via) not in beside:
        raise Undefined("period.column.via_unsupported", "a way to a figure's own date")
    col = ctx.data.column(ref.table, ref.column)
    if not (col.role == "time" or col.type in ("date", "timestamp")):
        raise Undefined("period.column_not_time", f"{ref.table}.{ref.column}")
    if not any(_dated_by(f, ref) for f in figures):
        raise Undefined("period.column_unused", f"{ref.table}.{ref.column}")
    for f in figures:
        # D18 (C7, O5): a metric of its own date on that table would not use it, beside
        # a figure that does: refused as phase 1 refuses it, not left unused for one. Of a
        # table no figure counts (D54), no metric of a date of its own does.
        if f.own_date and (f.own_date != ref.column if f.table == ref.table else not counted):
            raise Undefined("period.column_unused", f"{f.label}: {f.own_date}")


def _spans_read(data: Data, ctx: Context, dims: list[DimRead], f: Figure) -> set[tuple[str, str]]:
    """D60: the dates a figure's rows are read in time by: the period's, each time bucket's and
    each window's."""
    read = []
    if ctx.period is not None and f.time is not None:
        on = f.time
        read.append((on.table, on.column) if isinstance(on, ParentDate) else (f.table, on))
    for dr in dims:
        if dr.kind == "own_time" and _with_their_rows(data, dr, f):
            read.append((dr.dim.table, dr.dim.column))
        elif dr.kind == "own_time" and (column := _own_time_column(data, dr, f)) is not None:
            read.append((f.table, column))
        elif dr.kind == "bucket":
            read.append((dr.dim.table, dr.dim.column))
    windows = [*ctx.spec.windows, *([f.window] if f.window is not None else [])]
    return {*read, *((w.column.table, w.column.column) for w in windows)}


def _things_counted(ctx: Context, dims: list[DimRead], f: Figure, kept: Any) -> None:
    """D60: whether the figure counts the things some of its rows are kept one of each of, each
    once, by all that is asked of them, and what two of its counts may share (Figure.once).
    `kept`: the breakdowns it is told by (None: every one, D35)."""
    data, spec = ctx.data, ctx.asked_of(f.table)
    if not any(x.by is None for x in _one_rows([spec.filters, spec.dimensions, *_written_of(f)])):
        return
    groups: list[Ref] = []
    labels: list[Ref] = []
    chosen = [b.when for case in _cases(f.expression) for b in case.branches]
    for i, (dr, d) in enumerate(zip(dims, spec.dimensions, strict=True)):
        if kept is not None and i not in kept:
            continue
        if dr.kind == "labels":
            whens = [b.when for b in d.labels.branches]
            chosen += whens
            labels += [ref for when in whens for ref in _asked_beside(data, when)]
        elif dr.kind == "rows_in":
            groups += Presence(ctx, f.table, d.rows_in).asked_of(f.table)
        elif dr.kind == "own_time":
            groups.append(_bucketed_by(data, dr, f))
        else:
            groups.append((d.table, d.column, d.via))
            who = row_identity(data.table(d.table), d.column) if dr.kind == "plain" else None
            groups += [(d.table, who.instead, d.via)] if who is not None else []
    own = [ref for ri in f.rows_in for ref in Presence(ctx, f.table, ri).asked_of(f.table)]
    counts = f.agg == "count" and f.gap is None
    if counts and f.column is not None and not _never_null(data.table(f.table), f.column):
        own.append((f.table, f.column, ()))
    beside = [*groups, *own]
    for ri in spec.rows_in:
        beside += Presence(ctx, f.table, ri).asked_of(f.table)
    if ctx.period is not None and (on := f.time) is not None:
        dated = isinstance(on, ParentDate)
        beside.append((on.table, on.column, on.via) if dated else (f.table, on, ()))
    if f.gap is not None:
        beside += [(f.table, f.gap.by, ()), (f.table, f.gap.per, ())]
    asked = [*spec.filters, *f.conditions]
    once = _counted_once(data, f.table, asked, chosen, beside, counts)
    if not once:
        if spec.windows or f.window or spec.during or spec.near or (counts and f.between):
            raise uncovered("plan.unplanned", "a row picked in no order beside this")
        return
    f.once = tuple(once[0].each)
    f.spread = not _of_the_thing(data, once, [*groups, *labels])
    shared = [c.one_row for c in _flat(spec.filters) if _any_row(c)]
    shared.append(once[0].model_copy(update={"among": []}))
    for c in _flat(f.conditions):
        its = c.one_row.among if _any_row(c) else [c]
        own += [ref for inner in its for ref in _asked_beside(data, inner)]
    f.mixed = f.window is not None or not _of_the_thing(data, shared, own)


def _written_of(f: Figure) -> list[Any]:
    return [f.conditions, f.expression]


def _never_null(t: TableKnowledge, column: str) -> bool:
    """A column of the table's counted key: every row has a value."""
    return t.key_verified and column in t.key_columns


def _question_says(data: Data, spec: QuerySpec, table: str) -> bool:
    """D71: whether the question's conditions, or the labels of a breakdown, say the days of the
    rows of a table."""
    asked = said_of(data, spec, table)
    labels = [b.when for d in asked.dimensions if d.labels for b in d.labels.branches]
    return bool(_dates_said(data, table, [*asked.filters, *labels]))


def _tables_said(ctx: Context, figures: list[Figure], of_days: frozenset[str]) -> frozenset[str]:
    """D71: the tables of the figures whose rows' days the conditions of the question say."""
    data, spec = ctx.data, ctx.spec
    if ctx.period is not None:
        return frozenset()
    counted, found = {f.table for f in figures}, set()
    for table in counted:
        asked = said_of(data, spec, table)
        labels = [b.when for d in asked.dimensions if d.labels for b in d.labels.branches]
        own = [[*f.conditions, *_chosen_by(f.expression)] for f in figures if f.table == table]
        for f in figures:
            if f.table == table:
                kept = [*asked.filters, *f.conditions]
                past = [kept, *([*kept, c] for c in _chosen_by(f.expression))]
                _refuse_past_the_data(data, table, past)
        series = any(d.time_grain and d.table in counted for d in spec.dimensions)
        every = series or table in of_days
        if _days_are_said(data, table, [*asked.filters, *labels], own, every):
            found.add(table)
    return frozenset(found)


def aggregated_answer(ctx: Context) -> Answer:
    """Single-table and drill-across answers are one definition: each figure's rows are
    grouped by the breakdown on their own (D12), and the groups of all figures are met."""
    data, spec = ctx.data, ctx.spec
    resolved = resolve_measures(data, spec)
    base = [f for f in resolved if isinstance(f, Figure)]
    if not base:
        raise Undefined("measures.none", "only derived figures")
    everything = [*base, *(f.divide_by for f in base if f.divide_by)]
    # D35: the figures over every row of the question (or of each group of the dimensions
    # they keep) make no group; the groups are the others', or with none every row's.
    keeps = {
        f.index: tuple(m.overall.within)
        for f in base
        if (m := spec.measures[f.index]).overall is not None
    }
    own_figures = [f for f in base if f.index not in keeps]
    making = own_figures or base
    groups_of = [*making, *(f.divide_by for f in making if f.divide_by)]
    if keeps:
        times = {g.time for f in base for g in (f, f.divide_by) if g is not None}
        if len({f.table for f in base}) > 1 or len(times) > 1 or any(f.gap for f in base):
            # Figures of several tables, dates or gaps beside one over every row: not
            # defined here (the plan refuses them, plan.unplanned).
            raise uncovered("overall.apart")
    _check_period_column(ctx, everything)
    if ctx.period is not None:
        for f in everything:
            need_time(f)
    dims = read_dims(data, spec, base)
    of_days = frozenset(
        t for t in {f.table for f in everything} if _asks_days(data, spec, t, everything)
    )
    _refuse_parents_day(data, spec, {f.table for f in everything})
    said = _tables_said(ctx, everything, of_days)
    _refuse_other_days(data, spec, said)
    t_i = time_dim(dims)
    read_on = _dates_read_by(spec, everything)
    for f in everything:
        labels = [d.labels for d in spec.dimensions]
        held = [spec.filters, f.conditions, f.expression, labels]
        _refuse_dated_by_order(held, _spans_read(data, ctx, dims, f))
        _things_counted(ctx, dims, f, keeps.get(f.index))
    derived = [f for f in resolved if isinstance(f, DerivedFigure)]
    labelled = [f for f in resolved if isinstance(f, LabelFigure)]
    for d in derived:
        _check_derived(data, spec, resolved, dims, t_i, d, of_days)
    shape = "across" if len({f.table for f in base}) > 1 else "single"
    fill = any(d.dim.fill and d.dim.time_grain for d in dims)
    every = any(d.dim.fill and not d.dim.time_grain for d in dims)
    # empty.zero (2026-12-08 user ruling, news_7): a time bucket the question does not ask
    # to fill shows the buckets its groups have rows in alone, as GROUP BY keeps them, cut
    # after every figure read along time has read the calendar.
    observed_only = t_i is not None and not fill
    # D9: a time bucket dimension walks the calendar, with fill or not ("spine_fill_only":
    # a reading where only fill walks it), where it buckets each figure by its own time
    # (a bucket on another date than a figure's is not a calendar of its data); a figure
    # read back walks it to compute, and adds no row before the period.
    own_times = t_i is not None and all(
        _bucket_column(dims[t_i], f, data.readings) == f.time
        and not _of_its_rows(data, dims[t_i], f)
        for f in groups_of
    )
    spine = t_i is not None and (fill or (own_times and "spine_fill_only" not in data.readings))
    if t_i is not None and dims[t_i].dim.table == "over":
        # D20 (Q2): a bucket of an inner result's date groups its rows and walks no
        # calendar; a running total along it walks the calendar the inner rows bound
        # (definition table over.inner), whichever of its dates the figure is on.
        spine = fill or any(x.derive.op == "running_total" for x in derived)
    reads_back = t_i is not None and any(
        x.derive.op in READ_BACK_OPS or (x.derive.op == "change_rate" and x.derive.other is None)
        for x in derived
    )
    # §2.3 (oracle seed 5319): the calendar's groups are the breakdowns apart
    # from its time column. One on the raw value of the column a figure is bucketed by
    # (its own date, D12; any figure's: one calendar serves all, 4302 and 6817) decides
    # the bucket: the rows' groups, no calendar; a figure read along it, or every period
    # filled, refused.
    if t_i is not None and _own_bucketed(data, dims, t_i, groups_of):
        along = any(
            x.derive.op in READ_BACK_OPS
            or x.derive.op == "running_total"
            or (x.derive.op == "change_rate" and x.derive.other is None)
            for x in derived
        )
        if fill or along:
            raise Undefined("time.own_grouped", dims[t_i].dim.column or "")
        spine = reads_back = False
    if t_i is not None and any(
        _broken_by_days(data.table(f.table), d, [on])
        for f in groups_of
        if not _with_their_rows(data, dims[t_i], f) and (on := _own_time_column(data, dims[t_i], f))
        for i, d in enumerate(spec.dimensions)
        if i != t_i
    ):
        # D61: the days of a bucket that are of one group are not the calendar's.
        if fill or reads_back or any(x.derive.op == "running_total" for x in derived):
            raise uncovered("spine.part_beside")
        spine = False
    for f in everything:
        day_col = snapshot_day(data.table(f.table))
        if day_col is None or f.time is None or f.gap is not None:
            continue
        one = f.agg in LAST_DAY_AGGREGATIONS if f.time == day_col else as_of(data, f)
        daily = any(
            dr.grain == "day" and _bucket_column(dr, f, data.readings) == day_col for dr in dims
        )
        if (
            one
            and not daily
            and any(_broken_by_days(data.table(f.table), d, [day_col]) for d in spec.dimensions)
        ):
            raise uncovered("snapshot.day_part", "a count by a part of its day")
    calendar_walked = spine or reads_back
    if fill and len(dims) != 1 and "spine_fill_only" in data.readings:
        raise uncovered("dimension.fill_many")
    if calendar_walked and sum(d.kind in ("own_time", "bucket") for d in dims) > 1:
        raise uncovered("spine.two_time_buckets")
    for f in everything:
        # With no period and no calendar, time buckets only group the rows (D12: each on
        # its column); a figure of two dates needs one only to be read in a period.
        over = f.table == "over"  # D20: no period of its own, its bucket is its column's
        if (
            t_i is not None
            and not over
            and dims[t_i].kind == "own_time"
            and (ctx.period or calendar_walked)
        ):
            of_its_rows = _of_its_rows(data, dims[t_i], f)
            if calendar_walked and of_its_rows:
                raise uncovered("spine.other_column", f.table)  # as over any date not its own
            need_time(f)
            theirs = _with_their_rows(data, dims[t_i], f) or of_its_rows
            if not theirs and _bucket_column(dims[t_i], f, data.readings) is None:
                need_own_time(f)  # counted by its parent's date (D54), and met on none
            if calendar_walked and _bucket_column(dims[t_i], f, data.readings) != f.time:
                # A calendar over one date, the period over another: not defined here.
                raise uncovered("spine.other_column", f.table)
    for dr in dims:
        if dr.kind == "rows_in" and dr.dim.column and dr.dim.table not in {f.table for f in base}:
            raise uncovered("dimension.rows_in_table")
    grain = dims[t_i].grain if t_i is not None else None
    cache: dict[tuple, dict[tuple, list[Counted]]] = {}

    def grouped(f: Figure, asked: Range | None) -> dict[tuple, list[Counted]]:
        """A figure's rows by group, the question asked over `asked` (D10: a lookback
        bucket is the same question asked of that bucket)."""
        slot = (id(f), asked)
        if slot not in cache:
            own, whose = rows_belonging(data, spec, f.table)  # D57, D80
            tables = frozenset(g.table for g in everything)
            graded = _graded(own, f.table, [g for g in everything if g.table == f.table])
            if graded is None and GRADES_THINGS in data.readings and f.table != "over":
                raise uncovered(
                    "plan.unplanned", "the state of a day of what is not counted"
                )  # D83 (of an inner question's rows, not of what the outer one makes of them)
            here = Context(
                data,
                own,
                asked,
                tables,
                of_days=of_days,
                read_on=read_on,
                said=said,
                rows_of=f.table,
                whose=whose,
                graded=graded,
            )
            whens = [b.when for d in own.dimensions if d.labels for b in d.labels.branches]
            for c in (*own.filters, *f.conditions, *whens):
                for r in _leaves_of_things(c):  # refused whatever rows there are to ask it of
                    _thing_rows_read(here, f.table, r)
            read = [replace(dr, dim=d) for dr, d in zip(dims, own.dimensions, strict=True)]
            presence = {
                id(dr): Presence(here, f.table, dr.dim.rows_in)
                for dr in read
                if dr.kind == "rows_in"
            }
            groups: dict[tuple, list[Counted]] = {}
            for c in figure_rows(here, f):
                key = tuple(dim_value(here, f, dr, c, presence) for dr in read)
                groups.setdefault(key, []).append(c)
            cache[slot] = groups
        return cache[slot]

    def on_time(f: Figure) -> bool:
        """The time bucket groups this figure by its own time column."""
        if t_i is None or _of_its_rows(data, dims[t_i], f):
            return False
        return _bucket_column(dims[t_i], f, data.readings) == f.time

    def lookback(key: tuple, f: Figure) -> bool:
        if not calendar_walked or not on_time(f) or ctx.period is None or key[t_i] is None:
            return False
        return bucket_end(key[t_i], grain) < ctx.period.start

    def chosen(f: Figure, key: tuple, own: bool = True, pick: bool = True) -> list[Counted]:
        """The rows of the figure in the group: the reporting range is the period (∩ the
        key's bucket when it buckets the figure's time); a lookback bucket reads in full
        as the same question asked of that bucket (D10)."""
        b = key[t_i] if t_i is not None else None
        if lookback(key, f):
            asked = Range(b, bucket_end(b, grain))
            within = asked
        else:
            asked = ctx.period
            within = ctx.period or EVERYTHING
            if b is not None and on_time(f):
                within = within.meet(Range(b, bucket_end(b, grain)))
        found = grouped(f, asked).get(key, [])
        return select_days(data, f, found, within, own=own, pick=pick, period=ctx.period, spec=spec)

    def covered(f: Figure, key: tuple) -> bool | None:
        """D6 (F2): whether the figure's table has data for the key's time bucket; None:
        a bucket before the first with rows, with no period (BEFORE)."""
        b = key[t_i]
        if "missing_as_zero" in data.readings:
            return True
        known = coverage_start(data.table(f.table)) if dated(f) else None
        within = Range(b, bucket_end(b, grain))
        if ctx.period is not None and not lookback(key, f):
            within = within.meet(ctx.period)
        t = data.table(f.table)
        day_col = snapshot_day(t)
        modern = "spine_fill_only" not in data.readings
        on_day = day_col is not None and _bucket_column(dims[t_i], f, data.readings) == day_col
        if on_day and modern:
            # §2.3 rule 2 (snap.day): a bucket none of whose days the snapshot was taken is
            # NULL, with a period or without; of the days its conditions keep (D61).
            assert day_col is not None
            taken = _days_held(data, spec, f, day_col, grain == "day")
            return any(within.holds(d) for d in taken)
        if ctx.period is None and known is not None and modern:
            # D9: with no period the calendar is the covered range; a bucket before it is
            # not covered, but one a row of the group is of (D59).
            held = key in observed and outside(b) and known == measured_range()[0]
            return held or bucket_end(b, grain) >= known
        if ctx.period is None and first is not None and b < first:
            return None
        if on_day:
            return any(within.holds(day(r.get(day_col))) for r in data.rows[f.table])
        if ctx.period is None:
            return True
        end, start = coverage_end(t), coverage_start(t)
        return (end is None or b <= end) and (start is None or bucket_end(b, grain) >= start)

    def days_asked(f: Figure) -> bool:
        """D61: whether the bucket is one of a snapshot's days, and the figure of those its
        conditions on the parts of the day keep: a bucket of its other days alone has no data."""
        day_col = snapshot_day(data.table(f.table))
        return (
            day_col is not None
            and _bucket_column(dims[t_i], f, data.readings) == day_col
            and bool(_day_conditions(data, spec, f, grain == "day"))
        )

    def measured_range() -> tuple[date, date] | None:
        """D59: with no period, the days all the figures' tables were measured to hold between
        them, whichever of their dates the buckets are of."""
        held = [data.table(f.table) for f in groups_of]
        starts, ends = [coverage_start(t) for t in held], [coverage_end(t) for t in held]
        if ctx.period is not None or t_i is None or None in (*starts, *ends):
            return None
        if not all(map(dated, groups_of)):
            return None  # D9: a snapshot's days bound none of its other dates
        return min(starts), max(ends)

    def outside(b: date) -> bool:
        """D59: the bucket is none of the calendar's."""
        held = measured_range()
        return held is not None and not bucket(held[0], grain) <= b <= bucket(held[1], grain)

    def dated(f: Figure) -> bool:
        """D9: the table's partitions bound the bucket's date: it buckets by the partition
        key, or an event table's figure by its own time. Another date (a snapshot's signup
        day) has a range of its own, not measured."""
        if t_i is None:
            return False
        t = data.table(f.table)
        column = _bucket_column(dims[t_i], f, data.readings)
        key = t.temporal_partition_keys[0] if t.temporal_partition_keys else None
        return column is not None and (column == key or (t.role == "event" and column == f.time))

    def timed(f: Figure, key: tuple) -> bool:
        """The key's time bucket buckets the figure (on its period's date or another)."""
        return (
            t_i is not None
            and key[t_i] is not None
            and _bucket_column(dims[t_i], f, data.readings) is not None
            and not _with_their_rows(data, dims[t_i], f)
        )

    def of_the_period(f: Figure) -> bool:
        """D6: the bucket is of another date of the figure's rows than the one the period is on."""
        return ctx.period is not None and not on_time(f) and not isinstance(f.time, ParentDate)

    def _sql_empty(is_timed: bool) -> bool:
        """Diagnosis: the compiler's reading of a cell of no rows off its calendar."""
        if calendar_walked or (shape == "across" and t_i is not None):
            return False
        wanted = "sql_empty_timed" if is_timed else "sql_empty_untimed"
        return wanted in data.readings

    def untimed_covered(f: Figure) -> bool:
        """D6 (F2) for a group of no time bucket: its bucket is the question's period."""
        if "missing_as_zero" in data.readings or ctx.period is None:
            return True
        return holds_a_day(data, f, ctx.period)

    def no_rows(f: Figure, key: tuple) -> Any:
        """D6 (F2): the figure in a group it has no rows of."""
        adds = f.agg in ADDING
        if not adds:
            return None
        if _sql_empty(timed(f, key)):
            # SQL's aggregate over no rows where no calendar is joined: a count of the
            # group's rows is 0 and their sum NULL; a group of another table's is NULL.
            if not dims:
                return 0 if f.agg != "sum" else None
            return 0 if f.agg != "sum" and chosen(f, key, own=False, pick=False) else None
        if not timed(f, key) or of_the_period(f):
            # A group of no date (a NULL bucket) is in no period the data covers.
            if any(dr.grain and key[i] is None for i, dr in enumerate(dims)):
                return None
            return 0 if untimed_covered(f) else None
        cover = covered(f, key)
        if (
            not cover
            and (ctx.period is None or isinstance(f.time, ParentDate))
            and not days_asked(f)
            and chosen(f, key, own=False, pick=False)
        ):
            # D59, D54: its table's rows are of the bucket, none of them of its own conditions.
            return 0
        if cover is None:
            return BEFORE
        return 0 if cover else None

    def cell(f: Figure, key: tuple) -> Any:
        rows = chosen(f, key)
        value = aggregate(f, rows) if rows else no_rows(f, key)
        if f.divide_by is not None:
            num, den = number(value), number(cell(f.divide_by, key))
            return None if num is None or not den else num / den
        return value

    def covers(f: Figure, key: tuple) -> bool | None:
        """D10: a bucket a moving average may read (covered, or BEFORE: None)."""
        cover = covered(f, key)
        if f.divide_by is not None and cover:
            cover = covered(f.divide_by, key)
        return cover

    keys: dict[tuple, bool] = {}
    if not dims:
        keys[()] = True
    else:
        # D9: a group is a row where a figure has rows in the question's period (on any
        # of its days: a snapshot's count reads one of them, and is 0 where it has none).
        for f in groups_of:
            for key in grouped(f, ctx.period):
                if not lookback(key, f) and chosen(f, key, pick=False):
                    keys[key] = True
        # §2.3 rule 1: a group of the question's rows that no figure counts is a row too
        # ("question_groups_optional": the reading before, either way), but of an inner query's
        # subjects where each figure has conditions of its own (D20). The one
        # exception: when every figure's own conditions hold one on a partition key,
        # that is its period, and the groups are those of the rows within their union.
        ranges = [_partition_range(data, f) for f in own_figures] if dims else []
        ranged = bool(ranges) and all(ranges) and all(f.divide_by is None for f in own_figures)

        # D71: so too when every one of them says the days of the rows it counts.
        figures = [g for f in own_figures for g in (f, f.divide_by) if g is not None]
        days = {
            t: _ranges_said(data, t, [g.conditions for g in figures if g.table == t])
            for t in said
            if any(g.table == t for g in figures) and not _question_says(data, spec, t)
        }

        def within_ranges(f: Figure, rows: list[Counted]) -> bool:
            if f.table in said:
                held = days.get(f.table) or [[]]
                return any(
                    all(condition_holds(data, f.table, c.row, x) for x in own)
                    for c in rows
                    for own in held
                )
            if not ranged:
                return bool(rows)
            return any(
                all(condition_holds(data, f.table, c.row, pc) for pc in r if pc.table == f.table)
                for c in rows
                for r in ranges
            )

        optional = "question_groups_optional" in data.readings
        for f in groups_of if not ctx.counted_only else []:
            for key in grouped(f, ctx.period):
                if key in keys or lookback(key, f):
                    continue
                if within_ranges(f, chosen(f, key, own=False, pick=False)):
                    keys[key] = not optional
        if "groups_outside_period" in data.readings:
            for f in groups_of:
                for key, members in grouped(f, ctx.period).items():
                    if key not in keys and members:
                        keys[key] = False
    for i, dr in enumerate(dims):
        if dr.kind == "rows_in":
            # D8 (C8): rows of a NULL key are neither with nor without rows elsewhere; as a
            # breakdown they are in no group (decided, §2.3: no NULL group, a note).
            for key in [k for k in keys if k[i] is None]:
                del keys[key]
    left_empty: set[tuple] = set()  # D45: the things of no row whose figures are asked blank
    registered_ones: set[tuple] | None = None
    if every:
        things = ctx.things
        if things is None:
            if spec.windows or spec.near or spec.during:
                raise uncovered("fill.beside")
            counted_tables = {f.table for f in everything}
            tied = {Presence(ctx, t, r).subject for t in counted_tables for r in spec.rows_in}
            things = registered(data, dims, spec.filters, counted_tables, tied)
        if any(d.blank for d in spec.dimensions):
            left_empty = {thing for thing in things if thing not in keys}
        keys.update(dict.fromkeys(things, True))
        registered_ones = set(things)
    first = (  # with no period, the calendar's first bucket: the first of the answer's rows
        min((k[t_i] for k, r in keys.items() if r and k[t_i] is not None), default=None)
        or min((k[t_i] for k in keys if k[t_i] is not None), default=None)
        if t_i is not None
        else None
    )
    calendar_cover = ""
    laid_on = _calendar_date(data, dims[t_i], groups_of) if t_i is not None else None

    def left_in(b: date) -> bool:
        """D9 (spine.kept_days): a row of the question can be of the bucket."""
        return laid_on is None or _bucket_kept(data, spec, laid_on, b, grain)

    # The groups the rows make (D9, §2.3 rule 1), before the calendar adds its buckets.
    observed = set(keys)
    if spine:
        if ctx.period is not None:
            calendar = buckets(ctx.period.start, ctx.period.end, grain)
        else:
            # D9: the range the figures' tables cover; not known, from the first to the
            # last bucket with rows of the question (its groups, §2.3 rule 1).
            seen = sorted(k[t_i] for k, req in keys.items() if req and k[t_i] is not None)
            every = sorted(k[t_i] for k in keys if k[t_i] is not None)
            starts = [coverage_start(data.table(f.table)) if dated(f) else None for f in groups_of]
            ends = [coverage_end(data.table(f.table)) if dated(f) else None for f in groups_of]
            modern = "spine_fill_only" not in data.readings
            bounded = modern and all(starts) and all(ends)
            lo = min(starts) if bounded else (seen[0] if seen else None)
            hi = max(ends) if bounded else (seen[-1] if seen else None)
            partitioned = all(data.table(f.table).temporal_partition_keys for f in groups_of)
            calendar_cover = (
                ("partitions" if partitioned else "earliest_date") if bounded else "rows"
            )
            calendar = buckets(lo, hi, grain) if lo and hi else []
            wider = buckets(every[0], every[-1], grain) if every else []
            for w in wider:
                if w not in calendar and len(dims) == 1 and (w,) not in keys:
                    keys[(w,)] = False
        calendar = [w for w in calendar if left_in(w)]
        # Every group of the other dimensions has every bucket (one dimension: none).
        # With other dimensions and no group in the period there is no row (§2.3 rule
        # 1). A bucket is as required as its group: one a figure has rows of in any
        # bucket, or one only the question's rows make, which may be shown or not. A
        # group whose rows are all of no date is a group too (oracle seed 4991: a
        # presence group is a breakdown, crossed with the calendar like any other).
        others: dict[tuple, bool] = {}
        for k, req in keys.items():
            rest = k[:t_i] + k[t_i + 1 :]
            others[rest] = others.get(rest, False) or req
        if len(dims) == 1:
            others = {(): True}
        for rest, req in sorted(others.items(), key=repr):
            for w in calendar:
                full = (*rest[:t_i], w, *rest[t_i:])
                keys[full] = keys.get(full, False) or req
    if calendar_walked and t_i is not None and any(t_i in kept for kept in keys_kept(keeps)):
        # A figure of each bucket's rows over a calendar: a bucket of no row holds none of
        # its own (the plan refuses it, plan.unplanned).
        raise uncovered("overall.calendar_bucket")

    def overall_cell(f: Figure, key: tuple) -> Any:
        """D35: the figure over every row of the question whose kept dimensions are the
        group's (a group of no value with those of no value), counted afresh: never from
        the groups' figures. Its own conditions count within those rows."""
        kept = keeps[f.index]
        if f.divide_by is not None:
            num = number(overall_value(f, key, kept))
            den = number(overall_value(f.divide_by, key, kept))
            return None if num is None or not den else num / den
        return overall_value(f, key, kept)

    def overall_value(f: Figure, key: tuple, kept: tuple[int, ...]) -> Any:
        rows: list[Counted] = []
        for k, members in grouped(f, ctx.period).items():
            if lookback(k, f) or any(k[i] != key[i] for i in kept):
                continue
            if any(dr.kind == "rows_in" and k[i] is None for i, dr in enumerate(dims)):
                continue  # D8: a row of no subject is in no group
            rows += members
        within = ctx.period or EVERYTHING
        bucket = key[t_i] if t_i is not None and t_i in kept else None
        if bucket is not None and on_time(f):
            within = within.meet(Range(bucket, bucket_end(bucket, grain)))
        found = select_days(
            data, f, rows, within, own=True, pick=True, period=ctx.period, spec=spec
        )
        if found:
            return aggregate(f, found)
        if f.agg not in ADDING:
            return None
        if t_i is not None and t_i in kept and timed(f, key):
            cover = covered(f, key)
            return None if cover is None else 0 if cover else None
        if any(dims[i].grain and key[i] is None for i in kept):
            return None
        return 0 if untimed_covered(f) else None

    values: dict[tuple, list[Any]] = {}
    for key in keys:
        values[key] = [None] * len(resolved)
        for f in base if key not in left_empty else ():
            values[key][f.index] = overall_cell(f, key) if f.index in keeps else cell(f, key)
    if registered_ones is not None:
        for key in [k for k in keys if k not in registered_ones]:
            held = [v for v in values[key] if v is not None]
            if any(v not in (None, "") for v in key):
                continue
            if not held:
                del keys[key], values[key]  # D45: no name and no figure
            elif all(isinstance(v, Loose) and None in v.options for v in held):
                keys[key] = False

    def series(at: int, key: tuple, b: date) -> Any:
        """What the figure at `at` comes to in the group's bucket `b` (D58: one computed, of
        that bucket's counted figures)."""
        f = resolved[at]
        if isinstance(f, Figure):
            there = (*key[:t_i], b, *key[t_i + 1 :])
            return None if outside(b) and there not in observed else cell(f, there)
        return _either(
            *(
                _of_its_row(f.derive, lambda x, zero=zero: number(series(x, key, b), zero))
                for zero in (True, False)
            )
        )

    def series_covers(at: int, key: tuple, b: date) -> bool | None:
        """D58: whether the bucket is covered for every counted figure it comes to."""
        there = (*key[:t_i], b, *key[t_i + 1 :])
        if outside(b) and there not in observed:
            return False  # D59
        found = [covers(resolved[x], there) for x in sorted(_comes_to(spec, at))]
        return False if False in found else None if None in found else True

    begins = None
    if t_i is not None:
        # The first bucket there is anything to read of: the period's or the calendar's own,
        # or the rows', and as many before as a figure reads back.
        firsts = [k[t_i] for k in keys if k[t_i] is not None]
        if ctx.period is not None:
            firsts = [bucket(ctx.period.start, grain)]
        elif measured_range() is not None:
            firsts.append(bucket(measured_range()[0], grain))
        backs = [
            (x.derive.periods or 1) - 1 if x.derive.op == "moving_average" else 1 for x in derived
        ]
        begins = shift(min(firsts), grain, -max(backs, default=0)) if firsts else None
    if observed_only:
        # Only the groups' own buckets are rows; a figure read along time reads the
        # calendar by series, whatever rows are kept.
        keys = {k: req for k, req in keys.items() if k in observed}
        values = {k: v for k, v in values.items() if k in observed}
    required = [k for k, req in keys.items() if req]
    # What a running total adds up: the rows, not a bucket outside the calendar the answer may
    # show with none of the group's (D59).
    added = [
        k
        for k in keys
        if t_i is not None and k[t_i] is not None and (k in observed or not outside(k[t_i]))
    ]
    come_by = tuple(_come_by(data, resolved, i) for i in range(len(resolved)))
    for d in _made_in_order(derived):
        if d.derive.op in RANK_OPS:
            _place(d, values, keys, come_by[d.derive.of])  # D43: of every group at once
            continue
        for key in keys:
            readings = [
                _derived_value(
                    d,
                    values,
                    key,
                    required,
                    t_i,
                    grain,
                    series,
                    series_covers,
                    ctx,
                    zero,
                    begins,
                    added,
                    left_in,
                )
                for zero in (True, False)
            ]
            values[key][d.index] = _either(*readings)
    _label_groups(labelled, values, come_by)
    rows = [Row(tuple(key) + tuple(values[key]), req) for key, req in keys.items()]
    labels = [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
    answer = Answer(labels, len(dims), rows, shape=shape, cover=calendar_cover, come_by=come_by)
    return _cut(answer, spec, dims, order_dim(dims), ctx.ties)


def _label_groups(
    labelled: Iterable[LabelFigure], values: dict[tuple, list[Any]], come_by: Sequence[int]
) -> None:
    """D39: each group's label chosen by its figures, as compare keeps groups (an empty cell,
    D6, read as 0 and as NULL: either label)."""
    for g in labelled:
        for held in values.values():
            both = {_group_label(tuple(held), g.labels, zero, come_by) for zero in (True, False)}
            held[g.index] = both.pop() if len(both) == 1 else Loose(tuple(both))


def _made_in_order(derived: list[DerivedFigure]) -> list[DerivedFigure]:
    """D58: each figure made of others after every one it reads (none comes to itself:
    _refuse_steps)."""
    made: list[DerivedFigure] = []
    waiting = {d.index: d for d in derived}
    while waiting:
        for d in list(waiting.values()):
            if not any(ref in waiting for ref in _derived_from(d.derive)):
                made.append(waiting.pop(d.index))
    return made


def keys_kept(keeps: dict[int, tuple[int, ...]]) -> list[tuple[int, ...]]:
    """The dimensions each figure over more rows than its group's keeps (D35)."""
    return list(dict.fromkeys(keeps.values()))


def _loosened(value: Any, raw: list) -> Any:
    """Along time: when every cell read is empty (D6) the figure may be 0 or NULL."""
    if raw and all(isinstance(r, Loose) for r in raw):
        return Loose((value, None))
    return value


def _either(a: Any, b: Any) -> Any:
    """One value of two readings; Loose when they differ (flattened, each value once: a cell of 0
    or NULL that both readings find so is one of those two, not of four)."""
    if _same_reading(a, b):
        return a
    options: list[Any] = []
    for x in (a, b):
        for value in x.options if isinstance(x, Loose) else [x]:
            if not any(_same_reading(value, held) for held in options):
                options.append(value)
    return options[0] if len(options) == 1 else Loose(tuple(options))


def _same_reading(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, Loose) or isinstance(b, Loose):
        return a is b
    return abs(float(a) - float(b)) < 1e-12


def _with_their_rows(data: Data, dr: DimRead, f: Figure) -> bool:
    """D54: whether a time bucket groups a figure's rows by the date of the row each belongs to:
    that date itself, where the way to it is named with the period's from these rows beside a
    figure of its table's. A bucket of any other date is of none both are read by."""
    on = f.time
    if not isinstance(on, ParentDate) or not on.via or on.table not in data.among:
        return False
    if (dr.dim.table, dr.dim.column) != (on.table, on.column):
        raise uncovered("plan.unplanned", "a bucket of another date than the rows are read by")
    return True


def _of_its_rows(data: Data, dr: DimRead, f: Figure) -> bool:
    """D77: whether a bucket of another counted table's date groups the rows of a table that has no
    date by that of the row each belongs to there."""
    of = dr.dim.table
    dated = f.own_date or f.grouped_on is not None or f.time_ambiguous
    if dr.kind != "own_time" or of is None or of == f.table or dated:
        return False
    try:
        chain = data.path(f.table, of)
    except Undefined:
        return False
    return bool(chain) and not any(
        data.table(j.parent_table).temporal_partition_keys for j in chain
    )


def _bucketed_by(data: Data, dr: DimRead, f: Figure) -> tuple[str, str, tuple[str, ...]]:
    """The column an own-time bucket groups a figure's rows by, with the way to it from them."""
    if _with_their_rows(data, dr, f):
        assert isinstance(f.time, ParentDate)
        return f.time.table, f.time.column, f.time.via
    if _of_its_rows(data, dr, f):
        assert dr.dim.table is not None and dr.dim.column is not None
        return dr.dim.table, dr.dim.column, ()
    return f.table, _own_time_column(data, dr, f) or need_own_time(f), ()


def _own_time_column(data: Data, dr: DimRead, f: Figure) -> str | None:
    """The column an own-time bucket groups the figure's rows by (dim_value's); None: the
    figure has no time."""
    on = _bucket_column(dr, f, data.readings) or f.grouped_on
    if on is not None and "axis_ignores_period_column" in data.readings:
        return time_columns(data.table(f.table))[0]
    return on


def _calendar_date(data: Data, dr: DimRead, figures: Iterable[Figure]) -> Dimension | None:
    """D9 (spine.kept_days): the bucket as of the one date the figures' rows are bucketed by,
    whatever date it names (a metric's own, D12). None of several: a day a condition leaves out
    of one is a day of the other's rows still."""
    if dr.kind != "own_time":
        return dr.dim
    on = {_bucketed_by(data, dr, f)[:2] for f in figures}
    if len(on) != 1:
        return None
    table, column = on.pop()
    return dr.dim.model_copy(update={"table": table, "column": column})


def _bucket_kept(data: Data, spec: QuerySpec, dim: Dimension, b: date, grain: str) -> bool:
    """D9 (spine.kept_days): a day of bucket `b` no condition of the question is false on,
    each read on the bucketed date as the column's rows write it. D36: a tree is read in
    three values, a condition on that date its days, any other unknown on every day;
    all, any or none of them by Kleene's AND, OR and NOT."""

    def on_axis(c: Condition) -> bool:
        return c.table == dim.table and c.column == dim.column and c.code_set is None

    def of_part(c: Condition) -> str | None:
        """D61: the part of the bucketed date a condition is on."""
        read = _part_read(data.table(c.table), c.column) if c.table == dim.table else None
        return read[1] if read is not None and read[0] == dim.column else None

    def of_the_date(c: Condition) -> bool:
        return on_axis(c) or of_part(c) in _DAY_PARTS

    asked = [c for c in spec.filters if any(of_the_date(x) for x in _column_leaves([c]))]
    if not asked:
        return True
    col = data.column(dim.table, dim.column)
    # D9 uses the declared/profiled text form. A first execution row cannot turn an
    # unknown text domain into ISO-only dates: another representation of the same
    # calendar day can satisfy a different lexical comparison, and row order is not
    # semantic. Do not infer a table-wide constraint from the first observed row.
    table = data.table(dim.table)
    samples = (
        [table.latest_partition[dim.column]]
        if dim.column in table.latest_partition
        else [str(value) for value in col.values if value]
    )
    iso = bool(samples) and all(_ISO_DAY.fullmatch(value) for value in samples)
    compact = bool(samples) and all(_COMPACT_DAY.fullmatch(value) for value in samples)
    pattern = _ISO_DAY if col.type == "date" or iso else _COMPACT_DAY
    # A time, or a text of another form, is compared with no day.
    a_day = col.type == "date" or (not col.type.startswith("timestamp") and (iso or compact))

    def readable(c: Condition) -> bool:
        return a_day and (
            c.op in ("is null", "is not null")
            or (
                c.op not in ("like", "not like")
                and all(
                    pattern.fullmatch(str(value)) and day(value) is not None
                    for value in (c.value if isinstance(c.value, list) else [c.value])
                )
            )
        )

    def written(d: date) -> Any:
        if col.type == "date":
            return d
        return d.isoformat() if iso else d.strftime("%Y%m%d")

    def on(c: Written, d: date) -> bool | None:
        if isinstance(c, Condition):
            literal = None if c.op in ("is null", "is not null") else c.value
            if (part := of_part(c)) in _DAY_PARTS:
                read = data.column(c.table, c.column)
                return holds(c.op, read, _DAY_PARTS[part](d), literal, data.readings)
            if not on_axis(c) or not readable(c):
                return None
            return holds(c.op, col, written(d), literal, data.readings)
        if not c.items:
            return None
        held = [on(x, d) for x in c.items]
        if c.all_of:
            return False if False in held else None if None in held else True
        either = True if True in held else None if None in held else False
        return either if c.any_of or either is None else not either

    d = b
    while d <= bucket_end(b, grain):
        if all(on(c, d) is not False for c in asked):
            return True
        d += timedelta(days=1)
    return False


def _bucket_column(dr: DimRead, f: Figure, readings: frozenset = NO_READINGS) -> str | None:
    """D12 (B1): the column a time bucket dimension groups the figure by: the metric's own
    date, else the bucket's column of the figure's table, else the figure's time."""
    if dr.kind != "own_time":
        return None
    if f.own_date and "axis_dimension_column" not in readings:
        return f.own_date
    if dr.dim.table == f.table:
        return dr.dim.column
    return f.grouped_on


def _along_days(data: Data, dims: list[DimRead], summed: Iterable[int], f: Figure) -> bool:
    """Whether adding up over `summed` dimensions adds a snapshot's days together."""
    day_col = snapshot_day(data.table(f.table))
    return day_col is not None and any(
        _bucket_column(dims[i], f, data.readings) == day_col
        or _broken_by_days(data.table(f.table), dims[i].dim, [day_col])
        for i in summed
    )


def _check_derived(
    data: Data,
    spec: QuerySpec,
    resolved: list,
    dims: list[DimRead],
    t_i: int | None,
    d: DerivedFigure,
    of_days: frozenset[str] = frozenset(),
) -> None:
    """§2.4 I5 with §3 and D58: what a figure may be made of, and what may be added up again."""
    op, of, other = d.derive.op, d.derive.of, d.derive.other
    for ref in _derived_from(d.derive):
        if ref is not None and not 0 <= ref < len(resolved):
            raise Undefined("derive.of", f"{d.label}: {ref}")
        if ref is not None and isinstance(resolved[ref], LabelFigure):
            raise Undefined("labels.as_figure", "a label is no figure")
    if op in RANK_OPS:
        _check_placed(data, spec, resolved, d)
        return
    if op in ("formula", "difference", "ratio", "change_rate", "moving_average"):
        for ref in _derived_from(d.derive):
            if ref is not None and (kind := _kind_at(data, resolved, ref)) != "number":
                raise Undefined("derive.formula_kind", f"{resolved[ref].label}: {kind}")
    if op == "formula":
        return
    if op in ("difference", "sum", "ratio") and other is None:
        raise Undefined("derive.other", op)
    # D16: a period of one day is one day. H4 (D9): a snapshot's groups are each of one of
    # its days when it is broken down by its day, day by day; else a group of a period of
    # several days holds a subject of each of them (several groups at once).
    periodised = spec.period is not None and spec.period.start != spec.period.end

    def several_days(g) -> bool:
        day_col = snapshot_day(data.table(g.table))
        daily = day_col is not None and any(
            dr.grain == "day" and _bucket_column(dr, g, data.readings) == day_col for dr in dims
        )
        several = periodised or (spec.period is None and g.table in of_days)
        return several and not daily

    def adds_over(summed: list[int]) -> Callable[[Figure], bool]:
        """Whether a counted figure adds up over the dimensions `summed`, none of its groups
        left unknown (D46: one unknown leaves the whole unknown)."""

        def adds(f: Figure) -> bool:
            along = _along_days(data, dims, summed, f)
            periods = several_days(f)
            return not f.unknown_if_missing and additive(
                data, f, along_time=along, periodised=periods
            )

        return adds

    def in_its_row(f: Figure) -> bool:
        periods = several_days(f)
        return additive(data, f, along_time=False, periodised=periods, in_its_row=True)

    if op == "share":
        within = d.derive.within
        if within is not None and not (0 <= within < len(dims)):
            raise Undefined("derive.within", str(within))
        summed = [i for i in range(len(dims)) if i != within]
        if not _amount(resolved, of, adds_over(summed), alone=True):
            raise Undefined("derive.not_additive", f"share of {resolved[of].label}")
    if op == "sum":
        for ref in (of, other):
            if not _amount(resolved, ref, in_its_row):
                raise Undefined("derive.not_additive", f"sum of {resolved[ref].label}")
    if op in READ_BACK_OPS or op == "running_total" or (op == "change_rate" and other is None):
        if t_i is None:
            raise uncovered(f"{op}.no_time" if op == "running_total" else "derive.no_time", op)
        if not _computed_of_counted(resolved, of):
            raise Undefined("derive.along_made", f"{op} of {resolved[of].label}")
        if op == "moving_average" and not d.derive.periods:
            raise uncovered("moving_average.periods")
    if op == "running_total" and not _amount(resolved, of, adds_over([t_i]), alone=True):
        raise Undefined("derive.not_additive", f"running total of {resolved[of].label}")


def _amount(
    resolved: list, at: int, adds: Callable[[Figure], bool], *, alone: bool = False
) -> bool:
    """D58: whether a figure is an amount: a counted one that `adds` up, the sum or the
    difference of two, or, but where they are made of counted ones `alone`, the bucket before
    of one or its running total."""
    f = resolved[at]
    if isinstance(f, Figure):
        return adds(f)
    d = f.derive
    if d.op in ("sum", "difference"):
        return all(_amount(resolved, x, adds, alone=alone) for x in (d.of, d.other))
    return (
        not alone
        and d.op in ("previous", "running_total")
        and _amount(resolved, d.of, adds, alone=alone)
    )


def _computed_of_counted(resolved: list, at: int) -> bool:
    """D58: a counted figure, or one computed of its row's counted ones, one on another."""
    f = resolved[at]
    if isinstance(f, Figure):
        return True
    return of_its_group(f.derive) and all(
        _computed_of_counted(resolved, x) for x in _derived_from(f.derive) if x is not None
    )


def _kind_at(data: Data, resolved: list, at: int) -> str:
    """The kind of the figure at `at`: the bucket before is of its own figure's, any other
    made of others a number."""
    f = resolved[at]
    if isinstance(f, DerivedFigure) and f.derive.op == "previous":
        return _kind_at(data, resolved, f.derive.of)
    return _figure_kind(data, f)


def _check_placed(data: Data, spec: QuerySpec, resolved: list, d: DerivedFigure) -> None:
    """D43: a place is taken by a figure of a number or a time (a base one, or one made of
    others), in a direction written, among the rows of a dimension that is not the only."""
    derive = d.derive
    by = resolved[derive.of]
    if isinstance(by, DerivedFigure) and by.derive.op in RANK_OPS:
        raise Undefined("derive.rank_of_rank", d.label)
    kind = _kind_at(data, resolved, derive.of)
    if kind != "number" and not kind.startswith(("date", "timestamp")):
        raise Undefined("derive.rank_kind", kind)
    if derive.lowest is None:
        raise Undefined("derive.rank_order", d.label)
    if (derive.op == "ntile") != (derive.buckets is not None):
        raise Undefined("derive.rank_buckets", d.label)
    if derive.within is not None:
        if not 0 <= derive.within < len(spec.dimensions):
            raise Undefined("derive.within", str(derive.within))
        if len(spec.dimensions) < 2:
            raise Undefined("derive.rank_within_whole", d.label)


def _exact(v: Any, zero: bool, come_by: int = AS_IT_IS) -> Any:
    """D43: a cell as the value its place is taken by, an empty one (D6) read as 0 or as
    NULL; a decimal as its fraction (two of one unit apart are never one), one worked out in
    doubles at their digits (D72)."""
    if isinstance(v, Loose):
        v = v.options[0] if zero else v.options[1]
    v = at_digits(v, come_by)
    if isinstance(v, Decimal):
        return Fraction(v)
    if isinstance(v, bool):
        return int(v)
    return v


def _ascending(a: Any, b: Any) -> int:
    """Two values of a breakdown in order, NULL last."""
    if a is None or b is None:
        return (a is None) - (b is None)
    a, b = _exact(a, True), _exact(b, True)
    return (a > b) - (a < b)


def _ranked_places(derive: contract.Derived, members: list[tuple], vals: dict[tuple, Any]) -> dict:
    """D43: each member's place among those of a value."""
    valued = [k for k in members if vals[k] is not None]
    n = len(valued)
    sign = -1 if derive.lowest else 1

    def before(a: Any, b: Any) -> bool:
        return (a > b) if sign == 1 else (a < b)

    out: dict[tuple, Any] = {k: None for k in members}
    if derive.op == "ntile":
        assert derive.buckets is not None

        def order(x: tuple, y: tuple) -> int:
            if before(vals[x], vals[y]):
                return -1
            if before(vals[y], vals[x]):
                return 1
            for a, b in zip(x, y, strict=True):
                if c := _ascending(a, b):
                    return c
            return 0

        size, longer = divmod(n, derive.buckets)
        ordered = sorted(valued, key=cmp_to_key(order))
        at = 0
        for bucket in range(1, derive.buckets + 1):
            take = size + (1 if bucket <= longer else 0)
            for k in ordered[at : at + take]:
                out[k] = bucket
            at += take
        return out
    for k in valued:
        v = vals[k]
        ahead = sum(1 for j in valued if before(vals[j], v))
        if derive.op == "rank":
            out[k] = ahead + 1
        elif derive.op == "dense_rank":
            out[k] = len({vals[j] for j in valued if before(vals[j], v)}) + 1
        elif derive.op == "percent_rank":
            out[k] = 0.0 if n == 1 else ahead / (n - 1)
        else:  # cume_dist: the rows before it or tied with it
            out[k] = sum(1 for j in valued if not before(v, vals[j])) / n
    return out


def _place(
    d: DerivedFigure, values: dict[tuple, list[Any]], keys: dict[tuple, bool], come_by: int
) -> None:
    """D43: each group's place among the groups (those alike in `within`, NULL alike) by
    one of its figures, an empty cell (D6) read as 0 and as NULL: either place. A group
    that may be a row or not (D6, D9) moves the others' places: not defined here."""
    derive = d.derive
    peers: dict[Any, list[tuple]] = {}
    for key in keys:
        peers.setdefault(key[derive.within] if derive.within is not None else None, []).append(key)
    if any(not keys[k] for k in keys):
        raise uncovered("derive.rank_optional", d.label)
    readings = []
    for zero in (True, False):
        found: dict[tuple, Any] = {}
        for members in peers.values():
            found.update(
                _ranked_places(
                    derive,
                    members,
                    {k: _exact(values[k][derive.of], zero, come_by) for k in members},
                )
            )
        readings.append(found)
    for key in keys:
        values[key][d.index] = _either(readings[0][key], readings[1][key])


def _formula_value(e, figure) -> float | None:
    """D47: a formula of one group's figures, `figure` each one's number by its place."""
    if e.measure is not None:
        return figure(e.measure)
    if e.number is not None:
        return float(e.number)
    a, b = _formula_value(e.left, figure), _formula_value(e.right, figure)
    if a is None or b is None:
        return None
    if e.op == "+":
        return a + b
    if e.op == "-":
        return a - b
    if e.op == "*":
        return a * b
    return None if b == 0 else a / b


def _of_its_row(d: contract.Derived, figure: Callable[[int], float | None]) -> float | None:
    """A figure made of others of its row (of_its_group), `figure` each one's number by its
    place: none where one of them has none, or a divisor comes to 0."""
    if d.op == "formula":
        return _formula_value(d.formula, figure)
    a, b = figure(d.of), figure(d.other)
    if a is None or b is None:
        return None
    if d.op == "difference":
        return a - b
    if d.op == "sum":
        return a + b
    return None if b == 0 else (a / b if d.op == "ratio" else (a - b) / b)


def _derived_value(
    d,
    values,
    key,
    required,
    t_i,
    grain,
    series,
    covers,
    ctx,
    zero: bool,
    begins=None,
    added=(),
    left_in=None,
):
    """A derived figure in one group, with an empty cell read as 0 (zero) or NULL; along time,
    of the buckets from `begins` on that rows can be of (`left_in`), a running total of the
    groups `added`."""
    op, of = d.derive.op, d.derive.of

    def num(v):
        return number(v, zero)

    here = values[key]
    read = [here[x] for x in _derived_from(d.derive) if x is not None]
    if any(isinstance(x, Loose) and len(x.options) > 2 for x in read):
        raise uncovered("derive.loose", d.label)  # more readings than the two told apart here
    if of_its_group(d.derive):
        return _of_its_row(d.derive, lambda at: num(here[at]))
    v = here[of]
    if op == "share":
        within = d.derive.within
        peers = [k for k in required if within is None or k[within] == key[within]]
        total = sum(x for x in (num(values[k][of]) for k in peers) if x is not None)
        a = num(v)
        return None if a is None or total == 0 else a / total
    b = key[t_i]
    if b is None:
        return None
    # Along time a bucket with no rows of this figure is 0, whatever the other figures
    # hold (phase 1: the refunds' 2-month average over a month with none is 2.5); a bucket
    # before all rows (BEFORE) may be read either way.
    reading = zero

    def num(v):
        return number(v, True if v is EMPTY else reading)

    f_index = of
    if op == "running_total":
        # D10: the answer's rows up to this one (a bucket read back is no answer row).
        rest = key[:t_i] + key[t_i + 1 :]
        raw = [values[k][f_index] for k in added if k[:t_i] + k[t_i + 1 :] == rest and k[t_i] <= b]
        parts = [x for x in (num(r) for r in raw) if x is not None]
        if parts and all(isinstance(r, Decimal) for r in raw if r is not None):
            # As one read back: a total of exact values is exact.
            return sum(r for r in raw if r is not None)
        return _loosened(sum(parts) if parts else None, raw)

    def row_buckets(n):
        """The bucket and the n - 1 before it, those the question's conditions leave out passed
        over (D9, D59: the public QuerySpec defines previous as the row before in time, and
        periods as a count of rows; a day left out is no row, and no 0). Fewer where
        the buckets to read begin."""
        found, at = [], b
        while len(found) < n and at >= begins:
            if left_in(at):
                found.append(at)
            at = shift(at, grain, -1)
        return found

    def previous():
        rows = row_buckets(2)
        return series(of, key, rows[1]) if len(rows) == 2 else None

    if op == "previous":
        # The very value of the row before: an exact one is not made a floating-point number.
        before = previous()
        return before if isinstance(before, Loose | Decimal) else num(before)
    if op == "change_rate":
        raw = [v, previous()]
        now, before = num(raw[0]), num(raw[1])
        return _loosened(None if now is None or not before else (now - before) / before, raw)
    if op == "moving_average":
        # D10: a value only when all n buckets are covered (BEFORE: covered in the reading
        # of 0, not in the reading of NULL).
        window_buckets = row_buckets(d.derive.periods)
        if len(window_buckets) != d.derive.periods:
            return None
        cover = [covers(of, key, x) for x in window_buckets]
        if "ma_counts_calendar" in ctx.data.readings:
            if any(c is None for c in cover):  # the compiler's: n buckets of its calendar
                return None
        elif not all(c is True or (c is None and zero) for c in cover):
            return None
        raw = [v if n == 0 else series(of, key, x) for n, x in enumerate(window_buckets)]
        window = [num(r) for r in raw]
        if any(x is None for x in window):
            # Strict: a window holding a NULL bucket (an average's empty one) is NULL.
            return _loosened(None, raw)
        return _loosened(sum(window) / len(window), raw)
    raise uncovered("derive.op", op)


# ======================================================================================
# D11: compare, per-group n, rank, top/offset, rows shown
# ======================================================================================


class _Reversed(str):
    """A text compared the other way round: a text figure ranked from its highest."""

    def __lt__(self, other: object) -> bool:
        return str.__gt__(self, other)  # type: ignore[operator]


def _rank_key(value: Any, descending: bool) -> tuple:
    """D11: a value's place in the ranking, NULL last. A day or an instant (a min or max
    of a date) ranks by its time, not as a number; a text (a first or last value of a
    text column) as text. A value read several ways ranks by its first (the cut says it
    is loose)."""
    if isinstance(value, Loose):
        value = value.options[0]
    if isinstance(value, datetime):
        value = value.timestamp()
    elif isinstance(value, date):
        value = float(value.toordinal())
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return (0, 0.0, _Reversed(value) if descending else value)
    # Exact values separated by one unit must not become a floating-point tie.
    if isinstance(value, Decimal):
        v = Fraction(value)
    elif isinstance(value, int):
        v = value
    else:
        v = number(value)
    if v is None:
        return (1, 0.0, "")
    return (0, -v if descending else v, "")


def _measure_table(data: Data, m: Measure) -> str:
    """The table a base figure counts rows of ("" for a derived figure or a label)."""
    if m.derive is not None or m.labels is not None:
        return ""
    return _metric(data.snapshot, m.metric).table if m.metric else (m.table or "")


def _condition_columns(c: Any) -> Iterator[tuple[str, str, list[str]]]:
    """D41: the columns a condition on the row reads, its numbers' too, in order."""
    if isinstance(c, Condition):
        yield c.table, c.column, list(c.via)
        return
    for inner in (*c.all_of, *c.any_of, *c.none_of):
        yield from _condition_columns(inner)
    if c.compared is not None:
        yield from _expression_columns(c.compared.expression)
        if c.compared.other is not None:
            yield from _expression_columns(c.compared.other)
    if c.columns is not None:
        for r in (c.columns.column, c.columns.other):
            yield r.table, r.column, list(r.via)
    if c.one_row is not None:
        for name in c.one_row.each:
            yield c.one_row.table, name, list(c.one_row.via)


def _expression_columns(e: contract.Expression) -> Iterator[tuple[str, str, list[str]]]:
    """D41: the columns a number of the row reads, in order: left before right, a case's
    branches each its condition's then its number's, its otherwise last."""
    if e.column is not None:
        yield e.column.table, e.column.column, list(e.column.via)
    elif e.mapped is not None:
        yield e.mapped.table, e.mapped.column, list(e.mapped.via)
    elif e.elapsed is not None:
        yield from ((ref.table, ref.column, list(ref.via)) for ref in _moment_columns(e))
    elif e.case is not None:
        for b in e.case.branches:
            yield from _condition_columns(b.when)
            yield from _expression_columns(b.then)
        if e.case.otherwise is not None:
            yield from _expression_columns(e.case.otherwise)
    else:
        for side in (e.left, e.right, e.sqrt, _rounded_of(e), *_applied_to(e)):
            if side is not None:
                yield from _expression_columns(side)


def _figures_read(data: Data, table: str, measures: list[Measure]) -> Iterator[str]:
    """D41: the columns of `table` its figures read on the row; a parent's column, the
    columns the first join to it leaves from."""
    for m in measures:
        if _measure_table(data, m) != table:
            continue
        target = _metric(data.snapshot, m.metric).target_column if m.metric else m.column
        read = [
            *([(table, target, [])] if target else []),
            *([(table, m.by, [])] if m.by else []),
            *(_expression_columns(m.expression) if m.expression is not None else []),
        ]
        for other, column, via in read:
            if other == table and not via:
                yield column
                continue
            chain = data.path(table, other, via)
            if not chain:
                raise uncovered("top.rows_unreachable", f"{table} -> {other}")
            yield from (mine for mine, _ in chain[0].pairs)


def _rows_picked(data: Data, spec: QuerySpec) -> tuple[QuerySpec, tuple[int, ...] | None]:
    """D41: the spec with the dimensions top.rows adds, and those ties are broken by."""
    asked = spec.top is not None and spec.top.rows
    if spec.top is None and not spec.offset:
        return spec, None
    if spec.over is not None or spec.funnel is not None:
        if asked:
            raise uncovered("top.rows_inner", "rows of an inner query or a funnel")
        return spec, None
    tables = list(dict.fromkeys(t for m in spec.measures if (t := _measure_table(data, m))))
    if len(tables) != 1:
        if asked:
            raise uncovered("top.rows_across", "rows of several tables")
        return spec, None
    table = data.table(tables[0])
    shown = {
        d.column: i
        for i, d in enumerate(spec.dimensions)
        if d.table == table.id
        and d.column
        and not d.via
        and not d.time_grain
        and d.bins is None
        and d.labels is None
        and d.rows_in is None
        and d.given_in is None
    }
    key = list(table.key_columns) if table.key_verified else []
    if not asked and not (key and set(key) <= set(shown)):
        return spec, None
    wanted = key or list(dict.fromkeys([*shown, *_figures_read(data, table.id, spec.measures)]))
    dims = list(spec.dimensions)
    for name in wanted:
        if name in shown:
            continue
        col = data.column(table.id, name)
        shown[name] = len(dims)
        dims.append(Dimension(table=table.id, column=name, label=col.label or name))
    ties = tuple(shown[k] for k in key) if key else tuple(range(len(dims)))
    return spec.model_copy(update={"dimensions": dims}), ties


def _tie_key(value: Any, descending: bool) -> tuple:
    """D41: a key's place among rows tied on the ranked figure, as SQL orders its type
    (a text as text, never as the number it reads as), NULL last."""
    if value is None:
        return (1, 0)
    if isinstance(value, str):
        return (0, _Reversed(value) if descending else value)
    if isinstance(value, datetime):
        v: Any = value.timestamp()
    elif isinstance(value, date):
        v = value.toordinal()
    elif isinstance(value, Decimal):
        v = Fraction(value)
    else:
        v = value
    return (0, -v if descending else v)


def within_place(answer: Answer, values: Sequence[Any]) -> tuple:
    """D11, definition table order.asked: the place of a row's group in a "rank" order
    within a breakdown (Answer.within): labels in their written order (D38, a row of none
    last), ranges in theirs (D21), any other value as SQL orders its type, NULL last; a key
    of who the rows are (D22) by its value, then which identifier it is."""
    found: list[Any] = []
    for i in answer.within:
        value = values[i]
        if answer.within_among:
            among = answer.within_among
            found.append(among.index(value) if value in among else len(among))
        elif answer.within_bins:
            found.append(bin_rank(value))
        elif isinstance(value, Who):
            found += [_tie_key(value.value, False), _tie_key(value.kind, False)]
        else:
            found.append(_tie_key(value, False))
    return tuple(found)


def _ordered_within(answer: Answer, spec: QuerySpec, dims: list[DimRead]) -> None:
    """D11, definition table order.asked: a sort asked by a place counted within a
    breakdown (derive.within) orders the rows by that breakdown first (Answer.within)."""
    assert spec.sort is not None and spec.sort.measure is not None
    if not 0 <= spec.sort.measure < len(spec.measures):
        return
    d = spec.measures[spec.sort.measure].derive
    if d is None or d.op not in RANK_OPS or d.within is None or not 0 <= d.within < len(dims):
        return
    dim = dims[d.within].dim
    answer.within = (d.within,)
    answer.within_among = _labels_written(dim)
    answer.within_bins = dim.bins is not None


def _labels_written(of: Dimension | Measure) -> tuple[str, ...]:
    """D38, D39: a breakdown's labels, or a measure's, in the order written, `otherwise` last,
    each once."""
    if of.labels is None:
        return ()
    written = [b.label for b in of.labels.branches]
    written += [of.labels.otherwise] if of.labels.otherwise is not None else []
    return tuple(dict.fromkeys(written))


def _asked_order(
    spec: QuerySpec, dims: list[DimRead], k: int, come_by: Sequence[int]
) -> list[Asked]:
    """D55: what the rows are ordered by, each once, its first place kept."""

    def breakdown(i: int, descending: bool) -> Asked:
        dim = dims[i].dim
        return Asked(i, descending, among=_labels_written(dim), bins=dim.bins is not None)

    assert spec.sort is not None
    itself = {key.dimension for key in spec.sort.by}
    found: list[Asked] = []
    for key in spec.sort.by:
        if key.dimension is not None:
            found.append(breakdown(key.dimension, key.descending))
            continue
        assert key.measure is not None
        if among := _labels_written(spec.measures[key.measure]):
            found.append(Asked(k + key.measure, key.lowest, among=among, of_groups=True))
            continue
        d = spec.measures[key.measure].derive
        if (
            d is not None
            and d.op in RANK_OPS
            and d.within is not None
            and 0 <= d.within < len(dims)
            and d.within not in itself
        ):
            found.append(breakdown(d.within, False))
        by = come_by[key.measure]
        found.append(Asked(k + key.measure, not key.lowest, figure=True, come_by=by))
    once: dict[int, Asked] = {}
    for asked in found:
        once.setdefault(asked.column, asked)
    return list(once.values())


def asked_place(asked: Asked, value: Any) -> tuple:
    """D55: a value's place in one of what the rows are ordered by, no value last."""
    if asked.figure:
        return _rank_key(at_digits(value, asked.come_by), asked.descending)
    if asked.among or asked.bins:
        if asked.bins:
            unknown, at = bin_rank(value)
        else:
            unknown = value not in asked.among
            at = 0 if unknown else asked.among.index(value)
        return (1, 0) if unknown else (0, -at if asked.descending else at)
    return _tie_key(value.value if isinstance(value, Who) else value, asked.descending)


def _asked_places(order: Sequence[Asked], row: Row) -> tuple:
    return tuple(asked_place(asked, row.values[asked.column]) for asked in order)


def _asked_after(order: Sequence[Asked], column: int, descending: bool) -> Sequence[Asked]:
    """D55: what the question orders by after the figure in `column`, ordered that way."""
    for i, asked in enumerate(order):
        if asked.figure and (asked.column, asked.descending) == (column, descending):
            return order[i + 1 :]
    return ()


def _cut(
    answer: Answer,
    spec: QuerySpec,
    dims: list[DimRead],
    t_i: int | None,
    ties: tuple[int, ...] | None = None,
) -> Answer:
    """D11: compare, n per group, rank and top/offset, the rows shown. A cut inside tied
    values, or among optional rows (D6, D9), can keep several row sets; the answer then
    carries every candidate and the bounds of how many rows are kept. Rows (D41, `ties`)
    tied on the ranked figure are ordered by their key: one cut."""
    k = answer.keys
    rows = answer.rows
    come_by = (*[WHOLE] * k, *answer.come_by)

    def compared(r: Row, at: int) -> Any:
        """D72: a figure of the row as it is compared, where the first n are asked."""
        return at_digits(r.values[at], come_by[at])

    for mc in spec.compare:
        kept = []
        for r in rows:
            both = {_compares(r.values[k:], mc, zero, answer.come_by) for zero in (True, False)}
            if both == {True}:
                kept.append(r)
            elif both == {True, False}:  # an empty cell (D6): the row may or may not stay
                kept.append(Row(r.values, False))
        rows = kept
    answer.candidates = list(rows)
    order: Sequence[Asked] = ()
    graded = {i for i, m in enumerate(spec.measures) if m.labels is not None}
    if spec.sort is not None and (
        spec.sort.then or spec.sort.dimension is not None or spec.sort.measure in graded
    ):
        for key in spec.sort.by:
            if key.measure is not None and not spec.measures:
                raise Undefined("top.no_measure")
            if key.measure is not None and not 0 <= key.measure < len(spec.measures):
                raise Undefined("order.index")
            if key.dimension is not None and not 0 <= key.dimension < len(dims):
                raise Undefined("order.dimension")
        order = _asked_order(spec, dims, k, answer.come_by)
    loose = False
    lo = hi = None
    if spec.top_per_group is not None:
        tpg = spec.top_per_group
        if not (0 <= tpg.dimension < len(dims)) or not (0 <= tpg.measure < len(spec.measures)):
            raise Undefined("top_per_group.index")
        groups: dict[Any, list[Row]] = {}
        for r in rows:
            groups.setdefault(r.values[tpg.dimension], []).append(r)
        kept: list[Row] = []
        lo = hi = 0
        after = _asked_after(order, k + tpg.measure, True)

        def place(r: Row) -> tuple:
            return (_rank_key(compared(r, k + tpg.measure), True), *_asked_places(after, r))

        for members in groups.values():
            read = [k + tpg.measure, *(asked.column for asked in after)]
            if any(isinstance(r.values[i], Loose) for r in members for i in read):
                loose = True  # a value read two ways (D6) ranks two ways
            req = sorted((r for r in members if r.required), key=place)
            kept += req[: tpg.n]
            if len(req) < tpg.n:
                # The group's optional rows (D6) may fill the places its rows leave.
                kept += [r for r in members if not r.required]
            lo += min(tpg.n, len(req))
            hi += min(tpg.n, len(members))
            if len(req) > tpg.n and place(req[tpg.n - 1]) == place(req[tpg.n]):
                loose = True
            if len(members) > len(req) and len(req) < tpg.n:
                loose = True
        rows = kept
        answer.candidates = [r for r in answer.candidates]
    # D11, definition table order.asked: top ranks by top.measure; a sort asked shows the
    # rows by its measure, and ranks them where no top cuts them: the rows after the first n
    # (offset, no top) are after the first n of the order asked, else of the one shown.
    single = spec.sort is not None and not order
    named = [spec.top.measure if spec.top else 0, *([spec.sort.measure] if single else [])]
    if any(spec.measures and not 0 <= m < len(spec.measures) for m in named):
        raise Undefined("order.index")
    if single and not spec.measures:
        raise Undefined("top.no_measure")
    by = k + (spec.top.measure if spec.top else _made_ranks(spec))
    descending = not (spec.top and spec.top.lowest)
    if single and spec.top is None:
        by, descending = k + spec.sort.measure, not spec.sort.lowest
    answer.descending = descending
    placed = bool(order) and spec.top is None  # every row has its place in the order asked
    after = order if placed else _asked_after(order, by, descending)

    def picked(r: Row) -> tuple:
        """What the first n are taken by (every row's place, where no top cuts them)."""
        value = compared(r, by) if spec.top or spec.offset else r.values[by]
        first = () if placed else (_rank_key(value, descending),)
        return (*first, *_asked_places(after, r))

    ranked = sorted([r for r in rows if r.required], key=picked)
    optional = [r for r in rows if not r.required]
    limit = spec.limit if spec.top else contract.ROWS_SHOWN
    ranks = [*([] if placed else [by]), *(asked.column for asked in after)]
    if any(isinstance(r.values[i], Loose) for r in ranked for i in ranks) and (
        spec.top or spec.offset or len(ranked) > limit
    ):
        loose = True  # a value read two ways (D6) ranks two ways
    if spec.top or spec.offset:
        start, stop = spec.offset, spec.offset + limit
        if placed:
            _refuse_shown_cut(order, spec)
        if ties is not None:
            rest = [i for i in range(k) if i not in ties]
            ranked.sort(
                key=lambda r: (
                    *picked(r),
                    *(_tie_key(r.values[i], descending) for i in ties),
                    *(_tie_key(r.values[i], False) for i in rest),
                )
            )
        chosen = ranked[start:stop]
        for edge in (start, stop) if ties is None else ():
            if 0 < edge < len(ranked) and picked(ranked[edge - 1]) == picked(ranked[edge]):
                loose = True
        if optional:
            loose = True
        lo = len(chosen)
        hi = len((ranked + optional)[start:stop])
        rows = chosen
    elif len(ranked) > limit:
        answer.truncated = True
        if t_i is not None and spec.sort is None:
            # The newest buckets; within the oldest bucket kept, the groups in their order
            # (the other keys ascending): a cut that is the same every time.
            others = [i for i in range(k) if i != t_i]
            # By each key's value, NULL last (not as text: 9 before 10, a day before NULL).
            by_group = sorted(
                ranked,
                # The 0 stands in for NULL only, beside another NULL (never a real value).
                key=lambda r: [
                    (r.values[i] is None, r.values[i] if r.values[i] is not None else 0)
                    for i in others
                ],
            )
            by_time = sorted(
                by_group, key=lambda r: (r.values[t_i] is not None, r.values[t_i]), reverse=True
            )
            rows = by_time[:limit]
        else:
            _refuse_shown_cut(order, spec)
            rows = ranked[:limit]
            if picked(ranked[limit - 1]) == picked(ranked[limit]):
                loose = True
        lo = hi = len(rows)
    else:
        if spec.top_per_group is not None and loose:
            rows = ranked + optional
        else:
            rows = ranked + optional
            lo = hi = None
    answer.tied_cut = loose
    answer.count_bounds = (lo, hi) if lo is not None else None
    binned = next((i for i, dr in enumerate(dims) if dr.kind in ("bins", "labels")), None)
    if order:
        answer.order, answer.asked = "asked", tuple(order)
    elif spec.sort is not None:
        # Shown in the order asked: by its measure, whatever the cut ranked by.
        answer.order, answer.ranked = "rank", spec.sort.measure
        answer.descending = not spec.sort.lowest
        shown_by, down = k + spec.sort.measure, answer.descending
        rows = sorted(rows, key=lambda r: _rank_key(r.values[shown_by], down))
        _ordered_within(answer, spec, dims)
        if answer.within:
            # (a stable sort: each group's rows in the place's order, as they were)
            rows = sorted(rows, key=lambda r: within_place(answer, r.values))
    elif t_i is not None:
        answer.order, answer.time_key = "time", t_i
        answer.descending = spec.newest_period_first
    elif binned is not None and not (spec.top or spec.offset) and spec.top_per_group is None:
        answer.order, answer.time_key = "bins", binned  # D21: in the ranges' order
        labels = dims[binned].dim.labels
        if labels is not None:
            # D38: in the labels' order, as written, otherwise last; none after them.
            written = [b.label for b in labels.branches]
            written += [labels.otherwise] if labels.otherwise is not None else []
            answer.order, answer.among = "labels", tuple(dict.fromkeys(written))
    elif dims and spec.top_per_group is None:  # n per group: the order within is not fixed
        answer.order, answer.ranked = "rank", by - k
    answer.rows = rows
    return answer


def _refuse_shown_cut(order: Sequence[Asked], spec: QuerySpec) -> None:
    """D55: rows cut in an order that compares a figure as the answer shows it are not said
    here, where the values are the ones before they are rounded (D44)."""
    followed = any(asked.figure for asked in order[:-1])
    if followed and any(m.decimals is not None for m in spec.measures):
        raise uncovered("order.shown_cut", "cut by a figure as it is shown")


def _made_ranks(spec: QuerySpec) -> int:
    """Definition table order.asked, no order asked: the rows are first by the figure other
    measures make (the first derived one of two, not read along time: a ratio, a
    difference; or of a formula, D47) and no other such one is made of (D58), else by the
    number a list works out of each row beside a value of it (order.computed), else by the
    first measure."""
    made = {}
    for i, m in enumerate(spec.measures):
        d = m.derive
        if d is None or d.op in READ_BACK_OPS or d.op == "running_total":
            continue
        if d.other is not None or d.op == "formula":
            made[i] = _derived_from(d)
    steps = {ref for read in made.values() for ref in read}
    for i in made:
        if i not in steps:
            return i
    # D35: never by a figure over every row, the same in every group.
    first = next((i for i, m in enumerate(spec.measures) if m.overall is None), 0)
    shown = spec.measures[first] if spec.measures else None
    if shown is None or not _every_row_s(shown) or shown.column is None:
        return first
    if shown.aggregation not in ("max", "min"):
        return first
    for i, m in enumerate(spec.measures):
        e = m.expression
        if e is None or m.aggregation != shown.aggregation or not _every_row_s(m):
            continue
        worked_out = (e.op, e.case, e.sqrt, e.applied, e.elapsed, e.rounded)
        if any(x is not None for x in worked_out):
            return i
    return first


def _every_row_s(m: contract.Measure) -> bool:
    """order.computed: a figure of a column or of a number of each row, over every row."""
    return not (m.derive or m.divide_by or m.overall or m.filters or m.rows_in or m.window)


def _group_label(
    values: tuple, labels: contract.Labels, zero: bool, come_by: Sequence[int]
) -> str | None:
    """D39: the label of the first branch whose figures' condition holds, else otherwise."""
    return next(
        (b.label for b in labels.branches if _group_holds(values, b.when, zero, come_by)),
        labels.otherwise,
    )


def _group_holds(values: tuple, c: Written, zero: bool, come_by: Sequence[int]) -> bool:
    """D39: a group's figures compared as compare keeps groups (one of no value holds no
    comparison), every one of a group's (all_of), any (any_of) or none (none_of)."""
    assert isinstance(c, contract.ConditionTree)
    if c.figure is not None:
        return _compares(values, c.figure, zero, come_by)
    held = [_group_holds(values, x, zero, come_by) for x in c.items]
    if c.all_of:
        return all(held)
    if c.any_of:
        return any(held)
    return not any(held)


def _compares(
    values: tuple, mc: contract.MeasureCompare, zero: bool, come_by: Sequence[int]
) -> bool:
    """D11: a group's figure compared with a number or another of its figures, by D72."""

    def read(at: int) -> Any:
        if not (0 <= at < len(values)):
            raise Undefined("compare.index")
        v = values[at]
        return (v.options[0] if zero else v.options[1]) if isinstance(v, Loose) else v

    a, of_a = read(mc.measure), come_by[mc.measure]
    if mc.other is not None:
        b, of_b = read(mc.other), come_by[mc.other]
    elif mc.value is not None:
        b, of_b = _written(mc.value), DECIMAL
    else:
        raise Undefined("compare.value")
    if a is None or b is None:
        return False
    a, b = _compared_as(
        *(v if isinstance(v, int | Decimal) else float(v) for v in (a, b)), of_a, of_b
    )
    return {
        "=": a == b,
        "!=": a != b,
        ">": a > b,
        ">=": a >= b,
        "<": a < b,
        "<=": a <= b,
    }[mc.op]


# ======================================================================================
# Funnel (D7)
# ======================================================================================


def _normalised(table: str, conditions: list[Condition]) -> tuple[str, frozenset]:
    """D7 (R1): a step's condition set as written alike: `=` of a list is `in`, `!=` of a
    list is `not in`, one value is a list of one, values sorted."""
    out = set()
    for c in conditions:
        op, value = c.op, c.value
        if op in ("=", "in", "!=", "not in"):
            op = "in" if op in ("=", "in") else "not in"
            value = tuple(sorted(set(value if isinstance(value, list) else [value])))
        elif isinstance(value, list):
            value = tuple(value)
        out.add((c.table, c.column, op, value))
    return table, frozenset(out)


def known_apart(data: Data, one: tuple[str, str], other: tuple[str, str]) -> bool:
    """D7 (definition table funnel.subject): two columns, each known alone to name the rows of
    one table, that name them by different columns of it and by none alike: a code of a
    customer's is never an id of theirs. Not where the two were measured to hold the same."""
    names: list[set[tuple[str, str]]] = [set(), set()]
    for j in data.snapshot.joins:
        for at, (table, column) in enumerate((one, other)):
            if j.child_table == table and not j.parent_conditions and len(j.pairs) == 1:
                [(child, parent)] = j.pairs
                if child == column:
                    names[at].add((j.parent_table, parent))
    if one == other or names[0] & names[1]:
        return False
    for d in data.snapshot.shared_domains:
        if {(d.table, d.column), (d.other_table, d.other_column)} == {one, other}:
            return False
    return bool({t for t, _ in names[0]} & {t for t, _ in names[1]})


def funnel_answer(ctx: Context) -> Answer:
    """Per subject, step by step: the first row matching the step after the row that
    reached the step before (§5.1, D7). Rules first; the period keeps the steps' rows."""
    data, spec, fun = ctx.data, ctx.spec, ctx.spec.funnel
    readings = data.readings
    if spec.measures or spec.dimensions:
        raise Undefined("funnel.fields", "measures or dimensions beside a funnel")
    if spec.rows_in or spec.top or spec.top_per_group or spec.compare:
        raise Undefined("funnel.fields", "conditions a funnel does not read")
    if spec.offset:
        raise Undefined("funnel.fields", "offset")
    read: list[tuple[str, str, str]] = []  # each step's table, subject and time
    for s in fun.steps:
        table = s.table or fun.table
        subject = s.subject or fun.subject
        time = s.time or (fun.time if table == fun.table else None)
        if time is None:
            raise Undefined("funnel.step_time", f"{s.label}: a step of another table")
        data.column(table, subject)
        data.column(table, time)
        for c in s.filters:
            if not data.reaches(table, c.table, c.via):
                raise Undefined("funnel.step_filter", c.table)
        read.append((table, subject, time))
    for n, (table, subject, _) in enumerate(read):
        for before, other, _ in read[:n]:
            if known_apart(data, (before, other), (table, subject)):
                said = f"{before}.{other}, {table}.{subject}"
                raise Undefined("funnel.step_subject", said)
    # D7: a question's condition narrows the rows of its step table; elsewhere it asks
    # nothing a funnel reads.
    tables = {t for t, _, _ in read}
    for c in spec.filters:
        if c.table not in tables:
            raise Undefined("funnel.filter_table", c.table)
    if spec.period is not None and spec.period.column is not None:
        ref = spec.period.column
        if all((ref.table, ref.column) != (t, time) for t, _, time in read):
            raise Undefined("period.column_unused", f"{ref.table}.{ref.column}")
    kept: dict[str, list[tuple[int, dict]]] = {}
    said = set()  # D71
    for table in tables if ctx.period is None else ():
        asked = [c for c in spec.filters if c.table == table]
        steps = [s.filters for (t, _, _), s in zip(read, fun.steps, strict=True) if t == table]
        _refuse_past_the_data(data, table, [[*asked, *own] for own in steps])
        if _days_are_said(data, table, asked, steps):
            said.add(table)
    if said and any(_one_day_alone(data.table(t)) for t in tables - said):
        raise uncovered("days.said_some", "a step table of the newest day beside another")
    for table in tables:
        times = {time for t, _, time in read if t == table}
        by = frozenset(data.table(table).temporal_partition_keys if table in said else ())
        rows = pinned_rows(data, table, next(iter(times)) if ctx.period else None, by)
        kept[table] = [
            (i, r)
            for i, r in enumerate(rows)
            if kept_by_rules(data, table, r)
            and all(condition_holds(data, table, r, c) for c in spec.filters if c.table == table)
        ]
    written = [_normalised(t, s.filters) for (t, _, _), s in zip(read, fun.steps, strict=True)]
    repeats = [[j for j in range(n) if written[j] == written[n]] for n in range(len(written))]
    # Each step's rows by subject, in time order then by row identity: what the steps read
    # of the table (subjects, times, the steps' conditions' columns) in its column order.
    stepped: dict[str, set[str]] = {}
    for (table, subject, time), step in zip(read, fun.steps, strict=True):
        own = {c.column for c in step.filters if c.table == table}
        stepped.setdefault(table, set()).update({subject, time, *own})
    per_step: list[dict[str, list[tuple[datetime, tuple, int, dict]]]] = []
    by_day: list[bool] = []
    for (table, subject, time), step in zip(read, fun.steps, strict=True):
        t = data.table(table)
        identity = [c.name for c in t.columns if c.name in stepped[table]]
        by_day.append(data.column(table, time).type.lower() == "date")
        seq: dict[str, list] = {}
        for i, r in kept[table]:
            who, moment = r.get(subject), instant(r.get(time))
            if who is None or moment is None:
                continue
            if ctx.period is not None and not ctx.period.holds(moment.date()):
                continue
            if not all(condition_holds(data, table, r, c) for c in step.filters):
                continue
            ident = tuple((r.get(c) is None, r.get(c)) for c in identity)  # typed, NULL last
            seq.setdefault(str(who), []).append((moment, ident, i, r))
        per_step.append(seq)
    reached = [0] * len(fun.steps)
    for who in per_step[0]:
        after: datetime | None = None
        used: set[tuple[str, int]] = set()
        moments: list[datetime] = []
        for n in range(len(fun.steps)):
            table = read[n][0]
            again = max((moments[j] for j in repeats[n]), default=None)
            if "funnel_repeat_at_or_after" in readings:
                again = None
            candidates = []
            for moment, ident, i, _ in per_step[n].get(who, []):
                if after is not None and n and by_day[n]:
                    # A step written as a day is reached on the day of the step before,
                    # whatever the step before is written as (C9: DATE steps compare by
                    # date); a repeat of it is still strictly later: another day.
                    if moment.date() < after.date():
                        continue
                    moment = max(moment, after)
                elif after is not None and moment < after:
                    continue
                if "funnel_reuse" in readings:
                    strict = n > 0 and fun.steps[n].filters == fun.steps[n - 1].filters
                    if strict and moment == after:
                        continue
                else:
                    # Of a step written as a day by the day: a step of another table between
                    # the two lifts the moment of a row of that same day, and not its day.
                    same_day = by_day[n] and again is not None and moment.date() == again.date()
                    if (table, i) in used or (again is not None and moment <= again) or same_day:
                        continue
                candidates.append((moment, ident, i))
            if not candidates:
                break
            moment, _, i = min(candidates)
            reached[n] += 1
            after = moment
            moments.append(moment)
            used.add((table, i))
    first = reached[0]
    out = [
        Row((n + 1, s.label, reached[n], (reached[n] / first) if first else None))
        for n, s in enumerate(fun.steps)
    ]
    return Answer(["단계", "이름", "대상", "비율"], 1, out, order="steps", shape="funnel")
