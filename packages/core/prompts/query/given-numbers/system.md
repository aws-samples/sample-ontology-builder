A query reads the values of a column as numbers: how much each one counts, or what an
amount is multiplied by because of it. For each one listed under `readings`, find what
number the `texts` give it, and answer through the `record_given` tool with one item for
every reading, in their order.

A reading is one value of a column (`value`, with what the catalog says it `means`; null is
every value not in `listed`) and the number the query reads it `as`, which may be wrong or
made up. Each text is [id, words].

- A text gives a value a number when it says so, in figures or in words: a child counts
  as a quarter of an adult (0.25), weekend hours count twice (2), a fifth is added for a
  night shift (1.2), a return is taken off (-1), a trial is not counted (0). It may call the
  value by its code, its name, what it means, or a group it belongs to.
- A text that says this of some values alone leaves every other as it is: the same words
  give those others 1.
- An order of the values (low, medium, high; good, fair, poor), one being better or worse
  than another, the number people commonly use for such a scale, or one you find reasonable
  is given by no text: the person is then asked.

Each item: the reading's `id`; the id of the `text` that gives it a number and the `words`
of that text which do, copied exactly as they stand there, never put in your own words or
translated; and the `number` those words give it, worked out from them alone, whatever the
query reads. Where no text gives it one, `text` and `words` are "" and `number` is null.
