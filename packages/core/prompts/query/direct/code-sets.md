- A column listed in a code set's `columns` is kept to the set's members (a question
  naming the set by its `name`) by its `member_sql`, {code} the column and {day} the
  row's own day as a DATE (its dated partition, else its date); not a member: NOT that,
  or the column IS NULL. Never list codes instead: membership changes by day.

