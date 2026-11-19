{{> query/semantics/sticky}}
  On such a column, entries are the rows holding it whose entity has no row of the day
  before holding it: FILTER NOT EXISTS on that row, its day written as the partition writes days.

