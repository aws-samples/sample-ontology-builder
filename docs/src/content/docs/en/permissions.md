---
title: "Required Permissions"
description: "IAM permissions and service quotas for deploying Knoria from CloudShell, and the roles its stacks create"
---

## Overview

This page lists the AWS permissions that deploying Knoria needs. Three principals (a person or a role that is given permissions and acts in AWS) take part in a deploy, one after another: the person who runs the scripts, the CodeBuild role that the build runs as, and the CDK bootstrap roles. The page lists what each one may do, how the preflight (the script that checks the account before a deploy) checks those permissions, which roles the stacks create for the product to run as after the deploy, and which service quotas to request beforehand. The steps are in the [Quick Deploy Guide](./deployment.md). The roles of people inside a project (owner, editor, viewer) are not IAM permissions: see [Security](./security.md).

```
Person running scripts    → CloudFormation →   CodeBuild role          → cdk deploy →   CDK bootstrap roles
deploy-user-policy.json                        codebuild-policy.json                    cdk-hnb659fds-*
```

| Principal | Policy | What it does |
|---|---|---|
| The person who runs `deploy.sh`, `destroy.sh` or `preflight.sh` | `docs/deployment/iam/deploy-user-policy.json`, or administrator access | Uploads the source, creates the CodeBuild stack, starts and follows the build, runs the preflight |
| The CodeBuild role (the IAM role the builds run as) | `docs/deployment/iam/codebuild-policy.json`. The same statements are inline in the CodeBuild stack's templates, `deploy-codebuild.yml` and `destroy-codebuild.yml` | In a deploy build: CDK bootstrap and the worker role (each only when absent), the model smoke check, `cdk deploy --all`, the first sign-in. In a destroy build: deleting the stacks and what they retain |
| The CDK bootstrap roles (`cdk-hnb659fds-*`) | Created by `cdk bootstrap` | `cdk deploy` assumes the deploy role, and CloudFormation creates the resources as the execution role |

:::caution
The person's policy looks narrow, but it lets its holder create the CodeBuild role and run a build as that role. Whoever holds it can change the account as far as `codebuild-policy.json` reaches, and further: the person's policy does not limit which inline policy a role named `knoria-*-codebuild-*` is given. Grant it with that in mind.
:::

---

## The Person Running the Scripts

The person who runs the scripts needs the policy in the table below. Replace `<ACCOUNT_ID>` with the target account's ID, then attach `docs/deployment/iam/deploy-user-policy.json` to the IAM user or role that opens CloudShell. Each row of the table is a statement of that policy. The resources are narrowed to the names Knoria uses, except in the last three statements.

| Statement | Actions | Resources | Used for |
|---|---|---|---|
| `CodeBuildStacks` | CloudFormation: create, update, delete and describe stacks, change sets | Stacks `knoria-*-codebuild-*` | The CodeBuild stack of a deploy or a destroy |
| `ReadKnoriaStacks` | `cloudformation:DescribeStacks`, `cloudformation:ListStackResources` | Stacks `Knoria-*` | Reading an install's state and outputs |
| `CodeBuildProjects` | CodeBuild: create, update, delete and read the project, start, stop and read builds | Projects `knoria-*-codebuild-*` | Starting and following the build |
| `CodeBuildRoles`, `PassCodeBuildRoles` | IAM: create, tag, read and delete the role, put and delete its inline policy, and `iam:PassRole` to `codebuild.amazonaws.com` only | Roles `knoria-*-codebuild-*` | The CodeBuild role that the stack creates |
| `DeployBucket` | S3: create and delete the bucket, block public access, list, put, get and delete objects and versions | `knoria-deploy-src-<ACCOUNT_ID>-*` | The source zip, the settings file and the teardown scripts |
| `BuildLogs` | Logs: read events and streams, set the retention, delete the log group | `/aws/codebuild/knoria-*-codebuild-*` | Showing a failed build's log, setting the log's retention to 30 days |
| `InitialUser` | `cognito-idp:AdminGetUser`, `cognito-idp:AdminCreateUser` | The account's user pools | The first sign-in. Today the build creates it, and the preflight still checks these two actions for the person |
| `PreflightReads` | `iam:SimulatePrincipalPolicy`, `iam:GetRole`, Service Quotas reads, `lambda:GetAccountSettings`, `bedrock:GetInferenceProfile`, SSM parameter reads, `ec2:DescribeRegions`, `rds:DescribeOrderableDBInstanceOptions`, `athena:GetWorkGroup`, `cognito-idp:DescribeUserPoolDomain`, `logs:DescribeLogGroups` | `*` | The preflight's read-only checks |
| `PreflightModelCalls` | `bedrock:InvokeModel` | The Claude models and inference profiles, the Nova embeddings model | The preflight's four model calls |

:::note
Every action that the preflight simulates for the person is in this policy. The scripts also make calls that the policy file does not name:

