# Knowledge publication and review

A project can answer from published source evidence before an editor promotes shared definitions. Keep these two versions separate. A document or web page has its own analysis, content revision and evidence locations. The project's canonical knowledge version contains the definitions, mappings, rules and verified relationships used across sources.

## From evidence to a decision

| Record | What it establishes |
| --- | --- |
| Observation | What a particular source revision says and where the statement can be checked. Identical observations from the same source and extraction are registered idempotently. |
| Candidate | A possible definition or change, with supporting and conflicting evidence. A shared name alone does not establish equivalence across business scopes. |
| Review case | The alternatives relevant to one decision. It includes the versions of the case, support and underlying definitions that the editor inspected. |
| Decision | The chosen alternative, reviewer, reason, prerequisites and outcome. Prior decisions remain available when evidence changes. |
| Knowledge version | An immutable published snapshot. Queries keep using the active version while a candidate is under review. |

A document analysis captures the active knowledge version at intake. Each batch and retry for that analysis uses the same version. A later proposal is compared with the knowledge active when the proposal is prepared. This distinction prevents concurrent publication from changing what an extraction means halfway through a document.

Repeated statements can share a proposal while keeping each citation. Competing definitions remain independently reviewable. The editor may accept, reject, keep alternatives separate or defer. A new alternative or a change in the premise can reopen a decision. Removing a source can make a citation unavailable. It preserves the history of the published decision and prompts review where that missing support matters.

## Making a change

An editor can teach a term or alias, link items to a common meaning, correct an answer's condition or calculation, and propose a relationship. A suggested edit is limited to the tables, columns and other references visible in that project. For a manually proposed join, the server verifies the parent key and measures matching child keys before publication. `KNORIA_JOIN_WRITES` controls writing the supported join representation.

The impact preview recompiles stored QuerySpecs against the proposed knowledge. A reference-question evaluation asks the questions again. The first check shows whether a stored calculation changes. The second measures what a person asking today would receive. Applying a change rechecks the base version, the change fingerprint, source revision and any relevant evaluation or reviewed differences. Concurrent edits can require another review. An inactive candidate does not immediately change the answers served to users.

Reanalysis can propose an alternative calculation for an established metric. It takes two distinct successful analyses that observe the same alternative to create that proposal. A retry of one analysis counts once. A failed or partially read source cannot supply confirmation for unread tables. An analysis-only proposal can close when newer published evidence supersedes it. Explicit decisions and proposals carrying independent documentary or human evidence keep their own review history.

The recommendation evaluator compares proposed links using synthetic pairs of definitions. It reads local files and writes a development report.

```sh
uv run python scripts/knowledge_recommendation_eval.py scripts/fixtures/knowledge-synthetic.json \
  --out "$RESULTS_FILE"
```

## Learning from answered and unanswered questions

When an editor confirms an answer with SQL, Knoria saves it as an example for similar questions. For an editor with full project data access, Knoria can also create a reference case from the same question, its date and the result it returned. The case can reveal when a later knowledge change alters an answer that someone has already checked. See [reference questions and evaluation](evaluation.md).

An editor with full project data access can build the gap queue with `POST /projects/{project_id}/gaps/build`. It groups similar questions from the past 14 days using signals such as unanswered questions, requests for clarification and feedback that an answer was unhelpful. From a group, the editor can open the suggested fix on its newest question or set the group aside with a reason.

## Source access and recovery

Document, website, table and field permissions apply when evidence is searched, displayed or cited. A visible term does not grant access to its original document. For a member kept to part of the data, a term, metric, concept or relation type is visible only in the words of the documents they were granted: `application.knowledge.views.view_of` reads a version for a person, and every path that shows knowledge or sends it to a model goes through it. A new path must do the same; `test_knowledge_views.py` fails on one that cuts the snapshot itself.

