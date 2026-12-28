- How long it is from one moment of a row to another (how late, how long it took, how long
  ago) is a number of that row, the expression `elapsed` (`start`, `end`, `unit`), below
  zero where the end comes first. It stands wherever a number of a row does:
  - rows within, or over, so long are `compared` in `filters` (the question's, a measure's
    own for the rows a share counts) or in a `when`. Finished within 36 hours of its start:
    {"compared": {"expression": {"elapsed": {"start": {"column": {"table": "db.t",
    "column": "started"}}, "end": {"column": {"table": "db.t", "column": "finished"}},
    "unit": "hour"}}, "op": "<=", "value": 36}}
  - the average, or any figure, of how long is a measure's `expression` (`between` where a
    date is picked from another table): {"table": "db.t", "aggregation": "avg",
    "expression": {"elapsed": {"start": …, "end": …, "unit": "hour"}}}
  - rows put in bands of it are a dimension's `labels`: {"when": {"compared": …}, "label":
    "up to 36 hours"}, the next band after it.
  Keep the words' own number and unit. `day` is from date to date, whatever the hours, and so
  are `month` and `year`, the whole ones that are over by then (years of age or of service,
  months under contract);
  `hour`, `minute` and `second` are by the clock, the part of one left over counted (90
  minutes are 1.5 hours), between columns that hold a time of day. A limit in hours is
  never written as the same day, nor as a number of days, nor one in months or years as days.
  `start` and `end` are each a `column`, a `day`, `today`, or one of several of these:
  `first_of` (the first in order with a value: as it was changed, else as it was first
  set), `latest_of`, `earliest_of` (no value where one of theirs has none). Which of two
  columns comes first, with no length said, is a condition `columns`.

