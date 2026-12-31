---
title: "Question Answering"
description: "What happens between a question and its answer: answer paths, asking back, split questions, limits, and what an answer carries"
---

## Overview

Knoria answers a natural-language question by turning it into SQL and running it, and code checks that SQL before it runs. A question is admitted against a per-user limit (how many questions one user may have running at once), recorded, and handed to a worker, which makes the answer. The worker tries up to three **answer paths**, the ways a question becomes SQL, in a fixed order. The first is the QuerySpec path: the model writes the question down in a fixed form (a QuerySpec), and code makes the SQL. The second is the Ontop path: the model writes a query in SPARQL, the query language of ontologies, and Ontop turns it into SQL. It is used only where the Ontop stack is deployed. The third is SQL the model writes itself. Every path reads the same project knowledge (the project's ontology), cut to what the asker may see, and every path's SQL passes the same SQL firewall (the check of whether a query may run) before it reaches the warehouse.

A stored answer keeps its rows together with how they were made: the SQL, the notes that say how each figure was counted, the tables and rules that were read, the paths tried before the one that answered, and the knowledge version it was computed on.

This page follows a question from intake to its stored answer. The first path has a page of its own: [QuerySpec Compiler](./queryspec.md).

---

## Answer Paths

```
Question (status running)
  ↓
Knowledge for the question (the asker's view, the tables it is about, the conversation)
  ↓
1. QuerySpec   model fills a QuerySpec → compiler writes SQL → firewall → run → review
  ├─ answered                 → answer
  ├─ a word or a choice open  → needs_clarification (asks back)
  ├─ final refusal            → not_answerable, no later path
  └─ passed on                → the later paths start together and are read in order
       ↓
2. Ontop       model writes SPARQL → Ontop turns it into SQL → firewall → run → review
  ├─ answered with rows       → answer
  └─ passed on
       ↓
3. SQL         model writes SQL → firewall → run → review
  ├─ answered with rows       → answer
  └─ no path answered         → the QuerySpec refusal, or a doubted answer shown with its doubt
```

| Path | `engine` | Who writes the SQL | Tried |
|------|----------|--------------------|-------|
| QuerySpec | `queryspec` | The model fills a `QuerySpec` (the fixed form a question is written down in) through a tool call; the plan compiler (the code that plans a query from the QuerySpec and turns the plan into SQL) writes the SQL | Always first |
| Ontop | `ontop` | The model writes a query in SPARQL; the Ontop translator turns it into SQL over the project's mapping (which records what each table and column is in the ontology) | Only where the Ontop stack is deployed, after the QuerySpec path passes the question on |
| SQL | `direct` | The model writes the SQL over the same knowledge, rules and metric definitions | Last |

A later path (the Ontop path and the SQL path) reads only the question and the knowledge, never what an earlier path said, so the later paths are started together and read in order. A relative period such as "last week" that the QuerySpec path already resolved to dates is passed to them as a fact.

The first of them, in that order, whose answer holds ends the question. The answer is saved then, without waiting for a path still running beside it: that path begins no further model call or query, and a query it is running is stopped. What it spent is added to the answer's `tokens` and `billed_bytes` once it ends. A question that is stopped or fails is saved only after every path has ended.

### When a Question Moves to the Next Path

Each path that does not answer leaves a fall-through record, which says which path did not answer and why (`engine`, `kind`, `reason`, `code`). Its `kind`, and for some refusals its `code`, decides whether the next path is tried.

| How the QuerySpec path ended | `kind` | Next path tried |
|------------------------------|--------|-----------|
| The model wrote in the spec (the QuerySpec it filled) that the calculation is a shape a QuerySpec cannot express | `shape` | Yes |
| The model wrote in the spec (`rules_unheld`) what a project document says of the figure and the spec does not hold, or a document's rule on [rows written twice](#rows-written-twice) touches the figure and is not certain to hold of it | `shape` (with the code `document.rule_unheld`) | Yes |
| The compiler refused the spec, and also the spec written when the question was read again | `compile` (with the refusal `code`) | Yes, except `path.ambiguous` and `path.invalid`, which ask back which relationship to use |
| Which relationship to use is unclear, and there is no option to offer | `spec.route_unwritten` | Yes |
| The query failed to run | `run` | Yes |
| The reading left out part of the question or of the person's replies | `sent_back` | Yes |
| One number, such as a rate, is made of the rows of two tables, and the spec names a period on a date of one of them. The model was asked which date the rows of the other are counted by, and its spec still does not say | `sent_back` (with the code `period.whose_date`) | Yes |
| The model's answer was cut at its output limit, went past its context window, or was turned away by the provider. What had been written is not read, even when it has the form of a spec | `intent.cut_off`, `intent.context_full`, `intent.refused` | Yes |
| Rows came back with every figure empty | `empty` | Yes |
| No field of a spec shows something the question asked to be shown, such as a constant, a row of totals, or two columns written as one text | `answer.asked_unshown` | Yes |
| The review read the SQL as another calculation than asked | `doubted` | Yes |
| The compiler crashed on the spec (code `plan.crash`), or the path failed on a mistake of its own | `compile`, `crash` | Yes |
| The knowledge lacks what the question needs | `not_answerable` | No, with two exceptions where the next path is tried. One: the model wrote the spec over a narrowed part of the catalog, not the whole of it (`spec.narrow_view`). The catalog is the list of the knowledge's tables, columns, metrics, joins and terms that the model is shown. Two: code cannot confirm that what the spec names as missing is absent from the catalog, which includes a spec that names nothing (`spec.absence_unverified`) |
| The spec uses a construct only the plan compiler reads (listed below the table) | `plan_refused` | No |
| The question uses a concept a person defined. The later paths do not read that definition | `definition_held` | No. The question ends `not_answerable` with the refusal code `defined.paths` |
| The scan estimate is over the limit, or the query was stopped at the scan cap | `cost.estimate`, `cost.cap` | No |
| The source cannot be reached | `source.unreachable` | No |
| A join the question needs was measured to match no rows. That is a fact of the data, which no other path changes | `data` | No |
| A record list (an answer that lists records and computes no figure) does not declare its base table, the table whose records it lists, or an answer that is not a record list declares one that its spec does not read, also in the spec written when the question was read again | `records.source_required` | No |

The constructs only the plan compiler reads (the plan-only constructs) are these: a membership classification (subjects broken down by what they belong to), a relationship path named with `via` when it is one of several between two tables, a window (a condition that counts only the rows dated within some days of an anchor date) whose anchor is picked by a condition on a joined table, a code set (a named set of codes that go together), and an `entries` reading (one that counts only the subjects that newly took the value that day). A later path would read them another way. So a spec that uses one goes to no later path even when the QuerySpec path does not answer it, and that outcome is final.

A relationship path is held this way when a person picked it from the options offered, or when the spec ran and its answer failed. One the person named in their own words is told to the SQL path, which then reads the question alone. When the model wrote the path itself, it read it from the words of the question, and the later paths read the same words. So the question goes on when that spec gave no result to hold: its calculation has no shape in a spec, it did not compile, it was sent back, what the model wrote when it read the question again was not a spec, or it cannot show what was asked to be shown. A path that is the only one between its two tables was chosen by nobody, so it holds nothing back: a later path joins the tables the same way.

A later path starts only within 480 seconds, counted from the moment the worker has loaded the knowledge and read its data clock (the newest day the tables hold), so one more model call still fits in the worker's 900 second timeout. Past it no later path is started, and the fall-through record says `question.out_of_time`.

### What a Later Path's Answer Must Pass

An answer from Ontop or the SQL path is passed on, not served, when:

- a default filter of the knowledge (a condition applied when the question names no value for it) is missing from its SQL (`scope.default_filter_unapplied`). One that the asker may not read is added to the SQL as it runs, and neither the path nor the asker is shown it (see [Security](./security.md#documents-are-granted-apart-from-the-data));
- the question lists records, and its SQL is not proved to read them from the base table the spec declared (`records.population_unverified`);
- the model wrote beside its SPARQL (`rules_unheld`) what a project document says of the figure and the SPARQL does not hold (`document.rule_unheld`): Ontop is not asked;
- an Ontop answer's SPARQL compares no two variables though the question asks for a figure that relates rows to each other (a running total, a rank, the top n in each group), or answers a breakdown in one row (`sparql.construct_missing`);
- an Ontop answer's SQL tests no column of a condition that the QuerySpec path read in the question before it passed the question on (`answer.condition_unread`): it counts rows the question leaves out;
- its SQL holds the period to another date column than the one stated to it (`period.column_differs`), while another path is left to try;
- the result does not show what the question asked to be shown (`answer.asked_unshown`), while another path is left to try;
- the result is empty or the run failed;
- the review doubts it.

Not every answer passed on is dropped. A doubted answer is kept and used as a last resort when no other path answers, and so is one passed on for its period column or for what it does not show. An empty result whose SQL holds the default filter is served when no path after it finds rows.

Where the Ontop stack is deployed, each translation has a time limit (`KNORIA_ONTOP_TIMEOUT_S`, 25 seconds by default). When a translation fails on Ontop's side (a server error, a timeout, a failed connection) and not because of the question, the rest of that turn skips the Ontop path (`KNORIA_ONTOP_SKIP_AFTER_ERROR`, on by default; code `ontop.skipped`). A turn here is everything that runs to answer one request: an agent's turn, a split question with its parts, or the questions chained by replies.

### When No Path Answers

What the question ends with depends on how the QuerySpec path ended:

- It refused the question for what the knowledge lacks: `not_answerable`, with its reason.
- It stopped only at what a QuerySpec can express: `not_answerable`, with the reason of the last path that read the data and refused the question. Where none did, the answer says why the SQL path did not finish.
- It failed of itself: the model gave no reading, the spec did not compile or run, the path crashed, or it left a follow-up to the path whose SQL that follow-up edits. Where the path asked last read the data and refused the question, and not only because its query language cannot write the calculation, that refusal is the answer: `not_answerable`, with its reason. Otherwise the question is `failed`, and it can be asked again.

A refusal that the code gave a later path (one with a `code`) is about what that path wrote, so it is not said to the person in place of the first path's.

---

## Intake and Admission

### Fields of a Question

A question goes through the same intake, whichever way it is asked: the web app, the API, or the MCP tool `ask` (see [MCP](./mcp.md)). The user who asks needs at least the Viewer role, and the project needs an active knowledge version (the version now in use, which questions read).

| Field | Meaning |
|-------|---------|
| `question` | The text as written, 1 to 10,000 characters after trimming. Past the limit the request is refused, never cut |
| `conversation_id` | The conversation it continues. Without one a conversation is created, titled with the question's first 60 characters |
| `model_id` | One of the listed models. None, or one not listed, means the default |
| `response_language` | `ko`, `en` or `ja`: the language of the answer's words |
| `status` | The question's state: `running`, `answered`, `needs_clarification` (asked back, waiting for a reply), `clarified` (asked back and replied to), `not_answerable`, `failed`, `chat` (not about the data, replied to in words), `split` (split into several questions), `cancelled` (stopped) |
| `stage`, `step`, `tried` | While it runs: the path trying now, its step, and the paths tried before it |
| `term_answer` | On a question recorded again after a reply to a question back: the reply, which is the option or text, `remember`, or the parts chosen in a scope selection |
| `parts`, `parent_id` | A split question's part IDs, and a part's original question |

The intake returns the question as `running`. A question that is not about the data (a greeting) ends with status `chat` and a reply in words.

| `step` | Meaning | Web label |
|--------|---------|-----------|
| `prepare` | The knowledge and the conversation are loaded | Preparing project knowledge |
| `search` | The question's tables and knowledge items are selected | Finding relevant knowledge |
| `interpret` | The model reads the question into a `QuerySpec` | Prepare the query criteria |
| `retry` | A reading failed a check, and the question is read again | Recheck the query criteria |
| `data_clock` | Before a plan runs, the newest data of the tables it reads is measured | Checking data reference dates |
| `query` | The SQL runs | Query data |
| `review` | The result is checked against the question | Check query results |
| `evidence` | The answer waits for its document evidence, and the checked calculation is shown as a preview meanwhile | Checking document evidence |

### Admission

Admission checks how many questions the user already has running before a new one is taken. Each user may run a set number at once, and each running question takes one slot.

| Item | Value |
|------|-------|
| Questions a user may have running at once (slots) | 2 (`KNORIA_MAX_RUNNING_QUESTIONS`, 1 to 100) |
| What the limit counts | One user's questions, across projects and every way a person asks (the web app, the API, MCP) |
| Over the limit | The request is refused with HTTP 429 and nothing is recorded |
| Split parts | Take no slot of their own: they run under their original question's slot |
| Intake hold | 90 seconds: a slot reserved for a question that was never written is reclaimed after it |

The decision is one conditional write of the user's slot book (the record of the slots that user holds), which succeeds only if no other request changed the book in between. So two requests at the same moment cannot both take the last slot. Finished questions leave the book at the next admission.

### Workers

A worker is the Lambda function that takes an admitted question and makes its answer. One of three workers serves a question, depending on where it came from.

| Lambda | Serves | Settings |
|--------|--------|----------|
| `AnalysisWorker` | Questions asked through the API, and every part of a split question. The web chat also asks through the API unless it asks the answerer runtime (next row) | 15 minute timeout, 4,096 MB, no retry |
| `ChatQuestionWorker` | Questions the web chat asks of the answerer runtime (the AgentCore runtime that runs answerer, the web chat's agent; see [Agents](./agent.md)). It asks this way with answer streaming (`KNORIA_ANSWER_STREAM`) or the agent chat (`KNORIA_AGENT_CHAT`). `deploy.sh` sets both switches to `1` (on) unless another value is given (see [Deployment](./deployment.md#default-settings)) | 15 minute timeout, 2,048 MB, reserved concurrency 20, no retry |
| `McpQuestionWorker` | Questions from the remote MCP endpoint | 15 minute timeout, 2,048 MB, reserved concurrency 4, no retry |

The two question workers (`ChatQuestionWorker` and `McpQuestionWorker`) accept only an event made of exactly three fields, `action: "ask"`, `project_id` and `question_id`, so the other actions of `AnalysisWorker` cannot be reached through them.

An async invoke of a worker is never retried, because a retried question would run its query twice. A run claims its question with a lease, a mark that the question is taken for a set time (the worker timeout plus one minute). A second delivery of the same event returns `held` and makes no model call and no query. A question still `running` past the lease's deadline is read as `failed` with `job.deadline_passed`.

---

## What the Model Is Shown

### Knowledge for the Question

The worker reads the project's active knowledge version and reduces it to the asker's view: tables and columns outside their data scope are removed, with every join, metric and term built on them. For a person with a limited data scope, what is in the words of a document they were not granted is removed too (see [Security](./security.md#documents-are-granted-apart-from-the-data)). Then what belongs to this question alone is added: the asker's own taught terms that still await review, and definitions found in the documents they may read (for a person with a limited data scope, with the rules those documents state about the defined word). For a person who may read all of the data, rules that documents state about the selected tables are added from the knowledge graph (the project's ontology and what its analyzed documents state, written as a graph).

| Setting | Default | Effect |
|---------|---------|--------|
| `KNORIA_KNOWLEDGE_SELECTION` | `all` | Whether the model is sent a selection of the knowledge. `all`: every question is sent the part of the knowledge selected for it. `large`: a selection is sent only when the whole catalog is past 200,000 estimated tokens, and a smaller catalog is sent whole |
| `KNORIA_KNOWLEDGE_SEARCH` | On | Searches the knowledge index for the knowledge items that relate to the question, within 3 seconds; past it the tables are selected without the search results |
| `KNORIA_KNOWLEDGE_LINKING` | `wide` | How much of the selected tables is sent. `wide`: every column, of the selected tables and of the tables joined through. `lean`: on a question whose tables the model picked, only the model's pick and the tables found by an approved name or by the knowledge search are sent whole; the other tables (those only joined through, for example) are sent by their keys and the columns that match the question's words |
| `KNORIA_EXPLORE_SQL` | Off | Whether the model that writes SQL itself may look at the data before it writes: at most three read-only queries, 50 rows each, under the same access rules as the final SQL and within one scan budget with it. A question the knowledge settles is still answered in one call. SQL that is right only while something it saw stays so says it, and that is checked before the SQL runs |
| `KNORIA_SQL_FINDINGS` | Off | Whether the model that writes SQL itself is sent what the analysis found of each table, column and metric beside its name: what one row is, the description, the unit, what a row without a value is, what a metric leaves unsettled. It is always sent when `KNORIA_EXPLORE_SQL` is on, so that what is known is not looked up in the data |
| `KNORIA_NAMED_RULES` | Off | Whether a question that names a document is read with every rule the document states. The document's name (its file name or title, without a version or date) is read as a definition whose meaning is the document's own text from its first rule to its last, up to 6,000 characters. A longer document gives none, never a part. The tables are selected by those words too, and a QuerySpec that leaves out a column or a number of the rules is not accepted. The answer says it is based on the document, not on approved knowledge |
| `KNORIA_LEAN_PATHS` | Off | Whether a question the QuerySpec does not answer costs less when the later paths cannot answer it either. Ontop is not asked for a list or an object in one cell, which SPARQL has no value for. Every path is asked again over more tables only when one of them lacked a table. When the calculation is what none could say, only the QuerySpec is asked again, in case a metric or a summary table there makes it simple. SQL that fails to run is written a third time when the engine gives a new reason. The model that writes a query is told to call its tool instead of being held to the tool's schema while it writes, which takes about a third less time; an answer that does not fit the schema is asked for again the held way |
| `KNORIA_SECOND_LOOK` | On | Whether a question back is shown to the model once more before the person is asked, to leave out what is settled and to ask what else is open with it: one the model wrote, or one code asks about a word the model guessed. See [Asking Back](#asking-back) |
| `KNORIA_PLAN_AHEAD` | On | Start planning the first question of a conversation as the chat agent reads it. A single calculation in the original words can finish sooner. If the agent rewrites the question, asks for several calculations or uses no calculation, this can cost one unused model call. Follow-up questions skip this step. |

The tables for a question are selected as follows. First come the tables named by words of the question that the knowledge approves (the names and synonyms of its metrics, terms and concepts). To these are added the tables the knowledge search found and the 8 best tables by BM25 (a score of how well words match), and, when the catalog is past 200,000 estimated tokens, the model's own pick of tables. For a question that is given the one before it, which got no answer (see [The Conversation](#the-conversation)), the tables that question's words name or score best for are added too. The selected tables are sent in full with the tables they join to; the other tables are sent as one line each. When a reading fails because the selected tables lack what it needs, the selection is made once more with twice as many tables. How knowledge items are indexed and ranked is described in [Search](./search.md).

### The Conversation

The model also reads the last four questions of the conversation that were answered, clarified or replied to in words, each as the question and a summary of its answer. A question that was refused, or whose run failed, is not among them. When it is the one right before the new question, it is given beside the last answer shown, with what Knoria asked back about it and the replies: after an answer by month and a refused "only the main shop?", "by publisher instead" is read as of the main shop too. The model takes nothing from it when the new question goes back to the answer shown or asks something new. Where no answer was shown yet, it is given only to a question that refers to it ("add the publisher to that list"). Earlier questions pass the same scope check as a stored answer that is shown again: an answer that read data the asker's scope no longer covers is not passed to the model. Where the knowledge search is on, up to three answers an editor confirmed for similar questions are shown as worked examples: the confirmed answer's `QuerySpec` to the QuerySpec path, its question and SQL to a path that writes SQL.

A follow-up that changes the answer before it is written as an edit of that answer's QuerySpec, and the model records what it removed or replaced. Knoria then compares the two by structure. A part that is gone without being recorded (a condition, a period, a column, a figure, the order, the top n or a definition) is sent back once, and the answer says so (`sent_back.unkept`). These are not a loss:

- The question before is asked over again inside the new one ("and on average over all of them?")
- The change is recorded under another kind, but names the part, or the value a condition holds the rows to
- The same calculation is written another way: a metric as the figure it computes, or a ratio whose figures moved to other places
- The question says the days of that answer again ("and in May, by region?" after an answer of 1 to 31 May). The same month of another year is other days
- The rows shown are now summarized, and the record says so

A period recorded as changed whose days are still those of the answer before is sent back once too: "and July?" after an answer of August, written of August again. Written so again, it is answered, and the answer says which days it counts (`period.range`).

What held the answer before to fewer rows and holds this one no more is said on the answer, whether the model recorded the change or not (`scope.previous_left_out`): "Computed without these conditions of the previous question: Region = Seoul, 2026-08-01~2026-08-31." Someone who asked for the change sees it confirmed, and someone who did not sees that the figure is of other rows. It covers a condition, a period, a definition and the number a figure was compared with. It is not said where the answer shows what took the place of the part that is gone: another value of the same column, another period, a breakdown by the column, or the same condition on one figure alone.

A follow-up that changes an answer that Ontop or the SQL path wrote is left to that path, which edits the query it wrote. That path can ask the person nothing, so what the follow-up leaves open is asked back first, and the question goes to that path once the person has replied.

### The Data's Own "Today"

A question may name a period relative to today, such as "last week", but the data may not run up to today. So Knoria measures the newest day the data holds, and uses it beside today's date when it reads a period.

- The request tells the model `today` and `data_until`, the newest day any table holds
- Each table's newest data is measured at most once an hour; a failed measurement is tried again after 5 minutes
- The model names a relative period by its kind (`last_week`, `last_n_days`); code finds its days on the calendar from the day the question was asked, in the `Asia/Seoul` zone
- A period wholly outside the data is `not_answerable` with `period.no_data` or `period.no_data_before`, never a blank figure or 0
- A relative period that lies wholly after the newest data is counted once more when the answer is a single figure, this time back from the data's newest day in place of today, and the answer says so (`period.counted_to_data`). The answer is kept with the days it counted, so a question after it is of those days
- A "recently" that says no length is asked back with three lengths (7, 30 and 90 days), each with its days. They are counted back from today, or from the data's newest day when the last 7 days hold none of the data, and the question then says that day. The days picked are the ones counted, a length replied is counted back from the same day, and a question after the answer keeps its days

For example, when the data ends on 14 February 2006 and "last week" is asked long after, the answer reads: "Counted for last week (2006-02-06~2006-02-12), back from the data's newest payment date, 2006-02-14." The first reading, counted from today, stays in the answer as a fall-through record of kind `period.data_clock`.

### The Date a Period Is On

A figure that counts a table's own rows has no date of its own when it is no metric and the table holds neither events nor daily states: a count of members, not of what they did. The spec then names the date its period is on (`period.column`), one of the rows counted or of the row each of them belongs to.

- When it names none, or a date those rows do not have, the spec is sent back to the model once, with the dates they do have (`sent_back.period_undated`)
- Knoria never takes a date for it, even when the rows have only one: the members of March are not the members who joined in March, and only the question says which is meant
- The period may be of the rows each of them has in another table ("customers who ordered in August"). Written as a condition on the date of those rows (`rows_in.filters`), it is read as written, and nothing is asked about the date the customers joined. When the spec states one period for everything instead, the dates of the orders are sent back beside those of the customers, with where to write each
- When the date is still missing, the next path is tried (`sense.no_time`). When neither the rows nor those they have in another table have a date, the question is refused with the same code

### A Day of the Week, a Month or an Hour of the Wrong Date

A table often has more than one date, and a document that says lessons are on Thursdays seldom says which of them it means. A spec that checks the day of the week of the wrong date keeps no row, and the answer would show that as 0 or leave the group out.

- Before the query runs, the rows of that table are counted by the date that the condition names and by the table's other dates. The other conditions that stand beside it are kept, and so are the asker's rules and default filters. The question's period is not
- When no row meets the condition by the date it names and some do by another, the spec is sent back to the model once, with both counts. When the model moves the condition to one of those dates, the answer is computed by that date, and everything else stays as the model first wrote it. When it keeps the date, the answer stands, because there may really be none
- Only a part that comes round again is checked this way (a day of the week, a month or a quarter of any year, a day of the month, an hour), and only a condition the model wrote, not one that a definition places. A question without such a condition runs no more queries than before. A table whose size is unknown or larger than 1 GiB is not counted

### A Period of Each Figure's Own

When one period covers the whole question, the spec holds it once and the compiler applies it to every figure. When the periods differ ("the sign-ups of March and of April"), each figure holds its own as conditions on a date column. Code then checks those conditions against the words of the question that state a period, which the model lists in the spec:

- When no date condition can be one of the stated periods, the spec is sent back to the model once, with the missing words (`sent_back.condition_dropped`). The same happens when a figure, or a rate made of figures, is named by a period that its own dates do not hold ("March sales" with no date at all)
- When the period is still missing after that, this path does not answer, because the figures would count other rows than the ones asked for. The next path is tried (`period.unheld`)
- A condition with one end alone may be all the question asks, or the period with its other end left out. `< 2026-04-01` is right for "until March", and is also "March" without its first day. So is the first or the last day of a year for "since January" and "until December", because such a day is otherwise read by its year only. The spec is sent back once, told which rows it counts ("every row up to 2026-03-31") and asked which of the two is meant. Written the same again, it is answered, and the answer says the days (`sense.dated_by`)
- The answer says which days, or hours, each figure was computed from (`sense.dated_by`). It also says when a figure has no condition on a date (`sense.undated`), such as all members beside the sign-ups of March, whether March is kept by dates, by a text (`202603`) or by a number of its own
- What happened in a month may be asked beside the state of one day: "how many times what was let out in May was the water left on its last day". `time_sense` is one word for every figure, so with `day_state` the figure of a snapshot is the state asked for, and what happened is read for the days of its own conditions or of the question's period. The answer says the days of each
- Which figure is a state is read from its table and its days, not from the word the model wrote. The question is refused (`sense.event_period`) when no figure is a snapshot's state of one day, when a snapshot is added up over several days, and when what happened has no first or no last day. It is also refused when the question has a period and the conditions of one figure keep days outside it. Every figure is counted over that period, so with the last day of May as the period, what was let out in May would be the figure of that day alone
- The state of a day may also be asked of figures with no sense of time of their own. Of a table that keeps one row of each thing as it is now, the answer says that the rows there are now were counted (`sense.current_rows`). Of a table that keeps a row for each day, it says the days the figure is of instead (`sense.dated_by`), or that no condition keeps any (`sense.undated`). Where each day is a partition, the answer says which one was read
- A figure made of two others (a ratio, a change, a difference or a sum) is sent back once as well when only one of the two is of the period. "The share of grade G in March's sign-ups" with the month missing from the total, "the share of March in this year's sign-ups" with the year missing from it, and "March's grade G sign-ups in all members" are written as the same two figures, so the model is asked which one the question means. When it leaves the other figure as it was, the answer says that the other figure is of every date. When it moves the period to the other figure alone, the next path is tried (`period.unheld`). Asked alone, this question does not use the one reading that a mistake may take, such as a column that does not exist. A ratio that a document defines ("the first half's cancellation rate") is asked about only for a period its name does not say ("of subscriptions begun this year"). The model is told to write that period in the `filters` of the reference to the definition, which narrow every count the definition is made of
- A metric divided by another (`divide_by`, or a metric the catalog divides, such as sales per order) is sent back once when only the measure's own `filters` say the period. Those conditions narrow the numerator alone, so "March's sales per order" would be March's sales over every order. The model is told to state the period for the whole question, or to write the numerator and the denominator as two measures. Written the same way again, it is answered only when both count the same thing, which is the period's share of all. Otherwise the next path is tried (`period.unheld`). The answer states the days of the numerator and of the denominator separately
- That question is about the other figure alone, so the days of the figure of the period are compared with the first reading's. The same days, in any form, are answered. When only the month or the quarter is left of them (the March of every year) and nothing else changed, the first reading is answered. When the days are others, or are of another date column, nothing shows which of the two readings is right, so the next path is tried (`period.unheld`)

A question may also state a second period beside the one that covers every figure: "received in March and finished in May", or a month against the month before it. A spec has one period for the whole question, so the second one is looked for in the other places that keep days: the conditions on a date, those on the rows a thing has in another table (`rows_in.filters`), and the figures that the spec moves to an earlier period (`period_shift`).

- When none of these can be the second period, the spec is sent back once, told that its period is another one and where the second belongs. When it is still missing, the next path is tried (`period.unheld`)
- The first may be said without its year ("received in March and finished in May"), or relative to today. Code finds those days, and a spec sent back is told them, so that the second is written for the year that fits them
- In a follow-up, such words may name the days of the answer before ("those 3 months"). The model is then also told to keep the days, if that is what the words mean, and to quote them
- A second period with no number of its own ("last week") is not looked for in the conditions, because code finds those days itself. The spec is sent back to name the kind of period. "The month before" is held by a figure moved to the period before

The check compares the numbers in the words with the numbers the dates are written by, and with the length of time between them. The dates may be days, months or years in one column (`2026-03-01`, `202603`, `FY2025`), or a year and a month in two columns. A period is also held in these cases:

- It is a year, a quarter, a month or a day between two others the question states, and one range covers them all ("2023, 2024 and 2025")
- It is a number of months or years up to the day of the question, counted from the first day of one ("the last 5 years" from 1 January)
- It is a quarter, and the figure is of the day the quarter ends or begins ("the balance at the end of Q2")
- It is a month or a day typed the way it is stored ("the sign-ups of 202603")
- It is the same months of each of several years, or months beside another column of small numbers such as a region
- It is a week counted from its Sunday or from its Monday, or a year said by its last two digits ("the 1980s and 90s", "FY25")
- It is a time the calendar has no number for, such as a term or a round of applications, and the dates are of its year. The number of the term itself is not checked

A value that the question names beside its periods, such as "the 2025 edition" or "the second sale", is not taken for a date or a number of the period.

The check reads a month's English name as its number, the way "3월" and "3月" write it, both in the question and in the data. "March 2026" therefore needs dates of March, and not just any dates of 2026. It interprets no other word in any language. "March" and "until March" are therefore the same to it, so a condition that only ends on 31 March passes for both, and one that only ends before 1 April is asked about for both. The days in the answer show which of the two was counted. A month that the data keeps by its name in a language other than English, and other than the question's, is not recognized, so such a question is passed to the next path.

---

## Asking Back

Asking back is a question put to the person before an answer is given, when the answer depends on something only they can decide. The question then ends as `needs_clarification`, and what is asked is in its `clarification`.

| Case | What is offered |
|------|-----------------|
| A word the knowledge does not know (**Unknown word**) | Candidate meanings grounded in the catalog (the model is told to give 2 to 4), or none when nothing grounds one |
| A word the knowledge does not know that calls something the data holds by another name, and could name something else in it too ("status" where two tables have one) | What the model read it as and what else it could be, up to 4 |
| A word of the question the knowledge does not know that the model read by a rule of its own: one number worked out of several columns, or rows kept by several columns at once, by what another word is defined as or from a limit nothing gave | What the model read it as, to take as it is. None when several words are asked at once |
| A word that a document defines under another name, or that is the name of one class a document defines ("Watch" of a risk level) | That definition or class to confirm first, with its document and meaning shown in the question, then the other candidates |
| A value left open (**Value left open**): which subject, which period or which item | The candidates |
| A value of a column that has no number where each value counts as one: a definition says High is 3, Medium 2 and Low 1, and rows the question reads hold Critical | The number to count it as, in the person's own words, or one option: leave those rows out |
| Rows from before the day a document applies its definition from ("this holds for every visit made from 1 May 2031"), where it does not say how they are counted | Only the rows from that day on, or the earlier ones by the same definition |
| Several relationships between two tables that take some row to different rows, or that no analysis compared (`path.ambiguous`) | The join routes to pick from, which the server finds among the knowledge's joins |
| No path could answer for want of a word's meaning | The word, with up to 4 options |
| More independent calculations than are split automatically (8) | A scope selection (next section) |

A word that calls something the data holds by another name, and could name nothing else in it, is not asked back: asked what they mean by "unpaid", a person can only say the word again. The answer reads it and says how beside its figures (`word.read_as`). That holds whether the word is one column, a table, or something no single column holds, such as a score a document computes. So it does for a word it read the same way in the answer before, and for a word of the model's own that the person did not write. It holds too for a word the model tied to no column and read as what a definition already says, whatever else the word could name: a document's, a term's, or one the person gave when a word was asked back ("delay" as the glossary's "Days Overdue"). A word that needs a rule someone has to set, such as a limit or a grade ("large customers"), is asked, unless the model shows what already settles it (below). The model says which of the two a word is when it writes the spec (`assumed_terms`), and code adds any other column whose own label says the word.

Code also reads the spec itself. If the model calls a word another name but works one number out of several columns for it (an "adjusted bounce ratio" as the bounce rate times one less the click-through rate), or keeps rows for it by several columns or by another word's definition, the word has a rule and is asked. It is asked too if the model keeps rows for it from a number of its own ("big orders" as another name of the amount, with the orders of 500 or more kept). These are not asked:

- Several columns that are each shown by themselves
- Two dates, which are the two ends of one length of time
- A word that names every column of its number ("the gap between the news score and the social score")
- A word whose definition is named in its initials ("Vendor Network Centrality" read by the "VNC score")
- A limit that the question, the conversation, a document or the catalog writes, in figures, in words or in another unit ("over two hours" as 120 minutes), and 0, which only parts what is above it from what is below
- A word that only the person's reply to a question back said
- A word the person explains as they ask with it ("Large markets are the countries that sold 500 or more. List the large markets"), where the model read it as those words say

These words are asked before a question goes on to a later path too, because that path would read them by a guess of its own. Only words the person wrote are asked there, since no figure of the spec rests on them, and none is where the spec also says that the data lacks something the question needs.

A question whose reply would change nothing is not put to the person. Where it offers two or three options, code reads each of them in the place of the others and runs it, with no model call. When all of them give the same rows, the question is answered and the answer says so (`clarify.options_agree`). A spec that says its fields hold less than was asked is not compared this way, because its rows are only a part of the answer. The person is then asked before the question goes on to a later path.

Code reads the SQL of the answer as well, whichever path wrote it. Where it counts each value of a column as a number set for it (a weight, a score, a multiplier), rows of a value with no number would be left out of the sum or the average without a word. One query counts those rows, only among the rows the answer reads and never reading more than the answer did, and the person is asked what number the value counts as. Knoria never assumes one. It is not asked when any of these holds; the answer then says how many rows were left out (`figure.values_unnumbered`):

- The text that gives the numbers names the value too ("Critical is not scored")
- The person was asked about the value before in the conversation, and left it out or did not know
- The rows holding it are less than 1% of the rows read, or more than 8 values have no number

A number given in the reply is used from then on in the conversation, also inside a definition that is computed by its own calculation, and with `remember` it can be kept for the project. The question shows the numbers already set only when they come from the person's own words or from a document that person may open.

A question back costs the person a turn, so it has to ask what is open, all of it at once, and nothing that is settled. The model is therefore shown the question once more before the person is (`KNORIA_SECOND_LOOK`), when it asks one itself and when code asks about a word the model read by a guess of its own:

- What the question, the knowledge, an earlier answer or an earlier reply already settles is left out. Where nothing is left to ask, the question is answered instead
- What else is open and would change the answer is asked with it, at most five points on a line each, as the reading the model would take ("I would sort by the visits, the most first. Is that right?"), so that one reply settles them together
- Where the answer would be a table, the table itself is said as the last point, for the person to set right: what one row is, the columns in their order, the sort and how many rows are shown, with a label, a share or a date as it would stand there
- Where the model asked about a figure the data holds nothing for, so that no reply could make it computable, the question is refused with what is missing

A word the model guessed is answered in place of code's question only when the model shows what settles it. It copies the words that do: a document's sentence, a label or a value of the catalog, or what the person said before. Code takes the answer when every copy stands in what the model was given to read and the model settles each word so a second time. The answer then says how each of these words was read, and by what (`word.read_by`).

The question is asked as it was first written when the second look gives neither a question nor an answer, or an answer that rests on the model's own guess of a word asked about. What code asks about a value with no number, a relationship or a service is not looked at again. The second look is one more model call, and one more again before an answer takes the place of code's question. A question that asks about several words has no options to pick, so its text names the choices.

A document may apply a definition from one day on and say nothing of the rows before it. Knoria never assumes how those are counted. When a figure is computed by the calculation read from that definition, one query counts the rows of the answer from before the day, never reading more than the answer did, and the person is asked once when there are some. Nothing is asked, and no query is run, when the question's own period or condition begins on that day or later by the same date. The reply holds for every definition the document applies from that day, for the rest of the conversation and, with `remember`, for the project. SQL that the model or Ontop wrote does not say which definition it computes, so such an answer is given and says how many of its rows are from before the day (`figure.definition_before_day`).

![A question asked back, with its options, a reply in the person's own words and the checkbox that keeps the meaning in the knowledge](../assets/clarification.png)

A reply (`POST .../questions/{id}/reply`, or the MCP tool `reply`) takes one of these forms:

| Reply | Fields |
|-------|--------|
| Pick an option | `option` (its index) |
| Answer in words | `text` (up to 10,000 characters) |
| Keep the meaning | `remember: true` beside `option` or `text` |
| Confirm a scope selection | `scope_selection_id` and `selected_parts`, with no `option`, `text` or `remember` |

The question asked back becomes `clarified`, and the same question is recorded again as a new `running` question that carries the reply. It takes a slot like any question. A clarification that comes back unchanged after it was answered is not asked a second time. If the reply was in the person's own words, the question is read once more by the SQL path alone, which is given those words. If that does not settle it, or if the reply picked an option, the question ends as `not_answerable`.

An option can be answered in words ("the second one, and only this year's"). The model that reads the reply is given the options as the person saw them, and the option it takes is kept beside the person's own words. It counts as picked, here and in the questions after it, and what else the reply says is read with it. A reply that is one option's whole name is that option picked. A reply that takes none of them is read with what was offered, so "none of these" says what it turns down.

A relationship answered in words is the one the question is then computed by. Where the question also counts the rows of a table that belong to those (the scans of the parcels), they are read by it too.

A relationship picked from the options is put into the spec that asked for it, and no model writes that spec again. What the project documents say of its tables holds of it all the same: rows written twice are counted once, and a table that is to list every registered thing lists it.

A reply can answer with a name the project already defines ("by the realised rate", "loyal customers only"). The question is then read with that definition, as if it had said the name itself:

- A definition in a project document. Where it states a calculation the code can run, the figure is computed by it, and the answer says whose definition it used
- An approved term or metric, with its tables, also when the catalog is too large to be shown whole
- The rules of a document the reply names

The model that writes the answer reads a reply beside the question it replies to, so "yes" or "the second one" means what was asked, and a period it proposed and the person accepted is theirs. Where a definition was read out of the reply, the reply's own words go with it, for what else they say: an order, a rounding, which rows stay, or the day a length of time is counted back from.

Only the person's own words count. A name that only the model's reading of the reply contains adds nothing, and a word that two documents define differently is read with neither.

:::note
A reply with `remember` does not change the knowledge at once. It creates a pending change set (a group of changes to apply to the knowledge) titled "Term learned in a conversation: ..." that an editor decides in knowledge review (see [Knowledge](./knowledge.md)). Until it is applied, only the questions of the person who taught the term read it. A reply that agrees to one of Knoria's own proposals (for example a number for each grade) is that conversation's assumption and is never proposed as a knowledge change, and a relationship picked in a reply applies to that one question.
:::

---

## Split Questions and Scope Selection

When one question asks for two or more independent calculations, Knoria splits it into one part per calculation and answers each part on its own (a split question). When there are many parts, it first asks the person to confirm which parts to query: that is a scope selection. This feature is behind the deploy switch `KNORIA_SPLIT_QUESTIONS`, which `deploy.sh` sets to `1` (on) on every run unless its `--env-file` sets another value (see [Deployment](./deployment.md#default-settings)).

| Case | Switch on | Switch off |
|------|-----------|------------|
| 2 to 8 independent calculations | Status `split`: each part is asked as a question of its own | `not_answerable`; the message names the parts |
| A part that is itself several calculations, 8 or fewer with the others | They take its place among the parts, and nothing is asked | `not_answerable` |
| 9 to 16 parts, or a part whose calculations would make more than 8 | `needs_clarification` with a `scope_selection` to confirm | `not_answerable` |
| More than 16 parts | Asks the person to narrow the question | `not_answerable` |

A part is a stored question with `parent_id` set. It reads the same day, conversation and scope as its original question, runs as its own worker invocation, and may ask back on its own. At most 2 parts run at once (`KNORIA_PARTS_AT_ONCE`, 2 to 8); the next one starts as soon as any of them ends. With `KNORIA_PARTS_HERE` set to `1` (off by default), the parts that start first run inside the original question's invocation, so they do not wait for new ones to start; the parts after them are still invocations of their own.

A scope selection is a saved list of the proposed queries with an ID. The web app shows it as the card **Confirm what to query**, where the person sets each target to **Include** or **Skip** and sends the choice with **Query selected targets**. The server runs only the saved texts of the chosen indices, and refuses the reply when the knowledge changed since the selection was offered (a version that only adds translations does not count), or when the person's scope no longer covers the scope it was offered within.

![The Confirm what to query card on its Review tab: four of six targets included, two skipped, and Query selected targets](../assets/scope-selection.png)

---

## What an Answer Carries

| Field | Content |
|-------|---------|
| `status`, `engine`, `model_id`, `knowledge_version` | How the question ended, the path that wrote the SQL, the model used, and the knowledge version the answer was computed on |
| `columns`, `column_types`, `rows`, `total_rows` | The result's columns and rows, each column's type as the query engine reported it, and the full row count when the rows were cut |
| `sql`, `sql_pretty`, `source` | The SQL shown to the person (the query that ran, without the rules the person may not see), the same SQL laid out for reading, and the SPARQL when the Ontop path answered |
| `spec`, `reason_shown` | The `QuerySpec` the answer was made from, and how it read the question, in the person's words |
| `notes` | The notes on how it was computed: codes with values, which the screen shows as sentences in the reader's language |
| `read` | What the answering SQL read |
| `column_schema`, `column_readings` | Each column's role, and whether it reads as a percentage or a number |
| `fallthrough` | The fall-through records: the paths that did not answer, and why |
| `evidence` | What the project's documents state about what the answer computes |
| `clarification`, `scope_selection`, `parts` | A question back, a scope selection, or the parts of a split question |
| `refusal`, `message` | A refusal's code with its values, and the words shown |
| `elapsed_ms`, `tokens`, `scanned_bytes`, `billed_bytes` | Time, model tokens, and bytes scanned and billed |

![Two answers in a conversation, a chart and a single figure, each with View details](../assets/main-screen.png)

### Notes and Assumptions

A note is a short statement of how an answer was computed. It is stored as a code with values, not as a sentence, and the screen shows it as a sentence in the reader's language. For example, `period.relative` says which days a relative period was counted over, and `rows.excluded` reads "Rows where active = 0 are left out of every figure." Four notes are shown beside the figures, not only in the notes list: `told.assumed`, a proposal the person agreed to for this conversation, `word.read_as`, a word the knowledge does not define and how the answer read it, `word.read_by`, a word read by what the documents, the data or the conversation say of it, and `answer.figure_left_out`, a figure the question asked that was not computed. Words the answer read in a particular way are listed as `spec.assumed_terms`; the person can propose one as knowledge with **Yes, propose as knowledge**.

### Empty Values

In SQL, a sum of several values of one row, such as a base fee, fuel and extras, is empty when any one of them is empty, and a total, an average or a comparison leaves an empty value out without saying so. Often the empty value means that nothing was charged, and the row should count with 0 for it. Sometimes the value is not known yet, and leaving the row out is right. The data does not say which of the two it is.

After the SQL of the QuerySpec path or the SQL path has run, code looks for such sums in it. For each level of the SQL that has one (at most three levels), one query counts the rows the sum leaves out, only among the rows the answer reads and never reading more than the answer did. No query is needed when every row the analysis sampled holds a value of each of them (`empty_share`, see [Knowledge](./knowledge.md)).

- When a sum leaves out 1% or more of its rows, the model that wrote the query is told once how many rows are left out and which columns are empty in them. From the question, the person's replies and the project's documents it decides what an empty value means: it writes the query again with 0 in its place, keeps the query as it is, or asks the person.
- The answer says how many rows its sums leave out and which columns are empty in them (`figure.rows_left_out`), however few they are.

Three kinds are not counted, because there an empty value is right as it is: the time between two dates (a job that has not ended has no length yet), a change from the row before (the first row has none before it) and a sum of averages. An answer from Ontop is not checked either: its SQL keeps only the rows that have every value.

The model is told in the same way, once, of a figure that has no value in any row of the result while another column has one, such as an average over a condition that no row meets. An answer that still shows the figure says so (`answer.blank_figure_kept`).

If the query written again gives no answer, the first answer is kept.

### Rows Written Twice

A project document may say that several rows are one thing written again: two survey sheets of one number are one answer, or a sheet marked as a copy is not counted. Knoria reads such a rule once, when the document is analysed, and measures on the data whether the rows it speaks of are alike. Where they are, code counts each such thing once in every question that counts the rows of that table, or the rows that were written again with them, such as the replies on each sheet. The model that writes the query is told that code does this, and does not write it. The answer names the document (`document.rows_once`, or `document.copies_out` for rows that say themselves that they repeat).

A question about the repeated rows themselves, such as how many sheets were read in twice, counts every row, and the answer says so (`document.rows_every`).

What is not certain is not counted this way. The next path is given the rule's own words and writes its own query for:

- A figure or a condition that reads a column in which the repeated rows were found to differ, or which has another value on every row
- A rule that takes the last of several versions, or any other row by its order
- A table whose key was not verified, or is made of several columns
- A question that picks things by rows only one of the copies has, such as a query raised about one of two sheets

A calculation that a document defines, such as a response rate, is read as if no row were repeated and counts on the rule. Where the rule cannot be used, because its document was deleted or the person may not read it, the definition is given to the question in its words and is not computed by that calculation.

The rows are measured once. Copies written later that differ from their first row are not noticed until the rule is read again, which happens when the document is registered again after the catalog or the document changed.

### Rows Left Out of Every Figure

A project document may say that some rows are in no figure at all, such as a survey sheet handed in blank or one filled in for a trial. Knoria reads such a rule once, after the document's calculations, as a condition on the rows of one table. It then compares that condition on the data with what the calculations count. The rule is carried out by code only where two or more calculations were read with it and none of them counts such a row. When a definition was left unread because the document does not say how those rows are told apart, it is read again with that condition. Code then leaves the rows out of every figure that counts the rows of that table, or the rows the calculations count without them, such as the replies on a blank sheet.

The model that writes the query is given the rule's words with the rest of the document. When its query counts those rows and says nothing of them, it is asked once whether the question is about them. If it is not, code leaves them out, and the answer says which rows they are and names the document (`document.rows_left_out`).

A question about those rows themselves, such as how many sheets came in blank, counts them, and so does a question that follows it. Where the query does not show this by itself and the model said so, the answer says it too (`document.rows_left_in`).

Code leaves nothing out of:

- A list of rows, which shows each row as it is
- A question that names a row by its own key
- A figure of other rows that belong to those, where no calculation was read to count them without

Where the condition has no certain place in the query, such as in what a ratio is divided by alone, the next path is given the rule's own words and writes its own query. Code does not change an SQL or a SPARQL query that a model wrote. Where one counts those rows and reads no column that tells them, the model is told so once. It then leaves them out, or keeps the query as it is.

### Numbers Kept in Another Unit

A project document may say that data is kept in one unit and given to readers in another, such as payments kept in cents and reports in dollars, or weights kept in grams and given in kilograms. Knoria reads this once, when the document is analysed, for the columns the document speaks of. A total, an average or a breakdown of such a column is then given in the unit the document gives, and the answer names the document and both units (`document.unit_given`).

The numbers of a condition follow. For payments over 500 dollars, a column kept in cents is compared with 50000. Where code turned a number of the query for this, the answer says which (`document.unit_compared`).

A question that asks for the amounts as they are kept, such as a total in cents, is answered in cents. A list of rows shows each value as it is kept, and so does a figure that stands beside one of no known unit. The answer then says in which unit it is (`document.unit_kept`).

Code turns nothing where:

- No document says both units, or two documents say different ones of the same column
- One unit is not a fixed whole number of the other, such as another currency, or litres given in kilograms
- The query computes with a number of its own. The model that writes it is told both units and turns them there
- A document defines the figure. Its calculation was read with the document's own words on units
- A model wrote the query in SQL or SPARQL. It is given the document's words

### What Was Read

`read` lists what the answering SQL read: the tables, the join columns, the rules that left rows out, the partition ranges, the question's own conditions, and the numerator and denominator of each ratio. It is read off the SQL shown to the person, so a rule they may not see is counted as hidden and not named. For an answer from SQL a model wrote, `rules` is `null`: not recorded, which is not the same as none applied.

### Column Roles

`column_schema` gives each output column one role. The role comes from the plan that produced the result, never from header text or cell values.

| Role | Meaning |
|------|---------|
| `dimension` | A column the result is broken down by |
| `dimension_label`, `dimension_kind` | A column that holds the display name or the kind of another dimension column (`of` is that column's index) |
| `measure` | A computed figure |
| `unknown` | A column whose role the path could not confirm: all columns of model-written SQL, and results of the Ontop path in a shape its analysis does not cover |

### Review and Confirmation

Every answer a path gives is read once more by a second model call, the review, which compares what the SQL computes with the question. It names the kind of a difference (`condition_missing`, `condition_extra`, `figure`, `breakdown`, `period`, `ranks`, `other`) or lets the answer stand, and a review call that itself fails never blocks an answer. The first reading is not told what the project's documents state. When it doubts an answer and documents were given to the model that wrote the query, the answer is read a second time with those statements and the doubt, and the second reading decides: a limit that a document sets is not taken for one the query added, and a step that a document requires is one the query must hold. In a follow-up, what the person told Knoria about the question before it is marked as told of that question. It still says what its words mean, and SQL that follows the follow-up's own words where they ask for something else is not doubted for leaving it. When the QuerySpec path's answer is doubted, the spec is written again once with the doubt stated, and if that answer is doubted too the question is passed on. When the spec chose one of several relationships, the spec written again keeps the relationship and what is counted. If it changes either, or its answer is doubted too, the question ends `not_answerable` with `review.relationship_unconfirmed`. A spec whose relationship a person picked is not written again. When the SQL path's answer is doubted in a way that would have it refused, the model that wrote the SQL is told the doubt once: it writes another SQL, which is checked and reviewed as the first one was, or keeps its SQL, and then the doubt stands. When no other path answers, the doubted answer is served with its doubt, except for the first three kinds of the list (a condition of the question missing from the SQL, a condition in the SQL that the question does not have, another figure or unit), for which the answer is refused with a `review.*` code. An extra condition leads to a refusal only when it is certain that it is not a rule the answer applied.

An editor can confirm an answer that has SQL with **This is right · keep as a confirmed answer**. The confirmed answer becomes a worked example shown to the model for similar questions and, when the editor may read all of the data, a reference question (a question that answers are checked against) in [Evaluation](./evaluation.md).

### Document Evidence

`evidence` holds what the project's documents state about what the answer computes. Each item has the document, a kind (`definition`, `rule`, `metric`, `fact`), the text, a quote, and the segment the quote is in (a part of a document, such as a page or a slide). It is read from the knowledge graph (see [Knowledge Graph](./graph.md)) by the graph reader Lambda. The read begins when the SQL starts to run, and the answer waits up to 35 seconds for it. A read that fails or runs late leaves the note `documents.evidence_partial`. Evidence is read only for a person who may read all of the data, because a document may describe any table.

---

## Result Limits and Ordering

| Item | Value |
|------|-------|
| Rows shown | 1,000 |
| Rows read | 1,001: one more, so the answer knows it was cut |
| `top.n` (how many rows a top n keeps) | 1 to 1,000 |
| `top_per_group.n` (how many rows a top n in each group keeps) | 1 to 100 |
| Notes on a cut result | `answer.truncated`, or `answer.truncated_newest` when the newest rows are the ones kept, with `answer.rows_counted` when the full row count was taken or `answer.rows_uncounted` when it was not |

When the screen cut a result (`answer.truncated`), its details offer **Download all rows** in place of the CSV of the rows shown. It runs the answer's SQL again without the 1,000-row cap, with the access of the person who asked and on the data as it is now, and saves every row as a CSV file. Rows that the question or the SQL chose (a top n, a `LIMIT`, the newest buckets) are never extended, and when Knoria cannot prove that the SQL returns every row, it says why and makes no file. A file holds up to 1,000,000 rows or 1 GB and can be downloaded again for an hour without another query.

The QuerySpec path orders rows in the plan:

1. A sort the question asks (`sort`) is the shown order. It is by a figure (highest first, or lowest) or by a breakdown (its values ascending, or descending), and then, for rows alike in it, by each thing the question names next ("by branch, the largest sales first in each"). Rows with no value come last. A figure another thing follows is compared as the answer shows it, after rounding.
2. With `top`, the first n by the ranked measure are kept. Rows tied for the last place are taken in the order the sort names after that measure.
3. Otherwise a result with a time bucket is shown in time order, and when cut it keeps the newest buckets.
4. Otherwise bins and labels keep their defined order, and other rows are ordered by the first measure, highest first (by a ratio or difference made of two measures, when the answer has one).

With `offset` and no `top`, the rows skipped are the first n of the order asked or, when none is asked, of the first figure above.

Every order ends in the whole set of group columns, so equal figures never make the rows differ from one run to the next.

The later paths keep an `ORDER BY`, `LIMIT` or `OFFSET` their SQL states. A simple grouped result with no order gets a default. One grouped by a time bucket is shown in time order and, when it is cut, keeps its newest buckets. Any other is ordered by the first aggregate descending, then the group columns ascending, NULLs last. A result with more rows than the 1,000 shown, whose order cannot be proved to be fixed, is not served as an answer: the SQL path is asked once to add a deterministic order, and the Ontop path passes the question on with `result.order_unproved`.

---

## Stopping a Question

A running question can be stopped before it answers. This feature is behind the deploy switch `KNORIA_STOP_QUESTIONS`, which `deploy.sh` sets to `1` (on) like the switch for split questions. While it is off a stop request is refused with HTTP 409 and the composer shows no stop button.

1. The asker, or an owner of the project, selects the stop button, labelled **Stop answering** (`POST .../questions/{id}/cancel`).
2. `cancel_requested` is written on the question, only while it is `running`.
3. The worker checks it before each path, each model call and each query. A query running at that moment is stopped in Athena.
4. The question ends as `cancelled`. Its answer keeps only the tokens spent and the bytes billed.

A stop request for a question that already ended returns the question as it is.

---

## Models

| Model ID | Composer label | Shown as |
|----------|----------------|----------|
| `global.anthropic.claude-sonnet-5-5` | Claude Sonnet 5.5 | Default · balanced |
| `global.anthropic.claude-opus-5-5` | Claude Opus 5.5 | Deeper · slower |
| `global.anthropic.claude-haiku-5-5` | Claude Haiku 5.5 | Faster · lighter |

The default model is set by `KNORIA_LLM_MODEL_ID`, and the list of models to pick from by `KNORIA_QUESTION_MODELS`. Only Claude model IDs are accepted: a question's model calls carry the customer's schema, samples and words, so a setting that names another family fails validation. Model calls use a 10 second connect timeout, a 120 second read timeout, and at most 3 attempts.

### Forced Tool Calls

Each path needs one answer of a known shape from the model. So its request forces a tool call: the model must call the named tool and answer in that tool's schema, for example `record_query` for the `QuerySpec` and `record_review` for the review. Claude Sonnet 5.5 and Opus 5.5 refuse a forced tool choice, so Knoria sends such a request one of two ways. The choice depends on the tool's schema, not on the model:

| Way | Used when | How |
|-----|-----------|-----|
| Structured output | The tool's schema has a strict form within the limits (at most 24 optional and 16 union-typed properties) | The schema is sent as `outputConfig.textFormat` with type `json_schema`; the JSON answer the model returns is read back as the tool call |
| Chosen call | No strict form exists or it is too large, as for `record_query` | The tool choice is left to the model (`auto`), and the last line of the system prompt tells it to call the tool once |

Constraints that structured output cannot hold (numeric bounds, string lengths, `minItems` above 1) move into the field descriptions, and the path's own validation still enforces them. If Bedrock rejects a strict schema as a grammar that is too large, the request is sent again as a chosen call.

---

## SQL Firewall and Member Scope

The SQL firewall is the check a query passes just before it runs. Whatever wrote the SQL, it runs only if it is one read-only query over tables the knowledge holds, all in one source, that reads no table or column the asker is kept from. A member's data scope (the tables, columns and rows an owner lets a Viewer member see) also narrows the knowledge the model is shown, and an exclusion rule (a rule that leaves rows with a certain value out of every figure) that reads data a member may not see is applied without being named: see [Security](./security.md#member-scopes-and-the-two-walls).

---

## Scan Limits

The data that a question's queries may scan is limited, and the limit is checked twice: by an estimate before a query runs, and by watching the bytes scanned while it runs.

| Check | When | Limit | Result |
|-------|------|-------|--------|
| Estimate | Before the QuerySpec path's SQL runs | 20 GiB | `not_answerable` with `cost.estimate`, or `cost.estimate_fits`, which says how many days fit |
| Cap | While any question query runs | 20 GiB by default (`KNORIA_QUESTION_SCAN_LIMIT_BYTES`) | The query is stopped. On the QuerySpec path the question ends `not_answerable` with `cost.cap`; a later path's stopped query counts as a failed run |

The estimate multiplies the partitions the SQL keeps of each table by the bytes per partition of the columns it reads. It refuses only on reads that the analysis measured and validated against real scans; an unmeasured read refuses nothing. The cap is enforced by reading the bytes Athena reports while the query runs, and the bytes of a stopped query are still billed and recorded in `billed_bytes`. Both refusals of the QuerySpec path are final: no later path tries.

---

## Stored Answers When a Scope Narrows

A member's answer was computed within the scope they had when they asked. An owner may narrow that scope later, so every read of a stored question for a person is checked against that person's scope as it is now.

| The reader's scope now covers | What is served |
|-------------------------------|----------------|
| All of the data | The question as stored |
| What the SQL read, and the scope the answer was made within | The answer, without document evidence and without the SQL of a passed-on path that reads outside the scope |
| What the SQL read, but not the wider scope it was made within | The computed parts only: rows, SQL, computed notes, column roles. Not the model's words, the question back, the parts of a split question or the fall-through records |
| Less than the SQL read | The question text alone, with `withheld: "access.narrowed"` |
| The data, but not a document that says what the answer computes | The question text alone, with `withheld: "source.access"` |

The check re-reads the stored SQL: each table must be one the knowledge names, and each table and column must be within the reader's scope. A reader kept to some rows is shown an answer's rows only when the answer was made within the rows that reader may see. For example, an answer made over store 3's rows is not shown to a reader who sees only store 4, and an answer made over every row is not shown to a reader who sees only store 3. A copy served with fields removed is never written back to the store. For an answer withheld as `access.narrowed` the web app shows: "The data you may see changed after this was answered, so its answer is not shown. Ask a project owner if you need it." For one withheld as `source.access` it shows: "This answer cannot be shown now."
