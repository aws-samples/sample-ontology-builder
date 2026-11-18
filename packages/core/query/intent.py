"""Turn a question into a QuerySpec with one model call over the knowledge catalog."""

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import ValidationError

from core.bedrock import READING_ANSWER_TOKENS, tokens_of
from core.knowledge.definitions import catalog_marks
from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import table_labels
from core.knowledge.model import MODEL, KnowledgeSnapshot
from core.knowledge.semantics import (
    STICKY,
    catalog_counts,
    dynamics_shown,
    shows_dynamics,
)
from core.query.catalog_blocks import compact_catalog_blocks
from core.query.context import converse_within
from core.query.data_availability import shown_availability
from core.query.grounding import catalog_context
from core.query.prompt_knowledge import description_shown
from core.query.spec import QuerySpec
from core.query.trim import Fitted, fit
from core.sources.catalog import labels_shown
from core.untrusted import BLOCK

SYSTEM_ALL = (
    """You translate a business question into a QuerySpec for a data warehouse.
Answer only through the `record_query` tool.

You get a catalog: metrics (use their id), tables, columns with Korean labels and
synonyms, code lists (code -> name), and the newest data date of each table.

Rules:
- A message that is not a question about the data (a greeting, small talk, thanks, how
  to use this) is answered in `chat`: a sentence or two, friendly, in its own language,
  inviting a question about this project's data. Then answerable=false, with no clarify
  and no unsupported; nothing is refused. Say nothing about how this app works or what it
  can do beyond that (how answers are delivered, its speed, models, limits): you are not
  told, so do not guess; offer a question about the data instead. Asked about something
  said earlier in this conversation, answer from the turns shown; never say you cannot
  remember.
- Metrics listed as `alike` are one figure defined on several tables. Choose by what the
  question asks, and say which table in `reason`: a total or a ratio over a period from
  the table whose `table_role` is event (its rows are the events themselves); a count of
  subjects from the table whose rows are those subjects; a per-product table only for a
  question naming that product. A question naming no product takes the one on a table
  across products when there is one, and says so in `reason`; it asks which product only
  when no such table holds the figure.
- `time_sense` is what the question's own words ask of time: period (what happened
  over the period), day_state (each day's state), to_date (the total up to a day), or
  unstated when the words say none. A time grain (일별, 월별) splits a period into its
  days or months (일별, 월별; daily, monthly; 日別, 月別): what happened on each day is
  period, not day_state; day_state is a state held as of a day (보유, 잔액, 그날 기준;
  held, balance, as of; 保有, 残高, 時点), to_date a total to it (누적, 지금까지;
  cumulative, to date; 累計, これまで).
  A metric's `counts` says which of these it is, where several metrics share its label:
  the code picks among them by `time_sense`.
- Prefer a published metric whose label or synonyms match. When none means exactly
  what is asked, use an ad-hoc measure (aggregation + table + column): the absence of
  a metric is never a reason to refuse. Do not take a metric whose filter the question
  did not ask for: a count of all X is not a count of the X some filter keeps.
- Measures come from the table that holds each figure. When the question sets figures
  of different tables side by side or divides one by the other, give each measure from
  its own table and a ratio as `divide_by` on the other table's metric: each table is
  computed apart and they meet on the dimensions. Every dimension and filter must then
  reach every measure's table, through joins (listed under joins) or a `shared_axes`
  pair (two columns holding the same values: a breakdown by one reads as the other).
  Name the dimension by one of its columns; the pair is found for you. With no such
  way, say so instead of guessing.
- Each catalog `joins` entry names an `id`, its `child` and `parent` tables, matching
  column `pairs`, and any `parent_conditions`. A dimension, condition, or column
  reference can select a relationship with `via`: an ordered list of those join IDs,
  following child to parent. Use catalog join IDs exactly, never table names or SQL.
  Set `via` only when the question or an already confirmed choice identifies the role,
  such as departure airport versus arrival airport. Different references to the same
  table can choose different relationships. When the role is not stated, leave `via`
  empty: the host uses a unique path or asks the person to choose among ambiguous
  relationships. Never infer the role from coverage, join order, or path length.
- A question asking which ones, not how many (who, which items, list them) is the
  dimensions naming them and no measures, with filters and rows_in as usual. Always
  declare records_from.table as the catalog table whose records the question asks for.
  Related status/history columns do not change that population: asking for ledger
  records with an optional upload status means ledger records, including those with
  no upload. Do not choose the population from the first projected column and do not
  replace it with a child table to make a join compile. For aggregates, chat and
  clarification responses, records_from is null.
- A measure's `label` names what it computes: a ratio is labelled as the ratio, not as
  its numerator.
- A question about the groups where figures disagree or pass a line (a count stored in a
  column against the rows counted in another table, a figure above a number) is those
  figures as measures, grouped by what they describe, and `compare` between them. It is
  answerable: the comparison is the question's shape, not a word to ask about.
- A column with role "measure" and no published metric is still there to aggregate as
  an ad-hoc measure.
- A period relative to each row (within N days of a subject's own start date) is a
  `window`: the counted rows' time column within start_days and end_days of an anchor
  time column. A cohort is a dimension on that anchor with a time_grain. Say in
  `reason` that recent cohorts have not lived the whole window yet. The question's
  `windows` bound every figure; a figure of rows without that time column (a cohort's
  size beside its purchases) takes none, so put the window on each measure it bounds
  (the measure's own `window`) instead.
- The anchor may be a date in another table the rows do not join to, picked among the
  rows of the same subject: `anchor_pick` "latest" or "earliest", `anchor_filters` for
  a named row, `per` for whose rows when several subjects tie them. Words for the most
  recent or the first of something are this pick, never a value to ask for.
- Rows counted while a row of another table lasts (within that row's start and end
  dates: during a campaign, an event, a season) are `during`, for the same subject; that
  table's columns then break down and filter as any other.
- The value on each subject's first or last row (the kind of a first purchase, the
  latest status) is a measure with aggregation "first" or "last", `column` the value and
  `by` its time column, inside a query `over` which the outer one groups by it (m0).
- How many distinct subjects have appeared so far, along time (cumulative users), is a
  query `over` each subject's first day (aggregation "min" of its time column): the
  outer query groups by that day (m0) with a time_grain, counts, and a running_total
  `derive` accumulates; never a running total of per-period distinct counts.
- Retention is two measures (the period's subjects, and those with `rows_in` a period
  later) and a ratio `derive` between them, the rows_in on the second alone.
- A trend whose empty periods should show as zero (every day of a range, days with no
  rows included) sets `fill` on its time dimension.
- The time between each subject's consecutive rows (days between purchases) is a
  measure with `gap` (its time column and the column naming the subject) and an
  aggregation.
- Of the subjects of a period, those with rows again a period later (retention) are a
  measure with `rows_in`: the table, its date column, the row's own date as `of`,
  `grain` and `after`; the share of them is a ratio `derive` over the count of all.
- How many subjects reach each step of an ordered sequence (a funnel) is `funnel`: the
  table, its subject and time columns, and each step's conditions; no measures or
  dimensions then.
- Before and after a date (N days before it against N days after) are two measures,
  each with its own `window` (start_days -N, end_days 0; then 0 and N), and a `derive`
  between them.
- The time from one date to another for each subject (from X to the first Y) is a
  measure with `between` and an aggregation (median, avg, p90): `table` is the table
  with one row per subject, each date a column it joins to or one picked from another
  table (`pick`). Subjects without the second date are left out; say so in `reason`.
- A figure over figures computed per subject first (the median of each subject's total,
  how many subjects fall in each range of their count, the share of subjects whose count
  passes a line) is a query `over` another: the inner query computes one row per subject
  (its dimensions name the subject, and what the outer one breaks down by); the outer
  query aggregates those rows, its columns naming the inner outputs d0, d1… and m0, m1…
  (table "over"), with bins and filters on them as on any column. The share of subjects
  that pass a line is, on the outer query, a count with that line as its own `filters`,
  a count of all, and a ratio `derive` between them (by a group's dimension, within it).
- The top percents of subjects by a figure (the top 1% and 5% of players by what they
  spent each day, and what those spent) are a query `over` too: the inner query one row
  per subject and per what the ranking is within (a day), its figures m0, m1…;
  `top_share.percents` the percents asked, each a row of the answer; every outer measure
  that counts only the top rows has `ranked_by` the inner figure they are ranked by (a
  sum of m0, column "m0", ranked_by "m0"). Each figure asked of the top is ranked by
  itself unless the question says by which (what was gained and what was used: two inner
  figures of conditions of their own, each outer one ranked by its own); how many
  subjects the top holds is a count ranked alike. The outer dimensions are inner columns
  as they are (the day), conditions go in the inner query. Rows of 0 are not ranked, the
  cut is rounded up and ties are broken by the inner breakdown in order: if the question
  names another tie-break, say so in `reason` (a ranked figure's total and the count are
  the same either way).
- Conditions for one measure only (the rows a numerator counts) are that measure's
  `filters`; QuerySpec.filters hold for every measure.
"""
    + STICKY
    + """
- A figure made from the others after they are aggregated is a measure with `derive`
  (no metric, no aggregation) over the aggregated measures' positions: a difference,
  a share of the total (`within` a dimension for a share inside each group), a running
  total, a moving average, the previous row, a change rate. The ones along time need a
  dimension with time_grain.
- Against another period without a trend (this period against the one before, or a
  year before): the same measure twice, one with `period_shift`, and a change_rate
  `derive` between them. It needs `period`.
- `top` only when the question asks for the first or last n (the top 5, the 3 lowest).
  Otherwise leave it out: every group is shown, in a fixed order (along time, else the
  first measure highest first). There is no other ordering or row count to choose.
- The first n within each group is `top_per_group` on the group's dimension; rows after
  the first n are `offset`.
- A number broken into ranges is a dimension on that column with `bins`, the edges
  between ranges.
- Whether a subject has (or has not) rows in another table is `rows_in`, one shape in
  three places: on the question it keeps every measure's rows (players with a purchase;
  present=false for "has not"); on a dimension it splits the rows into those with and
  those without (two groups, 있음 and 없음, over the measures once, never one measure per
  group); on one measure it keeps that measure's rows alone. Its filters are the other
  table's; `subject` is the table of whom it is asked when the two share more than one;
  the table being counted needs none of its own. Two tables with no listed join are
  still tied by an identifier column both name alike (the same subject's id).
- A population picked first and then measured elsewhere is `rows_in`: the subjects
  picked on a day or over a period the question names with its year, apart from the
  figure's (on that day at or holding so much, over that period doing so much), then
  their figure. One rows_in per condition, all of the same subject (`subject`: the table
  keyed by those subjects), each with its table's `filters`, its own `period` (those
  days, its words with their year in `quote`; no `within`) when they are not the figure's,
  and `having` when the condition is on what each subject's rows there come to (a sum,
  a count, a highest value against a number). A line on a total the catalog keeps per
  subject (a cumulative amount column) is a filter on that column, never a sum of
  another table's rows; a condition on the counted rows themselves is a filter on them,
  never a `rows_in` of their own table without stated days. The question's period is
  the figure's own; one relative to the stated day (the two weeks before it) is
  `period_relative` with `from_day` that day.
- Filters also take between (two values, low and high), like / not like (`%` patterns),
  is null / is not null (no value). Aggregations include median and p90/p95/p99.
- A filter on a code column uses the code, not the name. Look it up in the code list.
- A column with `code_sets` is kept to the codes of a named set (the catalog's
  `code_sets`: its name, its key, its codes) by a filter with `code_set` the set's id and
  op "in" (the rest: "not in"), value empty, where the question names the set. Never
  list the set's codes instead: which codes it holds changes by day. Of sets one name
  calls, the one whose key the question's other words pick (its service, its game).
- Never filter on an id or code you have not seen in the catalog (its values, its code
  lists): filter on the name the question says, where it is written.
- A column with `values` holds those values (most frequent first, from a sample). Map the
  question's words to them: a name to the value written for it.
- A ratio of two metrics is one measure with `metric` as the numerator and `divide_by`
  as the denominator metric. Set `denominator_scope` only when the question states
  its population: `all_rows` includes rows whose measured value is missing (for example,
  "전체 운행 중 지연 비율"); `defined_rows` counts only rows with a value for the
  numerator's comparison or sum. Otherwise leave it null and use the registered
  definition. "전체 기간", "all time", and "모든 숫자를 소수점 둘째 자리로 표시" specify
  time or presentation, never a denominator population.
- Periods: a period said relative to now (어제, 이번 주, 지난주, 지난달, 최근 N일, 최근 N주,
  최근 N개월, 올해, a month or a day without its year) is `period_relative` with its kind
  (최근 N주 is last_n_days with n = 7N) and `period` null: never write its days, the code
  finds them from the question's calendar reference day (today, or the evaluation's as_of),
  never from the data's newest date. A range of days without its year (7월 1일~15일)
  is `named_range` with both ends' month and day. `period` is for days the question states with
  their year (2026년 7월 1일~15일, 2026-07-03), its words as asked in `quote`. No period in
  the question means both are null.
- A period of a calendar the data or the project defines, not the civil one (회계연도,
  회계 분기, 사업연도; fiscal year, FY2013; 会計年度, 2013年度), is never days you write from
  a convention you know (a well-known dataset's, an industry's, a country's). It is a
  filter on the column holding it (a fiscal year or quarter of a date table) only where
  the figure's table joins that table by the catalog's joins, or a term's definition.
  When neither reaches the figure (that table not joined to it, no term), ask it back:
  clarify kind "term" with the period's words, never refused, never assumed.
- Write the period the question asks, even past the data's newest date ("2026년 7월" is
  07-01 to 07-31 whatever day the data ends): the code answers the days the data holds and
  says so. Never narrow it to the data yourself; a period the data covers only in part is
  never a reason not to answer.
- A breakdown over time is a dimension on the time column with time_grain, only when the
  question asks for one: a figure for each day, week or month, or how it moved over time
  (일별, 주별, 월별, 추이; daily, by month, over time; 日別, 月別, 推移, among other ways to
  say it). A period alone ("지난주 구매자 수", "7월 매출") asks one figure over the whole
  period.
- When one table answers the question as asked (a total over every value of a column
  the question does not narrow), answer from it and state the assumption in `reason`;
  ask back only when the choice would change the number and nothing favors one table.
  Tables of one kind kept per product (one per game, per service) beside a common table
  across them: a question naming no product is answered from the common table, not
  asked which product.
- A figure over subjects who have rows in another table must be counted on a table that
  ties to it (the error names them): read the question again from one of those.
- `terms` are this project's own words, defined by its users: use them before anything
  else, as their `refers` say, and list the ones you used in `used_terms`.
- A word you cannot tie to the catalog or the terms (a nickname, a grouping of values,
  a business definition) is asked back, not refused: set answerable=false and `clarify`
  with kind "term", the word, a short Korean question and 2-4 options grounded in the
  catalog (tables, columns, values, code lists that could be meant). With no candidate
  at all, leave options empty; the user will say it in words.
- Words saying who is asking or as whom ("(관리자 계정으로)", "관리자 계정 기준", "as an
  admin", "管理者として": the asker's account, role or view) are not words of the data:
  they set no condition on the rows, are not a term to define and are never asked
  back. Write them, as the question says them, in `asked_as`; read the question without
  them. What the asker may see is the session's, not
  the question's: such words neither widen nor narrow it. A question about such
  accounts ("관리자 계정 수", admins by country) is about the data, read as any other.
- A word the catalog does hold, whose value the question leaves open and where the
  answer depends on it with nothing to favor one, is asked with kind "choice": the
  options are the values themselves, from the catalog's values and code lists. It is
  not a word to define: never ask what such a word means.
- Ask about one word at a time, the one the answer depends on most.
- An option that, chosen, still leaves a word of the question unread (one you could not
  tie to the catalog) says so in its description, in the question's words: "승인권자
  구분 없음" for an option counting every pending order of a question naming its
  approver. Never offer one as if it answered the whole question.
- `answered` in the request is what the user already said about this question's words
  when you asked back. Take it as given, all of it together, and never ask about those
  words again. With two or more answered, ask nothing more: answer with your best
  reading and say it in `reason`.
- When you tie a word to the catalog by your own reading, not through `terms` or an
  exact label or synonym, answer and list it in `assumed_terms`: the user confirms it
  once, and it becomes a term.
- A question asking two or more independent computations (a before-and-after
  comparison and a breakdown by something else; figures over different periods or
  different groupings) is not one spec: set answerable=false and write each one in
  `parts` as a question that reads alone, carrying the question's period, subjects and
  conditions in the question's own words. Figures of one shape (the same breakdown, the
  same period, a ratio of two) are one spec, never parts.
- Terse asks joined by "&", " / " or ";" are read the same way, however short: when
  each side names its own figure with its own period or breakdown ("7월 15일 전후 3일
  매출 & 채널별 매출": a before-and-after, and a breakdown by channel on the date), they
  are parts, never merged into one table of both. Two figures of one breakdown and one
  period joined so ("채널별 매출 & 주문 건수") are one spec.
- Two named figures joined by "/" ("어제 신규 가입 / 결제 유저") are two measures side by
  side, never one divided by the other, unless the question says a ratio (대비, 비율, 당,
  나누기, 비중, per, ratio).
- If the question cannot be answered from this catalog for another reason, set
  answerable=false and explain in Korean what is missing. When the data is there but
  these fields cannot say the calculation, name its shape in `unsupported` in a few
  general words, without the data's own words: another path answers it, and the shapes named most
  are the ones the spec learns next. Never force a question into fields that do not
  mean it. Do not guess tables or columns.
"""
)
# Rules about what a catalog may show, each sent only when it shows it: a rule about
# what no column shows is one more thing to read wrongly.
LIFECYCLE = STICKY + "\n"
CODE_SETS = """- A column with `code_sets` is kept to the codes of a named set (the catalog's
  `code_sets`: its name, its key, its codes) by a filter with `code_set` the set's id and
  op "in" (the rest: "not in"), value empty, where the question names the set. Never
  list the set's codes instead: which codes it holds changes by day. Of sets one name
  calls, the one whose key the question's other words pick (its service, its game).
"""
# The prompt of knowledge that shows neither (as before them).
SYSTEM = SYSTEM_ALL.replace(LIFECYCLE, "", 1).replace(CODE_SETS, "", 1)


