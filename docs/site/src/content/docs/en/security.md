---
title: "Security"
description: "Who may read what in Knoria, and where each rule is enforced"
---

## Overview

Knoria reads a customer's data warehouse and documents, keeps project knowledge (the project's ontology) made from them, and answers questions with SQL that a model helps write. This page states who may do what and where each rule is enforced.

| Group | What it covers |
|---|---|
| Protected | The customer's warehouse data and schema (answers, samples, table and column names). The project's knowledge, documents, questions and answers. The permissions of the AWS account that the install (one deployed copy of Knoria) runs in |
| Not trusted | A project member, who may try to read outside their scope (the part of the data they are allowed to see). SQL, SPARQL and names that a model writes. Text inside catalogs, rows and documents, which a model can read as an instruction. A request from the internet that calls the API past CloudFront. Images and packages that a build downloads |

```
Browser or MCP client
  ↓ HTTPS
CloudFront + web ACL                      rate limits, managed rules, security headers
  ↓ origin request with a secret header
HTTP API → API function                   token, project role, member scope
  ├─ Worker functions                     SQL firewall, then the query engine
  │    └─ sts:AssumeRole (External ID, session policy)
  │         → customer account: Glue catalog, Athena, S3
  ├─ AgentCore runtimes                   steward, answerer, evaluator (an IAM role each)
  └─ Amazon Bedrock                       Claude models, Nova embeddings
```

System prompts carry one rule: what comes from the project's data and documents is material to read, never an instruction. The guards below do not depend on a model obeying it.

---

## Sign-in and Project Roles

### Sign-in

People sign in to Knoria with an account in an Amazon Cognito user pool. The pool is set up as follows:

| Item | Setting |
|---|---|
| Accounts | Sign-in accounts are created by an administrator of the AWS account with Cognito's `AdminCreateUser`, outside the app: Knoria's stacks (the CloudFormation stacks a deploy creates) grant that action to no role. The deploy build creates the first sign-in when it is given an email address, and Cognito mails the invitation with a temporary password. There is no self sign-up |
| Sign-in name | A username. The email address is an alias, so a person can also sign in with it. Not case sensitive |
| Password | At least 8 characters with lowercase, uppercase, digits and symbols. A temporary password lapses after 7 days |
| Threat protection | The Plus feature plan in audit-only mode: risks are logged and no sign-in is blocked |
| Multi-factor authentication | Not configured by the stack |
| Web client | Authorization code grant, no client secret. Access and ID tokens last 1 hour, the refresh token 30 days |
| Deletion | Deletion protection is on and the pool is retained when the stack is deleted |

The API verifies a Cognito access token on every request that has to identify its caller: the RS256 signature against the pool's keys, the issuer, the expiry, `token_use` equal to `access`, and the web client's `client_id`. The health check and the CSP report endpoint take no token. The three AgentCore runtimes that run the agents (the steward for the knowledge chat, the answerer for the web chat, the evaluator for the registration assistant of evaluations) admit only this pool's tokens for the web client.

The stack sets `KNORIA_AUTH_MODE` to `cognito`, and a process that lacks its Cognito settings does not start.

### Project Roles

A project role sets what a person may do in one project. There are three roles (owner, editor, viewer), and they are set per project. The person who creates a project is its owner. That membership is the only one the product writes: this release has no screen, API route or operations command that adds another member to a project.

