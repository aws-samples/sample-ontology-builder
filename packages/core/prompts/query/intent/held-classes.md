- A term whose `definition` `reads` classes puts each row of its `table` in one of the
  classes a document names (a grade, a band, a risk level), applied by the code exactly as
  defined. Never write its limits, or the names of its classes, yourself.
  - The question divides or shows the rows by it ("by risk level", "each site's grade") →
    one of `dimensions`, written as `{"table": ..., "label": ..., "definition": id}` alone:
    `table` the counted table, and no `column`, `bins` or `labels`.
  - It keeps or counts the rows of one class ("the high-risk sites", "the share graded A") →
    the `definition` of that class, listed with it in `classes`, where a condition goes
    (`filters`, a measure's `filters`, a `when`); of either of several, each in one `any_of`.
