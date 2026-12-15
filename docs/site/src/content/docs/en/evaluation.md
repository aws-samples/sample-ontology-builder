---
title: "Evaluation"
description: "How Knoria checks answers against reference questions: in the product, and as the gate for a knowledge change"
---

## Overview

Knoria checks whether its answers are right with reference questions. A reference question is a question saved in the project with the checks its answer must pass. It is asked through the same path a person's question takes: the project's knowledge (the project's ontology), the model, the compiler and the query engine. The strictest check compares the rows of the answer with the rows of a reference SQL (the SQL taken as the correct answer); this is execution accuracy. The reference SQL runs on the source its tables live in.

A project editor keeps the reference questions in the project and runs them in the **Knowledge evaluations** dialog. A run gives a verdict per question (passed, not met or unchecked) and, when it compares two answers, an outcome per question (what changed between the two answers, such as improved or regressed).

```
Reference question
  ├─ Ask it through the answer path (knowledge → model → compiler → query engine) → answer rows
  └─ Run the reference SQL on the same source → reference rows
        ↓
  Compare the rows (as a multiset: duplicates count, order does not; columns matched by their values)
        ↓
  Verdict per question
```

For the answer paths themselves see [Answering](./answering.md) and [QuerySpec](./queryspec.md).

---

## How Rows Are Compared

A `sql_result` check compares the answer's rows with the rows of its reference SQL. The reference SQL is exactly one `SELECT`, parsed in the Trino dialect.

| Rule | Detail |
|---|---|
| Row count | Must be equal. Two empty results match |
| Columns | Names and order do not matter. Each reference column maps to a distinct answer column that holds the same values. The answer may carry extra columns |
| Rows | Compared as a multiset under that mapping: duplicates count, order does not |
| Order | Compared when the reference SQL ends in `ORDER BY` with `LIMIT`. When several rows tie for the last places, any of the tied rows is accepted. To find them, a form of the reference SQL that ranks its rows runs once |
| The question's day | A reference column that the reference's own condition fixes to one day may be left out of the answer |

Each column is read by the type the engine reports. When the engine reports none, the kind is inferred from the values and the verdict records that.

| Kind | Compared |
|---|---|
| Integer | Exactly |
| Decimal | At the column's scale (its number of decimal places) |
| Float | Within a relative and absolute tolerance of `1e-9` |
| Date | As the day |
| Timestamp | As the instant, with trailing zeros of the fraction trimmed |
| Text, boolean | As exact text |
| Mixed kinds | These pairs are compared with each other: number with number (float tolerance when either is a float), date with timestamp, date or timestamp with text (the text read as a day, or a month as its first day), and a number that is the start of a bucket with a range label such as `10~20` |

---

## Evaluation in the Product

**Knowledge evaluations** opens from the knowledge screen and from the screens where a change is reviewed. Reading needs a member who sees all of the project's data; adding questions and starting runs needs an editor. The dialog has the tabs **Reference questions** and **Runs**, and editors also see **Register from files or chat**.

![The Knowledge evaluations dialog on the Runs tab: the runs, and one question's result with its reference SQL](../assets/evaluation.png)

### Reference Questions and Checks

A reference question holds the question, an optional question date (the day the question is treated as asked on), up to 4 replies to expected ask-backs (questions Knoria asks back when a term or a choice is open) and 1 to 12 checks. A project holds up to 1,000 reference questions. Each edit makes a new revision, and a run pins the revisions it used.

| Check (`kind`) | Label in the dialog | Passes when |
|---|---|---|
| `status` | Expected behavior | The answer ended as expected: `answered`, `needs_clarification`, `not_answerable`, `split` or `cancelled` |
| `contains`, `not_contains` | Contains text, Excludes text | The response holds, or does not hold, the text |
| `number` | Numeric range | The value of a one-row result lies between `minimum` and `maximum`, within `tolerance` |
| `row_count` | Result row count | The number of rows lies in the range |
| `sql_result` | Reference SQL result | The answer's rows equal the rows of the reference SQL, by the comparison by type |
| `latency`, `scan_bytes` | Response time (ms), Billed scan (bytes) | The answer stayed within the limit |
| `rubric`, `semantic` | Business criterion (model), Meaning match (model) | A model grader scores the response at or above `threshold` (default 0.8) |

Each check is marked required or not, and only required checks decide the verdict. A reference question needs at least one required check of a kind that can establish correctness: `contains`, `number`, `row_count`, `sql_result`, `rubric` or `semantic`. Status and performance checks describe an answer and do not show that it is right. The reference SQL of a `sql_result` check is never given to the answering model.

The save button on an answer (**Save**, or **Save as reference** on a document answer) opens the **Save as a reference question** dialog, which seeds a reference from it. The dialog labels it a regression reference (one that checks that the product still answers as it did), "separate from independently verified ground truth".

### Registering from Files or Chat

On the **Register from files or chat** tab, an editor uploads files that hold questions, or talks with a registration assistant, to prepare drafts of reference questions. The registration assistant is the evaluator, an agent that runs on Bedrock AgentCore Runtime. In S3 its IAM role reads and writes only under the `evaluation-imports/` prefix of the project folders (`projects/*/evaluation-imports/*`), where the registration files are. The role's policy does not hold it to one project. See [Agents](./agent.md).

| Item | Value |
|---|---|
| File formats | XLSX, CSV, TSV, PDF, DOCX, TXT, MD |
| File limits | 4 MiB per file; 5 files and 8 MiB per registration session (a set of uploaded files, a conversation and drafts); a PDF of more than 30 pages is refused |
| Drafts | Up to 200 per session, visible only to the person who started the session |
| Assistant tools | `read_source`, `list_drafts`, `get_draft`, `propose_cases` (up to 8 drafts per call) |
| Turn limits | 12 model calls or 180 seconds per turn (one message from the person and the assistant's work on it, up to the end of its response) |

A draft made from a file quotes the question as written and points at its row or page. A SQL that a file records as one that was run in the past is an observation, not a reference SQL: using it as a `sql_result` check needs the person's confirmation, and it is refused when the file records that answer as incorrect. Registering the selected drafts does not start a run.

### Runs and Results

1. On **Reference questions**, select up to 200 questions.
2. Set **Model to evaluate** and, to compare models, **Model to compare**. Turn on **Compare before and after** to answer each question twice.
3. Set **Total run scan budget (GiB)**: 10 by default, at most 100.
4. Choose **Evaluate selected questions**.

A run answers privately: it writes nothing to the project's knowledge or conversations. The question date is fixed, but queries read live data, so data that changes between two answers can change an outcome.

| Verdict | Shown as | Meaning |
|---|---|---|
| `passed` | Passed | Every required check passed. A reference question may name choices that a response may ask back about instead of answering (a region or a period, for example). A response that asks back about such a choice is judged by the grade of that ask-back alone |
| `failed` | Not met | A required check failed, or the response was not an answer (an ask-back or a refusal to answer, for example) and no required `status` check expected that |
| `unverified` | Unchecked | A check could not be judged: a truncated result, a failed query or model call, or no required check that can establish correctness |

| Outcome | Shown as | Meaning |
|---|---|---|
| `improved`, `regressed` | Improved, Regressed | The verdict went from failed to passed, or from passed to failed |
| `changed`, `unchanged` | Changed values, Unchanged | Same verdict; the exact result differs, or is the same |
| `unverified` | Not compared | A side could not be judged or compared |
| `intended` | Intended change | A person confirmed a regression or a changed value as meant, with a reason |

### The Evaluation Worker

Runs execute on a Lambda function of their own (`EvaluationWorker`).

| Item | Value |
|---|---|
| Accepted event | Only `evaluate_registered` with a project ID and a run ID |
| Timeout and memory | 15 minutes and 8,192 MB. A longer run continues in a new invocation from its checkpoints |
| Concurrency | Reserved at 2 for the install, no asynchronous retries, one active run per project, 4 cases (the reference questions of a run) at a time |
| Lease (a time-limited claim on the run) | 960 seconds. A run whose lease expires becomes `interrupted` and can be resumed with **Resume remaining cases**, unless its code, prompt set (the set of prompts the run uses) or settings changed or its budget is spent |
| Answer path | The question engine (the part of Knoria that builds and checks the SQL, runs it and returns the answer), asked directly. Where the project's web chat answers with agent turns, the run asks the web chat's agent (the answerer) instead: when `KNORIA_AGENT_CHAT` is on, or when the project has an analyzed document, a document collection with documents, or active knowledge without tables |

---

## Evaluation as the Gate for a Knowledge Change

Two readings stand between a proposed change and the active knowledge. See [Knowledge](./knowledge.md) for the review flow.

| Reading | What it does | Limits |
|---|---|---|
| Impact review | Recompiles stored questions that were answered through QuerySpec on the knowledge the change would make, then runs and compares the results of those whose SQL differs | The newest 300 questions, one per wording; up to 6 result comparisons within 20 seconds |
| Reference evaluation | Answers the selected reference questions before and after the change | The run limits above |

The impact review returns an `impact_token`: a hash of the project, the base version (the knowledge version the change was made from), the changes (with the waiting change sets applied with them, or the candidate version's number) and the source revision. It is a staleness check, not an authorization. An apply sends the token and the base version back, and the API answers 409 when:

| Code | When |
|---|---|
| `knowledge.base_moved`, `knowledge.impact_stale` | Another version became active, or the changes differ from those the review was made for |
| `evaluation.stale` | The run named in the request is not the newest comparison run for this token |
| `evaluation.running` | That run is still queued or running |
| `evaluation.review_required` | That run has a question whose outcome is `regressed` or `changed` and is not yet confirmed as intended |
| `evaluation.unverified` | That run did not complete, or a question did not pass, and the person did not acknowledge the unchecked items |
| `knowledge.review_conflict` | Another write conflicts with the change |
| `knowledge.held_answers` | For a candidate version or a registry decision: an answer that an editor confirmed, or that a reference question was saved from, would break or change, and the person did not acknowledge it |

A reference evaluation is not required to apply a change: with no comparison run for the token, the apply proceeds on the impact review. When a run exists, its result binds.

---

## Improvement Proposals after an Evaluation

From a finished run, **Improvement proposals** opens a workbench. It shows a diagnosis of the run's results, and in it a person drafts a proposed knowledge change, validates it and applies it. The workbench keeps observations apart from hypotheses and applies nothing by itself.

| Step | What it does |
|---|---|
| Diagnosis | Reads the stored records of the run with rules, without a model call. Each diagnosis is `confirmed`, `hypothesis` or `insufficient_evidence` |
| Split | Groups cases that come from the same file or share a question template (questions that differ only in numbers or quoted values) and assigns whole groups to a generation set (the cases a proposal is made from) or a holdout set (cases kept out of proposal making, for validation) |
| Model diagnosis | Optional. **Run model diagnosis** takes up to 5 generation cases and a limit of at most 1 USD. Holdout cases are refused as input |
| Draft | **Draft from documents** takes candidate definitions from a project document that is independent of the files the reference questions came from |
| Validation | **Start this validation** starts a comparison run over the proposal's cases, the holdout cases, cases that passed before, affected cases and up to 10 controls picked from the remaining cases |
| Apply | **Apply validated changes** goes through the same change path as any knowledge change and is refused while a blocker remains |

Blockers include a changed reference revision, changed knowledge or source, an unresolved regression, unverified checks, and a validation that needs more than 85 cases. The workbench warns when no unexposed holdout case exists (one not yet used in making or validating a proposal) and when a change would define a term for the whole project.

---

## Reading a Result Honestly

| Figure | What it shows | What it does not show |
|---|---|---|
| A pass on a reference SQL the customer's data team wrote | Agreement with an independent reading of the question | Anything about questions outside the set |
| A pass on a reference saved from the product's own answer | That the product still answers as it did | Independent accuracy: the reference is what the product itself answered |
| A pass from a `rubric` or `semantic` check | A model judged the response against the criterion | SQL or numeric correctness |
| `unchanged` in a comparison run | The exact result is the same in both answers | That the result is right |
| An impact review with unchanged results | Stored QuerySpec questions compile and return the same | That a business definition is correct |

:::note
Report the `unverified` verdicts beside any share of passes. An `unverified` verdict is neither a pass nor a failure.
:::
