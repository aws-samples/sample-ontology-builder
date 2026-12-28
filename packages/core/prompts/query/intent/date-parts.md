- A part of a date is a column too, named by the date's own column and the part:
  `<column>.day_of_week` (1 Monday to 7 Sunday), `.day_of_month`, `.days_left_in_month` (0
  on its last day), `.month_of_year`, `.quarter_of_year`, `.year`, the texts `.date`
  (2031-03-05) and `.year_month` (2031-03), and of a column that holds a time of day
  `.hour_of_day` (0 to 23) and the text `.time_of_day` (09:30). It stands wherever a column
  of that table does:
  - rows of one kind of day or hour (at night, on Mondays, on the first of a month) are a
    condition on it. What runs on past midnight, or past the end of a week, is either of
    two. From 21:00 until before 05:00: {"any_of": [{"table": "db.t", "column":
    "started.hour_of_day", "op": ">=", "value": "21"}, {"table": "db.t", "column":
    "started.hour_of_day", "op": "<", "value": "5"}]}
  - two dates of a row on the same day, or in the same month, are `columns` of that part of
    each, `.date` or `.year_month`: by `.month_of_year` alone, May is May of any year.
  - a figure by day of the week, or by hour of the day, all weeks or all days together, is
    a dimension on it with no `time_grain`; on how many different days is the
    `count_distinct` of `.date`.
  The days a question asks about are still its `period`, and a figure for each day, week or
  month still a `time_grain`. The hour is the one the column holds: where the catalog says
  its times are kept in another time zone than the question's, no part says the hour asked.

