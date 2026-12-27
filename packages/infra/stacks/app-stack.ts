import { CfnAccessPolicy } from 'aws-cdk-lib/aws-opensearchserverless';
import { Provider } from 'aws-cdk-lib/custom-resources';
import {
  Function as LambdaFunctionResource,
  Code as LambdaCode,
  Runtime as LambdaRuntime,
} from 'aws-cdk-lib/aws-lambda';
import { createHash } from 'node:crypto';
import { connectionSettings } from '../constructs/connection-settings.js';
import { logTarget } from '../constructs/access-logs.js';
import { ManagedConnections, connectionPrefix } from '../constructs/managed-connections.js';
import { PASSWORD_PATH, PasswordFieldEncryption } from '../constructs/password-field-encryption.js';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import {
  ArnFormat,
  CfnOutput,
  CustomResource,
  Duration,
  RemovalPolicy,
  SecretValue,
  Size,
  Stack,
  type StackProps,
} from 'aws-cdk-lib';
import { CfnStage, HttpApi } from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import {
  AllowedMethods,
  type BehaviorOptions,
  CachePolicy,
  type CfnDistribution,
  Distribution,
  Function as CloudFrontFunction,
  FunctionCode,
  FunctionEventType,
  OriginRequestPolicy,
  ViewerProtocolPolicy,
} from 'aws-cdk-lib/aws-cloudfront';
import { HttpOrigin, S3BucketOrigin } from 'aws-cdk-lib/aws-cloudfront-origins';
import {
  AccountRecovery,
  CfnManagedLoginBranding,
  type CfnUserPool,
  FeaturePlan,
  ManagedLoginVersion,
  OAuthScope,
  StandardThreatProtectionMode,
  UserPool,
} from 'aws-cdk-lib/aws-cognito';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { Rule, RuleTargetInput, Schedule } from 'aws-cdk-lib/aws-events';
import { LambdaFunction, SfnStateMachine } from 'aws-cdk-lib/aws-events-targets';
import {
  ArnPrincipal,
  Effect,
  type IRole,
  Policy,
  PolicyStatement,
  Role,
} from 'aws-cdk-lib/aws-iam';
import {
  Architecture,
  DockerImageCode,
  DockerImageFunction,
  Tracing,
  type IFunction,
} from 'aws-cdk-lib/aws-lambda';
import { Platform } from 'aws-cdk-lib/aws-ecr-assets';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import {
  Choice,
  Condition,
  DefinitionBody,
  type IChainable,
  Fail,
  JitterType,
  IntegrationPattern,
  JsonPath,
  LogLevel,
  Map as MapState,
  Parallel,
  Pass,
  Result,
  StateMachine,
  Succeed,
  TaskInput,
  Timeout,
  Wait,
  WaitTime,
} from 'aws-cdk-lib/aws-stepfunctions';
import {
  CallAwsService,
  LambdaInvoke,
  StepFunctionsStartExecution,
} from 'aws-cdk-lib/aws-stepfunctions-tasks';
import { Queue, QueueEncryption } from 'aws-cdk-lib/aws-sqs';
import { CfnWorkGroup } from 'aws-cdk-lib/aws-athena';
import {
  AgentRuntimeArtifact,
  Runtime,
  RuntimeAuthorizerConfiguration,
  RuntimeNetworkConfiguration,
} from 'aws-cdk-lib/aws-bedrockagentcore';
import { SecurityGroup, SubnetType, type ISecurityGroup, type IVpc } from 'aws-cdk-lib/aws-ec2';
import { BlockPublicAccess, Bucket, BucketEncryption, type IBucket } from 'aws-cdk-lib/aws-s3';
import { type ISecret, Secret } from 'aws-cdk-lib/aws-secretsmanager';
import { BucketDeployment, Source } from 'aws-cdk-lib/aws-s3-deployment';
import type { Construct } from 'constructs';
import { McpEndpoint } from '../constructs/mcp-endpoint.js';
import { McpAuthorization } from '../constructs/mcp-authorization.js';
import { SnsAction } from 'aws-cdk-lib/aws-cloudwatch-actions';
import { Monitoring } from '../constructs/monitoring.js';
import { PythonFunction } from '../constructs/python-function.js';
import type { IKey } from 'aws-cdk-lib/aws-kms';
import { Realtime } from '../constructs/realtime.js';
import { webSecurityHeaders } from '../constructs/web-security.js';
import { explainWildcard, explainWildcardGrants } from '../constructs/wildcard-reasons.js';
import { loginBrandingSettings } from './login-branding.js';
import type { InstallNames } from './install-names.js';

export interface AppStackProps extends StackProps {
  repoRoot: string;
  table: ITableV2;
  mcpAuthorization: ITableV2;
  mcpCimdHosts?: string[];
  mcpCimdDocuments?: string[];
  mcpSigningKey: IKey;
  mcpPublishedSigningKeys?: IKey[];
  mcpLoginKey: IKey;
  artifacts: IBucket;
  datalake: IBucket;
  documents: IBucket;
  /** Data's access logs bucket: the site bucket's access logs and CloudFront's. */
  accessLogs: IBucket;
  /** Warehouses copied into our account (DataStack.copies). */
  copies: IBucket;
  /**
   * The install's search index (main.ts KNORIA_SEARCH_BACKEND): "s3vectors", the vector
   * bucket (DataStack.searchVectors, by its name); "lancedb", the search service Lambda
   * over DataStack.searchBucket and searchLock; or "opensearch", the collection
   * (DataStack.searchCollection: its ARN, name and endpoint).
   */
  searchBackend?: 's3vectors' | 'lancedb' | 'opensearch';
  searchVectorBucketName?: string;
  searchCollectionArn?: string;
  searchCollectionName?: string;
  searchEndpoint?: string;
  searchBucketName?: string;
  searchLock?: ITableV2;
  /**
   * IAM principals (an operator's user or role ARN) the collection also lets read and write
   * its indexes, for knoria_ops search-backfill and search-smoke; none by default.
   */
  searchOperators?: string[];
  /**
   * The install's names (stacks/install-names.ts). Its worker role is the existing IAM role
   * the workers run as when reaching customer accounts. Customer roles
   * trust it by name, so it lives outside every stack; CDK only attaches policies to it.
   * Everything else runs as a role of its own.
   */
  names: InstallNames;
  /**
   * Customer roles admitted although their trust does not check the External ID, each
   * for the one project it serves (role ARN -> project id).
   */
  trustedRoles?: Record<string, string>;
  /** Project-bound catalog grants in our account, serialized for the shared settings model. */
  currentAccountConnections?: string;
  /** Optional deployment-managed reader for scoped queries on non-copy Glue databases. */
  currentAccountScopedReaderRoleArn?: string;
  /** Who writes the QuerySpec (core.query.engines); default "llm". */
  specEngine?: string;
  /** The commit deployed (deploy-app sets it): what rollback-check and rollback-to read as the release running. */
  commit?: string;
  /** What the erasure sweep does: erases again what an owner's deletion left (on, the default), says what it would (dry_run), or nothing (off). */
  eraseRedrive?: 'off' | 'dry_run' | 'on';
  /** Whether a question of independent computations is answered in parts (RUNBOOK: two steps); off by default. */
  splitQuestions?: boolean;
  /**
   * Documents analyzed at once: the analysis queue's lanes (FIFO message groups). Their
   * pages share 30 model calls at once (document_queue.MODEL_CALLS_AT_ONCE); 1 by default.
   */
  documentLanes?: number;
  /**
   * Whether the web asks questions of the answerer, streamed (config.json answerStream);
   * off by default: the API's POST, the worker, and the web polling.
   */
  answerStream?: boolean;
  /** Default remains the existing chatbot until a paired agent comparison is reviewed. */
  agentChat?: boolean;
  /** Allow translating saved answer explanations through the configured model. */
  answerTranslation?: boolean;
  /** Writers turn on after all deployed apps can read file_upload sources. */
  fileUploads?: boolean;
  /** New context writers are enabled only after every reader understands snapshot schema 2. */
  sourceContext?: boolean;
  /** Enable notifications after the data stream and the new app readers are deployed. */
  realtime?: boolean;
  /** Where alarms are emailed; none: they go to the topic only. */
  alarmEmail?: string;
  /**
   * What the API does with a request that did not come through CloudFront (no origin
   * secret): refuses it (enforce, the default), answers and logs it (report: the first
   * deploy, while CloudFront and the function take the secret in either order), or nothing.
   */
  originCheck?: 'off' | 'report' | 'enforce';
  /**
   * The OriginVerify version CloudFront and the API take (docs/operations/security.md, rotating it):
   * a new one given, both are updated with it; none, the current one.
   */
  originSecretVersion?: string;
  /**
   * The key generations of the new DB user password's field-level encryption kept, and
   * the one CloudFront encrypts with (docs/operations/security.md, replacing the key). An install's
   * only, as the managed connections are.
   */
  passwordKeyGenerations?: string[];
  activePasswordKeyGeneration?: string;
  /** Bedrock model (inference profile) used by analysis. */
  llmModelId: string;
  /**
   * The models a person may pick for a data question beside llmModelId (Claude alone:
   * customer data goes to no other family), each an inference profile. Granted to the
   * worker and the answerer only, profile and foundation model; none: llmModelId alone.
   */
  questionModels?: string[];
  /**
   * Whether a person may stop a question while it is answered (status cancelled); off by
   * default, until the release before it reads a cancelled question (RUNBOOK).
   */
  stopQuestions?: boolean;
  graph: {
    vpc: IVpc;
    clientSecurityGroup: ISecurityGroup;
    endpoint: string;
    clusterResourceId: string;
  };
  /** Carries SPARQL to Ontop, when it is deployed. */
  ontopTranslator?: IFunction;
  /** The web ACL (in us-east-1) in front of the distribution. */
  webAclArn: string;

  /** Built web app (packages/apps/web/dist). */
  webAssetPath: string;
  /** Extra OAuth callback origins, e.g. the local dev server. */
  localOrigins: string[];
  /**
   * The remote MCP endpoint (/api/mcp) and its OAuth authority. On unless an install turns
   * it off (KNORIA_REMOTE_MCP=0): Knoria issues the tokens itself and agents register their
   * own callbacks, so an install needs nothing named to have it. Off, the web chat's
   * in-process MCP stays.
   */
  remoteMcp: boolean;
  /** Browser origins allowed to call the remote MCP directly; none is assumed. */
  mcpAllowedOrigins: string[];
}

/** How many rounds an analysis's link and publish each run in at most (application/analysis/deadlines.py). */
export const LINK_ROUNDS = 2;
export const PUBLISH_ROUNDS = 5;
/** How many rounds a web source's crawl runs in at most (application/analysis/deadlines.py). */
export const WEB_ROUNDS = 3;
/** How many rounds a web source's summary runs in at most (application/analysis/deadlines.py). */
export const WEB_SUMMARY_ROUNDS = 3;

/** How long a temporary password stands: the pool's policy, and the invitation that says it. */
const TEMPORARY_PASSWORD_DAYS = 7;

/** Web routes without a file extension are served by the SPA; /api/* never reaches this. */
// /{prefix}/runtimes/{arn}/invocations reaches AgentCore as /runtimes/{arn}/invocations:
// the steward's runtime at /steward/*, the answerer's at /answerer/*.
const runtimeRewrite = (prefix: string) => `function handler(event) {
  var request = event.request;
  request.uri = request.uri.replace(/^\\/${prefix}/, '');
  return request;
}`;

const SPA_REWRITE = `function handler(event) {
  var request = event.request;
  if (!request.uri.includes('.')) request.uri = '/index.html';
  return request;
}`;

export class AppStack extends Stack {
  constructor(scope: Construct, id: string, props: AppStackProps) {
    super(scope, id, props);
    explainWildcardGrants(this);
    const membershipWrites = process.env.KNORIA_MEMBERSHIP_WRITES ?? '0';
    if (!['0', '1'].includes(membershipWrites)) {
      throw new Error('KNORIA_MEMBERSHIP_WRITES must be exactly 0 or 1');
    }
    const names = props.names;
    // The models a question may be answered with: the default first (Settings.model_choices).
    const questionModels = [
      props.llmModelId,
      ...(props.questionModels ?? []).filter((m) => m !== props.llmModelId),
    ];
    for (const model of questionModels) {
      // Customer data goes to Claude alone: a model of another family is not deployed.
      if (!/^(?:[a-z]{2,6}\.)?anthropic\.claude-[a-z0-9.:-]+$/.test(model)) {
        throw new Error(`a question model is a Claude model, not ${model}`);
      }
    }

    // Identity: administrators create users; there is no self sign-up. Users sign in
    // with a username; email is an alias. Sign-in aliases are fixed at pool creation.
    const userPool = new UserPool(this, 'UserPool', {
      selfSignUpEnabled: false,
      signInAliases: { username: true, email: true },
      signInCaseSensitive: false,
      accountRecovery: AccountRecovery.EMAIL_ONLY,
      // Eight characters of all four kinds, checked when a password is set (one set before
      // stands until it is changed). A temporary password lapses in the 7 days the
      // invitation says (InviteMessageTemplate below).
      passwordPolicy: {
        minLength: 8,
        requireLowercase: true,
        requireUppercase: true,
        requireDigits: true,
        requireSymbols: true,
        tempPasswordValidity: Duration.days(TEMPORARY_PASSWORD_DAYS),
      },
      // Plus, for threat protection: each sign-in is given a risk level and checked for
      // leaked credentials. Audit only to begin with, as AWS advises for two weeks or more:
      // risks are logged and no sign-in is blocked, until the logs are read and full
      // function's responses chosen (its default blocks a sign-in with leaked credentials).
      featurePlan: FeaturePlan.PLUS,
      standardThreatProtectionMode: StandardThreatProtectionMode.AUDIT_ONLY,
      removalPolicy: RemovalPolicy.RETAIN,
      // Every sign-in lives here: a stack mistake must not take it.
      deletionProtection: true,
    });
    (userPool.node.defaultChild as CfnUserPool).addMetadata('cdk_nag', {
      rules_to_suppress: [
        {
          id: 'AwsSolutions-COG3',
          reason:
            'Threat protection runs audit-only first, as AWS advises for two weeks or more before full function (https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pool-settings-threat-protection.html): risk is logged and no sign-in blocked until its responses are chosen.',
        },
      ],
    });
    // The hosted sign-in on Managed Login (v2), so it can wear the app's look (below).
    const domain = userPool.addDomain('LoginDomain', {
      cognitoDomain: { domainPrefix: `${names.cognitoDomainPrefix}-${this.account}` },
      managedLoginVersion: ManagedLoginVersion.NEWER_MANAGED_LOGIN,
    });

    // A run's failures, kept a month (execution data left out: it names customer tables).
    const machineLogs = (name: string) =>
      new LogGroup(this, `${name}RunLogs`, {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      });

    // Web: a private bucket served only through CloudFront.
    const logsTo = logTarget(this, props.accessLogs);
    const site = new Bucket(this, 'Site', {
      serverAccessLogsBucket: logsTo,
      serverAccessLogsPrefix: 'site/',
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });
    const spaRewrite = new CloudFrontFunction(this, 'SpaRewrite', {
      code: FunctionCode.fromInline(SPA_REWRITE),
    });
    const stewardRewrite = new CloudFrontFunction(this, 'StewardRewrite', {
      code: FunctionCode.fromInline(runtimeRewrite('steward')),
    });
    const answererRewrite = new CloudFrontFunction(this, 'AnswererRewrite', {
      code: FunctionCode.fromInline(runtimeRewrite('answerer')),
    });
    const evaluatorRewrite = new CloudFrontFunction(this, 'EvaluatorRewrite', {
      code: FunctionCode.fromInline(runtimeRewrite('evaluator')),
    });

    // Customer accounts trust this role by name. Worker entrypoints share its data
    // permissions; their invocation permissions are granted separately below.
    const workerRole = Role.fromRoleName(this, 'DbAccessRole', names.workerRole, {
      mutable: true,
    });

    // API: FastAPI on Lambda behind an HTTP API, reached through CloudFront at /api/*.
    // It runs as a role of its own, without access to customer accounts or the graph.
    const apiLogs = new LogGroup(this, 'ApiLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const apiFunction = new PythonFunction(this, 'ApiFunction', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-api',
      // The first-party chatbot's routes (/chat) are an MCP client of the shared contract.
      workspacePackages: ['knoria-mcp-contract'],
      handler: 'knoria_api.lambda_handler.handler',
      logGroup: apiLogs,
      // Its own share of the account's concurrency: a flood of API calls neither starves
      // the worker's analyses and questions nor grows past it. Measured over 14 days:
      // at most 14 at once, p99 0.54 s; the stage below admits no more than this.
      reservedConcurrentExecutions: 50,
    });
    const apiRole = apiFunction.role!;
    const realtime = new Realtime(this, 'Realtime', {
      repoRoot: props.repoRoot,
      table: props.table,
      enabled: props.realtime ?? false,
    });
    realtime.grantTickets(apiRole);
    apiFunction.addEnvironment('KNORIA_REALTIME', props.realtime ? '1' : '0');
    apiFunction.addEnvironment('KNORIA_REALTIME_TABLE_NAME', realtime.table.tableName);
    apiFunction.addEnvironment('KNORIA_REALTIME_URL', realtime.url);
    // What their calls need (docs/operations/iam/aws-calls.txt), no more: CDK's grantReadWriteData and
    // grantReadWrite add streams, table descriptions and object locks and tags.
    grantItems(props.table, apiRole);
    grantItems(props.table, workerRole, [...ITEMS, 'dynamodb:Scan']);
    grantObjects(props.artifacts, apiRole);
    grantObjects(props.artifacts, workerRole);
    workerRole.addToPrincipalPolicy(
      new PolicyStatement({
        effect: Effect.ALLOW,
        actions: ['sts:AssumeRole'],
        resources: ['*'],
        // Customer roles admit only sessions named text2sql-*.
        conditions: { StringLike: { 'sts:RoleSessionName': 'text2sql-*' } },
      }),
    );
    explainWildcard(workerRole, {
      actions: ['sts:AssumeRole'],
      condition: 'sts:RoleSessionName',
      why: "reading customer accounts: a customer's role ARN is a person's input when connecting, not known when this stack is deployed; sessions are held to text2sql-* names, and Knoria refuses a customer role whose trust policy does not check the project's External ID (adapters/warehouse/athena_glue.require_bound; a role connected before that check stays admitted for its one project)",
      doc: 'https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_create_for-user_externalid.html',
    });