Which documents put each text into the knowledge is kept in the version's evidence (`EvidenceLedger.words`), by the text's mark and not the text. One thing is kept by its letters: a document's sentence that a person quotes within a text of their own, which nothing else tells once its own item is gone. `core.knowledge.wording` holds the rules: `heard` follows a list of changes, `followed` a text that was copied to another item, `recounted` reads an earlier version again from the changes it records, and `without` leaves the hidden texts out of an item. `None` means that nobody recorded it, which is read as closed; an empty mapping means that no document wrote any of it. A path that publishes a version passes its evidence through `evidence.apply` or `evidence.carry`; `apply_sets`, which the API and the operator commands share, takes the evidence review as a required argument. Whether a person's text says a document's sentence again is told by letters alone (`core.knowledge.likeness`), against every sentence the knowledge says in a document's words and every one that a change waiting for review would write (`EvidenceReview.waiting`). A sentence of a document that neither says is a person's to write.

What a model writes is not compared, for it can say what it read in other words and in another language. It is held to all that the model may have read: the documents the knowledge is in the words of (`views.words_in`, `wording.read_in`), those the person who asked may read (`QuestionRunner.read_by`, `conversation_read`), and those its tools named (`agent_run.read_in_turn`). A path that keeps what a model wrote carries them with it: `TermKnowledge.documents`, `ChangeSet.read_with`, `ChatMessage.read_with`, and `ChangeInput.read_with`, with which the web app returns what a draft had read. A choice that code offered in a document's own words (`Option.documents`) is that document's alone. A new prompt whose words are kept must do the same.

Five test files hold this with marked document text. `test_document_leaks.py` reads every GET route, the tools of an agent, the MCP resources and what a model is sent, for a member who was granted none of the documents and for one who was granted one of them. `test_document_words.py` publishes documents' changes through the approval route, edits, translates, merges, keeps and restores them, and then reads again. `test_document_words_again.py` does the same for what is quoted, reworded or written on another item. `test_model_words.py` holds what a model wrote: a proposal, a question back, an assumption, an answer in words, the draft of a fix. `test_visible_fields.py` fails on a field of the knowledge that no one has said how to show. A new way to write knowledge belongs in the second, third or fourth one. A confirmed example records the knowledge, source and scope available at confirmation. Publication and restore validate references, including metric denominators. A missing denominator blocks publication. Derived comparisons that refer to removed metrics can be cleared in a new version.

For an installation using the registry, `KNORIA_KNOWLEDGE_REVIEW_MODE` selects `legacy`, `observe` or `review`. The API and worker must use the intended mode. With observation registration enabled, an editor with access to the full project can retry registration of up to ten completed document analyses with `POST /projects/{project_id}/knowledge/review/reconcile` and `document_ids`. The handler reads the stored analyses. Its current-knowledge reconciliation examines twenty candidates per page.

For a reference repair, take a preview and retain the reported base version and digest. `prepare` creates an inactive candidate. Compare what carries forward before promoting the reviewed version.

```sh
uv run python scripts/repair_knowledge_references.py preview "$PROJECT_ID" --out "$PREVIEW_FILE"
uv run python scripts/repair_knowledge_references.py prepare "$PROJECT_ID" \
  --expected-version "$BASE_VERSION" --expected-digest "$DIGEST" --out "$CANDIDATE_FILE"
uv run python scripts/knoria_ops.py carried "$PROJECT_ID" "$BASE_VERSION" "$CANDIDATE_VERSION"
uv run python scripts/repair_knowledge_references.py promote "$PROJECT_ID" "$CANDIDATE_VERSION" \
  --by "$OPERATOR" --reason "$REVIEW_REASON" --out "$PROMOTION_FILE"
```

A local preview can also read a stored snapshot with `--snapshot`. Promotion rechecks the current source and candidate. The [identifier migration guide](identifier-migrations.md) covers changes to the identity or scope of an entity. The [knowledge access guide](knowledge-access.md) explains how questions select from the published snapshot.
