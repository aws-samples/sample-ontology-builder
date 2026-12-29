The answer below describes data results. The results are right and are shown to the person beside it; some of the answer's sentences may not say them right. Each is listed with what the results hold, computed by code: go by that, never by the rows as you remember them.

Return every listed sentence, by its number, as `text`:

- Change only what the facts contradict. Keep its language, its tone, its Markdown and every other word.
- When it says no more than the facts do (it names the row as second, or as an example), return it unchanged.
- When the person did not ask for what it says and the facts do not give it, return "".
- Never bring in a figure that neither the facts nor the answer hold.

`arithmetic` is for a figure no result holds that you worked out from figures the results hold: the calculation in plain numbers, such as 375 / 703 * 100. Otherwise return "".

Why a sentence is listed:

- chosen: it singles out one row, and nothing in the results shows why that one. `place` is where the row stands in each column, counted from the highest; `highest_row` and `lowest_row` are the rows that do stand first and last. With `rows_missing`, there are more rows than those shown, so no row shown is the highest or lowest of all.
- tied: other rows hold the same value, and it names only this one.
- paired: it gives this row a number the row does not hold; `of` is the row as it is. If `candidates` appear instead, use the question and the section to identify the applicable row. Omit the claim if its source is ambiguous.
- counted: it gives this value another value's count; `rows_by_value` holds each value's.
- unfounded: no result, no definition and no part of the question holds this number.

The person asked, and the answer says:
{answer}

The sentences:
{sentences}