    // Analysis: Step Functions drives the worker Lambda through the pipeline stages.
    const workerLogs = new LogGroup(this, 'AnalysisWorkerLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    // An imported role cannot take AWS managed policies, so grant logging directly.
    workerLogs.grantWrite(workerRole);
    const worker = new PythonFunction(this, 'AnalysisWorker', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.analysis_worker.handler',
      role: workerRole,
      logGroup: workerLogs,
      timeout: Duration.minutes(15),
      // Room to convert a large CSV to UTF-8 before uploading it again.
      ephemeralStorageSize: Size.gibibytes(4),
      // A 233-table publish holds about 1.6 GB of what it read before it writes the
      // version, whose graphs take a few hundred MB more: at 2048 MB its last round
      // thrashed past 15 minutes. The final work starts
      // only under analysis.FINAL_MEMORY_SHARE of this.
      memorySize: 4096,
      // Questions arrive as async invocations; the worker records its own failures, and a
      // retry would run the question's query again.
      retryAttempts: 0,
    });
    // Only deployment/operator credentials and the erasure schedule invoke this entry.
    // No application role gets InvokeFunction for it. Its shared data role remains a
    // separate limitation: this is an invocation boundary, not parser isolation.
    const operatorLogs = new LogGroup(this, 'OperatorWorkerLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    operatorLogs.grantWrite(workerRole);
    const operatorWorker = new PythonFunction(this, 'OperatorWorker', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.operator_worker.handler',
      role: workerRole,
      logGroup: operatorLogs,
      timeout: Duration.minutes(15),
      ephemeralStorageSize: Size.gibibytes(4),
      memorySize: 4096,
      retryAttempts: 0,
    });
    const evaluationLogs = new LogGroup(this, 'EvaluationWorkerLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    evaluationLogs.grantWrite(workerRole);
    // Registered evaluations cannot consume the interactive worker's concurrency. Their
    // bundle alone of the workers' holds the first-screen agent and its MCP stack: a case
    // is answered as the deployment answers a person's question (knoria_api
    // evaluation_agent), privately.
    const evaluationWorker = new PythonFunction(this, 'EvaluationWorker', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-evaluation-worker',
      workspacePackages: ['knoria-worker', 'knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_evaluation_worker.handler.handler',
      role: workerRole,
      logGroup: evaluationLogs,
      timeout: Duration.minutes(15),
      // The agent path holds a run's shared knowledge, graph and four lanes of answers: a
      // fresh wave peaked at 1.5 GB on a 233-table project, and its wave guard hands on at
      // 85% (evaluation_runner.MEMORY_SHARE). Lambda bills by memory, but these lanes
      // mostly wait on models, so headroom costs little beside the models.
      memorySize: 8192,
      // A timed-out invocation is not run again: the run's own continuation chains its
      // waves, and its lease expiry records the stop.
      retryAttempts: 0,
      reservedConcurrentExecutions: 2,
    });
    // Preparing an uploaded JSON file reads up to 1 GiB for up to 15 minutes, on a
    // concurrency of its own: a few large files cannot take the analysis worker's
    // questions and imports. Its entry admits only json_prepare with stored IDs.
    const jsonPrepareLogs = new LogGroup(this, 'JsonPrepareWorkerLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    jsonPrepareLogs.grantWrite(workerRole);
    const jsonPrepareWorker = new PythonFunction(this, 'JsonPrepareWorker', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.json_worker.handler',
      role: workerRole,
      logGroup: jsonPrepareLogs,
      timeout: Duration.minutes(15),
      // The prepared tables are staged in temporary files before their upload.
      ephemeralStorageSize: Size.gibibytes(4),
      memorySize: 2048,
      retryAttempts: 0,
      // A preparation not begun by then is past its deadline (json_import.PREPARE_DEADLINE).
      maxEventAge: Duration.minutes(20),
      reservedConcurrentExecutions: 2,
    });
    new Policy(this, 'PrepareJsonFiles', {
      roles: [apiRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [jsonPrepareWorker.functionArn],
        }),
      ],
    });
    new Policy(this, 'RunReferenceEvaluation', {
      roles: [apiRole, workerRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [evaluationWorker.functionArn],
        }),
      ],
    });
    // Projects their owner deleted whose erasure did not end (its start lost, or it
    // stopped): erased again by the worker's sweep (project_deletion.redrive), which
    // says what it would erase until KNORIA_ERASE_REDRIVE turns it on.
    new Rule(this, 'EraseRedrive', {
      schedule: Schedule.rate(Duration.minutes(30)),
      targets: [
        new LambdaFunction(operatorWorker, {
          event: RuleTargetInput.fromObject({ action: 'redrive_erasures' }),
          retryAttempts: 0,
        }),
      ],
    });
    const stage = (
      id: string,
      action: string,
      fields: Record<string, string>,
      resultPath?: string,
    ) =>
      throttledAgain(
        new LambdaInvoke(this, id, {
          lambdaFunction: worker,
          payload: TaskInput.fromObject({ action, ...fields }),
          payloadResponseOnly: true,
          retryOnServiceExceptions: true,
          resultPath,
        }),
      );
    const ids = {
      'project_id.$': '$$.Execution.Input.project_id',
      'run_id.$': '$$.Execution.Input.run_id',
    };
    // One table of a per-table stage (a Map item).
    const table = {
      'project_id.$': '$.project_id',
      'run_id.$': '$.run_id',
      'database.$': '$.database',
      'table.$': '$.table',
    };
    // Profiling runs Athena in the customer's account, whose concurrent-query limit (about
    // 20 per account) their own work shares: eight at a time leaves them room.
    const profileTables = new MapState(this, 'ProfileTables', {
      itemsPath: JsonPath.stringAt('$.tables'),
      maxConcurrency: 8,
      resultPath: '$.results',
    }).itemProcessor(
      // A table whose stage crashed (the worker timed out, ran out of memory, or kept
      // failing) is failed alone, with what was caught: the other tables go on.
      stage('Profile', 'profile', table).addCatch(
        stage('ProfileFailed', 'profile_failed', { ...table, 'error.$': '$.error' }),
        { resultPath: '$.error' },
      ),
    );
    // One model call per table, nearly all at once: the calls wait on the model, and a
    // throttled one retries with backoff (see analysis.py).
    const interpretTables = new MapState(this, 'InterpretTables', {
      itemsPath: JsonPath.stringAt('$.tables'),
      maxConcurrency: 16,
      resultPath: '$.interpretations',
    }).itemProcessor(
      stage('Interpret', 'interpret', table).addCatch(
        stage('InterpretFailed', 'interpret_failed', { ...table, 'error.$': '$.error' }),
        { resultPath: '$.error' },
      ),
    );
    // The graph is rebuilt from the published Turtle, from inside the graph VPC.
    const graphLogs = new LogGroup(this, 'GraphLoaderLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const graphLoader = new PythonFunction(this, 'GraphLoader', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.graph_loader.handler',
      logGroup: graphLogs,
      timeout: Duration.minutes(10),
      memorySize: 2048,
      vpc: props.graph.vpc,
      vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
      securityGroups: [props.graph.clientSecurityGroup],
    });
    // Its own role: the graph's only writer. It reads the published Turtle and records
    // whether the version loaded.
    const graphLoaderRole = graphLoader.role!;
    // Exactly what it does (docs/operations/iam/narrow-roles.json): reads a version's record and its
    // Turtle, says whether it loaded; no more of the table or the buckets.
    grantItems(props.table, graphLoaderRole, [
      'dynamodb:GetItem',
      'dynamodb:Query',
      'dynamodb:PutItem',
    ]);
    grantReads([props.artifacts, props.documents], graphLoaderRole);
    graphLoaderRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: [
          'neptune-db:connect',
          'neptune-db:ReadDataViaQuery',
          'neptune-db:WriteDataViaQuery',
          'neptune-db:DeleteDataViaQuery',
        ],
        resources: [
          `arn:aws:neptune-db:${this.region}:${this.account}:${props.graph.clusterResourceId}/*`,
        ],
      }),
    );
    // The graph read at answer time: what the documents say about an answer. Its own
    // role reads the graph and nothing else.
    const graphReader = new PythonFunction(this, 'GraphReader', {
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.graph_reader.handler',
      logGroup: new LogGroup(this, 'GraphReaderLogs', {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
      timeout: Duration.seconds(30),
      memorySize: 512,
      vpc: props.graph.vpc,
      vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
      securityGroups: [props.graph.clientSecurityGroup],
      environment: { KNORIA_GRAPH_ENDPOINT: props.graph.endpoint },
    });
    graphReader.role!.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['neptune-db:connect', 'neptune-db:ReadDataViaQuery'],
        resources: [
          `arn:aws:neptune-db:${this.region}:${this.account}:${props.graph.clusterResourceId}/*`,
        ],
      }),
    );

    const loadGraph = throttledAgain(
      new LambdaInvoke(this, 'LoadGraph', {
        lambdaFunction: graphLoader,
        payload: TaskInput.fromObject({
          'project_id.$': '$$.Execution.Input.project_id',
          'version.$': '$.publish.version',
        }),
        payloadResponseOnly: true,
        retryOnServiceExceptions: true,
        resultPath: '$.graph',
      }),
    );

    // A large source's publish reads for longer than one worker invocation: a read that
    // would not end within it is not started, and the publish returns "continue" with what
    // it read kept (application/analysis/round_reads.py). It is run again, the next round, up to
    // PUBLISH_ROUNDS rounds in all (application/analysis/deadlines.py: they fit the machine's
    // timeout), then the run fails, said why.
    const publish = stage(
      'Publish',
      'publish',
      { ...ids, 'round.$': '$.publish.round' },
      '$.publish',
    );
    const published = new Choice(this, 'Published')
      .when(
        Condition.and(
          Condition.booleanEquals('$.publish.continue', true),
          Condition.numberLessThan('$.publish.round', PUBLISH_ROUNDS),
        ),
        publish,
      )
      .when(
        Condition.booleanEquals('$.publish.continue', true),
        new Fail(this, 'PublishUnfinished', {
          error: 'PublishUnfinished',
          cause:
            `[analysis.publish_unfinished] 게시가 ${PUBLISH_ROUNDS}번의 실행에도 끝나지 ` +
            '않았습니다: 원본을 읽는 데 걸리는 시간이 분석에 주어진 시간보다 깁니다.',
        }),
      )
      .otherwise(
        loadGraph.next(
          stage('Finalize', 'finalize', {
            ...ids,
            'results.$': '$.results',
            'link.$': '$.link',
            'interpretations.$': '$.interpretations',
            'publish.$': '$.publish',
          }),
        ),
      );
    // A link over many tables reads as long (sketches, lookups, a dictionary's rows one
    // after another, every relationship measured): run in rounds the same way, up to
    // LINK_ROUNDS (127 tables of a JSON source were cut off at 15 minutes). A
    // result without "continue" (a worker from before link rounds, which linked whole) is
    // done.
    const link = stage('Link', 'link', { ...ids, 'round.$': '$.link.round' }, '$.link');
    const going = Condition.and(
      Condition.isPresent('$.link.continue'),
      Condition.booleanEquals('$.link.continue', true),
    );
    const linked = new Choice(this, 'Linked')
      .when(Condition.and(going, Condition.numberLessThan('$.link.round', LINK_ROUNDS)), link)
      .when(
        going,
        new Fail(this, 'LinkUnfinished', {
          error: 'LinkUnfinished',
          cause:
            `[analysis.link_unfinished] 관계 찾기가 ${LINK_ROUNDS}번의 실행에도 끝나지 ` +
            '않았습니다: 원본을 읽는 데 걸리는 시간이 분석에 주어진 시간보다 깁니다.',
        }),
      )
      .otherwise(
        interpretTables
          .next(
            new Pass(this, 'PublishFirst', {
              result: Result.fromObject({ round: 0 }),
              resultPath: '$.publish',
            }),
          )
          .next(publish)
          .next(published),
      );
    const pipeline = new Parallel(this, 'Pipeline', { outputPath: '$[0]' })
      .branch(
        stage('Prepare', 'prepare', ids)
          .next(profileTables)
          .next(
            new Pass(this, 'LinkFirst', {
              result: Result.fromObject({ round: 0 }),
              resultPath: '$.link',
            }),
          )
          .next(link)
          .next(linked),
      )
      .addCatch(
        runReadAgain(stage('RecordFailure', 'fail', { ...ids, 'error.$': '$' })).next(
          new Fail(this, 'AnalysisFailed'),
        ),
      );
    const publicationIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'job_id.$': '$$.Execution.Input.job_id',
    };
    const rebuild = stage(
      'RepublishSaved',
      'republish_publish',
      { ...publicationIds, 'round.$': '$.publish.round' },
      '$.publish',
    );
    const rebuilt = new Choice(this, 'Republished')
      .when(
        Condition.and(
          Condition.booleanEquals('$.publish.continue', true),
          Condition.numberLessThan('$.publish.round', PUBLISH_ROUNDS),
        ),
        rebuild,
      )
      .when(
        Condition.booleanEquals('$.publish.continue', true),
        new Fail(this, 'RepublishUnfinished'),
      )
      .otherwise(
        throttledAgain(
          new LambdaInvoke(this, 'LoadRepublishedGraph', {
            lambdaFunction: graphLoader,
            payload: TaskInput.fromObject({
              'project_id.$': '$$.Execution.Input.project_id',
              'version.$': '$.publish.version',
            }),
            payloadResponseOnly: true,
            retryOnServiceExceptions: true,
            resultPath: '$.graph',
          }),
        ).next(stage('FinishRepublication', 'republish_finish', publicationIds)),
      );
    const republication = new Parallel(this, 'Republication', { outputPath: '$[0]' })
      .branch(
        new Pass(this, 'RepublishFirst', {
          result: Result.fromObject({ round: 0 }),
          resultPath: '$.publish',
        })
          .next(rebuild)
          .next(rebuilt),
      )
      .addCatch(
        runReadAgain(stage('RecordRepublicationFailure', 'republish_fail', publicationIds)).next(
          new Fail(this, 'RepublicationFailed'),
        ),
      );
    const operation = new Choice(this, 'AnalysisOperation')
      .when(
        Condition.and(
          Condition.isPresent('$.republish'),
          Condition.booleanEquals('$.republish', true),
        ),
        republication,
      )
      .otherwise(pipeline);
    const analysis = new StateMachine(this, 'Analysis', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('Analysis'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(operation),
      timeout: Duration.hours(2),
    });
    // A policy of its own: in the role's shared policy it would make the worker (which
    // needs that policy) and the state machine (which needs the worker) a cycle.
    new Policy(this, 'InvokeModel', {
      roles: [apiRole, workerRole],
      statements: [
        new PolicyStatement({
          // Converse alone: only the steward streams (its own statement).
          actions: ['bedrock:InvokeModel'],
          resources: this.modelArns([props.llmModelId]),
        }),
      ],
    });
    // The models a person may pick for a question beside the default, to the worker alone
    // of the two: it answers the questions asked of the API (the API answers none itself).
    const picked = questionModels.filter((m) => m !== props.llmModelId);
    if (picked.length) {
      new Policy(this, 'InvokeQuestionModels', {
        roles: [workerRole],
        statements: [
          new PolicyStatement({
            actions: ['bedrock:InvokeModel'],
            resources: this.modelArns(picked),
          }),
        ],
      });
    }
    new Policy(this, 'StartAnalysis', {
      roles: [apiRole],
      statements: [
        new PolicyStatement({
          actions: ['states:StartExecution'],
          resources: [analysis.stateMachineArn],
        }),
      ],
    });

    // Questions: the API records a question and invokes the worker without waiting.
    new Policy(this, 'AskQuestion', {
      roles: [apiRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [worker.functionArn],
        }),
      ],
    });

    // CSV sources: our own Glue databases and Athena workgroup over the data lake.
    const csvWorkgroupName = names.csvWorkgroup;
    const csvQueryOutput = `s3://${props.datalake.bucketName}/athena-results/`;
    const csvWorkgroup = new CfnWorkGroup(this, 'CsvWorkgroup', {
      name: csvWorkgroupName,
      recursiveDeleteOption: true,
      workGroupConfiguration: {
        // Not enforced: a CSV import is a CTAS that writes its table where the table
        // lives (external_location), which a workgroup enforcing its settings refuses.
        // Every query of ours names this output location itself; the per-query scan
        // limit and the engine hold either way.
        enforceWorkGroupConfiguration: false,
        resultConfiguration: { outputLocation: csvQueryOutput },
        bytesScannedCutoffPerQuery: 10 * 1024 ** 3,
        engineVersion: { selectedEngineVersion: 'Athena engine version 3' },
      },
    });
    grantObjects(props.datalake, apiRole);
    grantObjects(props.datalake, workerRole);
    new Policy(this, 'CsvCatalog', {
      roles: [apiRole, workerRole],
      statements: [
        new PolicyStatement({
          actions: [
            'athena:StartQueryExecution',
            'athena:GetQueryExecution',
            'athena:GetQueryResults',
            'athena:StopQueryExecution',
            'athena:GetWorkGroup',
          ],
          resources: [
            `arn:aws:athena:${this.region}:${this.account}:workgroup/${csvWorkgroupName}`,
          ],
        }),
        new PolicyStatement({
          actions: [
            'glue:CreateDatabase',
            'glue:GetDatabase',
            'glue:CreateTable',
            'glue:DeleteTable',
            'glue:GetTable',
            'glue:GetTables',
            // A CSV table imported again takes its new files and types in one catalog
            // change (csv_warehouse.replace_table): the old one is read until then.
            'glue:UpdateTable',
            // A query naming a partition's values reads it by GetPartition, not
            // GetPartitions (a copy's first analysis was refused without it).
            'glue:GetPartition',
            'glue:GetPartitions',
            'glue:BatchCreatePartition',
          ],
          resources: [
            `arn:aws:glue:${this.region}:${this.account}:catalog`,
            `arn:aws:glue:${this.region}:${this.account}:database/${names.csvDatabasePrefix}*`,
            `arn:aws:glue:${this.region}:${this.account}:table/${names.csvDatabasePrefix}*/*`,
          ],
        }),
      ],
    });

    // A scoped member's CSV questions are read as this role, the worker assuming it with a
    // session policy naming their tables alone (core.sources.scope_policy): the
    // engine holds their scope beside our firewall. It reads CSV data and writes query
    // results, nothing else; only the worker may assume it.
    const csvScopedReader = new Role(this, 'CsvScopedReader', {
      assumedBy: new ArnPrincipal(workerRole.roleArn),
      maxSessionDuration: Duration.hours(1),
    });
    csvScopedReader.addToPolicy(
      new PolicyStatement({
        actions: [
          'athena:StartQueryExecution',
          'athena:GetQueryExecution',
          'athena:GetQueryResults',
          'athena:StopQueryExecution',
          'athena:GetWorkGroup',
        ],
        resources: [`arn:aws:athena:${this.region}:${this.account}:workgroup/${csvWorkgroupName}`],
      }),
    );
    csvScopedReader.addToPolicy(
      new PolicyStatement({
        actions: [
          'glue:GetDatabase',
          'glue:GetTable',
          'glue:GetTables',
          'glue:GetPartition',
          'glue:GetPartitions',
        ],
        resources: [
          `arn:aws:glue:${this.region}:${this.account}:catalog`,
          `arn:aws:glue:${this.region}:${this.account}:database/${names.csvDatabasePrefix}*`,
          `arn:aws:glue:${this.region}:${this.account}:table/${names.csvDatabasePrefix}*/*`,
        ],
      }),
    );
    props.datalake.grantRead(csvScopedReader);
    props.datalake.grantPut(csvScopedReader, 'athena-results/*');
    workerRole.addToPrincipalPolicy(
      new PolicyStatement({ actions: ['sts:AssumeRole'], resources: [csvScopedReader.roleArn] }),
    );

    // Copied warehouses (a warehouse_copy source): their own Glue databases (kcopy_*, apart
    // from the CSV ones' knoria_*), workgroup and bucket, read with the worker's own role,
    // no customer role. The worker writes the copy (reading the customer's objects with
    // its session) and erases it; a scoped member reads as the copy reader, held to their
    // session policy, as the CSV reader is, but reaching the copies alone.
    const copyWorkgroupName = names.copyWorkgroup;
    const copyGlue = [
      `arn:aws:glue:${this.region}:${this.account}:catalog`,
      `arn:aws:glue:${this.region}:${this.account}:database/${names.copyDatabasePrefix}*`,
      `arn:aws:glue:${this.region}:${this.account}:table/${names.copyDatabasePrefix}*/*`,
    ];
    const copyAthena = [
      `arn:aws:athena:${this.region}:${this.account}:workgroup/${copyWorkgroupName}`,
    ];
    const currentConnections = JSON.parse(props.currentAccountConnections ?? '{}') as Record<
      string,
      { catalog?: string; region: string }[]
    >;
    const currentCatalogs = [
      `arn:aws:athena:${this.region}:${this.account}:datacatalog/AwsDataCatalog`,
      ...Object.values(currentConnections)
        .flat()
        .filter((c) => c.catalog)
        .map((c) => {
          if (
            !/^[A-Za-z0-9_@/-]{1,256}$/.test(c.catalog!) ||
            !/^[a-z]{2}(-[a-z]+)+-\d$/.test(c.region)
          ) {
            throw new Error('Invalid current-account catalog or region');
          }
          return `arn:aws:athena:${c.region}:${this.account}:datacatalog/${c.catalog}`;
        }),
    ];
    workerRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['athena:ListTableMetadata'],
        resources: [...new Set(currentCatalogs)],
      }),
    );
    const athenaReads = [
      'athena:StartQueryExecution',
      'athena:GetQueryExecution',
      'athena:GetQueryResults',
      'athena:StopQueryExecution',
      'athena:GetWorkGroup',
    ];
    new CfnWorkGroup(this, 'CopyWorkgroup', {
      name: copyWorkgroupName,
      recursiveDeleteOption: true,
      workGroupConfiguration: {
        // Not enforced: every query of ours names its project's folder under this output
        // (project_output), and a scoped member's session may write there alone. Enforced,
        // Athena wrote every result to the root instead, which that session is refused,
        // and a project's results outlived it. The bucket encrypts
        // by default; the per-query scan limit and the engine hold either way.
        enforceWorkGroupConfiguration: false,
        resultConfiguration: {
          outputLocation: `s3://${props.copies.bucketName}/athena-results/`,
          encryptionConfiguration: { encryptionOption: 'SSE_S3' },
        },
        bytesScannedCutoffPerQuery: 100 * 1024 ** 3,
        engineVersion: { selectedEngineVersion: 'Athena engine version 3' },
      },
    });
    grantObjects(props.copies, workerRole);
    new Policy(this, 'CopyCatalog', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({ actions: athenaReads, resources: copyAthena }),
        new PolicyStatement({
          actions: [
            'glue:CreateDatabase',
            'glue:GetDatabase',
            'glue:DeleteDatabase',
            'glue:CreateTable',
            'glue:DeleteTable',
            'glue:GetTable',
            'glue:GetTables',
            // A query naming a partition's values reads it by GetPartition, not
            // GetPartitions (a copy's first analysis was refused without it).
            'glue:GetPartition',
            'glue:GetPartitions',
            'glue:BatchCreatePartition',
          ],
          resources: [
            ...copyGlue,
            `arn:aws:glue:${this.region}:${this.account}:userDefinedFunction/${names.copyDatabasePrefix}*/*`,
          ],
        }),
      ],
    });
    const copyScopedReader = new Role(this, 'CopyScopedReader', {
      assumedBy: new ArnPrincipal(workerRole.roleArn),
      maxSessionDuration: Duration.hours(1),
    });
    copyScopedReader.addToPolicy(
      new PolicyStatement({ actions: athenaReads, resources: copyAthena }),
    );
    copyScopedReader.addToPolicy(
      new PolicyStatement({
        actions: [
          'glue:GetDatabase',
          'glue:GetTable',
          'glue:GetTables',
          'glue:GetPartition',
          'glue:GetPartitions',
        ],
        resources: copyGlue,
      }),
    );
    props.copies.grantRead(copyScopedReader);
    props.copies.grantPut(copyScopedReader, 'athena-results/*');
    workerRole.addToPrincipalPolicy(
      new PolicyStatement({ actions: ['sts:AssumeRole'], resources: [copyScopedReader.roleArn] }),
    );
    if (props.currentAccountScopedReaderRoleArn) {
      workerRole.addToPrincipalPolicy(
        new PolicyStatement({
          actions: ['sts:AssumeRole'],
          resources: [props.currentAccountScopedReaderRoleArn],
        }),
      );
    }

    // A deleted project's CSV databases go with it; projects are erased in the worker.
    // DeleteDatabase is also authorized on the database's functions (none are made): without
    // them it is refused, and the project stays deleting.
    new Policy(this, 'EraseCsvDatabases', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({
          actions: ['glue:DeleteDatabase', 'glue:DeleteTable', 'glue:GetTables'],
          resources: [
            `arn:aws:glue:${this.region}:${this.account}:catalog`,
            `arn:aws:glue:${this.region}:${this.account}:database/${names.csvDatabasePrefix}*`,
            `arn:aws:glue:${this.region}:${this.account}:table/${names.csvDatabasePrefix}*/*`,
            `arn:aws:glue:${this.region}:${this.account}:userDefinedFunction/${names.csvDatabasePrefix}*/*`,
          ],
        }),
        // Results written before each project had a folder of its own are found by the
        // queries Athena still remembers of the workgroup.
        new PolicyStatement({
          actions: ['athena:ListQueryExecutions', 'athena:BatchGetQueryExecution'],
          resources: [
            `arn:aws:athena:${this.region}:${this.account}:workgroup/${csvWorkgroupName}`,
          ],
        }),
      ],
    });

    const csvIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'source_id.$': '$$.Execution.Input.source_id',
    };
    const importTables = new MapState(this, 'ImportTables', {
      itemsPath: JsonPath.stringAt('$.tables'),
      maxConcurrency: 4,
    }).itemProcessor(
      stage('ImportTable', 'csv_import_table', {
        'project_id.$': '$.project_id',
        'source_id.$': '$.source_id',
        'table_name.$': '$.table_name',
      }),
    );
    // The state machine, not the worker, starts the analysis: the worker naming a state
    // machine that invokes it would be a dependency cycle.
    const startAnalysis = new StepFunctionsStartExecution(this, 'StartAnalysisRun', {
      stateMachine: analysis,
      input: TaskInput.fromObject({
        'project_id.$': '$.analysis.project_id',
        'run_id.$': '$.analysis.run_id',
      }),
      name: JsonPath.stringAt('$.analysis.run_id'),
    });
    const csvPipeline = new Parallel(this, 'CsvPipeline', { outputPath: '$[0]' })
      .branch(
        stage('CsvPrepare', 'csv_prepare', csvIds)
          .next(importTables)
          .next(stage('CsvFinalize', 'csv_finalize', { ...csvIds, 'results.$': '$' }))
          .next(
            new Choice(this, 'AnyTableImported')
              .when(Condition.isNotNull('$.analysis'), startAnalysis)
              .otherwise(new Succeed(this, 'NothingToAnalyze')),
          ),
      )
      .addCatch(
        stage('CsvRecordFailure', 'csv_fail', { ...csvIds, 'error.$': '$' }).next(
          new Fail(this, 'CsvImportFailed'),
        ),
      );
    const csvImport = new StateMachine(this, 'CsvImport', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('CsvImport'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(csvPipeline),
      timeout: Duration.hours(2),
    });
    new Policy(this, 'StartCsvImport', {
      roles: [apiRole],
      statements: [
        new PolicyStatement({
          actions: ['states:StartExecution'],
          resources: [csvImport.stateMachineArn],
        }),
      ],
    });

    // A separate workflow keeps already queued legacy CSV executions compatible.
    // File attempts carry their immutable import id through every stage.
    const fileIds = {
      ...csvIds,
      'import_id.$': '$$.Execution.Input.import_id',
    };
    const fileTables = new MapState(this, 'FileImportTables', {
      itemsPath: JsonPath.stringAt('$.tables'),
      maxConcurrency: 4,
    }).itemProcessor(
      stage('FileImportTable', 'csv_import_table', {
        'project_id.$': '$.project_id',
        'source_id.$': '$.source_id',
        'table_name.$': '$.table_name',
        'import_id.$': '$.import_id',
      }),
    );
    const filePipeline = new Parallel(this, 'FilePipeline', { outputPath: '$[0]' })
      .branch(
        stage('FilePrepare', 'csv_prepare', fileIds)
          .next(fileTables)
          .next(stage('FileFinalize', 'csv_finalize', { ...fileIds, 'results.$': '$' }))
          .next(
            new Choice(this, 'AnyFileTableImported')
              .when(
                Condition.isNotNull('$.analysis'),
                new StepFunctionsStartExecution(this, 'StartFileAnalysis', {
                  stateMachine: analysis,
                  input: TaskInput.fromObject({
                    'project_id.$': '$.analysis.project_id',
                    'run_id.$': '$.analysis.run_id',
                  }),
                  name: JsonPath.stringAt('$.analysis.run_id'),
                }),
              )
              .otherwise(new Succeed(this, 'NoFileTablesToAnalyze')),
          ),
      )
      .addCatch(
        stage('FileRecordFailure', 'csv_fail', { ...fileIds, 'error.$': '$' }).next(
          new Fail(this, 'FileImportFailed'),
        ),
      );
    const fileImport = new StateMachine(this, 'FileImport', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('FileImport'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(filePipeline),
      timeout: Duration.hours(2),
    });
    fileImport.grantStartExecution(apiRole);

    const contextIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'draft_id.$': '$$.Execution.Input.draft_id',
      'attempt.$': '$$.Execution.Input.attempt',
      'revision.$': '$$.Execution.Input.revision',
    };
    const contextReady = new Succeed(this, 'ContextReady');
    const prepareContext = stage('PrepareSourceContext', 'context_prepare', contextIds);
    const waitDocuments = new Wait(this, 'WaitForContextDocuments', {
      time: WaitTime.duration(Duration.seconds(10)),
    });
    prepareContext.next(
      new Choice(this, 'ContextPrepared')
        .when(Condition.booleanEquals('$.done', true), contextReady)
        .otherwise(waitDocuments.next(prepareContext)),
    );
    const contextSubmitted = new Succeed(this, 'ContextAnalysisSubmitted');
    const startContextAnalysis = new StepFunctionsStartExecution(this, 'StartContextAnalysis', {
      stateMachine: analysis,
      input: TaskInput.fromObject({
        'project_id.$': '$.analysis.project_id',
        'run_id.$': '$.analysis.run_id',
      }),
      name: JsonPath.stringAt('$.analysis.run_id'),
    });
    startContextAnalysis.addCatch(contextSubmitted, {
      errors: ['StepFunctions.ExecutionAlreadyExists'],
    });
    const planContextAnalysis = stage('PlanContextAnalysis', 'context_apply', contextIds);
    const waitSource = new Wait(this, 'WaitForContextSource', {
      time: WaitTime.duration(Duration.seconds(15)),
    });
    planContextAnalysis.next(
      new Choice(this, 'ContextAnalysisPlanned')
        .when(Condition.booleanEquals('$.done', false), waitSource.next(planContextAnalysis))
        .when(Condition.isNull('$.analysis'), contextSubmitted)
        .otherwise(startContextAnalysis.next(contextSubmitted)),
    );
    const contextPipeline = new Parallel(this, 'SourceContextPipeline', { outputPath: '$[0]' })
      .branch(
        new Choice(this, 'SourceContextAction')
          .when(Condition.stringEquals('$.mode', 'prepare'), prepareContext)
          .when(Condition.stringEquals('$.mode', 'apply'), planContextAnalysis)
          .otherwise(new Fail(this, 'InvalidContextAction')),
      )
      .addCatch(
        stage('RecordContextFailure', 'context_fail', contextIds).next(
          new Fail(this, 'SourceContextFailed'),
        ),
      );
    const sourceContext = new StateMachine(this, 'SourceContext', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('SourceContext'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(contextPipeline),
      timeout: Duration.hours(2),
    });
    sourceContext.grantStartExecution(apiRole);

    // OCR finds the lines on scanned pages (PP-OCRv5 on ONNX Runtime): too large for a
    // zip bundle, so a container image with its models built in.
    const ocrLogs = new LogGroup(this, 'DocumentOcrLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const ocr = new DockerImageFunction(this, 'DocumentOcr', {
      tracing: Tracing.ACTIVE,
      code: DockerImageCode.fromImageAsset(path.join(props.repoRoot, 'packages/apps/ocr'), {
        platform: Platform.LINUX_ARM64,
      }),
      architecture: Architecture.ARM_64,
      logGroup: ocrLogs,
      memorySize: 3008,
      timeout: Duration.minutes(2),
      environment: { KNORIA_DOCUMENT_BUCKET: props.documents.bucketName },
    });
    // Its own role: it reads page images and nothing else.
    props.documents.grantRead(ocr);
    new Policy(this, 'ReadPageLines', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({ actions: ['lambda:InvokeFunction'], resources: [ocr.functionArn] }),
      ],
    });
    worker.addEnvironment('KNORIA_OCR_FUNCTION_NAME', ocr.functionName);
    // What the OCR image is (its sources' digest): a page read by another is read again.
    worker.addEnvironment('KNORIA_OCR_READER', ocrReader(props.repoRoot));

    const renderer = new DockerImageFunction(this, 'DocumentRenderer', {
      tracing: Tracing.ACTIVE,
      code: DockerImageCode.fromImageAsset(
        path.join(props.repoRoot, 'packages/apps/document-renderer'),
        {
          platform: Platform.LINUX_ARM64,
        },
      ),
      architecture: Architecture.ARM_64,
      logGroup: new LogGroup(this, 'DocumentRendererLogs', {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
      memorySize: 4096,
      ephemeralStorageSize: Size.gibibytes(1),
      timeout: Duration.minutes(5),
      reservedConcurrentExecutions: 4,
      environment: {
        KNORIA_RENDERER_VERSION: rendererReader(props.repoRoot),
      },
      // The converter parses untrusted files, and Lambda refuses the filter that would
      // keep it from opening sockets: its subnet has no path out but the S3 gateway
      // (its signed links), so a document cannot reach the Internet.
      vpc: props.graph.vpc,
      vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
      securityGroups: [
        new SecurityGroup(this, 'DocumentRendererGroup', {
          vpc: props.graph.vpc,
          description: 'Office renderer: out to the S3 gateway alone (isolated subnets)',
        }),
      ],
    });
    // Its role reads no documents: the worker gives it signed links for the one it renders
    // (packages/adapters/execution/office_renderer.py). The converter it runs parses
    // untrusted files and, Lambda refusing prctl(PR_SET_DUMPABLE), could read its keys.
    new Policy(this, 'RenderOfficeDocuments', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [renderer.functionArn],
        }),
      ],
    });
    worker.addEnvironment('KNORIA_DOCUMENT_RENDERER_FUNCTION_NAME', renderer.functionName);
    // What a document's analysis reads past its statements, and a source's past its tables,
    // each a model call of its own.
    for (const name of [
      'KNORIA_DOCUMENT_CALCULATIONS',
      'KNORIA_DOCUMENT_BEARINGS',
      'KNORIA_READ_REFERENCES',
    ]) {
      worker.addEnvironment(name, process.env[name] ?? '1');
    }

    // Documents: prepare, extract batches in parallel, publish. Extraction waits on the
    // model; a throttled call retries with backoff (document_pipeline.py).
    grantObjects(props.documents, apiRole);
    grantObjects(props.documents, workerRole);
    // A recording's speech to text (application/documents/transcription.py): its own jobs
    // (knoria-*) alone. The service reads the copy and writes the transcript in the
    // documents bucket with the worker's access (grantObjects: the copy is made from the
    // version analyzed, s3:GetObject* covering its version).
    workerRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: [
          'transcribe:StartTranscriptionJob',
          'transcribe:GetTranscriptionJob',
          'transcribe:DeleteTranscriptionJob',
        ],
        resources: [
          `arn:${this.partition}:transcribe:${this.region}:${this.account}:transcription-job/knoria-*`,
        ],
      }),
    );
    const documentIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'document_id.$': '$$.Execution.Input.document_id',
      'request.$': '$$.Execution.Input',
    };
    // One batch of a document's segments (a Map item).
    const batch = {
      'project_id.$': '$.project_id',
      'document_id.$': '$.document_id',
      'version.$': '$.version',
      'number.$': '$.number',
      'segments.$': '$.segments',
      'request.$': '$$.Execution.Input',
    };
    // A document's pages, and its text segments (each read and extracted in one call),
    // are read many at once, each its own model call, in waves: each wave asks the stage's
    // shared model calls for its width (document_wave: the 30 the running documents
    // share, at least its turn's floor of 30 // lanes) and reads twice that many, so a
    // long document widens as the other lanes finish and narrows as they fill. Each call
    // reserves its input and its maxTokens from Sonnet's tokens-a-minute quota as it
    // starts: 30 at once are well inside it (docs/engineering/sources-and-documents.md).
    const inWaves = (name: string, items: string, map: MapState, then: IChainable) => {
      const wave = stage(
        `${name}Wave`,
        'document_wave',
        {
          'project_id.$': '$.project_id',
          'document_id.$': '$.document_id',
          'items.$': items,
          'cursor.$': '$.cursor',
          'request.$': '$$.Execution.Input',
        },
        '$.wave',
      );
      const advance = new Pass(this, `${name}Advance`, {
        inputPath: '$.wave.cursor',
        resultPath: '$.cursor',
      });
      wave
        .next(map)
        .next(advance)
        .next(
          new Choice(this, `${name}Waves`)
            .when(Condition.booleanEquals('$.wave.done', false), wave)
            .otherwise(then),
        );
      return new Pass(this, `${name}FromStart`, {
        result: Result.fromNumber(0),
        resultPath: '$.cursor',
      }).next(wave);
    };
    // Each page without a text layer read on its own (OCR and the vision model): a run cut
    // short is asked again from the pages not yet read.
    const readPages = new MapState(this, 'ReadPages', {
      itemsPath: JsonPath.stringAt('$.wave.items'),
      itemSelector: {
        'project_id.$': '$.project_id',
        'document_id.$': '$.document_id',
        'index.$': '$$.Map.Item.Value',
        'reader.$': '$.reader',
      },
      maxConcurrencyPath: '$.wave.width',
      resultPath: JsonPath.DISCARD,
    }).itemProcessor(
      modelRetried(
        stage('DocumentReadPage', 'document_read_page', {
          'project_id.$': '$.project_id',
          'document_id.$': '$.document_id',
          'index.$': '$.index',
          'reader.$': '$.reader',
          'request.$': '$$.Execution.Input',
        }),
      ),
    );
    // Each page then read as a whole (its pictures included), on its own, before the
    // batches are extracted from them. A page this could not read is read again by its
    // batch's extraction (which keeps the pages read already), or fails that batch alone.
    const analyzePages = new MapState(this, 'AnalyzePages', {
      itemsPath: JsonPath.stringAt('$.wave.items'),
      itemSelector: {
        'project_id.$': '$.project_id',
        'document_id.$': '$.document_id',
        'version.$': '$.version',
        'index.$': '$$.Map.Item.Value',
      },
      maxConcurrencyPath: '$.wave.width',
      resultPath: JsonPath.DISCARD,
    }).itemProcessor(
      modelRetried(
        stage('DocumentAnalyzePage', 'document_analyze_page', {
          'project_id.$': '$.project_id',
          'document_id.$': '$.document_id',
          'version.$': '$.version',
          'index.$': '$.index',
          'request.$': '$$.Execution.Input',
        }),
      ).addCatch(new Pass(this, 'DocumentPageLeftToItsBatch'), {
        resultPath: JsonPath.DISCARD,
      }),
    );
    const extractBatches = new MapState(this, 'ExtractBatches', {
      itemsPath: JsonPath.stringAt('$.wave.items'),
      itemSelector: {
        'project_id.$': '$.project_id',
        'document_id.$': '$.document_id',
        'version.$': '$.version',
        'number.$': '$$.Map.Item.Value.number',
        'segments.$': '$$.Map.Item.Value.segments',
      },
      maxConcurrencyPath: '$.wave.width',
      resultPath: JsonPath.DISCARD,
    }).itemProcessor(
      // A batch whose extraction crashed (the worker timed out, after its retries) is
      // written as extracting nothing, with why: the document is analyzed from the rest.
      modelRetried(stage('DocumentExtract', 'document_extract', batch)).addCatch(
        stage('DocumentExtractFailed', 'document_extract_failed', {
          ...batch,
          'error.$': '$.error',
        }),
        { resultPath: '$.error' },
      ),
    );
    const publishDocument = modelRetried(
      stage('DocumentPublish', 'document_publish', {
        ...documentIds,
        'version.$': '$.version',
        'batches.$': '$.batches',
      }),
    );
    const cutIntoBatches = stage('DocumentBatches', 'document_batches', {
      ...documentIds,
      'version.$': '$.version',
      'segments.$': '$.segments',
    });
    cutIntoBatches.next(
      inWaves(
        'AnalyzePages',
        '$.pages',
        analyzePages,
        inWaves('ExtractBatches', '$.batches', extractBatches, publishDocument),
      ),
    );
    const prepareDocument = stage('DocumentPrepare', 'document_prepare', documentIds).next(
      inWaves('ReadPages', '$.unread', readPages, cutIntoBatches),
    );
    // A recording is transcribed first: begun, then asked after until it is in.
    const transcribe = stage(
      'DocumentTranscribe',
      'document_transcribe',
      documentIds,
      '$.transcription',
    );
    transcribe.next(
      new Choice(this, 'DocumentTranscribed')
        .when(Condition.booleanEquals('$.transcription.done', true), prepareDocument)
        .otherwise(
          new Wait(this, 'DocumentTranscribeWait', {
            time: WaitTime.duration(Duration.seconds(20)),
          }).next(transcribe),
        ),
    );
    const documentPipeline = new Parallel(this, 'DocumentPipeline', { outputPath: '$[0]' })
      .branch(
        new Choice(this, 'DocumentIsRecording')
          .when(
            Condition.and(
              Condition.isPresent('$.recording'),
              Condition.booleanEquals('$.recording', true),
            ),
            transcribe,
          )
          .otherwise(prepareDocument),
      )
      .addCatch(
        stage('DocumentRecordFailure', 'document_fail', { ...documentIds, 'error.$': '$' }).next(
          new Fail(this, 'DocumentAnalysisFailed'),
        ),
      );
    const documentAnalysis = new StateMachine(this, 'DocumentAnalysis', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('DocumentAnalysis'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(documentPipeline),
      timeout: Duration.hours(2),
    });
    // A collection import's stages, each a worker run: prepare it; queue its documents
    // (each analyzed in its turn in the DocumentQueue below, whose last ends the import);
    // finish it (publish its members, then delete the vectors of those it no longer has).
    const collectionIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'import_id.$': '$$.Execution.Input.import_id',
      'token.$': '$$.Execution.Input.token',
    };
    const collectionFinish = stage('CollectionFinish', 'collection_finish', collectionIds);
    // A web source's run (application/documents/web_sources.py), in the same machine and
    // the same worker: its preview; or its crawl, a round a run up to WEB_ROUNDS, then its
    // assembly, which, within its caps, makes the collection's new import, prepared,
    // confirmed and queued here as an uploaded folder's are.
    const webIds = {
      'project_id.$': '$$.Execution.Input.project_id',
      'web_source_id.$': '$$.Execution.Input.web_source_id',
      'token.$': '$$.Execution.Input.token',
    };
    const imported = (from: string) => ({
      'project_id.$': '$$.Execution.Input.project_id',
      'import_id.$': `${from}.import_id`,
      'token.$': `${from}.token`,
    });
    const webFinish = stage('WebFinish', 'collection_finish', imported('$.confirmed'));
    const webAssemble = stage('WebAssemble', 'web_assemble', webIds, '$.assembled').next(
      new Choice(this, 'WebImported')
        .when(
          Condition.and(
            Condition.isPresent('$.assembled.imported'),
            Condition.booleanEquals('$.assembled.imported', true),
          ),
          stage('WebPrepare', 'collection_prepare', imported('$.assembled'), '$.prepared')
            .next(
              stage(
                'WebConfirm',
                'web_confirm',
                {
                  'project_id.$': '$$.Execution.Input.project_id',
                  'import_id.$': '$.assembled.import_id',
                },
                '$.confirmed',
              ),
            )
            .next(stage('WebEnqueue', 'collection_enqueue', imported('$.confirmed'), '$.queued'))
            .next(
              new Choice(this, 'WebNothingQueued')
                .when(
                  Condition.and(
                    Condition.isPresent('$.queued.finish'),
                    Condition.booleanEquals('$.queued.finish', true),
                  ),
                  webFinish,
                )
                .otherwise(new Succeed(this, 'WebQueued')),
            ),
        )
        // Over its caps: nothing imported, the source says by how much.
        .otherwise(new Succeed(this, 'WebOverCap')),
    );
    const webCrawl = stage(
      'WebCrawl',
      'web_crawl',
      { ...webIds, 'round.$': '$.crawl.round' },
      '$.crawl',
    );
    // A round of a project deleted meanwhile is skipped, said with no "continue": done.
    const webGoing = Condition.and(
      Condition.isPresent('$.crawl.continue'),
      Condition.booleanEquals('$.crawl.continue', true),
    );
    const webCrawled = new Choice(this, 'WebCrawled')
      .when(
        Condition.and(webGoing, Condition.numberLessThan('$.crawl.round', WEB_ROUNDS)),
        webCrawl,
      )
      .when(
        webGoing,
        new Fail(this, 'WebCrawlUnfinished', {
          error: 'WebCrawlUnfinished',
          cause:
            `[web.crawl_unfinished] 사이트를 ${WEB_ROUNDS}번의 실행에 다 가져오지 못했습니다: ` +
            '페이지 상한을 낮추거나 섹션을 나눠 가져오세요.',
        }),
      )
      .otherwise(webAssemble);
    webCrawl.next(webCrawled);
    const webSummarize = stage(
      'WebSummarize',
      'web_summarize',
      { ...webIds, 'round.$': '$.summary.round' },
      '$.summary',
    );
    const webSummaryGoing = Condition.and(
      Condition.isPresent('$.summary.continue'),
      Condition.booleanEquals('$.summary.continue', true),
    );
    webSummarize.next(
      new Choice(this, 'WebSummarized')
        .when(
          Condition.and(
            webSummaryGoing,
            Condition.numberLessThan('$.summary.round', WEB_SUMMARY_ROUNDS),
          ),
          webSummarize,
        )
        .when(
          webSummaryGoing,
          new Fail(this, 'WebSummaryUnfinished', {
            error: 'WebSummaryUnfinished',
            cause: `[web.summary_unfinished] 사이트 요약이 ${WEB_SUMMARY_ROUNDS}번의 실행에도 끝나지 않았습니다.`,
          }),
        )
        .otherwise(new Succeed(this, 'WebSummaryWritten')),
    );
    const collectionWork = new Parallel(this, 'CollectionWork', { outputPath: '$[0]' })
      .branch(
        new Choice(this, 'CollectionMode')
          .when(
            Condition.stringEquals('$.mode', 'prepare'),
            stage('CollectionPrepare', 'collection_prepare', collectionIds),
          )
          .when(Condition.stringEquals('$.mode', 'finish'), collectionFinish)
          .when(
            Condition.stringEquals('$.mode', 'web_preview'),
            stage('WebPreview', 'web_preview', webIds),
          )
          .when(
            Condition.stringEquals('$.mode', 'web_crawl'),
            new Pass(this, 'WebCrawlFirst', {
              result: Result.fromObject({ round: 0 }),
              resultPath: '$.crawl',
            }).next(webCrawl),
          )
          .when(Condition.stringEquals('$.mode', 'web_assemble'), webAssemble)
          .when(
            Condition.stringEquals('$.mode', 'web_summary'),
            new Pass(this, 'WebSummaryFirst', {
              result: Result.fromObject({ round: 0 }),
              resultPath: '$.summary',
            }).next(webSummarize),
          )
          .otherwise(
            stage('CollectionEnqueue', 'collection_enqueue', collectionIds).next(
              new Choice(this, 'CollectionNothingQueued')
                .when(Condition.booleanEquals('$.finish', true), collectionFinish)
                .otherwise(new Succeed(this, 'CollectionQueued')),
            ),
          ),
      )
      .addCatch(
        new Choice(this, 'FailedRun')
          .when(
            Condition.isPresent('$.web_source_id'),
            stage('WebRecordFailure', 'web_fail', { ...webIds, 'error.$': '$.error' }).next(
              new Fail(this, 'WebFailed'),
            ),
          )
          .otherwise(
            stage('CollectionRecordFailure', 'collection_fail', {
              ...collectionIds,
              'error.$': '$.error',
            }).next(new Fail(this, 'CollectionFailed')),
          ),
        // The run's input kept beside the error: a web source's run is told by it.
        { resultPath: '$.error' },
      );
    const documentCollection = new StateMachine(this, 'DocumentCollection', {
      tracingEnabled: true,
      logs: {
        destination: machineLogs('DocumentCollection'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(collectionWork),
      // One stage of an import, each a worker run or two (deadlines.py).
      timeout: Duration.hours(1),
    });
    documentCollection.grantStartExecution(apiRole);

    // The analysis queue: every document to analyze, uploaded alone or in a collection,
    // waits its turn here, and one a lane is analyzed at a time in the order asked (its
    // pages many at once). A lane is a FIFO message group, which hands out no message of
    // the group while one is taken and not deleted: a turn ends by deleting its message,
    // and whichever execution of DocumentQueue asks next takes the lane's next.
    // Sending starts one; an execution that finds nothing to take ends, one that ends a
    // turn starts the next, and the sweep below starts one every ten minutes, so a job
    // is never left waiting with nobody to take it. A job taken five times without its
    // turn ending (an execution stopped each time) goes to the dead letters (alarmed).
    const documentDeadLetters = new Queue(this, 'DocumentQueueDeadLetters', {
      fifo: true,
      retentionPeriod: Duration.days(14),
      encryption: QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
    });
    // A turn lives at most this long (deadlines.py QUEUE_TURN_TIMEOUT_SECONDS): its
    // document's analysis (2 hours) and the turn's own begin and end. Its message stays
    // taken a little longer, so another execution never takes it while it is running.
    const turn = Duration.minutes(150);
    const documentQueue = new Queue(this, 'DocumentQueue', {
      fifo: true,
      // SQS's most: a document may wait behind a large collection (deadlines.py QUEUE_*).
      retentionPeriod: Duration.days(14),
      visibilityTimeout: turn.plus(Duration.minutes(10)),
      deadLetterQueue: { queue: documentDeadLetters, maxReceiveCount: 5 },
      encryption: QueueEncryption.SQS_MANAGED,
      enforceSSL: true,
    });
    // Named, so the API and the worker that start it, and it its next turn, refer to it
    // by name: a reference would be a cycle (it invokes the worker).
    const documentQueueName = `${this.stackName}-DocumentQueue`;
    const documentQueueArn = Stack.of(this).formatArn({
      service: 'states',
      resource: 'stateMachine',
      resourceName: documentQueueName,
      arnFormat: ArnFormat.COLON_RESOURCE_NAME,
    });
    const nextTurn = new CallAwsService(this, 'DocumentQueueNextTurn', {
      service: 'sfn',
      action: 'startExecution',
      parameters: { StateMachineArn: documentQueueArn, Input: '{}' },
      iamResources: [documentQueueArn],
      iamAction: 'states:StartExecution',
      resultPath: JsonPath.DISCARD,
    });
    const take = new CallAwsService(this, 'DocumentQueueTake', {
      service: 'sqs',
      action: 'receiveMessage',
      parameters: {
        QueueUrl: documentQueue.queueUrl,
        MaxNumberOfMessages: 1,
        VisibilityTimeout: turn.plus(Duration.minutes(10)).toSeconds(),
        AttributeNames: ['ApproximateReceiveCount'],
      },
      iamResources: [documentQueue.queueArn],
      iamAction: 'sqs:ReceiveMessage',
      resultPath: '$.taken',
    });
    const job = new Pass(this, 'DocumentQueueJob', {
      parameters: {
        'job.$': 'States.StringToJson($.taken.Messages[0].Body)',
        'receipt.$': '$.taken.Messages[0].ReceiptHandle',
        'turns.$': '$.taken.Messages[0].Attributes.ApproximateReceiveCount',
      },
    });
    const turnIds = { 'project_id.$': '$.job.project_id', 'job.$': '$.job' };
    const claim = stage(
      'DocumentQueueClaim',
      'document_queue_claim',
      { ...turnIds, 'turns.$': '$.turns' },
      '$.claim',
    );
    const done = stage(
      'DocumentQueueDone',
      'document_queue_done',
      { ...turnIds, 'claim.$': '$.claim' },
      '$.done',
    );
    const analyze = new StepFunctionsStartExecution(this, 'DocumentQueueAnalyze', {
      stateMachine: documentAnalysis,
      integrationPattern: IntegrationPattern.RUN_JOB,
      name: JsonPath.stringAt('$.claim.execution_name'),
      input: TaskInput.fromJsonPathAt('$.claim.input'),
      resultPath: JsonPath.DISCARD,
      taskTimeout: Timeout.duration(Duration.minutes(130)),
    });
    // Its end read whatever it was: the document's own record says it (done fails one
    // whose analysis wrote no end).
    analyze.addCatch(done, { resultPath: JsonPath.DISCARD });
    const deleted = new CallAwsService(this, 'DocumentQueueDelete', {
      service: 'sqs',
      action: 'deleteMessage',
      parameters: { QueueUrl: documentQueue.queueUrl, 'ReceiptHandle.$': '$.receipt' },
      iamResources: [documentQueue.queueArn],
      iamAction: 'sqs:DeleteMessage',
      resultPath: JsonPath.DISCARD,
    });
    // An import whose last document this was: its finish (once: named by its attempt).
    const finishImport = new StepFunctionsStartExecution(this, 'DocumentQueueFinishImport', {
      stateMachine: documentCollection,
      name: JsonPath.stringAt('$.done.finish.name'),
      input: TaskInput.fromJsonPathAt('$.done.finish.input'),
      resultPath: JsonPath.DISCARD,
    });
    finishImport.addCatch(nextTurn, {
      errors: ['StepFunctions.ExecutionAlreadyExistsException'],
      resultPath: JsonPath.DISCARD,
    });
    // A turn that could not begin is given back: taken again shortly, counted each time
    // (QueueTurns.claim fails the document past MOST_TURNS; the dead letters past five).
    const giveBack = new CallAwsService(this, 'DocumentQueueGiveBack', {
      service: 'sqs',
      action: 'changeMessageVisibility',
      parameters: {
        QueueUrl: documentQueue.queueUrl,
        'ReceiptHandle.$': '$.receipt',
        VisibilityTimeout: 30,
      },
      iamResources: [documentQueue.queueArn],
      iamAction: 'sqs:ChangeMessageVisibility',
      resultPath: JsonPath.DISCARD,
    });
    claim.addCatch(giveBack, { resultPath: JsonPath.DISCARD });
    giveBack.next(
      new Wait(this, 'DocumentQueueWaitToTakeAgain', {
        time: WaitTime.duration(Duration.seconds(35)),
      }).next(take),
    );
    done.addCatch(deleted, { resultPath: JsonPath.DISCARD });
    done.next(deleted);
    deleted.next(
      new Choice(this, 'DocumentQueueImportEnded')
        .when(Condition.isPresent('$.done.finish.name'), finishImport.next(nextTurn))
        .otherwise(nextTurn),
    );
    const documentTurns = new StateMachine(this, 'DocumentQueueTurns', {
      stateMachineName: documentQueueName,
      tracingEnabled: true,
      logs: {
        destination: machineLogs('DocumentQueue'),
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
      definitionBody: DefinitionBody.fromChainable(
        take.next(
          new Choice(this, 'DocumentQueueHasJob')
            .when(
              Condition.isPresent('$.taken.Messages[0]'),
              job
                .next(claim)
                .next(
                  new Choice(this, 'DocumentQueueRuns')
                    .when(
                      Condition.and(
                        Condition.isPresent('$.claim.run'),
                        Condition.booleanEquals('$.claim.run', true),
                      ),
                      analyze.next(done),
                    )
                    .otherwise(done),
                ),
            )
            .otherwise(new Succeed(this, 'DocumentQueueIdle')),
        ),
      ),
      timeout: turn,
    });
    new Rule(this, 'DocumentQueueSweep', {
      schedule: Schedule.rate(Duration.minutes(10)),
      targets: [new SfnStateMachine(documentTurns, { input: RuleTargetInput.fromObject({}) })],
    });
    // The API and the worker queue documents: send, and start a turn.
    new Policy(this, 'QueueDocuments', {
      roles: [apiRole, workerRole],
      statements: [
        new PolicyStatement({ actions: ['sqs:SendMessage'], resources: [documentQueue.queueArn] }),
        new PolicyStatement({ actions: ['states:StartExecution'], resources: [documentQueueArn] }),
      ],
    });
    for (const fn of [apiFunction, worker]) {
      fn.addEnvironment('KNORIA_DOCUMENT_QUEUE_URL', documentQueue.queueUrl);
      fn.addEnvironment('KNORIA_DOCUMENT_QUEUE_DISPATCHER_ARN', documentQueueName);
      // The state machines are named, their ARNs' common part said once (an environment
      // is at most 4 KB: application/settings.py STATE_MACHINES).
      fn.addEnvironment(
        'KNORIA_STATE_MACHINE_PREFIX',
        `arn:${this.partition}:states:${this.region}:${this.account}:stateMachine:`,
      );
      fn.addEnvironment('KNORIA_DOCUMENT_LANES', String(props.documentLanes ?? 1));
    }

    // Only CloudFront reaches the API: its origin requests carry this secret, which the
    // API's entry point checks, so the execute-api address alone (past the web ACL) is
    // refused. Both take it at deploy time as a dynamic reference: no template holds it.
    const originVerify = new Secret(this, 'OriginVerify', {
      description:
        'Knoria: the header CloudFront sends the API, proving the request came through it',
      generateSecretString: { passwordLength: 48, excludePunctuation: true },
    });
    const originDigestFunction = new LambdaFunctionResource(this, 'OriginDigestFunction', {
      runtime: LambdaRuntime.PYTHON_3_14,
      handler: 'index.handler',
      code: LambdaCode.fromAsset(path.join(props.repoRoot, 'packages/infra/assets/origin-digest')),
      timeout: Duration.seconds(20),
      memorySize: 128,
      description: 'Deployment-only origin digest and immutable version; never returns plaintext',
    });
    originDigestFunction.addToRolePolicy(
      new PolicyStatement({
        actions: ['secretsmanager:GetSecretValue'],
        resources: [originVerify.secretArn],
      }),
    );
    const originDigestProvider = new Provider(this, 'OriginDigestProvider', {
      onEventHandler: originDigestFunction,
    });
    const originDigest = new CustomResource(this, 'OriginDigest', {
      serviceToken: originDigestProvider.serviceToken,
      properties: { SecretArn: originVerify.secretArn, VersionId: props.originSecretVersion ?? '' },
    });
    const originValue = originSecret(originVerify, originDigest.getAttString('VersionId'));
    apiFunction.addEnvironment('KNORIA_ORIGIN_DIGEST', originDigest.getAttString('Digest'));
    apiFunction.addEnvironment('KNORIA_ORIGIN_CHECK', props.originCheck ?? 'enforce');

    const httpApi = new HttpApi(this, 'HttpApi', {
      defaultIntegration: new HttpLambdaIntegration('Api', apiFunction),
    });
    // A ceiling for the whole API: screens poll every few seconds, so this is far above
    // what people make, and below what a runaway client (or a caller past CloudFront) could.
    // A request past CloudFront is refused in milliseconds, so at this rate it holds few
    // of the function's reserved executions; it does spend the stage's rate, which is
    // shared (an HTTP API takes no web ACL): the residual a flood still has.
    const defaultStage = httpApi.defaultStage?.node.defaultChild as CfnStage;
    defaultStage.defaultRouteSettings = { throttlingRateLimit: 50, throttlingBurstLimit: 50 };
    // Who called what, and how it ended, for a month: the API's own access log (an HTTP
    // API writes it through API Gateway's service-linked role). No query string, header or
    // body is written; the address is the caller's (CloudFront's edge for the app's own).
    const apiAccessLogs = new LogGroup(this, 'HttpApiAccessLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    defaultStage.accessLogSettings = {
      destinationArn: apiAccessLogs.logGroupArn,
      format: JSON.stringify({
        requestId: '$context.requestId',
        ip: '$context.identity.sourceIp',
        requestTime: '$context.requestTime',
        method: '$context.httpMethod',
        routeKey: '$context.routeKey',
        path: '$context.path',
        status: '$context.status',
        responseLength: '$context.responseLength',
        latencyMs: '$context.responseLatency',
        integrationError: '$context.integrationErrorMessage',
      }),
    };

    // The same headers on the app, the API, the steward and the answerer.
    // CDK names the policy (and the distribution's origin access control) by its path,
    // which begins with the stack's name: the install's, so another install's differs.
    // The sign-in domain as its name is made (addDomain above), not domain.baseUrl(): the
    // same address, without the headers waiting on the domain, so the pool's invitation
    // can name the app (the distribution) with no cycle.
    const responseHeadersPolicy = webSecurityHeaders(this, 'SecurityHeaders', {
      region: this.region,
      cognitoDomain: `https://${names.cognitoDomainPrefix}-${this.account}.auth.${this.region}.amazoncognito.com`,
      csvUploadBucket: props.datalake.bucketName,
      documentBucket: props.documents.bucketName,
      realtimeUrl: realtime.url,
    });
    const apiOrigin = new HttpOrigin(`${httpApi.apiId}.execute-api.${this.region}.amazonaws.com`, {
      customHeaders: { 'x-knoria-origin': originValue },
    });
    const apiBehavior: BehaviorOptions = {
      origin: apiOrigin,
      viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
      allowedMethods: AllowedMethods.ALLOW_ALL,
      cachePolicy: CachePolicy.CACHING_DISABLED,
      originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
      responseHeadersPolicy,
    };
    // A new DB user's password, encrypted by CloudFront at the edge on the one path that
    // carries it (field-level encryption): an install's only, as the connections are.
    const passwordEncryption =
      names.id === undefined
        ? undefined
        : new PasswordFieldEncryption(this, 'PasswordEncryption', {
            prefix: connectionPrefix(names.id),
            repoRoot: props.repoRoot,
            generations: props.passwordKeyGenerations,
            activeGeneration: props.activePasswordKeyGeneration,
          });
    const distribution = new Distribution(this, 'Distribution', {
      defaultRootObject: 'index.html',
      // Standard logging to the access logs bucket (its ACL grant is CloudFront's to add).
      enableLogging: true,
      logBucket: logsTo,
      logFilePrefix: 'cloudfront/',
      webAclId: props.webAclArn,
      defaultBehavior: {
        origin: S3BucketOrigin.withOriginAccessControl(site),
        viewerProtocolPolicy: ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        responseHeadersPolicy,
        functionAssociations: [
          { function: spaRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
        ],
      },
      additionalBehaviors: {
        // First, ahead of /api/* (CloudFront takes the first pattern that matches): the
        // API's behavior with the encryption (its ID set below, which CDK has no prop for).
        ...(passwordEncryption ? { [PASSWORD_PATH]: apiBehavior } : {}),
        '/api/*': apiBehavior,
        // The knowledge steward, streamed from AgentCore Runtime. A turn may be quiet while
        // it measures; the steward sends a heartbeat well inside the read timeout.
        '/steward/*': {
          origin: new HttpOrigin(`bedrock-agentcore.${this.region}.amazonaws.com`, {
            readTimeout: Duration.seconds(60),
          }),
          viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: AllowedMethods.ALLOW_ALL,
          cachePolicy: CachePolicy.CACHING_DISABLED,
          originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          responseHeadersPolicy,
          functionAssociations: [
            { function: stewardRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
          ],
        },
        // Data questions, answered and streamed from AgentCore Runtime. An Athena query may
        // be quiet for minutes; the answerer sends a heartbeat well inside the read timeout.
        '/answerer/*': {
          origin: new HttpOrigin(`bedrock-agentcore.${this.region}.amazonaws.com`, {
            readTimeout: Duration.seconds(60),
          }),
          viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: AllowedMethods.ALLOW_ALL,
          cachePolicy: CachePolicy.CACHING_DISABLED,
          originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          responseHeadersPolicy,
          functionAssociations: [
            { function: answererRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
          ],
        },
        '/evaluator/*': {
          origin: new HttpOrigin(`bedrock-agentcore.${this.region}.amazonaws.com`, {
            readTimeout: Duration.seconds(60),
          }),
          viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: AllowedMethods.ALLOW_ALL,
          cachePolicy: CachePolicy.CACHING_DISABLED,
          originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          responseHeadersPolicy,
          functionAssociations: [
            { function: evaluatorRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
          ],
        },
      },
    });
    if (passwordEncryption) {
      (distribution.node.defaultChild as CfnDistribution).addPropertyOverride(
        'DistributionConfig.CacheBehaviors.0.FieldLevelEncryptionId',
        passwordEncryption.configId,
      );
    }
    const appUrl = `https://${distribution.distributionDomainName}`;
    // An administrator created by AdminCreateUser (a CloudShell install's first sign-in,
    // scripts/cloudshell/build-deploy.sh) is mailed where to sign in, as whom, and the
    // temporary password Cognito makes them change there. Cognito requires both
    // placeholders; the app itself creates no users.
    (userPool.node.defaultChild as CfnUserPool).addPropertyOverride(
      'AdminCreateUserConfig.InviteMessageTemplate',
      {
        EmailSubject: 'Knoria 초대 · Knoria invitation',
        EmailMessage: [
          'Knoria에 초대되었습니다.<br><br>',
          `주소: <a href="${appUrl}/">${appUrl}</a><br>`,
          '사용자 이름: {username}<br>',
          '임시 비밀번호: {####}<br><br>',
          `처음 로그인할 때 새 비밀번호를 정합니다. 임시 비밀번호는 ${TEMPORARY_PASSWORD_DAYS}일 뒤 만료됩니다.<br><br>`,
          '---<br><br>',
          `You have been invited to Knoria at <a href="${appUrl}/">${appUrl}</a>.<br>`,
          'Username: {username}<br>Temporary password: {####}<br>',
          `You set a new password at your first sign-in; the temporary one expires in ${TEMPORARY_PASSWORD_DAYS} days.`,
        ].join(''),
      },
    );

    // The client comes after the distribution so its domain can be a callback URL.

    const client = userPool.addClient('WebClient', {
      generateSecret: false,
      authFlows: {},
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.EMAIL, OAuthScope.PROFILE],
        callbackUrls: [`${appUrl}/`, ...props.localOrigins.map((o) => `${o}/`)],
        logoutUrls: [`${appUrl}/`, ...props.localOrigins.map((o) => `${o}/`)],
      },
      accessTokenValidity: Duration.hours(1),
      idTokenValidity: Duration.hours(1),
      refreshTokenValidity: Duration.days(30),
      preventUserExistenceErrors: true,
    });
    // The hosted sign-in in Knoria's palette (login-branding.ts). `assets` empty, not
    // absent: an absent property leaves an asset uploaded before in place.
    new CfnManagedLoginBranding(this, 'LoginBranding', {
      userPoolId: userPool.userPoolId,
      clientId: client.userPoolClientId,
      useCognitoProvidedValues: false,
      settings: loginBrandingSettings,
      assets: [],
    });

    // The search index, on LanceDB: a Rust service (packages/search_service) on the
    // directory bucket, a container image built for arm64 as the OCR's is. Its own role:
    // the bucket's sessions (s3express:CreateSession, which a directory bucket's data calls
    // run under) and the commit lock's items, nothing else.
    const searchBackend = props.searchBackend ?? 'opensearch';
    const searchService = searchBackend === 'lancedb' ? this.searchService(props) : undefined;
    // The API and the worker share one settings model, so they get the same environment.
    const environment = present({
      KNORIA_AUTH_MODE: 'cognito',
      KNORIA_KNOWLEDGE_REVIEW_MODE: process.env.KNORIA_KNOWLEDGE_REVIEW_MODE ?? 'legacy',
      KNORIA_DOCUMENT_REEXTRACT_GENERATION: process.env.KNORIA_DOCUMENT_REEXTRACT_GENERATION ?? '',
      KNORIA_COGNITO_REGION: this.region,
      KNORIA_COGNITO_USER_POOL_ID: userPool.userPoolId,
      KNORIA_COGNITO_CLIENT_ID: client.userPoolClientId,
      KNORIA_TABLE_NAME: props.table.tableName,
      KNORIA_ARTIFACT_BUCKET: props.artifacts.bucketName,
      // The prompt set the functions run, stored by deploy-app under its hash
      // (prompts/sets/<id>.json, core/prompts); not set, a function runs its own files.
      KNORIA_PROMPT_SET: process.env.KNORIA_PROMPT_SET ?? '',
      // Reader deployment and draining older jobs precede explicit writer activation.
      KNORIA_SOURCE_MANIFEST_WRITES: process.env.KNORIA_SOURCE_MANIFEST_WRITES ?? '0',
      // Reader first: a change set linking a business meaning is written once the release
      // a rollback goes to reads it (core/knowledge/meanings.py WRITES).
      KNORIA_MEANING_WRITES: process.env.KNORIA_MEANING_WRITES ?? '0',
      KNORIA_JOIN_WRITES: process.env.KNORIA_JOIN_WRITES ?? '0',
      // A question past the linking target searches the knowledge index for its items
      // (application/knowledge/knowledge_search.py); which questions are sent a selection.
      KNORIA_KNOWLEDGE_SEARCH: process.env.KNORIA_KNOWLEDGE_SEARCH ?? '1',
      KNORIA_KNOWLEDGE_SELECTION: process.env.KNORIA_KNOWLEDGE_SELECTION ?? 'all',
      KNORIA_KNOWLEDGE_LINKING: process.env.KNORIA_KNOWLEDGE_LINKING ?? 'wide',
      KNORIA_DATALAKE_BUCKET: props.datalake.bucketName,
      KNORIA_DOCUMENT_BUCKET: props.documents.bucketName,
      KNORIA_CSV_WORKGROUP: csvWorkgroupName,
      KNORIA_CSV_QUERY_OUTPUT: csvQueryOutput,
      KNORIA_CSV_SCOPED_READER_ROLE_ARN: csvScopedReader.roleArn,
      KNORIA_COPIES_BUCKET: props.copies.bucketName,
      KNORIA_COPY_WORKGROUP: copyWorkgroupName,
      KNORIA_COPY_SCOPED_READER_ROLE_ARN: copyScopedReader.roleArn,
      KNORIA_CURRENT_ACCOUNT_CONNECTIONS_REF: connectionSettings(
        this,
        props.repoRoot,
        props.currentAccountConnections ?? '{}',
        [apiRole, workerRole],
      ),
      KNORIA_CURRENT_ACCOUNT_SCOPED_READER_ROLE_ARN: props.currentAccountScopedReaderRoleArn ?? '',
      KNORIA_LLM_MODEL_ID: props.llmModelId,
      KNORIA_DOCUMENT_EMBEDDING_MODEL: 'amazon.nova-2-multimodal-embeddings-v1:0',
      KNORIA_DOCUMENT_EMBEDDING_REGION: 'us-east-1',
      KNORIA_SEARCH_BACKEND: searchBackend,
      KNORIA_SEARCH_ENDPOINT: searchBackend === 'opensearch' ? (props.searchEndpoint ?? '') : '',
      KNORIA_SEARCH_FUNCTION_NAME: searchService?.functionName ?? '',
      KNORIA_SEARCH_VECTOR_BUCKET:
        searchBackend === 's3vectors' ? (props.searchVectorBucketName ?? '') : '',
      KNORIA_QUESTION_MODELS: questionModels.join(','),
      KNORIA_STOP_QUESTIONS: props.stopQuestions ? '1' : '0',
      KNORIA_SPEC_ENGINE: props.specEngine ?? 'llm',
      KNORIA_MEMBERSHIP_WRITES: membershipWrites,
      KNORIA_ERASE_REDRIVE: props.eraseRedrive ?? 'on',
      KNORIA_SPLIT_QUESTIONS: props.splitQuestions ? '1' : '0',
      KNORIA_COMMIT: props.commit ?? '',
      KNORIA_MEMBERSHIP_READER_VERSION: '1',
      // The install's Glue prefixes and metric namespace (none: the legacy install's).
      ...names.environment,
    });
    for (const fn of [
      apiFunction,
      worker,
      operatorWorker,
      evaluationWorker,
      jsonPrepareWorker,
      graphLoader,
    ]) {
      for (const [name, value] of Object.entries(environment)) fn.addEnvironment(name, value);
    }
    // What only answering a question reads (QuestionRunner), for the functions that answer one
    // and only when set. Never the API's: its environment is near Lambda's 4 KB, and a release
    // that set these there was refused at 4,147 bytes and rolled back (2026-12-23).
    const answering = present({
      // The model writing the SQL itself may look at the data first (core/query/explore.py).
      KNORIA_EXPLORE_SQL: process.env.KNORIA_EXPLORE_SQL ?? '',
      // It is told what the analysis found of what its catalog names (core/query/findings.py).
      KNORIA_SQL_FINDINGS: process.env.KNORIA_SQL_FINDINGS ?? '',
      // A document's name means the rules it states (core/documents/rule_sets.py).
      KNORIA_NAMED_RULES: process.env.KNORIA_NAMED_RULES ?? '',
      // The later paths are asked for less of a question they cannot answer (core/query/lean.py).
      KNORIA_LEAN_PATHS: process.env.KNORIA_LEAN_PATHS ?? '',
      // A question back its writer asks is read once more by it before the person is asked
      // (core/query/second_look.py). On unless set to 0.
      KNORIA_SECOND_LOOK: process.env.KNORIA_SECOND_LOOK ?? '',
      // How many of its parts are answered at once (application/analysis/deadlines.py).
      KNORIA_PARTS_AT_ONCE: process.env.KNORIA_PARTS_AT_ONCE ?? '',
      // Whether the first of them are answered in the question's own worker run.
      KNORIA_PARTS_HERE: process.env.KNORIA_PARTS_HERE ?? '',
    });
    for (const fn of [worker, operatorWorker, evaluationWorker]) {
      for (const [name, value] of Object.entries(answering)) fn.addEnvironment(name, value);
    }
    // The role a customer's role trusts (by name, beside the project's External ID): the
    // connect dialog shows it, as this install's (Knoria-<id>-Worker, or the legacy name).
    apiFunction.addEnvironment('KNORIA_WORKER_ROLE_ARN', workerRole.roleArn);
    // Only the API starts runs; the worker referring to its own state machine is a cycle.
    apiFunction.addEnvironment('KNORIA_ANALYSIS_STATE_MACHINE_ARN', analysis.stateMachineName);
    graphLoader.addEnvironment('KNORIA_GRAPH_ENDPOINT', props.graph.endpoint);
    apiFunction.addEnvironment('KNORIA_CSV_IMPORT_STATE_MACHINE_ARN', csvImport.stateMachineName);
    apiFunction.addEnvironment('KNORIA_FILE_IMPORT_STATE_MACHINE_ARN', fileImport.stateMachineName);
    apiFunction.addEnvironment('KNORIA_FILE_UPLOADS', props.fileUploads ? '1' : '0');
    apiFunction.addEnvironment('KNORIA_SOURCE_CONTEXT', props.sourceContext ? '1' : '0');
    apiFunction.addEnvironment(
      'KNORIA_SOURCE_CONTEXT_STATE_MACHINE_ARN',
      sourceContext.stateMachineName,
    );
    apiFunction.addEnvironment('KNORIA_QUESTION_FUNCTION_NAME', worker.functionName);
    apiFunction.addEnvironment('KNORIA_EVALUATION_FUNCTION_NAME', evaluationWorker.functionName);
    apiFunction.addEnvironment('KNORIA_JSON_FUNCTION_NAME', jsonPrepareWorker.functionName);
    // Connection tests, catalog captures and measured edits reach customer accounts
    // through the worker.
    apiFunction.addEnvironment('KNORIA_SOURCE_FUNCTION_NAME', worker.functionName);
    // JDBC connections Knoria makes in this account (way B): their own functions and roles,
    // an install's only (their names are under its id).
    if (names.id !== undefined && passwordEncryption) {
      new ManagedConnections(this, 'ManagedConnections', {
        installId: names.id,
        repoRoot: props.repoRoot,
        table: props.table,
        workerRole,
        api: apiFunction,
        accessLogs: logsTo,
        passwordEncryption,
      });
    }
    worker.addEnvironment(
      'KNORIA_TRUSTED_ROLES',
      Object.entries(props.trustedRoles ?? {})
        .map(([role, project]) => `${role}=${project}`)
        .join(','),
    );
    operatorWorker.addEnvironment(
      'KNORIA_TRUSTED_ROLES',
      Object.entries(props.trustedRoles ?? {})
        .map(([role, project]) => `${role}=${project}`)
        .join(','),
    );
    // An operator's split question and post-promotion translation continue through the
    // regular worker, never by invoking this operator entry again.
    operatorWorker.addEnvironment('KNORIA_QUESTION_FUNCTION_NAME', worker.functionName);
    apiFunction.addEnvironment(
      'KNORIA_DOCUMENT_COLLECTION_STATE_MACHINE_ARN',
      documentCollection.stateMachineName,
    );
    // A term learned in a conversation is loaded into the graph as soon as it is published.
    worker.addEnvironment('KNORIA_GRAPH_LOADER_FUNCTION_NAME', graphLoader.functionName);
    worker.addEnvironment('KNORIA_GRAPH_READER_FUNCTION_NAME', graphReader.functionName);
    operatorWorker.addEnvironment('KNORIA_GRAPH_LOADER_FUNCTION_NAME', graphLoader.functionName);
    operatorWorker.addEnvironment('KNORIA_GRAPH_READER_FUNCTION_NAME', graphReader.functionName);
    evaluationWorker.addEnvironment('KNORIA_GRAPH_READER_FUNCTION_NAME', graphReader.functionName);
    apiFunction.addEnvironment('KNORIA_GRAPH_READER_FUNCTION_NAME', graphReader.functionName);
    evaluationWorker.addEnvironment(
      'KNORIA_TRUSTED_ROLES',
      Object.entries(props.trustedRoles ?? {})
        .map(([role, project]) => `${role}=${project}`)
        .join(','),
    );
    new Policy(this, 'ReadDocumentEvidence', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [graphReader.functionArn],
        }),
      ],
    });
    // A split question's parts: each a run of the worker of its own, which it starts
    // itself (its own name from AWS_LAMBDA_FUNCTION_NAME: an environment naming it would
    // be a cycle).
    new Policy(this, 'AnswerQuestionParts', {
      roles: [workerRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [worker.functionArn],
        }),
      ],
    });
    apiFunction.addEnvironment('KNORIA_GRAPH_LOADER_FUNCTION_NAME', graphLoader.functionName);
    new Policy(this, 'LoadLearnedKnowledge', {
      roles: [apiRole, workerRole],
      statements: [
        new PolicyStatement({
          actions: ['lambda:InvokeFunction'],
          resources: [graphLoader.functionArn],
        }),
      ],
    });
    if (props.ontopTranslator) {
      worker.addEnvironment('KNORIA_ONTOP_FUNCTION_NAME', props.ontopTranslator.functionName);
      operatorWorker.addEnvironment(
        'KNORIA_ONTOP_FUNCTION_NAME',
        props.ontopTranslator.functionName,
      );
      evaluationWorker.addEnvironment(
        'KNORIA_ONTOP_FUNCTION_NAME',
        props.ontopTranslator.functionName,
      );
      apiFunction.addEnvironment('KNORIA_ONTOP_FUNCTION_NAME', props.ontopTranslator.functionName);
      new Policy(this, 'TranslateSparql', {
        roles: [workerRole],
        statements: [
          new PolicyStatement({
            actions: ['lambda:InvokeFunction'],
            resources: [props.ontopTranslator.functionArn],
          }),
        ],
      });
    }
    worker.node.addDependency(csvWorkgroup);

    // The knowledge steward: a Strands agent on AgentCore Runtime. AgentCore admits only
    // this pool's access tokens for the web client; the steward reads and records with a
    // role of its own and measures through the worker, which reaches customer data.
    const steward = new Runtime(this, 'Steward', {
      runtimeName: names.runtimes.steward,
      description: 'Knoria knowledge steward',
      agentRuntimeArtifact: AgentRuntimeArtifact.fromAsset(props.repoRoot, {
        file: 'packages/apps/steward/Dockerfile',
        platform: Platform.LINUX_ARM64,
        exclude: stewardContext(props.repoRoot),
      }),
      networkConfiguration: RuntimeNetworkConfiguration.usingPublicNetwork(),
      authorizerConfiguration: RuntimeAuthorizerConfiguration.usingCognito(userPool, [client]),
      requestHeaderConfiguration: { allowlistedHeaders: ['Authorization'] },
      environmentVariables: {
        ...environment,
        KNORIA_QUESTION_FUNCTION_NAME: worker.functionName,
      },
    });
    const evaluator = new Runtime(this, 'Evaluator', {
      runtimeName: names.runtimes.evaluator,
      description: 'Knoria evaluation registration from files and conversation',
      agentRuntimeArtifact: AgentRuntimeArtifact.fromAsset(props.repoRoot, {
        file: 'packages/apps/evaluator/Dockerfile',
        platform: Platform.LINUX_ARM64,
        exclude: evaluatorContext(props.repoRoot),
      }),
      networkConfiguration: RuntimeNetworkConfiguration.usingPublicNetwork(),
      authorizerConfiguration: RuntimeAuthorizerConfiguration.usingCognito(userPool, [client]),
      requestHeaderConfiguration: { allowlistedHeaders: ['Authorization'] },
      environmentVariables: Object.fromEntries(
        Object.entries(environment).filter(([name]) =>
          [
            'KNORIA_AUTH_MODE',
            'KNORIA_COGNITO_REGION',
            'KNORIA_COGNITO_USER_POOL_ID',
            'KNORIA_COGNITO_CLIENT_ID',
            'KNORIA_TABLE_NAME',
            'KNORIA_ARTIFACT_BUCKET',
            'KNORIA_DOCUMENT_BUCKET',
            'KNORIA_LLM_MODEL_ID',
            'KNORIA_COMMIT',
            'KNORIA_MEMBERSHIP_READER_VERSION',
            'KNORIA_MEMBERSHIP_WRITES',
            ...Object.keys(names.environment),
          ].includes(name),
        ),
      ),
    });
    grantItems(props.table, evaluator.role, [
      'dynamodb:GetItem',
      'dynamodb:Query',
      'dynamodb:PutItem',
    ]);
    evaluator.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [
          props.artifacts.arnForObjects('projects/*/evaluation-imports/*'),
          props.documents.arnForObjects('projects/*/evaluation-imports/*'),
          props.documents.arnForObjects('projects/*/documents/*/analysis/v*.json'),
        ],
      }),
    );
    evaluator.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:GetObjectVersion'],
        resources: [props.documents.arnForObjects('projects/*/evaluation-imports/*')],
      }),
    );
    evaluator.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:PutObject'],
        resources: [props.artifacts.arnForObjects('projects/*/evaluation-imports/*')],
      }),
    );
    evaluator.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
        resources: this.modelArns([props.llmModelId]),
      }),
    );
    // Exactly what it does (docs/operations/iam/narrow-roles.json): the stores it reads and writes
    // through the API's code, knowledge it publishes, and document analyses it reads
    // (kept beside the documents); no deletion of files, no member changes.
    grantItems(props.table, steward.role, [
      'dynamodb:GetItem',
      'dynamodb:BatchGetItem',
      'dynamodb:Query',
      'dynamodb:PutItem',
      'dynamodb:UpdateItem',
      'dynamodb:DeleteItem',
    ]);
    grantReads([props.artifacts, props.documents], steward.role);
    steward.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:PutObject'],
        resources: [props.artifacts.arnForObjects('*')],
      }),
    );
    worker.grantInvoke(steward.role);
    steward.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
        resources: [...this.modelArns([props.llmModelId])],
      }),
    );

    // Ask-only workers: the analysis worker's erase/import/analysis actions cannot be
    // invoked through them. Their entry accepts only stored question IDs; parts use the
    // existing bounded question scheduler in the analysis worker. One for the remote MCP
    // endpoint, one for the first-screen chatbot (the answerer): each has a concurrency of
    // its own, so external agents cannot take the chatbot's, nor the chatbot theirs.
    const questionWorkerProps = {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.question_worker.handler',
      role: workerRole,
      tracing: Tracing.ACTIVE,
      timeout: Duration.minutes(15),
      memorySize: 2048,
      // An async question is not run twice, and one not begun in 15 minutes is dropped
      // (alarmed below: AsyncEventsDropped).
      retryAttempts: 0,
      maxEventAge: Duration.minutes(15),
      environment: {
        ...environment,
        ...answering,
        KNORIA_QUESTION_FUNCTION_NAME: worker.functionName,
        KNORIA_GRAPH_READER_FUNCTION_NAME: graphReader.functionName,
        KNORIA_TRUSTED_ROLES: Object.entries(props.trustedRoles ?? {})
          .map(([role, project]) => `${role}=${project}`)
          .join(','),
        ...(props.ontopTranslator
          ? { KNORIA_ONTOP_FUNCTION_NAME: props.ontopTranslator.functionName }
          : {}),
      },
    };
    const mcpQuestionLogs = new LogGroup(this, 'McpQuestionLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    mcpQuestionLogs.grantWrite(workerRole);
    const mcpQuestionWorker = new PythonFunction(this, 'McpQuestionWorker', {
      ...questionWorkerProps,
      logGroup: mcpQuestionLogs,
      reservedConcurrentExecutions: 4,
    });
    const chatQuestionLogs = new LogGroup(this, 'ChatQuestionLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    chatQuestionLogs.grantWrite(workerRole);
    // The first-screen questions, which ran on the analysis worker's unreserved
    // concurrency before. 20: a person runs at most 2 questions at once (the shared
    // slot), so 10 people asking at the same moment before one waits; a split
    // question's parts run on the analysis worker, not here. The stack reserves 83 in
    // all (API 50, this 20, MCP 5, MCP questions 4, evaluation 2, JSON 2): an account
    // keeps at least 100 unreserved, so it needs a limit of 183 or more (1,000 by default).
    const chatQuestionWorker = new PythonFunction(this, 'ChatQuestionWorker', {
      ...questionWorkerProps,
      logGroup: chatQuestionLogs,
      reservedConcurrentExecutions: 20,
    });

    // The default chatbot is an MCP client. Intake uses the same scoped service
    // routes; answering is a durable ask-only worker job (its own, not the remote
    // MCP's), independent of the stream.
    const answererEnvironment: Record<string, string> = {
      ...environment,
      KNORIA_QUESTION_FUNCTION_NAME: chatQuestionWorker.functionName,
      KNORIA_AGENT_CHAT: props.agentChat ? '1' : '0',
      KNORIA_REALTIME: props.realtime ? '1' : '0',
      KNORIA_REALTIME_TABLE_NAME: realtime.table.tableName,
      KNORIA_REALTIME_URL: realtime.url,
    };
    apiFunction.addEnvironment('KNORIA_AGENT_CHAT', props.agentChat ? '1' : '0');
    apiFunction.addEnvironment('KNORIA_ANSWER_TRANSLATION', props.answerTranslation ? '1' : '0');
    // Whether an evaluation answers through the agent is the API's setting (its fingerprint).
    evaluationWorker.addEnvironment('KNORIA_AGENT_CHAT', props.agentChat ? '1' : '0');
    const answerer = new Runtime(this, 'Answerer', {
      runtimeName: names.runtimes.answerer,
      description: 'Knoria MCP chatbot and answer stream',
      agentRuntimeArtifact: AgentRuntimeArtifact.fromAsset(props.repoRoot, {
        file: 'packages/apps/answerer/Dockerfile',
        platform: Platform.LINUX_ARM64,
        exclude: answererContext(props.repoRoot),
      }),
      networkConfiguration: RuntimeNetworkConfiguration.usingPublicNetwork(),
      authorizerConfiguration: RuntimeAuthorizerConfiguration.usingCognito(userPool, [client]),
      requestHeaderConfiguration: { allowlistedHeaders: ['Authorization'] },
      environmentVariables: answererEnvironment,
    });
    realtime.grantTickets(answerer.role);
    answerer.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
        resources: this.modelArns(questionModels),
      }),
    );
    grantItems(props.table, answerer.role, [
      'dynamodb:GetItem',
      'dynamodb:BatchGetItem',
      'dynamodb:Query',
      'dynamodb:PutItem',
      'dynamodb:UpdateItem',
    ]);
    answerer.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [
          props.artifacts.arnForObjects('projects/*/knowledge/*'),
          props.artifacts.arnForObjects('projects/*/sources/*/context/*/revision.json'),
          props.artifacts.arnForObjects('projects/*/questions/*'),
          // The prompt set it is pinned to (core/prompts), read and never written.
          props.artifacts.arnForObjects('prompts/sets/*'),
          props.documents.arnForObjects('projects/*/documents/*'),
          props.documents.arnForObjects(
            'projects/*/document-collections/*/imports/*/manifest.json',
          ),
          props.documents.arnForObjects('projects/*/document-collections/*/imports/*/summary.json'),
          props.documents.arnForObjects(
            'projects/*/document-collections/*/imports/*/proposals.json',
          ),
          props.documents.arnForObjects('projects/*/document-collections/*/imports/*/tables/*'),
        ],
      }),
    );
    answerer.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:ListBucket'],
        resources: [props.artifacts.bucketArn, props.documents.bucketArn],
      }),
    );
    answerer.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:PutObject', 's3:DeleteObject'],
        resources: [props.artifacts.arnForObjects('projects/*/questions/*')],
      }),
    );
    answerer.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['lambda:InvokeFunction'],
        resources: [chatQuestionWorker.functionArn],
      }),
    );
    // The remote surface has its own role: no Glue, Step Functions, direct model call,
    // customer-role assumption, or writes to document/knowledge objects.
    const remoteMcp = props.remoteMcp;
    const mcpAuthorization = remoteMcp
      ? new McpAuthorization(this, 'McpAuthorization', {
          repoRoot: props.repoRoot,
          httpApi,
          apiOrigin,
          distribution,
          userPool,
          loginDomain: domain.baseUrl(),
          projects: props.table,
          state: props.mcpAuthorization,
          signingKey: props.mcpSigningKey,
          publishedSigningKeys: props.mcpPublishedSigningKeys,
          roleName: `${names.appStack}-McpAuth-${this.region}`,
          cimdHosts: props.mcpCimdHosts,
          cimdDocuments: props.mcpCimdDocuments,
          loginKey: props.mcpLoginKey,
          appUrl,
          originDigest: originDigest.getAttString('Digest'),
          originCheck: props.originCheck ?? 'enforce',
          responseHeadersPolicy,
          loginBrandingSettings,
          quickCallbacks: props.localOrigins.map((origin) => `${origin}/mcp/callback`),
          environment: {
            KNORIA_AUTH_MODE: 'cognito',
            KNORIA_COGNITO_REGION: this.region,
            KNORIA_COGNITO_USER_POOL_ID: userPool.userPoolId,
            KNORIA_COGNITO_CLIENT_ID: environment.KNORIA_COGNITO_CLIENT_ID,
            KNORIA_COMMIT: environment.KNORIA_COMMIT,
          },
        })
      : undefined;
    const mcp = remoteMcp
      ? new McpEndpoint(this, 'Mcp', {
          repoRoot: props.repoRoot,
          httpApi,
          apiOrigin,
          distribution,
          authorizationTable: props.mcpAuthorization,
          publishedSigningKeys: props.mcpPublishedSigningKeys ?? [props.mcpSigningKey],
          table: props.table,
          artifacts: props.artifacts,
          documents: props.documents,
          questionWorker: mcpQuestionWorker,
          appUrl,
          originDigest: originDigest.getAttString('Digest'),
          originCheck: props.originCheck ?? 'enforce',
          responseHeadersPolicy,
          loginBrandingSettings,
          callbackUrls: mcpAuthorization!.callbackUrls,
          allowedOrigins: props.mcpAllowedOrigins,
          environment: {
            KNORIA_AUTH_MODE: environment.KNORIA_AUTH_MODE,
            KNORIA_COGNITO_REGION: environment.KNORIA_COGNITO_REGION,
            KNORIA_COGNITO_USER_POOL_ID: environment.KNORIA_COGNITO_USER_POOL_ID,
            KNORIA_COGNITO_CLIENT_ID: environment.KNORIA_COGNITO_CLIENT_ID,
            KNORIA_TABLE_NAME: environment.KNORIA_TABLE_NAME,
            KNORIA_ARTIFACT_BUCKET: environment.KNORIA_ARTIFACT_BUCKET,
            KNORIA_DOCUMENT_BUCKET: environment.KNORIA_DOCUMENT_BUCKET,
            KNORIA_LLM_MODEL_ID: environment.KNORIA_LLM_MODEL_ID,
            KNORIA_DOCUMENT_EMBEDDING_MODEL: environment.KNORIA_DOCUMENT_EMBEDDING_MODEL,
            KNORIA_DOCUMENT_EMBEDDING_REGION: environment.KNORIA_DOCUMENT_EMBEDDING_REGION,
            KNORIA_SEARCH_BACKEND: environment.KNORIA_SEARCH_BACKEND,
            ...present({
              KNORIA_SEARCH_ENDPOINT: environment.KNORIA_SEARCH_ENDPOINT,
              KNORIA_SEARCH_FUNCTION_NAME: environment.KNORIA_SEARCH_FUNCTION_NAME,
              KNORIA_SEARCH_VECTOR_BUCKET: environment.KNORIA_SEARCH_VECTOR_BUCKET,
            }),
            KNORIA_QUESTION_MODELS: environment.KNORIA_QUESTION_MODELS,
            KNORIA_STOP_QUESTIONS: environment.KNORIA_STOP_QUESTIONS,
            KNORIA_COMMIT: environment.KNORIA_COMMIT,
            KNORIA_MEMBERSHIP_READER_VERSION: environment.KNORIA_MEMBERSHIP_READER_VERSION,
            KNORIA_MEMBERSHIP_WRITES: environment.KNORIA_MEMBERSHIP_WRITES,
            ...names.environment,
          },
        })
      : undefined;

    // The answerer's agent chat searches documents by meaning as the API and MCP do (its
    // in-process MCP backend): the same model, and the vectors' query below.
    new Policy(this, 'InvokeDocumentEmbeddings', {
      roles: [apiRole, workerRole, ...(mcp ? [mcp.role] : []), answerer.role],
      statements: [
        new PolicyStatement({
          actions: ['bedrock:InvokeModel'],
          resources: [
            `arn:${this.partition}:bedrock:us-east-1::foundation-model/amazon.nova-2-multimodal-embeddings-v1:0`,
          ],
        }),
      ],
    });

    const searchers = [apiRole, workerRole, ...(mcp ? [mcp.role] : []), answerer.role];
    if (searchBackend === 's3vectors') {
      // The vector bucket and its indexes: each role what its adapter class asks of them
      // (s3vectors_search.py RUNS_AS, docs/operations/iam/aws-calls.txt). A query returning or filtering
      // by metadata needs GetVectors beside QueryVectors.
      const bucket = this.formatArn({
        service: 's3vectors',
        resource: 'bucket',
        resourceName: props.searchVectorBucketName!,
      });
      const indexes = `${bucket}/index/*`;
      const query = ['s3vectors:QueryVectors', 's3vectors:GetVectors'];
      const grant = (id: string, roles: IRole[], actions: string[]) =>
        new Policy(this, id, {
          roles,
          statements: [new PolicyStatement({ actions, resources: [bucket, indexes] })],
        });
      grant(
        'SearchVectorsWrite',
        [workerRole],
        [
          ...query,
          's3vectors:GetIndex',
          's3vectors:CreateIndex',
          's3vectors:PutVectors',
          's3vectors:DeleteVectors',
        ],
      );
      grant('SearchVectorsDelete', [apiRole], [...query, 's3vectors:DeleteVectors']);
      grant('SearchVectorsQuery', [...(mcp ? [mcp.role] : []), answerer.role], query);
    } else if (searchService !== undefined) {
      // Every role that searches, writes or deletes reaches the index through the
      // service: what each may do there is what its adapter asks (lance_search.py RUNS_AS).
      new Policy(this, 'SearchServiceInvoke', {
        roles: searchers,
        statements: [
          new PolicyStatement({
            actions: ['lambda:InvokeFunction'],
            resources: [searchService.functionArn],
          }),
        ],
      });
    } else {
      // The search collection: IAM admits a role to its data API (aoss:APIAccessAll on the
      // collection), and its data access policy says what each may do there. The worker
      // makes the indexes, writes and deletes records and searches (the knowledge search of
      // its question workers, a version's readiness, a registered evaluation's documents); the
      // API searches and deletes a deleted document's records; MCP and the answerer search.
      new Policy(this, 'SearchCollectionAccess', {
        roles: searchers,
        statements: [
          new PolicyStatement({
            actions: ['aoss:APIAccessAll'],
            resources: [props.searchCollectionArn!],
          }),
        ],
      });
      const collection = props.searchCollectionName!;
      const indexes = [`index/${collection}/*`];
      const reads = ['aoss:ReadDocument', 'aoss:DescribeIndex'];
      new CfnAccessPolicy(this, 'SearchAccess', {
        name: `${collection}-access`.slice(0, 32),
        type: 'data',
        description: 'Knoria roles on the search collection: worker writes, API deletes, all read',
        policy: JSON.stringify([
          {
            Description: 'worker: indexes, records, search',
            Rules: [
              {
                ResourceType: 'index',
                Resource: indexes,
                Permission: [
                  ...reads,
                  'aoss:CreateIndex',
                  'aoss:UpdateIndex',
                  'aoss:WriteDocument',
                ],
              },
            ],
            Principal: [workerRole.roleArn, ...(props.searchOperators ?? [])],
          },
          {
            Description: 'api: search, and delete a deleted document',
            Rules: [
              {
                ResourceType: 'index',
                Resource: indexes,
                Permission: [...reads, 'aoss:WriteDocument'],
              },
            ],
            Principal: [apiRole.roleArn],
          },
          {
            Description: 'mcp and answerer: search',
            Rules: [{ ResourceType: 'index', Resource: indexes, Permission: reads }],
            Principal: [...(mcp ? [mcp.role.roleArn] : []), answerer.role.roleArn],
          },
        ]),
      });
    }

    if (mcp) {
      apiFunction.addEnvironment('KNORIA_MCP_RESOURCE_URL', mcp.resourceUrl);
      apiFunction.addEnvironment('KNORIA_MCP_SCOPE', mcp.scope);
      apiFunction.addEnvironment(
        'KNORIA_MCP_MANAGEMENT_FUNCTION_NAME',
        mcpAuthorization!.managementFunction.functionName,
      );
      mcpAuthorization!.managementFunction.grantInvoke(apiRole);
    }
    const runtimeConfig = {
      ...(mcp
        ? {
            mcp: {
              url: mcp.resourceUrl,
              clientId: mcpAuthorization!.clientId,
              issuer: mcp.issuerUrl,
              scope: mcp.scope,
              callbackUrls: mcp.callbackUrls,
            },
          }
        : {}),
      auth: 'cognito',
      region: this.region,
      userPoolId: userPool.userPoolId,
      clientId: client.userPoolClientId,
      cognitoDomain: domain.baseUrl(),
      stewardRuntimeArn: steward.agentRuntimeArn,
      evaluatorRuntimeArn: evaluator.agentRuntimeArn,
      // The web streams questions from it only once answerStream is turned on (local.env
      // KNORIA_ANSWER_STREAM=1), the API's POST and poll until then.
      answererRuntimeArn: answerer.agentRuntimeArn,
      answerStream: props.answerStream ?? false,
      agentChat: props.agentChat ?? false,
      answerTranslation: props.answerTranslation ?? false,
      fileUploads: props.fileUploads ?? false,
      realtime: props.realtime ?? false,
    };
    const website = new BucketDeployment(this, 'DeploySite', {
      destinationBucket: site,
      sources: [
        // The local dev config.json is replaced by the deployed one below.
        Source.asset(path.resolve(props.webAssetPath), { exclude: ['config.json'] }),
        Source.jsonData('config.json', runtimeConfig),
      ],
      distribution,
      distributionPaths: ['/*'],
    });
    // The new web client must not arrive before its chat routes and MCP workers.
    website.node.addDependency(
      apiFunction,
      answerer,
      chatQuestionWorker,
      mcpQuestionWorker,
      ...(mcp ? [mcp.function] : []),
      ...(mcpAuthorization
        ? [
            mcpAuthorization.function,
            mcpAuthorization.managementFunction,
            mcpAuthorization.auditFunction,
            mcpAuthorization.identitySyncFunction,
          ]
        : []),
    );

    const monitoring = new Monitoring(this, 'Monitoring', {
      email: props.alarmEmail,
      dashboardName: names.dashboard,
      metricNamespace: names.metricNamespace,
    });
    monitoring.watchFunction('Api', apiFunction);
    monitoring.watchOrigin(props.originCheck ?? 'enforce', apiFunction);
    if (mcpAuthorization) {
      mcpAuthorization.auditAlarm.addAlarmAction(new SnsAction(monitoring.topic));
      monitoring.watchFunction('McpAuthorization', mcpAuthorization.function);
      monitoring.watchFunction('McpManagement', mcpAuthorization.managementFunction);
      monitoring.watchFunction('McpAudit', mcpAuthorization.auditFunction);
      monitoring.watchFunction('McpIdentitySync', mcpAuthorization.identitySyncFunction);
    }
    monitoring.watchFunction('RealtimeRouter', realtime.router);
    monitoring.watchFunction('RealtimeFanout', realtime.fanout);
    monitoring.watchStream('RealtimeFanout', realtime.fanout);
    if (mcp) monitoring.watchFunction('Mcp', mcp.function);
    monitoring.watchFunction('McpQuestions', mcpQuestionWorker);
    monitoring.watchAsyncDrops('McpQuestions', mcpQuestionWorker);
    monitoring.watchFunction('ChatQuestions', chatQuestionWorker);
    monitoring.watchAsyncDrops('ChatQuestions', chatQuestionWorker);
    monitoring.watchFunction('Worker', worker);
    monitoring.watchFunction('Operator', operatorWorker);
    monitoring.watchAsyncDrops('Operator', operatorWorker);
    monitoring.watchFunction('GraphLoader', graphLoader);
    monitoring.watchErasures();
    monitoring.watchFunction('GraphReader', graphReader);
    monitoring.watchFunction('DocumentOcr', ocr);
    monitoring.watchFunction('DocumentRenderer', renderer);
    monitoring.watchMachine('Analysis', analysis);
    monitoring.watchMachine('CsvImport', csvImport);
    monitoring.watchMachine('FileImport', fileImport);
    monitoring.watchMachine('SourceContext', sourceContext);
    monitoring.watchMachine('DocumentAnalysis', documentAnalysis);
    monitoring.watchMachine('DocumentCollection', documentCollection);
    monitoring.watchMachine('DocumentQueue', documentTurns);
    monitoring.watchDeadLetters('DocumentQueue', documentDeadLetters);
    monitoring.watchApi(httpApi);
    monitoring.watchAnswers();

    new CfnOutput(this, 'AppUrl', { value: appUrl });
    new CfnOutput(this, 'RealtimeUrl', { value: realtime.url });
    new CfnOutput(this, 'AlarmTopicArn', { value: monitoring.topic.topicArn });
    new CfnOutput(this, 'UserPoolId', { value: userPool.userPoolId });
    new CfnOutput(this, 'ClientId', { value: client.userPoolClientId });
    new CfnOutput(this, 'StewardRuntimeArn', { value: steward.agentRuntimeArn });
    new CfnOutput(this, 'EvaluatorRuntimeArn', { value: evaluator.agentRuntimeArn });
    new CfnOutput(this, 'AnswererRuntimeArn', { value: answerer.agentRuntimeArn });
    new CfnOutput(this, 'CognitoDomain', { value: domain.baseUrl() });
    if (mcp) {
      new CfnOutput(this, 'McpUrl', { value: mcp.resourceUrl });
      new CfnOutput(this, 'McpClientId', { value: mcpAuthorization!.clientId });
      new CfnOutput(this, 'McpIssuer', { value: mcp.issuerUrl });
      new CfnOutput(this, 'McpScope', { value: mcp.scope });
    }
  }

  /**
   * What calling each of `models` takes: its inference profile in this account and region,
   * and the foundation model it routes to (a global profile routes in any region).
   */
  private modelArns(models: string[]): string[] {
    return models.flatMap((model) => [
      `arn:aws:bedrock:${this.region}:${this.account}:inference-profile/${model}`,
      `arn:aws:bedrock:*::foundation-model/${model.replace(/^[a-z]{2,6}\.(?=anthropic\.)/, '')}`,
    ]);
  }

  /** LanceDB's search service (packages/search_service): one function, its own role. */
  private searchService(props: AppStackProps): DockerImageFunction {
    const bucket = props.searchBucketName;
    const lock = props.searchLock;
    if (!bucket || !lock) throw new Error('LanceDB search names its bucket and its commit lock');
    const logs = new LogGroup(this, 'SearchServiceLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const service = new DockerImageFunction(this, 'SearchService', {
      tracing: Tracing.ACTIVE,
      code: DockerImageCode.fromImageAsset(path.join(props.repoRoot, 'packages/search_service'), {
        platform: Platform.LINUX_ARM64,
      }),
      architecture: Architecture.ARM_64,
      logGroup: logs,
      memorySize: 2048,
      timeout: Duration.minutes(2),
      environment: {
        // Each table on the directory bucket, its commits under the lock's items.
        KNORIA_SEARCH_URI: `s3+ddb://${bucket}?ddbTableName=${lock.tableName}`,
        RUST_LOG: 'info',
      },
    });
    service.addToRolePolicy(
      new PolicyStatement({
        actions: ['s3express:CreateSession'],
        resources: [
          `arn:${this.partition}:s3express:${this.region}:${this.account}:bucket/${bucket}`,
        ],
      }),
    );
    lock.grantReadWriteData(service);
    return service;
  }
}