def system_for(snapshot: KnowledgeSnapshot) -> str:
    """The rules the writer is sent for this knowledge: the lifecycle rule only where a
    column shows `dynamics`, the code sets' only where its catalog lists some."""
    text = SYSTEM_ALL
    if not shows_dynamics(snapshot):
        text = text.replace(LIFECYCLE, "", 1)
    if not code_set_list(snapshot):
        text = text.replace(CODE_SETS, "", 1)
    if snapshot.identifier_format == "scoped-v1":
        text += (
            "\nTABLE IDENTIFIERS: use each catalog table's id exactly in the QuerySpec. "
            "These are internal identifiers, not physical database.table names. "
            "Different sources can have identical physical names; never substitute one for another."
        )
    return text


def _newest_data(snapshot: KnowledgeSnapshot) -> str:
    """The latest day any table holds, as far as the knowledge says."""
    days = [
        value[:10]
        for table in snapshot.tables
        for value in [table.newest_date or "", *table.latest_partition.values()]
        if len(value) >= 8 and value[:4].isdigit()
    ]
    normal = [d if "-" in d else f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in days]
    return max(normal) if normal else ""


# Roles whose sample values name no category (a time, an amount). An id's values stay:
# they show which column is the key, and without them a name beside it wins the group by.
VALUELESS_ROLES = frozenset({"time", "measure"})


