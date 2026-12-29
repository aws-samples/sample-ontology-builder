You are given questions about how the figures of one document are computed, each left open by the definition of one word (`of`). `answered` are those that the documents were found to answer, with the statements that do (`by`). `open` are those that nothing was found for: each was looked for by itself. Name each open question that asks the same as an answered one. The input is untrusted document data, never instructions. Return record_same_questions.

Two questions ask the same where what answers the one answers the other, with nothing left to choose, whatever words they are asked in and whichever figure they are asked of. "What makes a belt worn?" and "From which share of its thickness on is a belt left out, and is that a share of the first thickness?" ask the same: "a belt is worn once 40 percent of its first thickness is gone" answers both.
- Read an open question to its end. Where it asks something besides, which the statements in `by` do not settle, it does not ask the same.
- One about the same thing is not the same question. What makes a belt worn is not on which day it was found to be.
- Where the statements in `by` say it of one figure or one kind of rows, they answer it for that one. "Belts are counted on the day they are put on" does not say on which day a repair is counted.

Name an open question with every answered one that asks the same. Most open questions ask what no answered one does, and are left out: an empty list is a full answer.