/**
 * The origin secret as CloudFront's header and the API's environment take it: a dynamic
 * reference, resolved at deploy time. CloudFormation resolves it again only for a resource
 * it updates, so a rotation names the new version, and both change with it.
 */
export function originSecret(secret: ISecret, versionId?: string): string {
  const value = versionId
    ? SecretValue.secretsManager(secret.secretArn, { versionId })
    : secret.secretValue;
  return value.unsafeUnwrap();
}

// A table's items as the API's and the worker's calls read and write them.
const ITEMS = [
  'dynamodb:GetItem',
  'dynamodb:BatchGetItem',
  'dynamodb:Query',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:DeleteItem',
  'dynamodb:BatchWriteItem',
  'dynamodb:ConditionCheckItem',
];

/** `actions` (ITEMS unless said) on a table's items and its indexes. */
function grantItems(table: ITableV2, role: IRole, actions: string[] = ITEMS) {
  role.addToPrincipalPolicy(
    new PolicyStatement({
      actions,
      resources: [table.tableArn, `${table.tableArn}/index/*`],
    }),
  );
}

/** Objects read, and listed so that a missing key is a 404, not a 403. */
function grantReads(buckets: IBucket[], role: IRole) {
  role.addToPrincipalPolicy(
    new PolicyStatement({
      actions: ['s3:GetObject'],
      resources: buckets.map((b) => b.arnForObjects('*')),
    }),
  );
  role.addToPrincipalPolicy(
    new PolicyStatement({ actions: ['s3:ListBucket'], resources: buckets.map((b) => b.bucketArn) }),
  );
}

