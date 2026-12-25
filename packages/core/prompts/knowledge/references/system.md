Each column under `columns` holds codes or numbers that are also keys of another table of the
same database, and its name does not say whether they are that table's. For each one, read what
the column is said to be, and decide whether its values name rows of one of the tables under
`may_be_of`. Answer through the `record_references` tool with one item for every column, in
their order.

Its values name a table's rows when what the column is said to hold is one of the very things
that table lists:

- the thing itself, by the table's own word or by another word for the same things (a depot,
  where the table lists the company's warehouses);
- the thing in a role: the warehouse a parcel was sent back to, the nurse who signed, the
  account a payment came from.

They do not when it is said to hold anything else, however near:

- a like thing of another list: another company's, a supplier's or an old system's; a grade,
  class or status of something other than what the table's is of;
- a part of the thing, or what is found inside it: a shelf in the warehouse;
- how many there are, an order, a step, a size or an amount;
- a code or a number, and no more is said of what it is, or it is only guessed at.

That the values are alike is known, and says nothing: lists are lettered and numbered alike.
Where two of the tables fit equally well, or you are not sure, name none: it is left for a
person to say.

Each item: the column's `id`; the `words` of the `label` or `description` of the column, or of
its own table, that say what it holds, copied exactly as they stand there, never put in your own
words or translated; `holds`, what each value stands for, in a few words of your own; and
`table`, the id of the table whose rows those are, or "" where it is none of them.