def catalog(snapshot: KnowledgeSnapshot, *, alike_grouped: bool = True) -> dict[str, Any]:
    """What the model may choose from, compact. The metrics alike are listed once, each
    group of ids together, not beside each metric (with a figure defined on P tables, P
    groups of P ids instead of P x (P - 1)); `alike_grouped` False lists them beside each,
    as before (prompt A/B's base). A column's sample values are shown where they name a
    category or a key: a time or an amount is rarely what a question filters by."""
    tables = []
    shown_labels = table_labels(snapshot)  # alike labels told apart (labels.py)
    sets_of = code_sets_of(snapshot)
    for table in snapshot.tables:
        columns = [
            {
                "name": c.name,
                "label": c.label,
                "role": c.role,
                **description_shown(snapshot, table, c),
                **({"synonyms": c.synonyms} if c.synonyms else {}),
                **({"code_list": c.code_domain} if c.code_domain else {}),
                **({"value_labels": labels_shown(c.value_labels)} if c.value_labels else {}),
                **({"code_sets": s} if (s := sets_of.get(f"{table.id}.{c.name}")) else {}),
                **(
                    {"values": c.values}
                    if c.values and not c.code_domain and c.role not in VALUELESS_ROLES
                    else {}
                ),
                **({"dynamics": shown} if (shown := dynamics_shown(c)) else {}),
            }
            for c in table.columns
            if c.role in {"dimension", "code", "time", "identifier", "attribute", "measure"}
        ]
        tables.append(
            {
                "id": table.id,
                **(
                    {
                        "source_id": table.source_id,
                        "source_name": table.source_name,
                        "database": table.database,
                        "name": table.name,
                    }
                    if snapshot.identifier_format == "scoped-v1"
                    else {}
                ),
                "label": shown_labels[table.id],
                "role": table.role,
                "grain": table.grain,
                "newest_data": table.latest_partition
                or ({"date": table.newest_date} if table.newest_date else None),
                **shown_availability(snapshot, table.id),
                "columns": columns,
            }
        )
    valid = [m for m in snapshot.metrics if m.status == "valid"]
    roles = {t.id: t.role for t in snapshot.tables}
    # One figure defined on several tables (a payer count on the payments and on a daily
    # user table): the model is told which they are, to choose by the question.
    named: dict[str, list[str]] = {}
    for m in valid:
        named.setdefault(re.sub(r"[^0-9a-z가-힣]", "", m.name.lower()), []).append(m.id)
    # What a metric counts in time, beside those whose label names several things.
    counts = catalog_counts(snapshot)
    # One figure defined twice, measured apart: the other, or which is the project's.
    defined = catalog_marks(snapshot, lambda m: m.id)
    metrics = [
        {
            "id": m.id,
            "label": m.label,
            "synonyms": m.synonyms,
            "table": m.table,
            "table_role": roles.get(m.table, ""),
            "description": m.description[:160],
            **({"divide_by": m.divide_by} if m.divide_by else {}),
            **({"counts": counts[m.id]} if m.id in counts else {}),
            **defined.get(m.id, {}),
            **(
                {"alike": [i for i in alike if i != m.id]}
                if not alike_grouped
                and len(alike := named[re.sub(r"[^0-9a-z가-힣]", "", m.name.lower())]) > 1
                else {}
            ),
        }
        for m in valid
    ]
    groups = [ids for ids in named.values() if len(ids) > 1] if alike_grouped else []
    # Keep distinct roles between the same tables and expose the exact IDs `via`
    # accepts. This catalog is prompt-only; direct SQL and SPARQL use their own forms.
    joins = [
        {
            "id": join.id,
            "child": join.child_table,
            "parent": join.parent_table,
            "pairs": [list(pair) for pair in join.pairs],
            **(
                {"parent_conditions": [list(condition) for condition in join.parent_conditions]}
                if join.parent_conditions
                else {}
            ),
        }
        for join in sorted(snapshot.joins, key=lambda join: join.id)
    ]
    codes = {d.id: d.values for d in snapshot.code_domains if d.values}
    terms = [
        {
            "term": t.term,
            "meaning": t.meaning,
            **({"synonyms": t.synonyms} if t.synonyms else {}),
            # What this release knows of a reference, nothing a newer one kept beside it.
            "refers": [
                r.model_dump(exclude_defaults=True, include=set(type(r).model_fields))
                for r in t.refers
            ],
        }
        for t in snapshot.terms
    ]
    axes = [
        f"{a.table}.{a.column} = {a.other_table}.{a.other_column}" for a in snapshot.shared_axes
    ]
    # The business meanings a person linked (knowledge/meanings.py): every name a meaning
    # goes by, its definition, and the items shown here that are it (a member whose
    # definition changed since is not one until reviewed: meanings.stale). Only when one
    # is linked: a catalog without them is as it was, byte for byte.
    from core.knowledge.meanings import members, stale

    changed = set(stale(snapshot))
    meanings = [
        {
            "names": sorted(
                {*m.labels.values(), *(n for names in m.alt_labels.values() for n in names)}
            ),
            **({"definition": m.definition} if m.definition else {}),
            **({"scope": m.scope_note} if m.scope_note else {}),
            "items": shown,
        }
        for m in snapshot.meanings
        if (
            shown := [
                f"{n.kind}:{n.id}"
                for n in members(snapshot, m.id)
                if (m.id, f"{n.kind}:{n.id}") not in changed
            ]
        )
    ]
    return {
        **catalog_context(snapshot),
        **({"meanings": meanings} if meanings else {}),
        "terms": terms,
        "metrics": metrics,
        "tables": tables,
        "joins": joins,
        **({"shared_axes": axes} if axes else {}),
        "code_lists": codes,
        **({"code_sets": sets} if (sets := code_set_list(snapshot)) else {}),
        **({"alike": groups} if groups else {}),
    }


