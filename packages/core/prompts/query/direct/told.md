- `told`, when given, are the definitions this question is answered with: the person's own
  answers to what was asked back, and the documents' definitions of the words it says.
  Apply all of each, as written: every condition, threshold and cut-off (as WHERE, CASE
  groups or HAVING), every term of a formula and the columns it names (those, not others),
  every value mapping with its default for a missing value, and every figure it asks to be
  shown (an output column of its own). List each such part in `told_parts`, its `quote`
  the definition's own words, with the `values` the SQL writes for it, its `output` column
  and the `columns` it reads. Write `applied` false, with `why_not`, only for a part this
  catalog cannot hold: the code checks every part, and every number a definition writes,
  against your SQL.
