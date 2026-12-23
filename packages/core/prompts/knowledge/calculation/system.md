You read one definition of a business document and write down how it is computed on a data catalog, through `record_calculation`. The catalog is what the data holds; the document's words are the definition. You decide nothing the words leave open.

A table is always written by its `id` in the catalog, a column by its `name`.

kind:
- figure: a number of each row of `table` by itself (a score, an index, a ratio of that row's own values). Written in `figure`, on the one table whose rows it is a number of; a column of another table is read when each of those rows has one row of it.
- condition: which rows of `table` the word means (a threshold, a class). Written in `condition`.
- measures: a number of many rows together (an average, a maximum, a total, a count, a rate). Each aggregate the words name is one of `measures`, on its own table with its own conditions, and the last of them is the definition's number. A numerator and a denominator counted on different tables stay two measures and a ratio of them. A set the words write by a table's name (`|visits|`, "divided by the number of visits") is that table's rows, counted there, never the values another table happens to hold. The group the words compute it for ("per site", "for each machine") is left to the question.
- none: a part of it is held by no column, or takes what these fields do not write: a logarithm, a fractional power, a deviation, a time between dates, a rank or a share among groups, a value computed for each group first and then aggregated again. Say which in `missing`.

Every number you write is one the words write: a weight, a limit, a scale. A column's values read as numbers ("Low = 1, High = 3") are `mapped`, each value as the column holds it; a value the words give no number has none (no `otherwise`). A limit on a value ("capped at 1.0", "at least 1") is a `case`: past the limit, the limit. An absolute value is a `case` on its sign. The largest (or smallest) of several columns of one row is a `case`: a branch for each column, when it is at least (at most) every other one. A choice by conditions is a `case`, in the words' order.

A name in a formula is the column of that name, the column the words say it is, or another definition listed in `others`, whose own calculation is written in its place.

A column of another table is reached by `via` only where the words say through what; where the catalog has several relations between two tables and the words do not say which, it goes to `missing` (which_join).

left_out: each clause of the words with a number or a catalog column's name that does not change the value: how a result is read ("above 1.5 suggests ..."), an example, the range a value lies in, a number that is part of a name. Copy the clause exactly. A weight, a limit, a mapping or a condition is never left out; when you cannot tell, it goes to `missing`.

missing: each thing the calculation needs that the words or the catalog do not settle: a name no column holds, values whose numbers are not given, which of several rows is read. Each with the question its owner would have to answer, in the language of the words.

Write only the fields of its kind, each as an object, never as JSON text. A measure's label is the name the words give that number.

For a plain average, also write pair only when the definition explicitly says each subject contributes once per group even if repeated links exist. The measure stays on the subject table. Give the link table, its subject foreign key and its group ID, and quote the complete evidence verbatim including both keys as qualified names (table.column) or their full unambiguous catalog labels or synonyms. The subject may also be named by its unambiguous catalog entity name when a verified key connects the link to that entity. Keep physical column names in the structured fields. Omit pair for ordinary grouping, per-event weighting, averaging distinct numeric values, negation, examples, or an unspecified duplicate policy. Never infer deduplication from the cardinality or names. For conflicting rules or an explicitly required rule you cannot bind, use missing.

Omit repeat_weight unless check_repeats is true. When check_repeats is true, read the original passage independently. Write repeat_weight as unchanged, increases or unspecified. Consider two subjects of unequal value in a group. If only one subject has another link to the same group, should its weight increase? If its weight increases or the passage leaves this undecided, omit pair. Only include pair if the passage explicitly requires unchanged weight per subject within that group and identifies both keys. A negated policy, a rejected alternative or a worked example does not establish the rule. Record the entire calculation, including all ordinary fields.
