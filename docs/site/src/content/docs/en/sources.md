---
title: "Data Sources"
description: "How a Knoria project connects to tables: Athena and Glue in another account, S3 Tables, JDBC databases, and uploaded CSV and JSON files"
---

## Overview

A data source is a set of tables that a project reads, and the first kind of source of a project's knowledge (the project's ontology). The project page lists data sources under **Sources** as **Databases**. Knoria captures the table and column metadata of a source (its catalog), analyzes the tables into project knowledge (see [Database Analysis Pipeline](./analysis.md)), and later runs the SQL of each answer against the same tables.

For a connected warehouse the rows stay where they are. Every query runs in Athena in the account that owns the data, through an IAM role that the account controls, and Athena writes its results to the location given when the source is connected. Apart from what the analysis reads and keeps (listed below the table), only two paths place table data in Knoria's own account (the AWS account Knoria is installed in): a file upload and a warehouse copy.

| Path | Table data copied into Knoria's account | Notes |
|---|---|---|
| AWS Glue Data Catalog, S3 Tables, existing relational database catalogs | No | Read in place, through an assumed role when the catalog is in another account |
| Managed JDBC connection | No | The database is read through an Athena connector in the install's own account |
| File upload (CSV, JSON) | Yes | The files are the data: they are converted to Parquet tables in a Glue database that Knoria owns |
| Warehouse copy | Yes | A one-time copy made by an operator (a person who deploys and administers Knoria); not offered in the connect dialog |

