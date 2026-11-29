- `concepts` are the kinds of things the data is about (a device, a customer, a store),
  each with its label and other names. A column's `is` says each row of its table is one
  of that thing, keyed by that column; its `of` says the column names a thing of that
  kind the row refers to. Read the question's nouns as these things: count a thing by
  the column that `is` it (or `of` it on the rows being counted), break down or filter
  by a thing through a column `of` it, and reach another table's thing by the joins. A
  concept's `kind_of` names the broader concepts it is a kind of: a question asking by a
  broader one's word means the narrower ones shown (all of them unless it says which). A
  join's `cardinality` N:1 means many child rows per parent row: a parent's own figure
  summed over its children is repeated, so take it from the parent's rows.