- `cloudformation describe-stacks` without a stack name, to find the installs of a region. The policy allows `DescribeStacks` only on Knoria's stack names.
- `iam list-role-tags` on the worker role, to find the region an install ID belongs to. When it is refused, the script reads the tag of the install's edge stack instead.
- `cloudformation describe-stack-resources`, to read a deployed install's search backend (`deploy.sh`). When it is refused, `s3vectors` is preselected.
- For the `lancedb` search backend: `ec2 describe-availability-zones`, and creating and deleting a probe directory bucket.
- Reading an S3 `--source` that is not in the deploy bucket.

If a script stops on one of these, grant that call or run the script with administrator access.
:::

---

## The CodeBuild Role

The CodeBuild role is the IAM role that the deploy build and the destroy build act as. The CodeBuild stack (the CloudFormation stack that `deploy.sh` and `destroy.sh` create for the build) creates the role, and the role goes with the stack: both scripts delete their CodeBuild stack when the build ends. The role's inline policy has these statements:

| Statement | Actions | Used for |
|---|---|---|
| `CloudFormationAndBootstrap` | `cloudformation:*`, SSM parameters (read, write, delete, tag), `tag:GetResources` | The stacks, the bootstrap version, cross-region references from the edge stack, finding what a deleted stack left behind |
| `AssumeCdkBootstrapRoles` | `sts:AssumeRole` on roles `cdk-hnb659fds-*` | `cdk deploy` |
| `ComputeAndStorage` | `lambda:*`, `s3:*`, `s3vectors:*`, `s3express:*`, `aoss:*`, `dynamodb:*`, `sqs:*`, `sns:*`, `states:*`, `events:*`, `logs:*`, `cloudwatch:*`, `secretsmanager:*`, `athena:*`, `glue:*`, `ecs:*`, `servicediscovery:*`, `route53:*` | Functions, queues, topics, state machines, rules, logs and alarms. The buckets and tables. The search index of each backend. The Athena workgroups and Glue databases. Ontop's service and private DNS |
| `Encryption` | KMS: describe keys, list aliases, create grants, encrypt, decrypt, generate data keys | Using keys. The statement holds no action that creates or deletes a key |
| `ContainerImages` | `ecr:*`, `ecr-public:GetAuthorizationToken`, `sts:GetServiceBearerToken` | Pushing the built images, pulling public base images |
| `GraphNetwork` | `ec2:Describe*`, and creating, changing and deleting VPCs, subnets, routes, security groups, network interfaces, VPC endpoints and tags | The isolated VPC of the graph and of Ontop |
| `Graph` | `rds:*`, `neptune-db:*` | The Neptune Serverless cluster |
| `Models` | `bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`, `bedrock:GetInferenceProfile`, `bedrock:GetFoundationModel` on the Claude models and inference profiles and the Nova embeddings model | The model smoke check |
| `AgentRuntimes` | `bedrock-agentcore:*` | The steward, evaluator and answerer runtimes |
| `WebAndSignIn` | `cloudfront:*`, `wafv2:*`, `apigateway:*`, `execute-api:*`, `cognito-idp:*` | The web distribution, the web ACL, the HTTP API, the user pool and the first sign-in |
| `KnoriaAndBootstrapRoles` | IAM role actions (create, delete, tag, update, attach and detach policies, put and delete inline policies, `iam:PassRole`) on roles `cdk-hnb659fds-*` and `Knoria-*` | The worker role, the stacks' roles, the bootstrap roles |
| `ServiceLinkedRoles` | `iam:CreateServiceLinkedRole`, `iam:GetRole` on `aws-service-role/*` | Service-linked roles |

The role is broad because one build bootstraps CDK, creates the worker role, calls the models, deploys every stack and, in a destroy, deletes the stacks and what they retain. Instead of the AWS managed `PowerUserAccess`, the policy names the services the Knoria stacks hold, and IAM only for the bootstrap roles, roles named `Knoria-*` and service-linked roles.

The build runs `cdk bootstrap` for the app's region and `us-east-1` only where no bootstrap exists, with CDK's defaults, and leaves an existing bootstrap as it is. The default bootstrap's CloudFormation execution role (`cdk-hnb659fds-cfn-exec-role-*`) has `AdministratorAccess`. An account that needs another execution policy bootstraps both regions before the deploy.

---

## How the Preflight Checks Permissions

```bash
bash deploy.sh --preflight
```

The preflight checks that the person who runs the scripts has the permissions they need, without creating anything. Section 1 of `preflight.sh` asks IAM, with `iam:SimulatePrincipalPolicy`, whether the calls that `deploy.sh` and `destroy.sh` make themselves are allowed (a simulation). A session of an assumed role is simulated as its role.

| Resource simulated | Actions |
|---|---|
| The CodeBuild stack `knoria-<id>-codebuild-deploy` | `cloudformation:CreateChangeSet`, `ExecuteChangeSet`, `DescribeStacks`, `DeleteStack` |
| The CodeBuild project | `codebuild:CreateProject`, `StartBuild`, `BatchGetBuilds`, `StopBuild` |
| The CodeBuild role | `iam:CreateRole`, `PutRolePolicy`, `DeleteRolePolicy`, `DeleteRole`, and `iam:PassRole` to `codebuild.amazonaws.com` |
| The deploy bucket and a source object in it | `s3:CreateBucket`, `PutBucketPublicAccessBlock`, `ListBucket`, `PutObject` |
| The build's log group | `logs:FilterLogEvents`, `PutRetentionPolicy`, `DeleteLogGroup` |
| A user pool of the region | `cognito-idp:AdminCreateUser`, `AdminGetUser` |

