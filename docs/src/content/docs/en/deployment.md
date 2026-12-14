---
title: "Quick Deploy Guide"
description: "Deploy Knoria into an AWS account from AWS CloudShell with deploy.sh and a CodeBuild project"
---

## Overview

Knoria is deployed into an AWS account by running one script, `deploy.sh`, in AWS CloudShell. The script creates every Knoria stack in that account, and one such deployed copy of Knoria is called an install. The script is made for a first deploy into a new, empty account. Run it again and it updates the same install.

`deploy.sh` builds nothing in CloudShell. It uploads the source and a settings file to a deploy bucket in the account (an S3 bucket that holds the files of a deploy), creates a CodeBuild project with CloudFormation, starts one build and follows it. When the build ends, it deletes the stack of that CodeBuild project (the CodeBuild stack). The deploy runs in a CodeBuild project, not in CloudShell, for three reasons:

- **CloudShell is too small to build in.** The build makes several container images: the three AgentCore runtimes that run the agents (steward, evaluator, answerer), the OCR function and the document renderer function (it converts Office files), the search service when you choose LanceDB as the search backend, and the optional Ontop (a translator from SPARQL to SQL, used to answer questions) when you turn it on. A CloudShell environment has only 1 vCPU, 2 GiB of memory and limited space for Docker images.
- **CloudShell sessions end.** A CloudShell session ends when it sits idle. A CodeBuild build keeps running after the session has ended.
- **Every image is for arm64.** CodeBuild's ARM build machine builds arm64 images as they are, without emulation.

The build creates these stacks. In the names, `<id>` is the install ID (a short name that tells the installs in one account apart), and "the app's region" in the table is the region you choose at deploy time:

| Stack | Region | Contents |
|---|---|---|
| `Knoria-<id>-Edge` | `us-east-1`, always | The WAF web ACL that filters requests in front of the app's CloudFront distribution |
| `Knoria-<id>-Data` | The app's region | The DynamoDB tables, the S3 buckets, the search index, and the KMS keys that the remote MCP (the MCP server outside agents connect to) signs its tokens and encrypts with |
| `Knoria-<id>-Graph` | The app's region | Neptune Serverless (the knowledge graph) in a VPC with no internet path |
| `Knoria-<id>-Ontop` | The app's region | Optional (`--with-ontop`): the Ontop translator on ECS Fargate |
| `Knoria-<id>-App` | The app's region | The web app (CloudFront), the API, the workers (the functions that run analysis, questions and evaluation), the state machines, the AgentCore runtimes, the Cognito user pool, the alarms |

`Knoria-<id>-Edge` always goes to `us-east-1` because CloudFront takes a web ACL only from that region. The embeddings model that search uses is called in `us-east-1` too: the stack pins that region. Everything else is in the region you choose.

:::note
A first deploy is estimated at 60 to 90 minutes. The fixed cost before any use is estimated at about $140 to $160 a month: Neptune Serverless, which keeps at least 1 NCU (Neptune capacity unit), and the WAF. Ontop adds about $100 a month. These are all list-price estimates, not measurements.
:::

---

## Prerequisites