/** A bucket's objects read, listed (versions too), written and deleted: its calls' needs. */
function grantObjects(bucket: IBucket, role: IRole) {
  bucket.grantRead(role);
  role.addToPrincipalPolicy(
    new PolicyStatement({
      actions: ['s3:PutObject', 's3:DeleteObject*', 's3:Abort*'],
      resources: [bucket.arnForObjects('*')],
    }),
  );
}

// A runtime image's build context: exactly what its Dockerfile copies (the steward's,
// packages/apps/steward/Dockerfile; the answerer's, packages/apps/answerer/Dockerfile), by
// construction. Every other entry of the repository root, of packages/ and of packages/apps/
// is named as an exclusion, read from the tree at synth time, with no negated pattern: an
// excluded folder is then not walked (a `**` with re-inclusions walked cdk.out and
// docs/local, minutes). A denylist written by hand drifted: a web-only change rebuilt the
// image via pnpm-lock.yaml.
const IMAGE_COPIES = ['pyproject.toml', 'uv.lock', 'packages'];
const IMAGE_NEVER = [
  // Tests and their fixtures are not shipped: a test-only change does not rebuild it.
  '**/tests',
  '**/node_modules',
  '**/.venv',
  '**/__pycache__',
  '**/.pytest_cache',
  '**/.mypy_cache',
  '**/.*',
];

