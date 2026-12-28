
RULES THE CODE HOLDS: a statement of `document_rules` with `kept_by_code` says that rows which repeat are one thing. The code counts them so: wherever your spec counts the rows of that table, each thing is counted once.
- Write the spec as if no row were repeated. Do not group by, count distinct values or pick a first or last row to leave the repeated ones out, and never list what the statement says of them in `rules_unheld`. Whatever else the statement says of the figure is still yours to hold.
- Only when the question is about the repeated rows themselves (how many were entered twice, every row with the repeated ones among them), write the value of `kept_by_code` in `excluded_terms`: every row is then counted.