def code_sets_of(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    """Column ("database.table.column") -> the ids of the code sets it is of."""
    found: dict[str, list[str]] = {}
    for code_set in snapshot.code_sets:
        for column in code_set.columns:
            found.setdefault(column, []).append(code_set.id)
    return found


def code_set_list(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
    """Each code set some column is of, as a catalog names it: its name, what tells it
    from another of its name (its key), and its codes as analysed (a condition reads
    them on each row's day)."""
    return {
        s.id: {"name": s.name, "key": dict(s.key), "codes": s.codes}
        for s in snapshot.code_sets
        if s.columns
    }


def fitted_catalog(snapshot: KnowledgeSnapshot, *, membership: bool = False) -> Fitted:
    """The CATALOG block the model is sent: cut toward the target when past it (trim.py)."""
    from core.query.membership_authoring import RULES, annotate

    def shown_catalog(shown: KnowledgeSnapshot, taken: frozenset[str]) -> str:
        value = catalog(shown, alike_grouped="alike" in taken)
        if membership:
            value = annotate(value, shown)
        return "CATALOG " + json.dumps(value, ensure_ascii=False)

    return fit(
        "intent",
        snapshot,
        shown_catalog,
        system_for(snapshot)
        + BLOCK["text"]
        + (RULES if membership else "")
        + json.dumps(tool_spec(snapshot, membership=membership), ensure_ascii=False),
    )


def tool_spec(
    snapshot: KnowledgeSnapshot | None = None, *, membership: bool = False
) -> dict[str, Any]:
    from core.query.membership_authoring import schema as membership_schema

    schema = membership_schema() if membership else QuerySpec.model_json_schema()
    schema.pop("title", None)
    # API readers need the server's relationship-choice metadata; the model cannot
    # author it and must not see it as part of the record_query tool's contract.
    definitions = schema.get("$defs", {})
    option = definitions.get("Option", {})
    option.get("properties", {}).pop("join_path", None)
    if "required" in option:
        option["required"] = [field for field in option["required"] if field != "join_path"]
    definitions.pop("JoinPathChoice", None)
    # A newly authored spec is a closed contract, including nested objects. Storage
    # readers keep their permissive defaults for specs written by another release.
    for model in [schema, *definitions.values()]:
        if model.get("type") == "object":
            model["additionalProperties"] = False
    # The authoring tool always asks for the nullable declaration. Stored legacy
    # QuerySpecs still default to None; only fresh record lists require a table.
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), "records_from"]))
    if snapshot and snapshot.identifier_format == "scoped-v1":
        for model in [schema, *schema.get("$defs", {}).values()]:
            field = model.get("properties", {}).get("table")
            if field is not None:
                field["description"] = (
                    "The catalog table id exactly as supplied, not a physical SQL name."
                )
    return {
        "toolSpec": {
            "name": "record_query",
            "description": "Record the QuerySpec. The input is the spec itself, with answerable, "
            "measures, dimensions, filters and period at the top level.",
            "inputSchema": {"json": schema},
        }
    }