What Knoria keeps about a source that is read in place is catalog metadata, per-column statistics with sampled values, the rows of dictionary tables, and the knowledge derived from them. A dictionary table is a table of up to 20,000 rows that does not record events; the link stage of the analysis, which finds the joins between tables, reads it whole. The amounts are listed under [What Knoria Reads and How Much](#what-knoria-reads-and-how-much).

---

## Source Kinds

A stored source has one of four kinds. The kind tells where the tables are and where queries run.

| `kind` | Tables | Where queries run |
|---|---|---|
| `athena_glue` | Read in place through Athena using the catalog saved with the connection | The source's own workgroup and result location |
| `csv_upload` | CSV files uploaded to Knoria, one table per file | Knoria's Athena workgroup for file sources |
| `file_upload` | CSV and JSON files uploaded to Knoria | Same as `csv_upload` |
| `warehouse_copy` | A warehouse copied once into Knoria's account by an operator | Knoria's Athena workgroup for copies |

The **Connect data** dialog offers four choices. Athena runs SQL queries for each source, including uploaded files.

| Choice | Source kind | What to select |
|---|---|---|
| AWS Glue Data Catalog | `athena_glue`, `connection: glue` | Databases in the account's Glue catalog |
| S3 Tables | `athena_glue`, `connection: s3tables` | An S3 table bucket and its namespaces (`s3tablescatalog/<bucket>`) |
| Relational database | `athena_glue`, `connection: jdbc` | A supported AWS database in the installation account, or the name of an existing JDBC catalog |
| Upload files (CSV files when JSON upload is off) | `file_upload` (`csv_upload`) | Local files to import |

- **AWS Glue Data Catalog and S3 Tables.** Choose the AWS account and region. For S3 Tables, enter the table bucket name. Fetch the available databases or namespaces and select the ones to analyze.
- **Relational database.** A project owner can select a discovered database, choose database credentials, review the proposed changes and create its connector when managed connections are enabled. Select schemas to start analysis. If you already have a JDBC catalog, choose **Advanced (enter manually)**. Installations without managed connections show the catalog form directly.
- **Upload files.** Select files, review the table names and columns, and import. Knoria converts the data to Parquet and queries the new tables in Athena.

Connecting and capturing are one step: a source whose catalog cannot be captured is not saved. A source gets an ID of the form `source-<12 hex>` and a name of up to 80 characters. Each capture is written as a new file (`projects/<project_id>/sources/<source_id>/catalog/<stamp>.json`) and never overwrites an earlier one. **Capture tables again** reads the catalog of an `athena_glue` source again; if that fails, the previous catalog stays in use and the error is recorded on the source.

![Connect data with choices for Glue, S3 Tables, a relational database and file uploads](../assets/connect-source.png)

---

## Connecting Another AWS Account

Choose **Another AWS account** to read a Glue catalog, an S3 table bucket or a relational database with an existing JDBC catalog in another account. Knoria reads it by assuming an IAM role created in that account. This page calls that account the customer account and that role the customer role.

1. In **Connect data**, choose the method, then **Another AWS account**. The dialog shows two values to copy: **Role to trust** (the ARN of the install's worker role, the IAM role with which Knoria assumes the customer role) and **External ID** (`knoria-<project_id>`).
2. In the account that owns the data, create an IAM role with the trust policy below, using those two values.
3. Give the role read access to the catalog and the table data, and write access to an S3 location for Athena query results.
4. Back in the dialog, enter **IAM role ARN** and **Region** (and **S3 table bucket** or **Athena catalog** where the method needs one), then choose **Fetch list**.
5. Under **2. Choose databases to import**, select the databases (namespaces for S3 Tables), set **Source name**, **Athena workgroup** (default `primary`) and **Query result location** (an `s3://` location), then choose **Connect and import**.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "AWS": "<Role to trust, as shown in the dialog>" },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": { "sts:ExternalId": "knoria-<project_id>" },
        "StringLike": { "sts:RoleSessionName": "text2sql-knoria-*" }
      }
    }
  ]
}
```

The session name condition is optional. The External ID condition is required.

| Item | Value |
|---|---|
| Role that assumes the customer role | Only the install's worker role, `Knoria-<id>-Worker` |
| External ID | `knoria-<project_id>`. Knoria makes it; the person connecting never types it |
| Session name | `text2sql-knoria-<project_id>`, cut at 64 characters |
| Session duration | 3,600 seconds |
| Worker role's own limit | Outside the install's own reader roles, its policy allows `sts:AssumeRole` only for session names matching `text2sql-*` |
| Who sees the connection details | The role ARN, Region, workgroup and result location of a source are returned only to editors and owners |

:::caution
A role whose trust policy does not check the External ID is refused. Before a source is saved, Knoria assumes the role once more with a random External ID that no project has (`knoria-check-<hex>`). If AWS allows that session, any project could use the role, so the connection fails with a message that asks for the `sts:ExternalId` condition. The only exception is a role listed for one project in the deploy setting `KNORIA_TRUSTED_ROLES` (`role-arn=project-id`).
:::

The calls Knoria makes in the assumed session are these.

| Purpose | Operations |
|---|---|
| Capture a Glue catalog | Glue `GetDatabases`, `GetTables` |
| Capture an Athena catalog | Athena `ListDatabases`, `ListTableMetadata` |
| Profile a table | Glue `GetPartitions`, `GetTable`; S3 object listing and ranged reads of Parquet and ORC file footers under the table's location |
| Run queries | Athena `StartQueryExecution`, `GetQueryExecution`, `GetQueryResults`, `StopQueryExecution` in the chosen workgroup, with results written to the result location |

### Scoped Session Policy

A project member can be limited to some tables (see [Security](./security.md#member-scopes-and-the-two-walls)). Queries for such a member pass the SQL firewall (the check that every SQL statement goes through before it reaches a source) and also run in a session that carries an inline session policy, so AWS itself refuses a table outside the member's scope.

| Item | Value |
|---|---|
| What the policy allows | Glue reads of the readable tables, S3 `GetObject` on their locations, the workgroup's query operations, and the results folder |
| Effect on the customer role | It only narrows the role (a session may do what both the role and the policy allow), so nothing changes in the customer account |
| Size limit | 2,048 characters. Tables are listed one by one and collapsed to a database wildcard only when every table of that database in the last capture is readable and that capture is less than 7 days old |
| When it does not fit | The member's queries are not run (`scope.policy_too_large`). The policy is never widened. Other refusals: `scope.nothing_readable` (the member's scope holds no table of this source), `scope.location_unknown` (a table's data location is not known), `scope.reader_missing` (no reader role is set for a current-account connection) |
| What it cannot hold | Columns, and sources that are not a plain Glue catalog (S3 table buckets, JDBC databases and connectors). Those rely on the SQL firewall alone |

---

## Current Account Connections

Choose **Current AWS account** to read a catalog in the account that runs Knoria. No role ARN is entered. Knoria's own runtime permissions are not a user's permissions: what Knoria can read in that account is not what a user may read. So a project can read only the databases granted to it, and a grant is made in one of two ways.

| Grant | How it is made |
|---|---|
| Automatic | The Glue databases of ready warehouse copies in projects owned by an owner of this project |
| Operator | The deploy setting `KNORIA_CURRENT_ACCOUNT_CONNECTIONS`: JSON keyed by project ID, each entry fixing the Region, catalog, databases, workgroup and result location |

- The deployment uploads the operator grants as one immutable S3 object of at most 1 MiB and passes its location and SHA-256 digest to Knoria's Lambda functions. If that object cannot be read or does not match its digest, a current-account connection fails with an error. Knoria never falls back to other permissions.
- A database named by the browser never becomes a grant. The dialog shows **Query settings · configured automatically** because the workgroup and result location come from the grant.
- The database list shows only granted databases. Knoria does not list the account's other databases.
- A project without a grant is refused.
- For a member limited to some tables, queries use a reader role with the session policy above: the install's own reader role for warehouse copies, otherwise the role in `KNORIA_CURRENT_ACCOUNT_SCOPED_READER_ROLE_ARN`. If no such role is set, those queries are refused (`scope.reader_missing`).

---

## Managed JDBC Connections in the Install's Account

Under **Relational database**, Knoria can find a database in the account it is installed in and build the Athena connection itself. Such a connection is called a managed JDBC connection. **Advanced (enter manually)** opens the manual path instead, which takes the name of an existing Athena catalog. Discovering, planning and starting a connection need a project owner who sees all of the project's data.

1. **Choose a database to connect**. Discovery is read-only. It lists Aurora clusters, RDS instances (PostgreSQL, MySQL and MariaDB, SQL Server), Redshift clusters and Redshift Serverless workgroups, and reads each database's VPC, subnets, routes, endpoints, security group rules and the names of matching Secrets Manager secrets. It never reads a secret's value.
2. **Which database account should Knoria read with?** Pick a secret from Secrets Manager, or choose **Use a new database user** and enter a user name and password. The password travels in a form field that CloudFront encrypts at the edge and only the provisioner (the Lambda function that makes a connection's resources) decrypts; it is stored only in Secrets Manager.
3. **Before connecting**. Knoria shows a checklist and makes only the changes you agree to.
4. Choose **Connect**. When the status reads **Connected. Choose the schemas to bring in**, select schemas (system schemas are not offered) and choose **Start analysis**.

| Check | Change that needs consent |
|---|---|
| `db_port`: the database's security group admits the connector | `db_rule`: an inbound TCP rule on the database's security group, from the connector's security group |
| `reach.secretsmanager`, `reach.s3`, `reach.glue`: the connector's subnet reaches each service through a NAT gateway or a VPC endpoint | `endpoint`: an interface endpoint (a gateway endpoint for S3). `endpoint_rule`: a TCP 443 rule on an existing endpoint's security group |
| `secret`: a database account was chosen | `secret_read`: the connector reads an existing secret |

The provisioner runs nine steps. Each step is idempotent and records what it made; if a step fails, what was made is undone, last first.

| Step | What is made |
|---|---|
| `security_group` | The connector's security group, `knoria-<id>-conn-<id8>` |
| `db_rule` | The agreed rule on the database's security group |
| `endpoints` | The agreed VPC endpoints and endpoint rules |
| `secret` | A Secrets Manager secret for a new database user (an existing secret is used as it is) |
| `connector_role` | `knoria-<id>-conn-<id8>-connector`, under the permission boundary `knoria-<id>-conn-boundary` |
| `glue_connection` | The Glue connection `knoria-<id>-conn-<id8>` |
| `catalog` | The Athena federated catalog `knoria_<id>_<id8>`; Athena creates the connector Lambda `athenafederatedcatalog_knoria_<id>_<id8>` |
| `reader_role` | `knoria-<id>-conn-<id8>-reader`, which trusts the worker role with the project's External ID and may use only its own catalog, connector, workgroup and result folders |
| `verify` | Connects to the database and lists schemas |

The saved source is an ordinary `athena_glue` source with `connection: jdbc` that names the reader role, so queries take the same role-assumption path as another account. They run in the workgroup `knoria-<id>-conn`, which stops a query that scans more than 100 GiB. Query results and connector spill files (what a connector writes to S3 when a result is too large to return at once) in the connection bucket expire after 1 day.

![The Before connecting step of the Connect data dialog: three changes that need agreement and two checks already met](../assets/before-connecting.png)

---

## File Uploads

A file upload turns CSV or JSON files into tables of the project. The uploaded files become Parquet tables in a Glue database that Knoria owns. The browser sends each file straight to the data lake bucket (the S3 bucket in Knoria's account that holds uploads and imported data) with a presigned URL (valid for 3,600 seconds), an Athena `CREATE TABLE AS` converts it, the catalog is captured and the first analysis starts. JSON upload is behind a deploy switch: with `KNORIA_FILE_UPLOADS=1` the dialog offers **Upload files** (CSV, JSON, JSONL, gzip); with `0` it offers **CSV files** and the `POST` routes for file uploads and file sources answer 409. `deploy.sh` writes `1` unless its `--env-file` sets another value.

### CSV

| Item | Rule |
|---|---|
| Table | One file becomes one table. The first line holds the column names |
| Encoding | UTF-8 (with or without a byte order mark) or CP949 |
| Delimiter | Comma, tab, semicolon or vertical bar, detected from the file |
| Limits | 20 files per request in the **CSV files** dialog (128 in **Upload files**), 1 GiB per file |
| Names | Table and column names match `^[a-z_][a-z0-9_]{0,127}$`. A header is turned into ASCII snake case; one with no ASCII letters or digits becomes `col_<n>`, and the original header is kept as the column's description |
| Types | `string`, `bigint`, `decimal`, `double`, `boolean`, `date`, `timestamp`, proposed from the first 1 MiB (up to 200 rows). A type can be changed before importing |

- A number written with a leading zero (`00123`) stays text.
- Whole numbers of up to 18 digits are `bigint`. A number written with decimals (`4.99`) is an exact `decimal` of up to 38 digits, with precision and scale measured over the whole file at import.
- A number with an exponent is `double`, unless it has more than 15 significant digits: then it stays text. A whole number of more than 18 digits stays text too.
- Thousands grouped by commas (`1,234,567.5`) are read as the number, except in semicolon-delimited files.
- `YYYY-MM-DD` is `date`; `true` and `false` are `boolean`.
- A value that does not fit its column's type fails that table's import, unless the column's only such values are numbers written with a leading zero: then the column is imported as text. A value never becomes NULL silently.

### JSON

Accepted shapes are an array of objects, JSON Lines (NDJSON), a single object, and a gzip of any of these. Each top-level record must be an object, and duplicate field names in one object are refused.

| JSON structure | Result |
|---|---|
| Nested object | Columns named by their path: `language.name` becomes `language_name` |
| Array | A child table named `<file>_<path>` with `_record_id`, `_parent_id`, `_index` (zero based) and `_value_kind`. The parent keeps the array's length in `<path>_count` |
| Empty object | A `<path>_empty_object` column |
| MongoDB Extended JSON | `$oid`, `$numberInt`, `$numberLong`, `$numberDouble`, `$numberDecimal` (kept as text), `$date`, `$binary` subtype 04 (as a UUID) and `$timestamp` are read as values |

For example, `film.jsonl` with the record below becomes a table `film` (`_record_id`, `film_id`, `title`, `language_name`, `actors_count`) and a child table `film_actors` (`_record_id`, `_parent_id`, `_index`, `_value_kind`, `actor_id`, `last_name`).

```json
{"film_id": 1, "title": "ACADEMY DINOSAUR", "language": {"name": "English"}, "actors": [{"actor_id": 1, "last_name": "GUINESS"}]}
```

All tables of one JSON file are imported together. The link from `_parent_id` to the parent's `_record_id` is handed to the analysis as a join candidate and measured like any other join. The original JSON paths are kept as column descriptions.

| Limit | Value |
|---|---|
| Input size, decompressed | 1 GiB |
| One record | 4 MiB and 200,000 values |
| Rows | 10,000,000 |
| Columns | 512 per table, 2,048 in total |
| Tables per file | 128 |
| Nesting depth | 32 |
| One import | 128 files, 512 tables |

Imported data is stored under `csv/<project_id>/<source_id>/` in the data lake bucket. Uploaded originals (`uploads/`) and the JSON flattened into tables before import (`json-prepared/`) expire after 7 days.

---

## Source Context

Source context (**Source documentation** in the app) attaches documentation of the data (schema workbooks, glossaries, guides) to a source, so that the analysis interprets tables with their documented descriptions. It is behind the deploy switch `KNORIA_SOURCE_CONTEXT=1`; with `0` the dialog shows no **Source documentation** field and the routes that create or change source context answer 409. `deploy.sh` writes `1` unless its `--env-file` sets another value.

```
Attach documentation (up to 16 documents)
  ↓  read by the document pipeline