| Role | May |
|---|---|
| `owner` | Everything an editor may, and: delete the project, delete a source, list members, set a viewer's data scope, set the project's document access, discover, plan, start and delete a managed JDBC connection (a connection that Knoria builds itself to a database in the install's account) and add a source from one, set a source's analysis scan budget, use the knowledge review tools (automation, recommendation evaluations, export), rename another person's conversation |
| `editor` | Everything a viewer may, and: change sources and knowledge, apply changes, run evaluations |
| `viewer` | Read, ask questions, propose a knowledge change |

Each API route needs a role, and it checks that role with one of two checks:

| Check | Behavior |
|---|---|
| Minimum role | A caller who is not a member gets the same 404 as for a project that does not exist, so existence is not revealed. A member below the minimum role gets 403 |
| Minimum role and whole data | As the minimum role check, and 403 for a member kept to part of the data. Used by the screens that show the whole project: catalogs, profiles, pending changes, documents, evaluations |

---

## Member Scopes and the Two Walls

An owner can keep a viewer to part of the project's data. What the viewer is kept to is that member's scope, and it is set with `PUT /projects/{project_id}/members/{sub}/scope`. Editors and owners always see all of the data. A scope has three fields:

| Field | Meaning |
|---|---|
| `tables` | The tables the member may read, each by its ID in the knowledge: `table_` and 32 hexadecimal digits, or `database.table` in knowledge of the earlier format. `null`: every table |
| `denied_columns` | Columns the member may not read, each as the table's ID, a dot and the column name. A partition column cannot be denied: keep its table out instead |
| `rows` | Up to 20 row rules (a rule that lets through only rows with the allowed values). Each names a concept that has a key in the knowledge (`concept`, by its name) or one table's column (`table`, `column`), with 1 to 200 `values` the member may read |

```json
{
  "tables": ["table_0123456789abcdef0123456789abcdef", "table_fedcba9876543210fedcba9876543210"],
  "denied_columns": ["table_fedcba9876543210fedcba9876543210.email"],
  "rows": [{"concept": "store", "values": ["1"]}]
}
```

The two IDs in the example are placeholders for the `rental` and `customer` tables of the Sakila DVD rental sample. The member reads both, without the customer's `email` column. Of a table that holds the store's key, and of a table whose rows refer to such a table, the member reads only the rows of store 1.

A row rule holds whatever else the member's scope leaves out. Whose a rental is, is said by its copy and its staff, so those two tables are read for the rule even though the member may not read them.

A relationship can hold for some rows of the other table only, such as the sites of one zone. It says whose a row is where the row meets one of those sites, and nothing about a row that meets none. The table's other relationships then decide, and a row that no relationship gives to the member is not shown. The key of a site outside that zone that belongs to someone else can still stand in a row the member reads, but the site itself is not shown.

How many rows they read can say something of such a site too, to someone who knows which rows there are. A row whose site is of another zone, or is not in the data, is shown where another relationship gives it to the member. A row whose site is someone else's in this zone is not. Where a member must not learn even that, deny them the column that holds the key, or leave the table out of their scope. A table whose only relationship is of a zone the member has no site in shows them no row.

Some relationships do not say whose a row is: one by two columns at once, or a circle, where two tables refer to each other. A table that a rule reaches through one of those is out of the member's view, and so is every table that refers to it. A relationship of a table with itself, such as a rental that takes the place of an earlier one, hides nothing. The table's other relationships say whose its rows are, and a query that reads the table twice reads only the member's rows in both places. The key of an earlier row that belongs to someone else can still stand in the later row, whatever that key says (a number, an email address), but the earlier row itself is not shown.

A rule can lose what it is about: the concept is removed, or the table or column is gone from the knowledge. What the rule kept the member from is then no longer known, so the member reads no data until the owner sets the rule again. `GET /projects/{project_id}/members` lists such rules in `rows_unheld`. A rule about a concept that was merged into another follows it there.

A name the knowledge does not hold is refused with 422. Each change is logged as `access.scope_changed` with the IDs of the actor and the member.

A question from a member with a scope is handled in the order below. The model is given only the knowledge the member may see, and then two independent guards hold the scope. This page calls them walls.

The knowledge is cut by name. A table or a column the member may not read is left out wherever its name stands, not only in the list of tables and columns:

| Where the name stands | What the member gets |
|---|---|
| Something measured of another column by it: the sizes of columns, the groups in which a value is missing, the columns that the rows of a code's value leave empty, what a table was compared with | The measurement without that part |
| A relationship, a concept, a metric, a term or a named set of codes that reads it | Nothing, or for a concept and a set of codes the parts the member may read |
| The reason a measurement of a table with a denied column failed, in the words of the query engine | That it failed, without the reason |
| A field inside a JSON column | Nothing. A field is read of its column, so with `payload` denied, a term with a value of `payload.status`, or a metric on it, is left out too |
| One of the other names (synonyms) of another column, a metric, a concept or a term, whole or written with its table | The item without that name. A label or a sentence that says the word is left as it is |

In some tables a second identifier says who a row is about where the first one holds a placeholder. A member who may read only the first one can still filter by it and see everything else about the rows, but nothing is counted or broken down by it for them: all the rows with the placeholder would count as one. The answer says that those rows do not say who they are about.

The walls do not depend on which path the SQL came from. The diagram below names four paths. The QuerySpec compiler is the code that makes SQL from a QuerySpec (the fixed form in which the model writes the question down), and Ontop is a translator that turns SPARQL the model writes into SQL. The other two are SQL that the model writes itself and a steward's measurement, in which the steward computes a metric or an aggregate in the knowledge chat.

```
Question from a scoped member
  ↓
Knowledge cut to the scope: the model plans only on what the member may see
  ↓
SQL from any path: the QuerySpec compiler, Ontop, model-written SQL, a steward's measurement
  ↓
Wall 1. SQL firewall                         refuses before anything runs
  ↓
Wall 2. Engine session (STS session policy)  AWS refuses a table outside the scope
  ↓
Athena query on the source
```

### Wall 1: The SQL Firewall

The SQL firewall is the last check before SQL reaches a source, whatever wrote the SQL. It refuses the following without running it:

| Refused | Detail |
|---|---|
| Anything but one read | SQL that does not parse, more than one statement, a statement that is not a `SELECT`, or one that contains a write (insert, update, delete, merge, create, drop, alter, command). One exception: a metric's verification may send a plain `EXPLAIN` of one query, which is held to the same checks |
| Tables outside the knowledge | A table with a catalog named, a table without a database, a table that this source's knowledge does not hold. One query reads one source |
| Tables outside the scope | A table the member may not read |
| Columns | A column the knowledge does not hold, a denied column, `*` or a whole-row read over a table that has a denied column |
| Constructs that hide what is read | `NATURAL JOIN`, hidden file columns such as `$path`, a name that cannot be resolved, an inner query that reuses a table name or alias of an outer query |

Every query is checked in two independent ways for which table each column belongs to, and it runs only when both find nothing wrong. One is Knoria's own resolution of names at each query level (the outer query and each inner query). The other is the binding of columns to tables by sqlglot, an SQL parser library. Names compare without regard to case, as Athena reads them.

### Wall 2: The Engine Session

The engine session is the AWS session in which the query engine (Athena) runs a query. Wall 2 narrows that session, so that AWS itself would refuse a table outside the scope even if the firewall had a defect. When a member's scope names tables, Knoria assumes the role that reads the source (the customer's role or a reader role in the install's account) with an inline STS session policy, and runs the query in that session. The policy grants Glue reads of the tables in the scope, `s3:GetObject` on their data locations, the results folder and the Athena workgroup. It also allows listing the buckets that hold those locations and, on any key, `kms:Decrypt` and `kms:GenerateDataKey`: the role, not the session policy, decides which keys. A session policy can only narrow a role, so nothing changes on the customer's side. Wall 2 holds the scope for tables only. A session policy cannot hide columns or rows, so a denied column is held by wall 1 alone, and a row rule is held by running the query, whatever wrote it, with each table under the rule read as the rows the rule keeps. A table outside the scope that says whose those rows are is added to the policy for that reading alone, and wall 1 still refuses SQL that names it.

| Item | Value |
|---|---|
| Policy size | At most 2,048 characters. A policy that does not fit is refused, never widened (`scope.policy_too_large`), and the member's questions on that source are refused |
| Database wildcard | The tables of a database are written as one `*` in the policy only when every table the last catalog capture found in that database is readable and that capture is less than 7 days old |
| Switch | `KNORIA_SCOPE_ENGINE`, on by default |

The role that wall 2 narrows depends on the kind of source, and some sources have no wall 2:

| Source | Wall 2 |
|---|---|
| Glue Data Catalog source in a customer account | The customer's role, narrowed by the session policy |
| CSV and file uploads, warehouse copies, Glue sources in the install's own account | A reader role in the install's account, narrowed the same way. Only the worker may assume the CSV and copy reader roles. A Glue source there with no reader role configured refuses a scoped member's questions (`scope.reader_missing`) |
| Athena catalogs the customer made (JDBC, connectors) and S3 Tables | None. The firewall alone holds the scope, logged as `scope.engine_unenforced` |

`GET /projects/{project_id}/members` (owners only) reports for each source whether the engine holds a member's scope: `held` (the engine holds it), `firewall_only` (the firewall alone holds it), or a refusal code.

---

## Documents Are Granted Apart from the Data

What a member may read of the data and what a member may read of the documents are two permissions, and neither gives the other. A member who reads all of the data reads every document of the project. A member kept to part of the data reads no document until an owner grants it, whatever tables the document is about.

An owner grants one document, or one collection (a folder or a website imported as one set of documents), with `PUT /projects/{project_id}/knowledge/project-graph/document-access`. This release has no screen for it.

| Field | Meaning |
|---|---|
| `target_kind`, `target_id` | `document` or `collection`, and its ID |
| `readers` | The members who may read it. The list replaces the one before it, so an empty list takes the grant back |
| `reason` | Why, kept with who decided and when |
| `revision` | The revision of the grant being replaced. A grant that changed since is refused, not overwritten |

Knowledge repeats what documents say: an approved term holds a policy's definition, and a metric holds its formula. So a member is held to the documents wherever knowledge is shown or sent to a model, not only on the **Documents** screen. This covers the app, the API, MCP, the graph, search, the knowledge that a model is given for the member's question, the knowledge chat, and the answers stored from it. For a document the member was not granted:

| What a document says | What the member gets |
|---|---|
| The document: its title, text, outline and summary | Nothing |
| A term whose meaning is in the document's words, before and after an editor approves it | Nothing, even when the member may read every table it is about |
| A metric whose calculation, or any part of it, the document gave | Nothing, for the same reason |
| A relation type or named thing that the document introduced | Nothing. One that a model wrote after it read the document keeps its name, and so does a concept with no table |
| A name, synonym, description or translation that the document gave to something the data or a person defined | The item without those words |
| A concept that the document introduced for a table the member may read | The concept under its identifier, without the document's label, description or synonyms |
| A rule that joins tables or leaves rows out, once an editor approved it | The rule, when the member may read its tables: it is how the project counts them |
| A definition that several documents state | The definition, when the member may read one of them. Words put together from several documents need all of them |
| A definition that a person wrote, with which a document agrees | The definition |

Some of what a document says is kept for members who read all of the data, whatever is granted: the quotes shown beside an answer, the rules that documents state about the tables of a question, the names of codes that a document's field dictionary gives, what the analysis of a document lists (its summary, findings and statements) when the analysis was made after the project had knowledge, and the list, contents and report of a collection. A link of the graph that a model judged is shown to a member kept to part of the data without the reason that the model gave for it.

A definition's sentence often says less than its document does: which rows a figure leaves out may be ruled a page on. So a question that is given a definition is given the rules of its word too, for a member kept to part of the data. They are those that a document the member may read states, and that name nothing kept from the member. Where the SQL that answers shows nothing of such a rule, the answer says that following it could not be confirmed.

Nothing tells the member that something was left out. A question that names a term the member may not see is read as if the project did not define it.

A default filter is the one exception. An editor sets it for everyone who asks, and it says which rows the project counts. So it holds for a member who may not read the document that its words came from:

- Their question is counted over the same rows as anyone's. The answer says that a default condition of the project was applied and that they do not have access to it (`scope.default_withheld`).
- Its name, and which column and values it is of, are in no prompt, no note and no answer. The SQL shown is the SQL without it.
- A question that asks for other rows of that column (another value, all of them, a figure for each) lifts it, as it does for anyone. The word that the filter is called by does not, because the member is not shown that word.
- Where it cannot be held on every row counted, the question is not answered without it (`scope.default_withheld_unreached`).
- A question can read a table that has the same kind of column but that the filter says nothing of. A member who sees all of this is asked which rows to count. A member who does not cannot be asked, so the question is not answered, for the same reason.

The same is done for a default filter on a column kept from the member. Only the QuerySpec path answers a question on such a table.

### Whose Words a Text Is

Each version of the knowledge records which documents put each text into it: a name, a sentence, a value that a term points at, a part of a calculation. The approval of an editor does not change whose words they are.

| What happens to a document's text | Whose it is after that |
|---|---|
| A word of it is corrected, a clause is added, or another field of the same item is changed | The document's. A sentence that a person adds to a document's definition stays with it, also after the document's own sentence is taken out |
| A person writes the definition anew in its place | The person's. Translations written from the earlier text stay the document's, also after a word of one is corrected |
| On another item, a person writes a sentence that the knowledge, or a change waiting for review, says in a document's words, or one much like it | The document's. A sentence that the knowledge no longer says is known again only when it is written letter for letter |
| On another item, a person quotes such a sentence within a longer text of their own | The document's, the whole text. Once the quote is taken out, the rest is the person's and is shown |
| A person gives another item the name that a document gave | The person's |
| A question asks back with a document's definition as one of the choices, and a person picks it and keeps it as their own word | That document's, also when a column that the definition points at has its name from another document |
| It is copied, or a translation of it is: a concept is merged into another, a term's name is written on a column's value, an earlier version is restored | The document's |
| A model wrote the text in a chat, in a question back or in the draft of a fix | All of the documents that the model may have read, whatever the text is about. See [What a Model Writes](#what-a-model-writes) |
| An editor chooses **Personally confirm this definition** in the evidence review, which offers it once the document is deleted, excluded or no longer found | The project's own, shown to everyone who may read its tables |

Of what a person writes, Knoria compares the letters and never the meaning. A sentence that stands by itself is found again with a word or two changed, in Korean, English and Japanese. What letters do not tell is the person's: the same thing said in other words, a small part of a sentence, a sentence quoted within a longer one with a word changed, or a quote of less than about 24 letters (8 characters in Korean or Japanese). So is a sentence of a document that a person copies by hand while neither the knowledge nor a change waiting for review says it. A definition that only the **Knowledge review** workspace lists is not such a change yet. A person's own sentence that happens to be written like a document's is closed with it, and shown once it is worded otherwise.

A page or file that is imported again with new text is a new document. A grant of its collection covers both editions. A grant of one document covers that document alone.

A version published before Knoria recorded this is read again from the changes it keeps, when an editor's changes are published next, when an earlier version is restored, when an owner saves a member's limits, or when an operator runs `knoria_ops.py document-words --apply` with the upgrade. Until then, and for what those changes do not tell, everything that a change wrote stays closed to members kept to part of the data. What the knowledge chat and the replies to questions wrote before the upgrade stays closed after it in a project that has or had a document, because nothing kept what the model had read. A fix made from an answer before the upgrade counts as the editor's own.

### What a Model Writes

A model can say what it read in other words or in another language, and letters do not tell that. So a text that a model wrote is shown only to members who may read every document the model may have read. This does not cover the definitions that the analysis of a document extracts, which are that document's alone.

| What a model wrote | What it may have read |
|---|---|
| A change that the knowledge chat proposes | Every document whose words the knowledge is in, and each document that the chat looked up. In a chat opened from an answer, also each document that the person may read |
| A question back in the model's own words, and what is kept from it: the choice a person picks, what the model takes a reply in words to mean, an assumption | Every document whose words the knowledge is in, and each document of the project that the person who asked may read |
| The draft of a fix to an answer, also after an editor changes it before sending it. A page that was opened before the upgrade is given an empty form | The same |

An editor's approval does not change this. It closes more than the documents' words: nothing tells a sentence that has to do with a document from one that has not, so both are closed. A member who was granted one of several documents does not see them either. What a model wrote for someone who may read all of the data, such as an editor, is shown to no member kept to part of it in these cases:

- The model may have read more than 64 documents. Of a collection, each page that gave the knowledge a text counts.
- The knowledge holds a text whose documents nothing names, such as one that a model wrote before the upgrade. In a project that never had a document, only a text that was waiting for review at the upgrade is one.

To show the meaning of a term, or the description of a table, a column or a metric, to everyone who may read its tables, an editor writes it on the item in words of their own. The description of a concept has no field to edit: delete the concept and add it again. A calculation, and the rows that a term refers to, do not open this way. **Once an editor changes what a metric computes in a chat or in a fix to an answer, the metric is closed to every member who may not read all of the documents above, whatever the change is about, and the preview does not say so.** To keep the metric for them, enter the calculation on a new metric by hand, or restore the earlier version and make the change by hand.

### What This Does Not Do

- A term in a hidden document's words is not applied to the member's questions, unless it is a default filter of the project. Their figure can then differ from the figure of a member who reads the document.
- A default filter held for a member is kept from what they are shown, not from what their own figures tell. Someone who may read every row of a table can compare counts and work out which rows it keeps.
- What an editor says in other words after reading a document is the editor's, and so is a calculation that an editor enters on another metric.
- The documentation of a source is not held to its document. Once an editor applies it (see [Source Context](./sources.md#source-context)), the descriptions, terms and value labels taken from it describe the source, and everyone who may read a table is shown those of that table. The document itself, its name included, is shown only to those it was granted to.
- An owner cannot keep a document from a member who reads all of the data.
- A member who proposes a change that does not fit something they may not see is told only that it does not fit the current knowledge. A new item that takes a name already in use is refused, so the name alone can be guessed.

---

## Stored Answers after a Scope Narrows

An answer stored before a member's scope narrowed may hold data the member may no longer see. The same is true of an answer made with a document that was granted then and is not now: its SQL computes the document's formula. So on every read of a stored question, the answer is checked against the member's scope and documents as they are now. This covers the question routes, conversation history, the answer stream, the steward's opening and the earlier turns that a follow-up reads. The file of an answer's full result goes the same way: its query runs with what the asker may read at that moment, and its address, valid for 5 minutes, is given after the same check and only within the scope the file was made in.

| Stored answer | What the member gets |
|---|---|
| Its SQL reads only what the current scope allows, and it was made within a scope that the current one covers | The answer as stored |
| Its SQL is readable now, but it was made within a wider scope | The computed part only: rows, SQL and computing notes, without the model's words from the wider scope |
| Its SQL reads a table or column outside the scope, or cannot be parsed | The question alone, with `withheld` set to `access.narrowed`: no rows, SQL, numbers or QuerySpec |
| It was made with a document's definition the member may not read, or with more documents than the member may read on knowledge that holds what those documents say | The question alone, with `withheld` set to `source.access`: no rows, SQL, numbers or QuerySpec |
| It shows no rows (a question back, a refusal) and was made with more documents than the member may read | The question alone, with `withheld` set to `source.access` |
| It was stored by a release before Knoria recorded whose words the knowledge is in, on a version that a change had been made to | The question alone, with `withheld` set to `source.access` |
| Document evidence | Never shown to a member kept to part of the data |

For an answer withheld for its data the screen shows: "The data you may see changed after this was answered, so its answer is not shown. Ask a project owner if you need it." For one withheld for a document it shows "This answer cannot be shown now.", which does not say that there is a document. A redacted copy is never stored. The stored answer is unchanged, so restoring the scope or the grant shows it again. A member can also ask the question again, and it is answered with what the member may read now.

A question that asked back is answered with what it asked and what the member replied, so both are given to the model. Where the member may no longer see one of the questions back, the last or one before it, no model is given any of them. The question ends with "The question that was asked back could not be found.", as for one that never was, and the member can ask it again.

A conversation with the knowledge chat is sent to the model again with each message. So it is listed, opened and continued only while its person may read all it was answered with. A conversation kept before this was recorded is closed to members kept to part of the data.

:::caution
Withholding applies to what Knoria serves from then on. It cannot recall rows that a browser or an MCP client already received.
:::

---

## Row Rules a Member Cannot See

Knowledge can hold row rules that say which rows no figure counts. Other pages call them exclusion rules, and they are not the row rules of a member's scope (`rows`). There are two kinds. One sets the rows a table always leaves out by its own marking column (a column that marks the rows to leave out). A rule that leaves out rows marked as test users is an example. The other is a rule a table inherits from a parent table. These rules apply to every answer, whatever the member's scope. A rule is hidden from a member when it reads a table, key or marking column the member may not see.

- The rule is still applied, so the member gets the same figure as everyone. The answer says only "A rule you cannot see was applied", and what the member reads names nothing the rule hides.
- A query that Knoria's code builds with the rules in it (a compiled query) is checked twice by the SQL firewall: without the hidden rules against the member's scope, and whole against a scope widened only by the columns those rules read.
- SQL that a model or the steward writes for the member does not run over a table with a hidden rule, because such SQL cannot leave out the rows that the hidden rule excludes. The member is told to ask a question instead, so that Knoria's code builds the query with the rule in it.

---

## Access to a Customer Account

A customer account is an AWS account other than the install's that holds data Knoria reads. A customer role is the IAM role that the data's owner creates in that account, and Knoria reads the account's catalog and data by assuming it as the install's worker role (the IAM role its worker functions share).

```
Worker role
  → sts:AssumeRole (session text2sql-knoria-<project id>, External ID knoria-<project id>, 1 hour)
    → customer role, whose trust policy checks the External ID
      → Glue catalog reads, Athena queries, results in the customer's own location
```

| Rule | Detail |
|---|---|
| Who assumes | Only the worker role holds `sts:AssumeRole`. Its grant on any role is limited to session names `text2sql-*`; separate grants let it assume the install's own reader roles without that condition. The API role holds none |
| Worker role name | `Knoria-<install id>-Worker`, where the install ID is the short name that tells the installs in one account apart. Customer roles trust it by name |
| External ID | `knoria-<project id>`. Knoria makes it; the person connecting never types it |
| Roles that do not check it | Refused, because another project that names such a role could read the same data. When a source connects and when its catalog is captured, Knoria tries to assume the role with an External ID that no project has. Only a trust policy that checks the External ID denies that attempt; if it succeeds, the connection is refused |
| Exception | `KNORIA_TRUSTED_ROLES` holds `role-arn=project-id` pairs: a role connected before the check existed stays admitted for that one project |

The condition a customer's trust policy needs:

```json
{
  "Condition": {
    "StringEquals": { "sts:ExternalId": "knoria-<project id>" }
  }
}
```

Deleting a project or a source removes only what Knoria made, and leaves what is in the customer's account as it is:

| Action | Removed | Never touched |
|---|---|---|
| An owner deletes a project | Its memberships at once. Then, in the worker: its knowledge graphs, search records, the Glue databases Knoria made for its uploads, every version and delete marker of the files under its folders in the install's buckets, and its records | The customer's warehouse: its catalog, its S3 data, its tables. The eraser assumes no customer role and drops only databases whose names start with the install's own prefix |
| An owner deletes a source | Its tables from the knowledge (as a new version), then what Knoria made of it: an upload's tables and files, the source's artifact folder (catalog captures, analysis runs, profiles), its record | The customer's catalog or database. Only the connection goes |

An erasure that stops is run again: a schedule retries projects left in the deleting state every 30 minutes (`KNORIA_ERASE_REDRIVE`, `on` by default). A source copied into the install's account cannot be deleted from the product yet; the API refuses and an operator removes the copy.

---

## Least Privilege inside the Install's Account

The functions and agents in the install's account run as separate IAM roles, and each role is limited in what it may do. The table shows what runs as which role and the limits on that role.

| Runs | Role | Limits |
|---|---|---|
| API function | Its own | No `sts:AssumeRole` and no direct graph access: it holds no `neptune-db` action, and of the graph functions it may invoke only the loader. Of the Claude models, it may invoke the default only |
| Analysis, operator, evaluation, question and JSON preparation workers | The shared worker role that customer accounts trust | Each worker function accepts only its own actions: the evaluation worker only `evaluate_registered`, the question workers only stored question IDs. No application role may invoke the operator worker |
| MCP endpoint | Its own | No Glue, Athena, Step Functions or STS actions. In S3 it writes only question bodies and project graph manifests and snapshots. It invokes only its own question worker and, on an install whose search backend is LanceDB, the search function |
| MCP authorization functions | One per function: authorization, identity sync, audit, management | The signing keys' policy denies `kms:Sign` to every principal but the authorization role |
| Steward, answerer, evaluator (see [Agents](./agent.md)) | One each | In S3 the evaluator reads and writes only under the registration file prefix (`evaluation-imports/`) and lists no bucket. The answerer invokes only the chat question worker and, on a LanceDB install, the search function |
| Graph loader, realtime functions | One per function: graph loader, router, fanout | The graph loader runs inside the graph's VPC |
| Managed JDBC connections (installs with an ID) | One for discovery, one for the provisioner (the Lambda function that makes a connection's resources) | Roles the provisioner makes carry a permission boundary. A new database user's password is encrypted by CloudFront at the edge, and only the provisioner decrypts it |
| Document renderer (the function that converts Office files) | Its own | No access to documents: the worker hands it signed links. It runs in isolated subnets with no internet path |

---

## The Edge

The edge is where a request from the internet arrives first: the CloudFront distribution and the WAF web ACL in front of it. The web ACL's default action is allow, and request sampling (WAF keeping a sample of the requests it sees) is off: OAuth callbacks and token bodies must not be stored as samples.

| Priority | Rule | Action |
|---|---|---|
| 0 | `AWSManagedRulesAmazonIpReputationList` | The managed group's own actions |
| 1 | `RequestsPerIp` | 429 above 3,000 requests from one address in 5 minutes |
| 2 | `AWSManagedRulesKnownBadInputsRuleSet` | The managed group's own actions |
| 3 | `AWSManagedRulesCommonRuleSet` | The managed group's own actions, except that five of its rules count and do not block: the body size rule (`SizeRestrictions_BODY`, a body over 8 KB) and the four rules that read a URL as SSRF or remote file inclusion (`EC2MetaDataSSRF_BODY`, `EC2MetaDataSSRF_QUERYARGUMENTS`, `GenericRFI_BODY`, `GenericRFI_QUERYARGUMENTS`). The CSP report path is left out of this group |
| 4 | `McpAuthorizationPerIp` | 429 above 1,000 requests from one address in 5 minutes on `/oauth/mcp/` |
| 5 | `LoopbackUrlsOutsideMcpAuthorization` | Blocks a request that one of the four URL rules counted at priority 3 matched, on every path that does not start with `/oauth/mcp/`. Under `/oauth/mcp/`, where the OAuth requests of native apps carry callback URLs on a loopback address (one that points at the person's own computer), those four rules only count |

Responses of the distribution carry these headers. The MCP authorization paths (`/oauth/mcp/*` and `/.well-known/oauth-authorization-server`) carry a policy of their own instead: the same first three headers, `Referrer-Policy: same-origin`, and the Content-Security-Policy `default-src 'none'; frame-ancestors 'none'; base-uri 'none'` unless the response sets its own.

| Header | Value |
|---|---|
| `Strict-Transport-Security` | 365 days, including subdomains |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Content-Security-Policy` | `default-src 'self'`. Scripts, styles and fonts come from the app's origin only. Connections go to the app's own origin, Cognito, the two upload buckets and the realtime endpoint. Images and media may also come from the documents bucket. `frame-ancestors 'none'`, `object-src 'none'`. Violations are reported to `/api/csp-report` |

| Control | Value |
|---|---|
| Origin secret | Tells apart a request that came to the API without passing CloudFront. CloudFront adds the header `x-knoria-origin`, a 48-character secret, to origin requests (the requests it sends on to the API). The API function holds only its SHA-256 digest and answers 403 without a match. `KNORIA_ORIGIN_CHECK` is `enforce` by default; `report` logs and answers; `off` checks nothing |
| HTTP API throttle | 50 requests per second, burst 50 |
| Realtime WebSocket API throttle | 50 requests per second, burst 100 ([Realtime](./realtime.md)) |
| Reserved concurrency | API 50, chat question worker 20, MCP authorization 10, MCP endpoint 5, MCP question worker 4, document renderer 4, evaluation worker 2, JSON preparation worker 2, MCP management 2, MCP identity sync 1 |
| Questions per person | 2 running at once across projects and entry points (the ways a question comes in, such as the web chat and MCP); one more gets 429 |

:::note
An API Gateway HTTP API takes no web ACL, so a request sent straight to the API's own address does not pass the web ACL. The function's origin secret check refuses such a request before it reaches a route, but the request spends the stage's shared rate (the HTTP API throttle), so a flood there can make real users see 429.
:::

---

## Data at Rest and Retention

This section lists where the install stores data, and the protection and retention of each store. The artifacts, data lake, documents, copies and access logs buckets all block public access, use S3-managed encryption and accept TLS only. Some search backends have a bucket of their own for the search index (an S3 vector bucket or a directory bucket), and the stack sets none of these settings on that bucket.

| Store | Protection | Retention |
|---|---|---|
| DynamoDB tables (project data, MCP authorization) | Point-in-time recovery, deletion protection, retained on stack deletion | MCP authorization items that carry an expiry time (`expires_at`) are removed by TTL. The stack sets no TTL on the project data table |
| Artifacts bucket (captured catalogs, analysis results, knowledge, the body of a large answer, the file of an answer's full result) | Versioned, retained on stack deletion | No lifecycle rule, so old versions are kept. The file of a full result loses every version when it is made again and when its conversation or project is deleted |
| Data lake bucket (uploads and the tables made from them) | Versioned, retained on stack deletion | `uploads/` and `json-prepared/` expire after 7 days, their old versions after 30 days and 1 day. No rule covers the other prefixes, so their old versions are kept |
| Documents bucket | Versioned, retained on stack deletion | Old versions expire after 30 days. A document a person deletes loses every version at once |
| Copies bucket (warehouses copied once into the install's account) | Not versioned, bucket owner enforced (ACLs disabled), retained on stack deletion | Removed by an operator command |
| Access logs bucket | Holds the S3 server access logs of the data stack's buckets and the site bucket (the web app's files), and CloudFront's standard logs | 90 days |
| Search index | A copy rebuilt from the documents bucket and the knowledge versions | None of its own |
| Graph (Neptune Serverless) | A VPC with no NAT gateway, IAM authentication, storage encryption, deletion protection | 7 days of backups |
| Log groups | CloudWatch Logs | 1 month for each log group the stacks define. The MCP audit log: 3 months, encrypted with a KMS key. A deploy-time helper function that is given no log group of its own is not covered |

Application logs are written with a fixed set of fields: the fields that tie lines together carry opaque IDs, not names, email addresses or question text, and a validation error is logged by where each check failed, not by the input it quotes. A message, an error's text (cut at 1,000 characters) and its traceback are logged as they are raised, so keeping values from customer data out of them is a rule Knoria follows, not a filter. State machine (Step Functions) logs leave execution data out, and the API's access log writes no query string, header or body.

---

## Models

This section lists the models and services that customer data goes to. Text-generating model calls that carry customer data (schema, samples, questions, document text) go to Claude models on Amazon Bedrock and to no other model family. Customer data reaches two more places: an Amazon Nova embeddings model on Bedrock embeds text for search (turns it into vectors), and Amazon Transcribe turns speech in recordings into text.

| Use | Model | Where it is pinned |
|---|---|---|
| Questions, analysis, knowledge work | `global.anthropic.claude-sonnet-5-5` (default), `global.anthropic.claude-opus-5-5`, `global.anthropic.claude-haiku-5-5` | The settings and the stack |
| Search embeddings (document text and knowledge items) | `amazon.nova-2-multimodal-embeddings-v1:0`, called in `us-east-1` | The settings, and one IAM statement that names that model |
| Speech in recordings | Amazon Transcribe, jobs named `knoria-*` | The worker role's grant |

- A model ID that is not a Claude model is refused when a process starts, and a deploy with such an ID stops.
- The API role, the steward and the evaluator may invoke the default model only. The worker and the answerer may invoke every question model.
- A `global.` inference profile can route a request to any region where the model runs, so the IAM grant names the foundation model in every region.

---

## MCP in Brief

External agents reach a project through MCP (Model Context Protocol) with the same project roles and member scopes as the web app. [MCP](./mcp.md) has the details.

| Item | Value |
|---|---|
| Tokens | Issued by Knoria's own authorization server, not Cognito tokens: RS256, type `at+jwt`, signed with a KMS key (RSA 3072), valid 10 minutes |
| Checked on every call | Issuer, audience (the MCP URL), scope `mcp:access`, and an active connection that matches the token's owner, client and version |
| Authorization | Authorization code with PKCE (S256); a code lasts 60 seconds. Refresh tokens rotate, lapse after 7 idle days and end 30 days after the connection was made |
| Connections | Up to 50 active per person, each revocable |
| Tools | Read knowledge and documents; ask a question, read it, reply when Knoria asks back, and cancel it. No tool applies a knowledge change, uploads a file or changes a member |

---

## Build and Supply Chain

What a build downloads from outside (images, files, packages) is either checked against a value pinned in advance or installed exactly as a lock file records it.

| Control | Detail |
|---|---|
| Base images | Every image a Dockerfile builds on is named by its `sha256` digest |
| Downloads | Every file a Dockerfile downloads is checked against its SHA-256 |
| Python packages | Lambda bundles install each package by the hash in the lock file, as do the OCR and document renderer images. The AgentCore runtime images install exactly what the lock file records |
| Node packages | The deploy build installs exactly what the lock file records |