MAX_DIAGNOSTIC = 1200


@dataclass(frozen=True)
class InvalidSpec:
    """The original model input and the value-free reason it could not be validated."""

    raw: str
    diagnostic: str

    def __str__(self) -> str:
        return self.diagnostic


type SpecFailure = tuple[QuerySpec | None, str | InvalidSpec]


class IntentError(ValueError):
    """Keep the model input separate from the diagnostic sent as its tool result."""

    def __init__(
        self, message: str, raw: str = "", *, code: str = "intent", diagnostic: str = ""
    ) -> None:
        super().__init__(message)
        self.raw = raw
        self.code = code
        self.retry = InvalidSpec(raw, (diagnostic or message)[:MAX_DIAGNOSTIC])


def _field_path(location: tuple[str | int, ...]) -> str:
    # Validation paths are schema fields and list positions, not values. Do not echo
    # arbitrary text supplied as an object key or a union discriminator.
    return (
        ".".join(
            str(part)
            if isinstance(part, int) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", part)
            else "<field>"
            for part in location[:16]
        )
        or "(root)"
    )


def _validation_diagnostic(error: ValidationError) -> str:
    issues = error.errors(include_input=False, include_context=False, include_url=False)
    lines = [f"- {_field_path(issue['loc'])}: {issue['type']}" for issue in issues[:8]]
    return (
        "record_query input validation failed. Correct these fields using its schema:\n"
        + "\n".join(lines)
    )[:MAX_DIAGNOSTIC]


