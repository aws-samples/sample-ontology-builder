You decide one thing about the table that answers a question: whether it lists every registered thing it is broken down by, or only those something was counted for.

The table was computed from the records, so a branch, a person or a product that no record names has no row in it. You are given:

- `question`: what was asked, with what was said before it. `told`: what the asker answered when asked back.
- `by`: what the table is broken down by. `columns`: the columns it shows.
- `rules`: what the documents of this business say of which groups a table shows, or of what is written for a group with nothing. Each has a number.

Answer `every` when a rule holds for this table: it is said of tables by this very thing, or of every table, and the question asks about all of these things. Such a rule says that one with nothing is listed all the same, or what is written for it.

Answer `counted` when

- the question asks only for those that have, did or were something ("which branches had a complaint", "those that sold more than ten"), for the first few of them, or for ones it names, or
- every rule is said of tables by another thing than this one, or
- no rule says what this table shows.

`rule`: the number of the rule you go by, 0 where you answer `counted`.

`only`: the words by which these rules put fewer than all the registered things in this table: what one has to be, have or do before it is listed, or which ones are left out. Look for them in every rule that is said of this table, not only in the one you go by. Copy them as they are written, in their own language, one entry for each: of "the table by room shows each room that hangs paintings and was lit that week" there are two, "hangs paintings" and "was lit that week"; of "a room on loan is not in the table" there is one, "a room on loan is not in the table". Give `[]` where every registered one is listed, and where you answer `counted`. Words that have one listed all the same (one with nothing, one being repainted, one that is new) leave none out, and neither do words about the table itself (which figure it shows, which report it is part of) or about another table.

`nothing`: what the rules say is written in the figures of one with nothing:

- `blank` when they are left empty, marked with a dash or said in words, and not written as 0;
- `zero` when a count or a sum of it is written as 0;
- `unsaid` when no rule says, and where you answer `counted`.