/** `packages`: the folders copied, under packages/ (`core`, `apps/api`). */
function imageContext(root: string, packages: string[]): string[] {
  const outside = readdirSync(root).filter((name) => !IMAGE_COPIES.includes(name));
  const copied = packages.map((name) => `packages/${name}`);
  // An entry copied is kept; one holding a copied folder (packages/apps) is walked; any
  // other is excluded whole.
  const others = (folder: string): string[] =>
    existsSync(path.join(root, folder))
      ? readdirSync(path.join(root, folder)).flatMap((name) => {
          const entry = `${folder}/${name}`;
          if (copied.includes(entry)) return [];
          if (copied.some((kept) => kept.startsWith(`${entry}/`))) return others(entry);
          return [entry];
        })
      : [];
  return [...outside, ...others('packages'), ...IMAGE_NEVER];
}

export function stewardContext(root: string): string[] {
  return imageContext(root, [
    'core',
    'application',
    'adapters',
    'mcp_contract',
    'apps/api',
    'apps/steward',
  ]);
}

export function answererContext(root: string): string[] {
  return imageContext(root, [
    'core',
    'application',
    'adapters',
    'mcp_contract',
    'apps/api',
    'apps/answerer',
  ]);
}

export function evaluatorContext(root: string): string[] {
  return imageContext(root, [
    'core',
    'application',
    'adapters',
    'mcp_contract',
    'apps/api',
    'apps/evaluator',
  ]);
}