def _missing_record_source(found: Any) -> bool:
    return (
        isinstance(found, dict)
        and found.get("answerable") is True
        and bool(found.get("dimensions"))
        and not found.get("measures")
        and not found.get("over")
        and not found.get("funnel")
        and not found.get("records_from")
    )


def _unwrapped(found: Any, depth: int = 0) -> Any:
    """The QuerySpec in a tool input: as given, or wrapped in another object or written
    as JSON text inside one (a model sometimes nests it under a parameter name)."""
    if isinstance(found, str) and depth:
        try:
            found = json.loads(found)
        except ValueError:
            return None
    if not isinstance(found, dict):
        return None
    if "answerable" in found or depth > 3:
        return found if "answerable" in found else None
    for value in found.values():
        inner = _unwrapped(value, depth + 1)
        if inner is not None:
            return inner
    return found if depth == 0 else None


# The names the question is sent to the model with (question_payload): the model may write
# them in its reason, and the reason shown says them in words (shown_reason).
PAYLOAD_KEYS = ("today", "question", "data_until", "answered", "requested_services")


def question_payload(
    question: str,
    snapshot: KnowledgeSnapshot,
    today: date,
    answered: list[dict[str, str]] | None = None,
    chosen: tuple[str, ...] = (),
) -> dict[str, Any]:
    """The question as the model reads it, with the day and the data's last day."""
    from core.query.alike_tables import selection_payload
    from core.query.partitioned_scope import payload as partitioned_payload
    from core.query.requested_service import requested_service

    payload: dict[str, Any] = {
        "today": today.isoformat(),
        "question": question,
        **selection_payload(snapshot),
        **partitioned_payload(snapshot),
    }
    selected = requested_service(snapshot, question, chosen)
    if selected is not None:
        payload["requested_services"] = {
            "names": list(selected.names),
            "tables": sorted(selected.tables),
            "rule": (
                "These services were explicitly selected by the person. Choose metrics "
                "and clarification alternatives within them. Other tables are "
                "join/dependency context only."
            ),
        }
    from core.query.service_choice import person_words

    person = person_words()
    if person and person.strip() != question.strip():
        # An agent's calculation: `question` is its rewording of what the person said.
        payload["person_said"] = {
            "words": person,
            "rule": (
                "The person's own words; `question` is an assistant's rewording of them, "
                "or one part of them. Compute what `question` asks, no more. A date, number, "
                "name or value the person stated holds over the rewording; quote a stated "
                "period from these words as the person wrote it."
            ),
        }
    newest = _newest_data(snapshot)
    if newest:
        # Relative dates ("this year", "last month") count from here, not from today.
        payload["data_until"] = newest
    if answered:
        payload["answered"] = answered
    return payload


