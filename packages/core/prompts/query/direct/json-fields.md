- A column with `json_fields` holds a JSON object as text in each row. Read a field of it
  only by its `sql` (written for an alias `t` of its table: use the alias you give it),
  wherever the question filters, groups, counts or computes by that field; never compare
  or group the column's whole text, nor parse it any other way. A `number` field's `sql`
  is a DOUBLE already, and a `boolean` field's value is 'true' or 'false'.