- Decide the region the app runs in and an install ID that names this install ([Region and install ID](#region-and-install-id)).
- Give the person who runs the scripts the policy in `docs/deployment/iam/deploy-user-policy.json` (replace `<ACCOUNT_ID>` with the target account's ID), or administrator access ([Required Permissions](./permissions.md)).
- Run the scripts in CloudShell, or in another shell with Bash 4 or later. macOS's default Bash 3.2 is not supported.

### Service Quotas

| Quota | Code | Needed |
|---|---|---|
| CodeBuild: concurrently running builds for ARM/Large environment | `L-596BEAB4` | 1 or more (the deploy build) |
| CodeBuild: concurrently running builds for ARM/Small environment | `L-5ED1D25B` | 1 or more (the destroy build) |
| Lambda: concurrent executions | `L-B99A9384` | 200 or more |

The Lambda quota must be at least 200 for this reason. The stacks reserve concurrency for some of their functions, and Lambda keeps 100 unreserved in an account. `preflight.sh`, the script that checks the account before a deploy (the preflight), adds up what the stacks reserve (100 today), and 100 more makes 200, the least the account limit can be. A new account's limit can be 10. A new account can also refuse its first build with `Cannot have more than 0 builds in queue` even when the CodeBuild quota shows 1 ([Troubleshooting](#troubleshooting)).

### Bedrock Model Access

| Model ID | Called in | Used for |
|---|---|---|
| `global.anthropic.claude-sonnet-5-5` | The app's region | The default model |
| `global.anthropic.claude-opus-5-5` | The app's region | A model a person can choose for a question |
| `global.anthropic.claude-haiku-5-5` | The app's region | A model a person can choose for a question |
| `amazon.nova-2-multimodal-embeddings-v1:0` | `us-east-1` | Embeddings for document and knowledge search |

The app calls Claude models only, through the inference profiles in the table, and one embeddings model. In a new account Anthropic models answer only after the one-time use case form is submitted in the Bedrock console. The preflight sends each model one short made-up message, so the preflight shows when the form has not been submitted.

---

## Deployment Steps

### Step 1. Make the Source Zip

On the machine that holds the Knoria repository, archive the commit to deploy as a zip file. `git archive` records the commit ID as the zip's comment, and the build puts it in an environment variable of the functions (`KNORIA_COMMIT`), so a function shows which commit is deployed.

```bash
git archive --format=zip HEAD -o knoria.zip
```

### Step 2. Upload It to CloudShell

Open CloudShell in the console of the target account, choose **Actions**, then **Upload file**, and upload `knoria.zip`. Unzip it and use the scripts inside.

```bash
unzip -q knoria.zip -d knoria && cd knoria
```

<!-- screenshot: CloudShell with the Actions menu open on Upload file -->

### Step 3. Run the Preflight

```bash
bash deploy.sh --preflight
```

The preflight (`preflight.sh`) checks that the account is ready before you deploy. It asks for the region and the install ID, then only reads the account: it creates and changes nothing. Its one cost is four short model calls. Fix every `[FAIL]` line in its output and run it again. `[info]` lines are notes, not failures.

| Section | What it checks |
|---|---|
| 0. The region | The region is enabled for the account, offers the 26 services on the preflight's list (S3 Vectors and Amazon Transcribe are not on it), and offers Neptune Serverless at the engine version the graph stack pins |
| 1. The caller's own permissions | Whether the person who runs the preflight may take the actions that `deploy.sh` and `destroy.sh` take themselves ([how](./permissions.md#how-the-preflight-checks-permissions)) |
| 2. Organization policies | No organization policy (an AWS Organizations SCP) denies what the CodeBuild role (the IAM role the builds run as) does |
| 3. Bedrock models | Each Claude inference profile is active and answers, and the embeddings model answers in `us-east-1` |
| 4. Quotas | Whether the three quotas in the Service Quotas table above are high enough |
| 5. CDK bootstrap and existing names | Whether CDK is bootstrapped (the bucket and roles CDK deploys with exist), which names the install takes, and whether an earlier install of the same ID left an Athena workgroup or a Cognito domain behind |

### Step 4. Run the Deploy

```bash
bash deploy.sh --source ../knoria.zip --admin-email you@example.com
```

The script asks for the region, the install ID and the search backend ([Choosing the search backend](#choosing-the-search-backend)). `--admin-email` is the email of the first sign-in. Without it the script asks for the email too: a new install needs one.

### Step 5. Confirm

Review what is about to be deployed and answer `y`. The settings, the approval note and the cost estimate are left out of this example.

```
Deploying Knoria into account <account-id>:
  install:  apne2
  region:   ap-northeast-2 (chosen); the CloudFront web ACL (Knoria-apne2-Edge) in us-east-1
  stacks:   Knoria-apne2-Edge, Knoria-apne2-Data, Knoria-apne2-Graph, Knoria-apne2-App
  worker:   Knoria-apne2-Worker (customer roles trust it by name)
  search:   s3vectors
  first sign-in: you <you@example.com>

Deploy? (y/N): y
```

:::caution
The build runs `cdk deploy` with `--require-approval never`, so it deploys every change without asking again. Your `y` here approves the IAM roles, policies and security groups of every stack at once.
:::

### Step 6. Wait for the Invitation

Once every stack is deployed, the build creates the first sign-in. If that sign-in already exists, it is left as it is and no email is sent. Cognito emails the invitation: the app's address, the user name and a temporary password that must be changed at the first sign-in. The email arrives even if your CloudShell session ended.

---

## Command-line Options

These are the options of `deploy.sh`. "Asked" in the Default column means that the script asks for the value in the terminal when the option is not given.

| Option | Default | Meaning |
|---|---|---|
| `--source LOCATION` | Asked | Where the source to deploy is: a local zip (`./knoria.zip`), an S3 object (`s3://bucket/key.zip`) or a public Git URL (`https://host/repo.git#ref`) |
| `--admin-email EMAIL` | Asked. A new install needs one | The first sign-in's email. An update may skip it |
| `--admin-username NAME` | The part of the email before `@` | The first sign-in's user name: letters, digits, `.`, `_` and `-` |
| `--env-file FILE` | None | A file of `KNORIA_NAME=value` lines that override the default settings |
| `--alarm-email EMAIL` | The `--admin-email` address | Where alarms are emailed |
| `--mcp-allowed-origins LIST` | Empty | Browser origins allowed to call the remote MCP endpoint, comma-separated. Empty allows none |
| `--with-ontop` | Off | Deploy `Knoria-<id>-Ontop` too (`KNORIA_ONTOP=1`) |
| `--search-backend NAME` | Asked, `s3vectors` preselected | The search backend: `s3vectors`, `lancedb` or `opensearch`, without asking |
| `--skip-model-smoke WHY` | The check runs | Skip the model smoke check (before deploying, the build sends test requests to this account's Bedrock). The reason is required |
| `--ci-skip-reason WHY` | `CloudShell install: no CI pipeline for this source` | The reason for deploying without waiting for a CI pipeline. The build log records it |
| `--region REGION` | Asked | The app's region, without asking |
| `--install-id ID` | Asked, the region's short code preselected | The install ID, without asking |
| `--preflight` | | Only run the preflight (`preflight.sh`), then exit. The preflight only reads the account |
| `--info` | | Print the deployed install's ID, URL, worker role and MCP details, then exit |
| `--follow` | | Follow the build an earlier `deploy.sh` started and, when it ends, finish as that run would have: delete the CodeBuild stack and print the summary |
| `--yes` | Asked | Go on without asking for confirmation |
| `--help`, `-h` | | Show the usage text |

Where the script has no terminal to ask in, pass `--source`, `--yes` and, for a new install, `--admin-email`. What it could not ask then takes its default: the region falls back to the shell's region, the install ID to the region's short code, and the search backend to the preselected one.

---

## Default Settings

Settings are `KNORIA_*` values that turn features of an install on or off, or set a value. `deploy.sh` writes the settings to the deploy bucket as `settings.env`, and the build reads that file. The build reads only `KNORIA_*` names from it and runs none of it as shell code. Every run of `deploy.sh`, a first deploy and an update alike, writes the switches in the table below as on unless the `--env-file` sets another value.

| Setting | Turns on |
|---|---|
| `KNORIA_SPLIT_QUESTIONS=1` | Answering a question of independent computations in parts |
| `KNORIA_STOP_QUESTIONS=1` | Stopping a question while it is being answered |
| `KNORIA_ANSWER_STREAM=1` | Streamed answers from the answerer runtime in the web app |
| `KNORIA_REALTIME=1` | Change notifications to open screens ([Real-time Notifications](./realtime.md)) |
| `KNORIA_FILE_UPLOADS=1` | File upload sources |
| `KNORIA_SOURCE_CONTEXT=1` | New drafts of source context (documents attached to a source that describe its data) |
| `KNORIA_AGENT_CHAT=1` | The agent chat (the web chat that the answerer agent answers) |
| `KNORIA_SOURCE_MANIFEST_WRITES=1` | Writing source manifests |
| `KNORIA_MEMBERSHIP_WRITES=1` | New membership operations in query plans |
| `KNORIA_MEANING_WRITES=1` | Change sets that link or unlink a business meaning |
| `KNORIA_JOIN_WRITES=1` | Joins that a person names, kept once the data bears them out |

The script also writes to the same file the values it resolved from the options and the prompts: `KNORIA_INSTALL_ID`, `KNORIA_SEARCH_BACKEND`, `KNORIA_MCP_ALLOWED_ORIGINS`, `KNORIA_CI_SKIP`, `KNORIA_ALARM_EMAIL`, the first sign-in (`KNORIA_ADMIN_EMAIL`, `KNORIA_ADMIN_USERNAME`), `KNORIA_ONTOP=1` with `--with-ontop`, `KNORIA_SKIP_MODEL_SMOKE` with `--skip-model-smoke`, and for LanceDB `KNORIA_SEARCH_AZ_ID` and, when the install already has its directory bucket, `KNORIA_SEARCH_BUCKET_NAME`. Settings it does not write keep their defaults.

To change a setting, put `KNORIA_NAME=value` lines in a file and pass `--env-file` on that run and on every later one: the settings are written anew each time, so a run without the file goes back to the defaults. Blank lines and `#` comments are skipped. `KNORIA_INITIAL_*`, `KNORIA_ADMIN_*` and `KNORIA_INSTALL_ID` lines are ignored, and a name that is not a `KNORIA_` name stops the script. For example, the remote MCP endpoint (`/api/mcp`) is on by default, and the line `KNORIA_REMOTE_MCP=0` turns it off ([MCP](./mcp.md)).

---

## Choosing the Search Backend

The search backend is the service that stores the search index and runs the searches. Each install uses one of the three below. The search index holds the knowledge search and the document search of every project. It is a copy, not an original: it can be rebuilt from what the documents bucket and the knowledge versions hold.

| Backend | What is deployed | Cost note (an estimate) |
|---|---|---|
| `s3vectors` (default) | An S3 vector bucket in `Knoria-<id>-Data`, with one index per kind (documents, knowledge) and project | Managed, paid by use, nothing to run |
| `lancedb` | An S3 Express One Zone directory bucket, a DynamoDB commit lock and a search service function (a container image) | No hourly charge, paid for storage and use |
| `opensearch` | An OpenSearch Serverless vector search collection | About $0.59 an hour while in use. It scales to zero when idle |

For `lancedb`, `deploy.sh` looks for an Availability Zone that offers S3 Express One Zone before the confirmation of step 5: it tries the region's zones one by one, creating and at once deleting an empty probe bucket. To name the zone yourself, set `KNORIA_SEARCH_AZ_ID` in the `--env-file`. On an update, the preselected backend is the one the install has now. Choosing another backend at the prompt changes the install's search index, so `deploy.sh` warns. With `--search-backend` it does not warn. See [Search](./search.md).

---

## Region and Install ID

### Region

The region here is the region the app runs in: the region of every stack but the edge stack. `deploy.sh`, `destroy.sh` and `preflight.sh` resolve it the same way. `--region` wins. Otherwise a terminal shows a numbered menu of regions, and Enter keeps the preselected region: the shell's region (in CloudShell, the region the console was showing) or, for `destroy.sh`, a region where an install was found. With no terminal to ask in, the shell's region (`AWS_REGION`, else `AWS_DEFAULT_REGION`) is used, and with none set the script stops.

The menu lists the regions where, when the list was read (2026-10-28), the services on the preflight's list were offered, the Claude inference profiles were active and Neptune Serverless could be created: `ap-northeast-2`, `ap-northeast-1`, `ap-south-1`, `ap-southeast-1`, `ap-southeast-2`, `us-east-1`, `us-east-2`, `us-west-2`, `ca-central-1`, `sa-east-1`, `eu-central-1`, `eu-west-1`, `eu-west-2`, `eu-west-3`, `eu-north-1`. You can type another region name, and the preflight checks it. A region that is not enabled for the account stops the script before anything is created.

### Install ID

The install ID is a short name that tells the installs in one account apart. One account can hold several installs, even in one region, so every resource name that another install could also want carries the install ID.

| Rule | Detail |
|---|---|
| Form | Lowercase letters and digits, a letter first, 2 to 12 characters |
| Reserved | `app`, `data`, `graph`, `ontop`, `edge`, `copy`, `worker`, `codebuild`, `deploy`, `login` |
| Refused | An ID that contains `aws`, `amazon` or `cognito` (Cognito refuses such a sign-in domain) |
| Default | The region's short code: `apne2` for `ap-northeast-2`, `usw2` for `us-west-2`, `euc1` for `eu-central-1`, `use1` for `us-east-1` |

For a second install in the same region, type another ID. When you type an ID that is already deployed in the chosen region, the script asks whether to update that install. An ID whose worker role (the IAM role the worker functions run as) or edge stack belongs to an install in another region is refused: an IAM role name is unique in the whole account and the edge stack always goes to the same region, so those two names can exist only once per account.

| What | Name |
|---|---|
| Stacks | `Knoria-<id>-Edge`, `-Data`, `-Graph`, `-Ontop`, `-App` |
| Worker role (customer roles in the accounts that hold the data trust this name) | `Knoria-<id>-Worker` |
| Cognito sign-in domain prefix | `knoria-login-<id>-<account>` |
| Athena workgroups | `knoria-<id>` (uploaded files), `knoria-<id>-copy` (copied warehouses), `knoria-<id>-conn` (database connections in the install's own account) |
| AgentCore runtimes | `knoria_<id>_steward`, `knoria_<id>_evaluator`, `knoria_<id>_answerer` |
| Glue databases made at run time | `knoria<id>_*` (uploads), `kcopy<id>_*` (copied warehouses) |
| CodeBuild stacks, projects and logs | `knoria-<id>-codebuild-deploy`, `knoria-<id>-codebuild-destroy` |
| Deploy bucket (shared by the region's installs) | `knoria-deploy-src-<account>-<region>`, keys under `<id>/` |

Functions, roles, buckets, tables and log groups are named by CloudFormation after the stack, so they carry the ID too. The CDK bootstrap (`CDKToolkit`) is one per region and shared.

---

## Monitoring a Deployment

### From CloudShell

`deploy.sh` prints the build ID, a link to the build in the CodeBuild console and the command that tails its log (`aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --follow --region <region>`). It then reads the build's status every 20 seconds and prints a line each time the build enters a new phase, such as `02:15:31Z phase BUILD`.

### From the CodeBuild Console

The CodeBuild console shows the build's progress too. Open the project `knoria-<id>-codebuild-deploy` in the CodeBuild console of the app's region. The project exists only until `deploy.sh` deletes the CodeBuild stack when the build ends. In the `PRE_BUILD` phase the build fetches and unzips the source. In the `BUILD` phase it runs the deploy in this order: installing the toolchain, the model smoke check, building the web app, the CDK bootstrap (when absent), creating the worker role (when absent), `cdk deploy --all` and creating the first sign-in. The model smoke check sends this account's Bedrock the same requests the app sends, on small made-up inputs, and a failure stops the build before any stack is deployed. `deploy.sh` sets the retention of the build's log group, `/aws/codebuild/knoria-<id>-codebuild-deploy`, to 30 days.

<!-- screenshot: the CodeBuild console on the running build of knoria-<id>-codebuild-deploy, phase details tab -->

### When the Session Ends or You Interrupt

| Event | What happens | What to do |
|---|---|---|
| The CloudShell session ends (after 20 to 30 minutes without input) | The build keeps running and still creates the first sign-in. Only the CodeBuild stack is left behind, because the script that deletes it has ended | Open CloudShell again and run with `--follow`. That run deletes the leftover stack once the build ends |
| You interrupt with Ctrl-C | The build is stopped and the CodeBuild stack is deleted. A stack that `cdk` was deploying at that moment goes on by itself and finishes or rolls back | Wait until that stack's deploy or rollback has ended, then run `deploy.sh` again |
| You run `deploy.sh` again while a build is running | Nothing is started twice. The script stops and tells you to run with `--follow` | Run with `--follow` |

```bash
cd knoria && bash deploy.sh --follow --region <region> --install-id <id>
```

### Print the Install's Information Again

`bash deploy.sh --info` prints the information of an install that is already deployed: the install ID, the region, the app URL, the worker role ARN, the user pool ID, and the MCP URL and client ID (or that the remote MCP is off). It prints no password. Like `--follow`, it works on the install in the region you choose, so give `--region` when the install is not in the shell's region.

---

## After Deployment

When the build succeeds, `deploy.sh` deletes the CodeBuild stack and prints a summary. It is shortened here: the full one also lists the stacks and the first sign-in.

```
  Knoria deployed (1a2b3c4d)
  Install: apne2
  Region:  ap-northeast-2 (the CloudFront web ACL in us-east-1)
  Worker:  arn:aws:iam::<account-id>:role/Knoria-apne2-Worker
           a customer account's role trusts this ARN, with the project's External ID
  App:     https://<distribution>.cloudfront.net
  Alarms:  confirm the SNS subscription mailed to you@example.com
  Again:   ./deploy.sh --info --region ap-northeast-2 --install-id apne2
```

1. Open the URL on the **App** line of the summary.
2. Sign in with the user name (by default the part of the email before `@`) or the email, and the temporary password from the invitation.
3. Set a new password when asked: at least 12 characters with a lowercase letter, an uppercase letter, a digit and a symbol.
4. Confirm the SNS subscription email. Alarm emails are not delivered until you do.
5. Connect a first data source. For that, a role in the data's account must trust the ARN on the **Worker** line of the summary, with the project's External ID as a condition. See [Data Sources](./sources.md) for how.

<!-- screenshot: the hosted sign-in page asking for a new password at the first sign-in -->

:::caution
The temporary password is the same for every install, so sign in as soon as the invitation arrives: until then, someone who knows the app's address and the email could sign in first. An unused temporary password expires after 7 days.
:::

---

## Updating an Install

To update an install to a new commit, make a new zip, upload it and run `deploy.sh` again with the same region and install ID. The script says that the install is already there and asks whether to update it, choose another ID or abort. `--admin-email` is optional on an update: press Enter at the email prompt without typing anything and the install's sign-ins stay as they are. Like a first deploy, an update has no step that reviews the changes: the build compares nothing with what is deployed (no `cdk diff`) and runs with `--require-approval never`. So review yourself what the new commit changes before you update an install that people use.

---

## Cleanup

`destroy.sh` deletes one install from the account: the whole install or, with `--keep-data`, only the app while its data stays.

```bash
bash destroy.sh                     # one whole install (type its ID to confirm)
bash destroy.sh --keep-data         # the app only
```

`destroy.sh` asks for the region (one where an install was found is preselected), then takes the install: the only one in the region, a menu when there are several, or `--install-id`. It lists the install's stacks, names the other installs as not touched, and asks you to type the install ID. A CodeBuild project (`knoria-<id>-codebuild-destroy`) then runs the destroy build, which needs no source zip.

| Option | Meaning |
|---|---|
| `--keep-data` | Delete the app only: `-App`, `-Ontop` and `-Edge`. The `-Data` and `-Graph` stacks, the user pool, the Glue databases and the worker role stay |
| `--purge-deploy-bucket` | Also delete the install's files in the deploy bucket, and the bucket when no other install's files are left in it |
| `--region`, `--install-id`, `--yes`, `--preflight`, `--help` | As for `deploy.sh`. Here `--preflight` runs the checks without the model calls |

The build deletes in this order, and deletes a stack only when its tags name this install and this region:

| Order | What is deleted |
|---|---|
| 1 | `Knoria-<id>-App`, then `Knoria-<id>-Ontop`, then `Knoria-<id>-Edge` in `us-east-1` once the app stack is gone |
| 2 | The Neptune cluster (deletion protection off, no final snapshot), then `Knoria-<id>-Graph` |
| 3 | `Knoria-<id>-Data`, then what it retained: the DynamoDB tables, every S3 bucket with all versions, the S3 vector bucket and its indexes, the S3 Express directory bucket |
| 4 | The Cognito user pool with every sign-in (its domain first) |
| 5 | The Glue databases `knoria<id>_*` and `kcopy<id>_*` |
| 6 | Log groups under the install's name prefixes |
| 7 | The worker role, only when its tags say that a CloudShell deploy created it for this install and region |

Steps 2 to 5 and the worker role are skipped with `--keep-data`. The script never touches `CDKToolkit` and its assets, another install, or anything else in the account. The deploy bucket stays unless you pass `--purge-deploy-bucket`. Two things stay in the account because the script has no step for them: the KMS keys that the Data stack retains, and what a database connection in the install's own account created at run time (`knoria-<id>-conn-*`). If something could not be deleted, the build names it and fails. Run `destroy.sh` again: what is already gone is skipped.

:::danger
Deleting an install is irreversible. It removes every project, document, uploaded file, copied warehouse, knowledge graph and sign-in of that install, and keeps no backup. A worker role that is deleted and created again under the same name is no longer the role that customer roles trust. A customer role's trust policy names the worker role, but IAM keeps that role's unique ID, so the connections to customer accounts end.
:::

---

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| `Cannot have more than 0 builds in queue` | The CodeBuild quota of a new account, as the preflight's note reports | Request an increase of `L-596BEAB4`, or ask AWS Support |
| `Model use case details have not been submitted` or `AccessDeniedException` in the preflight or the model smoke check | The Anthropic use case form, which a new account submits once | Submit it in the Bedrock console and wait a few minutes |
| `Specified ReservedConcurrentExecutions ... decreases account's UnreservedConcurrentExecution below its minimum value` | The Lambda concurrency limit is below 200 | Request an increase of `L-B99A9384` |
| The Athena workgroup `knoria-<id>` or the Cognito domain `knoria-login-<id>-<account>` already exists | An earlier install of the same ID left it without its stacks | Run `destroy.sh --install-id <id>` first: it deletes the user pool that holds the domain. It has no step for a workgroup, so delete a leftover workgroup yourself |
| `install ID <id> is the install in <region>'s` | That ID's worker role and edge stack belong to another region's install | Choose another ID |
| `toomanyrequests` on an image pull | The base images come from public ECR and `ghcr.io`, and CodeBuild's shared address met the anonymous limit | Deploy again a little later |
| `Your account must be verified before you can add new CloudFront resources` | CloudFront verification of a new account | Ask AWS Support, then deploy again. Stacks that exist are only updated |
| `requires bootstrap stack version` | The account's existing CDK bootstrap is old. The build never changes an existing one | An account administrator runs `cdk bootstrap` |
| Deleting Neptune or the VPC functions takes long | Their network interfaces can take 20 to 40 minutes to release (an estimate) | Wait. The destroy build times out after 180 minutes |

When a build fails, `deploy.sh` prints the end of its log and the command that reads all of it: `aws logs tail /aws/codebuild/knoria-<id>-codebuild-deploy --since 4h --region <region>`.

---

## Deployment Architecture

The diagram shows, in order, what one run of `deploy.sh` does.

```
deploy.sh (CloudShell)
  ├─ Upload source.zip and settings.env
  │   → s3://knoria-deploy-src-<account>-<region>/<id>/deploy/<timestamp>/
  ├─ Create the stack knoria-<id>-codebuild-deploy
  ├─ Start the build and follow its phases
  │   ↓
  │  CodeBuild (ARM, BUILD_GENERAL1_LARGE, privileged, 180 minute timeout)
  │   ├─ PRE_BUILD: fetch and unzip the source
  │   └─ BUILD: run the deploy
  │       ├─ Toolchain, settings, model smoke check, web build
  │       ├─ cdk bootstrap (the app's region and us-east-1, when absent)
  │       ├─ Worker role Knoria-<id>-Worker (when absent)
  │       ├─ cdk deploy --all
  │       │   ├─ Knoria-<id>-Edge    (us-east-1)
  │       │   ├─ Knoria-<id>-Data
  │       │   ├─ Knoria-<id>-Graph
  │       │   ├─ Knoria-<id>-Ontop   (optional)
  │       │   └─ Knoria-<id>-App
  │       └─ First sign-in → Cognito invitation email
  └─ Delete the CodeBuild stack and print the summary
```
