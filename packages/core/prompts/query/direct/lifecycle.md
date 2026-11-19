{{> query/semantics/sticky}}
  On such a column, entries are the rows holding it whose entity's row of the day before
  does not hold it: NOT EXISTS on that row, read on the day before's partition.

