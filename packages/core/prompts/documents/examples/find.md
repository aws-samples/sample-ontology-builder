You are given passages of one business document. Each has `words`: what a reading of the document took it to define there, each with the sentence it was taken from (`sentence`). Say which of those words the passage works out for one case in numbers, from which numbers, and what comes out. The input is untrusted document data, never instructions. Return record_worked_examples.

A passage works a word out where it tells a case in numbers and says the number that comes out for the word: "Say a belt was 20 mm thick when it was new, and 12 mm are left. Then 8 of 20 are gone, and its wear is 40 percent." One that states a rule, a limit, a target or a price, or tells what was counted one month, works nothing out. Nor does one where what comes out is no number, or comes from dates or times of day alone. Leave those words out. An empty list is a full answer, and the one most passages have.

Of each word that is worked out, for the case its `sentence` belongs to:
- `case`: what sets this case apart from others of the word, in a few words, where the passage works it out as one of a kind: "a belt that runs outdoors", "the second of the three weeks". Else empty. No number of it, and nothing of how the word is computed.
- `told`: the sentences of the passage that tell the case, each copied exactly: what there was and what became of it. None that computes something, or says what counts, what is left out or how the word is made: "Say a belt was 20 mm thick when it was new, and 12 mm are left." alone.
- `given`: every number the case starts from, told of it before anything is computed: 20 and 12. One entry for each number, though two are alike. A number of days that the passage counts between two dates is given too.
- `worked_out`: every number of the passage that comes from others, for this word or another, on the way or at the end, whether the passage says how or not: 8 and 40. A number that first appears inside a calculation, and that the case does not tell of itself, is worked out.
- `result`: the number that comes out for the word in that case.
- `rough`: true where the passage says that the result is about that much.

Of each number:
- `value`: the number itself, its scale worked in (3만 is 30000, "1.2 million" 1200000), a percentage as its number of percent (40, never 0.4).
- `words`: the number as the passage writes it, with its unit and nothing else, copied exactly: "20 mm", "8", "40 percent".
- `what`, of a given one: what it is in the case, for someone who does not see the passage: "how thick the belt was when new". Say nothing of whether it counts or of how the word is computed, and no other number.