```
1. The caller's own permissions (deploy.sh, destroy.sh)
  [ok]   cloudformation:CreateChangeSet
  [FAIL] codebuild:StartBuild (implicitDeny)
```

- **Without `iam:SimulatePrincipalPolicy`** the preflight prints `[info] could not simulate (needs iam:SimulatePrincipalPolicy)` with the error, adds that this does not mean the deploy fails, skips the rest of the simulation and runs the other checks.
- **Section 2, organization policies.** The same simulation is run over 34 of the actions that the CodeBuild role uses (one to three per service), reading only whether the organization's policies (AWS Organizations SCPs) allow each. So the person need not hold these actions. An action that an organization policy denies is reported as `[FAIL] <action> denied by an organization policy`. When the simulation cannot run, the section is skipped.
- **Limits of a simulation.** When a check failed, the preflight ends by saying that a deny can also come from a permissions boundary or an organization policy. Bedrock access and the quotas are checked with real calls, not simulated.

The preflight exits with 0 when every check passed, 2 when one failed and 1 when it could not run.

---

## Roles the Stacks Create

These are the IAM roles that the product runs as after the deploy. The stacks define them. The API, the workers and the graph functions each run as a different role.

| Role | Used by | What it may do |
|---|---|---|
| `Knoria-<id>-Worker` (the worker role: created by the build when absent, imported by the app stack by name) | The worker functions: analysis, questions, evaluation | Reads data sources. It may assume a role in another account only under a session name that starts with `text2sql-`. Roles in customer accounts (the accounts that hold the data) trust it |
| Scoped readers (`CsvScopedReader`, `CopyScopedReader`) | The worker role only, in sessions of at most 1 hour | Reads the install's uploaded or copied data through Athena and writes query results, under a session policy that names one scoped member's tables |
| The API function's role | The API behind `/api/*` | No `sts:AssumeRole` and no direct access to the graph. It starts the workers, the state machines and the graph loader, which run as roles of their own |
| The graph loader's role | The graph loader function | The graph's only writer |
| The graph reader's role | The graph reader function | Reads the graph and nothing else |
| The OCR function's role | The OCR function | Reads the documents bucket, where the page images are, and nothing else |
| The remote MCP endpoint's role | `/api/mcp` | No Glue, Step Functions, Claude model call, customer role assumption, or writes to document and knowledge objects |
| `Knoria-<id>-App-McpAuth-<region>` | The MCP authorization function | The only principal that the MCP token signing key (a KMS key) allows to sign |
| The search service's role (LanceDB only) | The search service function | Sessions on the directory bucket and the commit lock's items, nothing else |
| Roles of managed JDBC connections | Database connections in the install's own account, made at run time | Each carries the permissions boundary `knoria-<id>-conn-boundary` (a role's permissions cannot go beyond it) |

The three AgentCore runtimes, the real-time notification functions and the other MCP authorization functions have roles of their own too. Of all these roles, the worker role is the one to keep and never delete: a worker role that is deleted and created again under the same name is no longer the role that customer roles trust, because IAM keeps the unique ID of the role it trusts.

---

## Service Quotas to Request

A deploy needs these three quotas of the account at the values below or higher. Where one is lower, request an increase before the deploy.

| Quota | Service | Code | Needed |
|---|---|---|---|
| Concurrently running builds for ARM/Large environment | CodeBuild | `L-596BEAB4` | 1 or more, for the deploy build |
| Concurrently running builds for ARM/Small environment | CodeBuild | `L-5ED1D25B` | 1 or more, for the destroy build |
| Concurrent executions | Lambda | `L-B99A9384` | 200 or more: the stacks reserve 100 today, and Lambda keeps 100 unreserved |

The preflight reads the applied value of the two CodeBuild quotas, or the default when none is applied, and the Lambda limit from the account's Lambda settings. It counts the reserved concurrency that the stacks declare, so the Lambda figure can change from one release to the next. Model access on Amazon Bedrock is not a quota: see [Bedrock Model Access](./deployment.md#bedrock-model-access).

---

## What the Customer Grants

A data source in an AWS account other than the install's (a customer account) is read through a role that the data's owner creates in that account (the customer role). The customer role must meet these conditions:

- The customer role trusts the install's worker role, `arn:aws:iam::<account-id>:role/Knoria-<id>-Worker`. `deploy.sh --info` prints the ARN.
- The trust policy requires the project's External ID as a condition. Knoria refuses a role whose trust policy does not check it.
- Knoria assumes the customer role under a session name that starts with `text2sql-`.

What the customer role must allow on the data is described in [Data Sources](./sources.md). How the two accounts are kept apart is described in [Security](./security.md).
