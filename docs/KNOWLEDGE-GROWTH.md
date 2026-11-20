# Growing the knowledge by hand

How a person adds to or corrects the project's knowledge, and what holds each change
before it is used. Every path ends in an ordinary change set (`Change` → `ChangeSet` →
`apply_sets`), read with its impact first; no model publishes knowledge.

## The impact review (every apply)

- **Reach** (`core/knowledge/impact.reached`): every record a change adds, removes or
  changes, and what rests on them, followed to the end. Each is one of *breaks*, *answers*
  (may change answers) or *words* (label, description, other-language forms, synonyms
  only). A words-only change reaches nothing that rests on it. The reach is read against
  the active version prepared as the change is, so what preparation derives anew is not
  counted.
- **Questions asked before** (`application/knowledge/impact_reading`): the newest 300,
  compiled again. Where the SQL differs, up to six are run and their results compared
  (`core.query.evaluate.same_result`), within twenty seconds. The six are chosen in this
  order: the question a fix is made from, then confirmed questions, then questions a
  reference case keeps, then the newest. Results are grouped as same, differs, not
  counted, and breaks. Questions not counted are kept apart and never dropped from the
  total.
- **Held questions**: a question an editor confirmed, or one a reference case keeps,
  is held. A change that breaks a held question, or gives it a result not known to be
  the same, is applied only once a person says it is meant.
  - This holds for changes applied from the screen, candidate versions
    (`promote_candidate`), registry decisions, and the operator's
    `knoria_ops promote` (`--meant`).
  - The operator's `--force` keeps its meaning.

## Confirmed answers

Confirming an answer (`POST …/questions/{id}/verify`) keeps two things:

- **An example** (`VerifiedQuery`) for questions alike.
- **A reference case** (`verified_reference`) that expects the values the answer gave:
  - each figure of a one-row answer, within 0.01%;
  - a table by its row count and its SQL's result (its ORDER BY and LIMIT decide whether
    order counts);
  - read on the day the question was asked.

The two are joined by the question they came from. Either list says when the other half
is gone. A member kept to part of the data confirms the example only.

## Fixing from an answer

Under an answer, an editor chooses what is wrong: a missing condition, a wrong
calculation, what a word means, another name, or items that mean one thing.

- Claude fills that form (`application/knowledge/answer_fix`). It chooses only among the
  candidates it is shown: the answer's metrics, its tables' columns and values, and the
  words and concepts. Anything outside them, or anything the knowledge refuses, leaves
  the form to the person.
- The sheet then shows that question's answer before and after (impact `focus`), with
  the impact on the other questions.

## Direct input

- **Words** (`term.add`): the word, its meaning, other words, and the rows it names.
- **One meaning** (`meaning.link` / `meaning.unlink`): items found by name and linked,
  with what the decision rests on. The server mints the meaning's id and records who
  decided.
- **Joins** (`join.add`): decided 2026-11-20, a person's join is used only once the data
  bears it out (`core/knowledge/human_joins`).
  - It is measured as the analysis measures the joins it finds: at least 90% of the
    child rows naming a key must find their parent, and the parent key must repeat
    nowhere.
  - A join that fails is refused with its numbers.
  - The server measures it again when the change is sent; what the request says it
    measured is not trusted.
  - A re-analysis keeps it, unless the analysis found the same join itself.
  - It is written only once `KNORIA_JOIN_WRITES=1`, after the release a rollback goes
    to reads the kind.

## The gap queue

`application/questions/gap_queue` gathers the questions the knowledge did not answer
well, so an editor can see which knowledge to add next. It is built on asking, in the
review workspace under "빈틈" (`POST …/gaps/build`), from the last 14 days.

- **Signals.** Each signal is explicit:
  - the QuerySpec passed the question on;
  - the answer asked back, or did not answer;
  - the same conversation asked again in other words within 15 minutes;
  - a person taught a word the answer had assumed;
  - a reader said the answer did not help (`Question.feedback`, the button under every
    answer).
- **Grouping.** The signalled questions are embedded with Nova and grouped at cosine 0.9
  to each group's mean. At 0.82, one project's distinct gaps fell into a single group.
- **Labels.** Claude labels the ten largest groups. Each label is one line on the missing
  knowledge, plus the kind of fix it needs.
- **Fixing.** "고치기 열기" opens the fix sheet on the group's newest question, with the
  kind already chosen.
- **Setting aside.** An editor can set a group aside with a reason. If the same group
  comes back (cosine 0.93, or half of its questions shared), it stays folded with that
  reason and is not labelled again.