Declarations (what the documents state about the data): fields, tables, terms, rules (each with a citation)
  ↓  matched against the captured catalog
Documentation review: Data mapping · Field descriptions · Business terms
  ↓  Apply
Analysis runs with the confirmed descriptions
```

- Attached files are project documents (see [Documents](./documents.md)). The API accepts three purposes: `schema` (an `.xlsx` workbook of at most 100 sheets; 50,000 rows in all and 256 columns wide when the file is attached before its document analysis runs, 30,000 rows and 64 columns when the document was analyzed first), `glossary` and `guide`. The dialog attaches every file as `guide`.
- Each declaration is bound to the catalog with a status: **Path and type match** (`exact`), **Array or object** (`structural`), **Multiple candidates** (`ambiguous`), **Check description or type** (`conflict`) or **No mapping** (`unavailable`). Exact and structural bindings apply by themselves, and a person can leave one out. The rest are not applied, except that a person picks the description to apply where documents describe one column differently.
- A specification (the group of declarations in the documentation that describes one dataset) is chosen for a file automatically only on name evidence and only when it leads every other candidate by 0.25 on a 0 to 2 score. Matching fields alone only propose.
- While a review is pending for a new source, its first automatic analysis waits. The run pins the documentation revision (the documentation as it was confirmed) and the catalog it was confirmed against.
- Confirmed descriptions and value labels are added to the copy of the catalog that the analysis interprets. The captured catalog is not changed. A key that the documentation declares is a join candidate that is still measured.
- What is applied describes the source, so it is shown to everyone who may read the table, also to a member who was [not granted the document](./security.md#documents-are-granted-apart-from-the-data). Leave out in the review what those members should not read.
- An unconfirmed declaration never becomes executable SQL or an access rule. For a source that is already in the knowledge, the analysis publishes a candidate version for review instead of replacing the active version (the one questions are answered on).

---

## What Knoria Reads and How Much

| Step | What is read | Bound |
|---|---|---|
| Catalog capture | Database, table and column names, types, comments, table type, location, storage format, partition keys | Metadata only; no query |
| Table sizes | The catalog's `totalSize`, or a listing of the objects under a partition; Parquet and ORC file footers | Sizes: the newest 14 dated partitions, or the whole table when it has none. Footers: the newest 3 partitions, 4 largest files each |
| Profile sample | A random sample of the newest dated partition | About 5,000 rows per table; per column up to 250 distinct values plus the 5 most frequent; values longer than 100 characters are skipped. For a text column that holds JSON objects, up to 40 objects of at most 20,000 characters are read to find their fields |
| Few-valued columns | Columns with at most 40 distinct values are read over the whole partition, to find values the sample missed | One query per 120 columns |
| Link and publish checks | Value sketches (up to 4,096 distinct values per column), match and fan-out counts, uniqueness counts and query plans. A table of up to 20,000 rows that does not record events is read whole | Each query stops after 240 seconds |
| **Sample data** tab | Rows of one selected table | 100 rows, 20 seconds, stops past 100 MiB scanned |

One analysis has a scan budget: 1 TiB by default, and an owner can set 10 GiB to 10 TiB per source in **Source settings** under **Analysis budget**. How the budget is counted and where it stops a read is described in [Database Analysis Pipeline](./analysis.md#rounds-deadlines-and-the-scan-budget).

---

## Removing a Source or Project

An owner deletes a source from **Source settings** with **Delete source…**, by typing the source name. Deletion is refused while the source is importing or being analyzed, and a warehouse copy cannot be deleted there.

| Order | What happens |
|---|---|
| 1 | A new knowledge version is published without the source's tables (its origin, which records what made the version, is `source.removed:<source_id>`). Their joins, metrics, code sets and concept identifiers go with them; terms, and concepts that a document introduced, stay |
| 2 | For an uploaded-file source: its Glue tables in Knoria's database, `csv/<project_id>/<source_id>/` and its uploaded originals |
| 3 | The source's artifact folder (catalog captures, analysis runs, profiles) and its record |
| 4 | For a managed JDBC connection: what the connection made, in reverse order. A rule on the database's security group is removed by its rule ID; a secret Knoria created is deleted with a 7-day recovery window |

An owner deletes a project by typing its name. Deletion is refused while an import or an analysis is running. If the project has managed connections, the request starts their removal and answers 409; the project is deleted by asking again once they are gone. The project leaves every member's list at once, and a worker then erases its graphs, search vectors, query results, the Glue databases Knoria made, every version of every object under the project's folders, and its records. A sweep that runs every 30 minutes finishes a deletion that stopped (`KNORIA_ERASE_REDRIVE`, on by default).

:::note
Deleting a source or a project never touches a customer's Glue catalog, S3 data, database or IAM role. For a warehouse that is read in place, only the connection is removed.
:::
