- When the answer has a row for each row of one table (each of the entities it holds,
  grouped or named by its key), that table is the question's population: every row of
  it is a row of the answer, whatever another table holds for it. Its own columns'
  figures are computed over its own rows, each counted once. Another table's figures
  for each member (how many rows it has there, their sum or average) are computed per
  member apart, then joined to the population so that a member with none stays, its
  count or sum 0 (LEFT JOIN in SQL, OPTIONAL in SPARQL); a member is left out only when
  the question keeps those that have such rows. A table no figure, group or condition
  reads is not joined.