/** The OCR image's sources (its Dockerfile, pins and handler) by their digest. */
export function ocrReader(repoRoot: string): string {
  const digest = createHash('sha256');
  for (const name of ['Dockerfile', 'requirements.txt', 'handler.py']) {
    const file = path.join(repoRoot, 'packages/apps/ocr', name);
    if (existsSync(file)) digest.update(`${name}\n`).update(readFileSync(file));
  }
  return `ocr-${digest.digest('hex').slice(0, 12)}`;
}

export function rendererReader(repoRoot: string): string {
  const digest = createHash('sha256');
  for (const name of [
    'Dockerfile',
    'requirements.txt',
    'handler.py',
    'convert.py',
    'uno_convert.py',
  ]) {
    digest
      .update(`${name}\n`)
      .update(readFileSync(path.join(repoRoot, 'packages/apps/document-renderer', name)));
  }
  return `office-${digest.digest('hex').slice(0, 12)}`;
}

/**
 * A worker invocation the Lambda service throttled (TooManyRequests: the account's or the
 * function's concurrency full) is asked again, waiting longer each time; the retries the
 * task has for the service's own errors (retryOnServiceExceptions) do not cover it.
 */
/**
 * A worker invocation the model throttled (Bedrock's ThrottlingException, its tokens or
 * requests a minute spent: the worker's own client already retried it, adaptively) is
 * asked again later, waiting longer each time, rather than failing its page, batch or
 * document. What it read before is kept (a page read is not read again).
 */
