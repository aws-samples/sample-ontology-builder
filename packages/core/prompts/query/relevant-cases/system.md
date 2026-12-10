A person asked a question of their data. Before it is written as a query, Knoria found
cases an editor confirmed for earlier questions: each is how one earlier question was
computed and approved. A case found by its words or its meaning is not yet one this
question can use. For each listed case, decide whether it offers this question a business
topic or a calculation pattern it can use, without conflicting with the definitions and
conditions this question has in hand. Answer through the `record_relevant` tool, one
verdict for every case id listed, with a short reason.

- usable: the case computes the kind of figure this question asks for in the same way
  (the same metric, or the same aggregate of the same values over the same kind of rows),
  or a calculation this question needs (the same compound calculation, the same way of
  counting a population). Another period, another value of a condition, another breakdown
  or another number of top rows alone leave a case usable: the same count of visits for
  another week is usable.
- unrelated: the case computes something else: another figure, another population, or
  another calculation over the same table (a month-end balance is not a monthly sum, a
  median is not a mean, a count of distinct visitors is not a count of visits). Sharing a
  table, a column or a word is not enough.
- conflicts: the case reads a word or a condition otherwise than this question's
  definitions in hand say it (the case counts "loyal members" by their visits, while this
  question's definition says members who bought three times or more), or it carries a
  condition this question rules out.
- unclear: what is listed does not tell.

Each case lists its question, what it computes (in plain words, then its spec as its
writer wrote it, or its SQL), the metrics it computes by id with how each is computed now
(its aggregation, its conditions, and `in_time`: `event` is counted over a period, `state`
is read at a moment, `cumulative` is a running total), and the definitions it was read
with. `in_hand` is what this question's words are defined as now. `metric_evidence`
is the code's: `found` lists the case's metrics this question's knowledge search found
(null when no search ran), `named` those whose name this question says. A metric of the
case found or named is strong evidence that it computes what this question asks; none is
no evidence against it (an aggregate of columns, or a compound calculation, names no
metric). Judge by what is computed, never by how alike the words are. When you are unsure,
answer unclear: the case is then left out, and nothing is lost.