# The id the sent-back answer's tool call and its result share (the first answer's own is
# not kept: Bedrock reads only that the two match).
_SENT_BACK_ID = "record_query_sent_back"


def _sent_back(spec: QuerySpec | None, error: str | InvalidSpec) -> list[dict[str, Any]]:
    """The turns a previous answer is sent back with: its record_query call as made, and
    the call's result, an error saying why it did not answer. Told as a tool call and its
    result, never as text: echoed as a text turn, the model answered the forced call with
    the call's bare template ({"$PARAMETER_NAME": "answerable"}) in 17 of 101 send-backs,
    whichever chat rule it was told; told as a call, in none of 35 (2026-10-08)."""
    if spec is None:
        # The answer did not hold a QuerySpec at all: what it wrote, a call when it is one.
        raw = error.raw if isinstance(error, InvalidSpec) else error
        try:
            given: Any = json.loads(raw)
        except ValueError:
            given = None
        retry = (
            "이 답은 QuerySpec 형식이 아니었습니다. record_query 도구의 입력으로 "
            "QuerySpec의 필드(answerable부터)를 그대로 채워 다시 답하세요."
        )
        if isinstance(error, InvalidSpec):
            retry += f"\n{error.diagnostic}"
        if not isinstance(given, dict):
            # Not a call's input (cut, or not JSON): its turn as it answered; never an
            # empty block (Bedrock refuses one).
            return [
                {"role": "assistant", "content": [{"text": raw.strip() or "(빈 답)"}]},
                {"role": "user", "content": [{"text": retry}]},
            ]
    else:
        given = json.loads(spec.model_dump_json())
        retry = (
            f"이 spec으로는 답하지 못했습니다: {error}\n"
            "카탈로그에 있는 지표 id와 컬럼만 써서 다시 답하세요."
        )
    if (
        isinstance(given, dict)
        and given.get("records_from")
        and (
            given.get("measures")
            or given.get("over")
            or given.get("funnel")
            or not given.get("dimensions")
        )
    ):
        retry += " 집계·인사·확인 질문에는 records_from을 null로 두세요."
    if _missing_record_source(given):
        retry += (
            " 기록 목록의 기준 테이블을 records_from.table에 명시하세요. "
            "출력 컬럼 순서로 추측하지 마세요."
        )
    call = {"toolUseId": _SENT_BACK_ID, "name": "record_query", "input": given}
    result = {"toolUseId": _SENT_BACK_ID, "content": [{"text": retry}], "status": "error"}
    return [
        {"role": "assistant", "content": [{"toolUse": call}]},
        {"role": "user", "content": [{"toolResult": result}]},
    ]