function modelRetried<T extends LambdaInvoke>(task: T): T {
  task.addRetry({
    errors: ['ThrottlingException', 'ServiceUnavailableException', 'ModelNotReadyException'],
    interval: Duration.seconds(30),
    maxAttempts: 4,
    backoffRate: 2,
    jitterStrategy: JitterType.FULL,
  });
  return task;
}

/**
 * The failure task whose read of the run's record failed on the way (RunReadFailed: a
 * timeout, a throttled call; application/analysis/analysis_store.py) is asked again: read
 * as unreadable, it would write a run that already ended failed from its summary.
 */
function runReadAgain<T extends LambdaInvoke>(task: T): T {
  task.addRetry({
    errors: ['RunReadFailed'],
    interval: Duration.seconds(5),
    maxAttempts: 4,
    backoffRate: 2,
    jitterStrategy: JitterType.FULL,
  });
  return task;
}

function throttledAgain<T extends LambdaInvoke>(task: T): T {
  task.addRetry({
    errors: ['Lambda.TooManyRequestsException'],
    interval: Duration.seconds(2),
    maxAttempts: 6,
    backoffRate: 2,
    jitterStrategy: JitterType.FULL,
  });
  return task;
}

/**
 * An environment without its empty values: a setting unset reads as its default ("") in
 * application/settings.py, and a Lambda's environment is at most 4 KB (the
 * API's reached 4,045 bytes and its deploy was refused).
 */
export function present(environment: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(environment).filter(([, value]) => value !== ''));
}
