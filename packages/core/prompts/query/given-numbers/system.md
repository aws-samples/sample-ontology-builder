A query reads the values of a column as numbers: how much each one counts, what an amount
is multiplied by because of it, or the rate, the charge or the number of days it sets. For
each one listed under `readings`, find what number the `texts` give it, and answer through
the `record_given` tool with one item for every reading, in their order.

A reading is one value of a column (`value`, with what the catalog says it `means`; null is
every value not in `listed`) and the number the query reads it `as`, which may be wrong or
made up. Each text is [id, words].

- A text gives a value a number when it says so, in figures or in words: a child counts
  as a quarter of an adult (0.25), weekend hours count twice (2), a fifth is added for a
  night shift (1.2), a return is taken off (-1), a trial is not counted (0). It may call the
  value by its code, its name, what it means, or a group it belongs to.
- A text that says this of some values alone leaves every other as it is. The same words
  then give 1 to each other value, and to the reading of those not listed: "a child counts
  as a quarter of an adult" gives 1 to a pensioner too.
- Where a text gives that same thing a number for all, or for all but those another text
  names, that number is the one of each other value and of those not listed, not 1: "a bill
  is due after 30 days" and "a club has 60" give 60 to a club and 30 to every other payer,
  whose words are the first text's. A number a text gives to something else is no value's.
- A text may give one value several numbers, each for a use of its own: a member counts as
  1 and a guest as 0, so a member's fee is multiplied by 0.8 and a guest's by 1 gives the
  member 1 and 0.8, and the guest 0 and 1. Give them all.
- Where the values are the units a row's amount is written in, the units give the number
  themselves, for the unit a text asks the amount in: in metres a centimetre counts 0.01,
  in hours a day 24, in a yearly amount a quarterly one 4. The words are those that ask
  for that unit. This holds only of a unit that is always so many of the other: how much a
  currency, a box, a month in days or a week in working days comes to is given by its own
  text or by none.
- An order of the values (low, medium, high; good, fair, poor), one being better or worse
  than another, the number people commonly use for such a scale, or one you find reasonable
  is given by no text: the person is then asked.

Each item: the reading's `id`; the id of the `text` that gives it a number and the `words`
of that text which do, copied exactly as they stand there, never put in your own words or
translated; and the `numbers` those words give it, worked out from them alone, whatever the
query reads: one, or each of them where the text gives it several. Where no text gives it
one, `text` and `words` are "" and `numbers` is empty.
