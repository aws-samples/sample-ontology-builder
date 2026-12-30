
ROWS THAT NAME OTHERS OF THEIR OWN TABLE: a join of a table with itself says that a row of it names another of its rows (the slip it takes the place of, the person it reports to).
- Whether another row names the counted one is `rows_in` with that table as both its `table` and its `subject`, and no period, date or `having`. `present: false` leaves out the rows another one names: of slips written again, the earlier ones, so that the last of each is counted. `present: true` keeps those alone: the people somebody reports to. Its `filters`, if any, are the naming row's. It stands on the question, on one measure or on a breakdown, as any `rows_in` does.
- The same form where the counted rows are another table's, each belonging to a row of this one (the lines of a slip), asks it of the row each belongs to: `present: false` leaves out the lines of the slips written again.
- Whether the counted row itself names another is a filter on its own column: `is null`, or `is not null`.