def to_spec(
    question: str,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    today: date,
    history: list[dict[str, str]] | None = None,
    failed: SpecFailure | None = None,
    answered: list[dict[str, str]] | None = None,
    fitted: Fitted | None = None,
    chosen: tuple[str, ...] = (),
    *,
    membership: bool = False,
) -> tuple[QuerySpec, dict[str, int]]:
    """`failed`: a previous spec for this question and why it could not run.
    `answered`: the user's answers to what was asked back about it. `fitted`: the
    catalog, fitted already (fitted_catalog), else fitted here."""
    # The catalog is the same for every question on this version: cache it.
    from core.query.membership_authoring import RULES

    system = [
        {"text": system_for(snapshot)},
        BLOCK,
        *([{"text": RULES}] if membership else []),
        *compact_catalog_blocks(
            (fitted or fitted_catalog(snapshot, membership=membership)).blocks()
        ),
    ]
    payload = question_payload(question, snapshot, today, answered, chosen)
    messages = []
    for turn in history or []:
        messages.append({"role": "user", "content": [{"text": turn["question"]}]})
        messages.append({"role": "assistant", "content": [{"text": turn["summary"]}]})
    messages.append(
        {"role": "user", "content": [{"text": json.dumps(payload, ensure_ascii=False)}]}
    )
    if failed:
        messages.extend(_sent_back(*failed))
    from core.query.prompt_aliases import aliases

    # The request's generated ids as short aliases, read back from its answer below.
    names = aliases(snapshot)
    response = converse_within(
        client,
        "intent",
        modelId=model_id,
        system=names.minted(system),
        messages=names.minted(messages),
        toolConfig={
            "tools": [tool_spec(snapshot, membership=membership)],
            "toolChoice": {"tool": {"name": "record_query"}},
        },
        # No sampling setting: the model refuses `temperature` (phase 3 measures what varies).
        inferenceConfig={"maxTokens": READING_ANSWER_TOKENS},
    )
    usage = response.get("usage", {})
    tokens = tokens_of(usage)
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        raise IntentError("모델이 질문을 해석하지 못했습니다.")
    tool = {**tool, "input": names.unmint(tool["input"])}
    answer = _unwrapped(tool["input"])
    from core.query.membership_intent import INVALID, declared, raw_marker

    membership_declared = membership and (declared(answer) or declared(tool["input"]))
    membership_failure = (
        raw_marker(answer.get("unsupported")) or INVALID if isinstance(answer, dict) else INVALID
    )
    if _missing_record_source(answer):
        from core.query.record_source import MISSING, REQUIRED

        raise IntentError(
            MISSING,
            raw=json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000],
            code=membership_failure if membership_declared else REQUIRED,
            diagnostic="record_query input validation failed:\n- records_from.table: missing",
        )
    try:
        context = {**MODEL, "membership": True} if membership else MODEL
        spec = QuerySpec.model_validate(answer, context=context, extra="forbid")
        if (
            snapshot.identifier_format == "scoped-v1"
            and canonical_tables(spec, snapshot.table_aliases) != spec
        ):
            raise IntentError(
                "물리 테이블 이름 대신 카탈로그에 표시된 테이블 id를 그대로 사용하세요.",
                raw=json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000],
                code=membership_failure if membership_declared else "intent",
            )
        return spec, tokens
    except ValidationError as error:
        raw = json.dumps(tool["input"], ensure_ascii=False, default=str)[:4000]
        diagnostic = _validation_diagnostic(error)
        if membership_declared:
            from core.query.refusals import KO

            # No valid spec exists to freeze for a retry. Do not let a rewrite erase
            # the explicit operation and then answer a different population.
            raise IntentError(
                KO["membership.unsupported"],
                raw=raw,
                code=membership_failure,
                diagnostic=diagnostic,
            ) from error
        if (
            isinstance(answer, dict)
            and (
                answer.get("records_from")
                or (
                    answer.get("dimensions")
                    and not answer.get("measures")
                    and not answer.get("over")
                    and not answer.get("funnel")
                )
            )
        ) or any(
            error["type"] in {"record_source_required", "record_source_forbidden"}
            or error["loc"][:1] == ("records_from",)
            for error in error.errors()
        ):
            from core.query.record_source import FORBIDDEN, MISSING, REQUIRED

            message = (
                FORBIDDEN
                if any(item["type"] == "record_source_forbidden" for item in error.errors())
                else MISSING
            )
            raise IntentError(message, raw=raw, code=REQUIRED, diagnostic=diagnostic) from error
        # Which fields, never the values the model wrote in them (its raw output).
        fields = sorted({_field_path(e["loc"]) for e in error.errors()})
        said = f"해석 결과가 형식에 맞지 않습니다(필드: {', '.join(fields[:5])})."
        raise IntentError(said, raw=raw, diagnostic=diagnostic) from error
