import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App, FileSystem, Stack } from 'aws-cdk-lib';
import { Function as Lambda } from 'aws-cdk-lib/aws-lambda';
import { Secret } from 'aws-cdk-lib/aws-secretsmanager';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { afterAll, beforeAll, describe, expect, test } from 'vitest';
import { PASSWORD_PATH } from '../constructs/password-field-encryption.js';
import { PythonFunction, workspaceDependencies } from '../constructs/python-function.js';
import {
  AppStack,
  type AppStackProps,
  LINK_ROUNDS,
  PUBLISH_ROUNDS,
  WEB_ROUNDS,
  WEB_SUMMARY_ROUNDS,
  answererContext,
  ocrReader,
  rendererReader,
  originSecret,
  stewardContext,
} from '../stacks/app-stack.js';
import { DataStack } from '../stacks/data-stack.js';
import { BUTTON_TEXT, PRIMARY_BUTTON } from '../stacks/login-branding.js';
import { EdgeStack, REQUESTS_PER_IP_PER_5_MIN } from '../stacks/edge-stack.js';
import { GraphStack } from '../stacks/graph-stack.js';
import { installNames } from '../stacks/install-names.js';
import { unexplainedWildcards } from './wildcard-grants.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const env = { account: '123456789012', region: 'ap-northeast-2' };

let data: Template;
let graph: Template;
let app: Template;
let configuredApp: Template;
let mcpOffApp: Template;
let rotatingApp: Template;
let edge: Template;
let savedMembershipWrites: string | undefined;

// What only answering a question reads, as an install that sets all of it does.
const ANSWERING = {
  KNORIA_EXPLORE_SQL: '1',
  KNORIA_SQL_FINDINGS: '1',
  KNORIA_NAMED_RULES: '1',
  KNORIA_LEAN_PATHS: '1',
  KNORIA_SECOND_LOOK: '0',
  KNORIA_PARTS_AT_ONCE: '4',
  KNORIA_PARTS_HERE: '1',
};

function withSettings<T>(settings: Record<string, string>, build: () => T): T {
  const saved = Object.keys(settings).map((name) => [name, process.env[name]] as const);
  Object.assign(process.env, settings);
  try {
    return build();
  } finally {
    for (const [name, value] of saved) {
      if (value === undefined) delete process.env[name];
      else process.env[name] = value;
    }
  }
}

function lambdaNamed(name: string, template = app) {
  const matches = Object.entries(template.findResources('AWS::Lambda::Function')).filter(([id]) =>
    id.startsWith(name),
  );
  expect(matches).toHaveLength(1);
  return matches[0];
}

let lanceData: Template;
let retiringData: Template;
let lanceApp: Template;
let vectorData: Template;
let vectorApp: Template;

beforeAll(() => {
  savedMembershipWrites = process.env.KNORIA_MEMBERSHIP_WRITES;
  process.env.KNORIA_MEMBERSHIP_WRITES = '0';
  const web = mkdtempSync(path.join(tmpdir(), 'knoria-web-'));
  writeFileSync(path.join(web, 'index.html'), '<!doctype html>');
  // Skip Lambda bundling: these tests check the template, not the bundle.
  const cdk = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const dataStack = new DataStack(cdk, 'Data', { env });
  const graphStack = new GraphStack(cdk, 'Graph', { env });
  const edgeStack = new EdgeStack(cdk, 'Edge', {
    env: { ...env, region: 'us-east-1' },
    crossRegionReferences: true,
  });
  const props = {
    env,
    crossRegionReferences: true,
    repoRoot,
    table: dataStack.table,
    mcpAuthorization: dataStack.mcpAuthorization,
    mcpSigningKey: dataStack.mcpSigningKey,
    mcpLoginKey: dataStack.mcpLoginKey,
    artifacts: dataStack.artifacts,
    datalake: dataStack.datalake,
    documents: dataStack.documents,
    accessLogs: dataStack.accessLogs,
    copies: dataStack.copies,
    searchCollectionArn: dataStack.searchCollection!.attrArn,
    searchCollectionName: 'knoria-search',
    searchEndpoint: dataStack.searchCollection!.attrCollectionEndpoint,
    names: installNames(undefined, env.region),
    trustedRoles: { 'arn:aws:iam::210987654321:role/Legacy': 'project-legacy' },
    llmModelId: 'global.anthropic.claude-sonnet-5-5',
    questionModels: ['global.anthropic.claude-sonnet-5-5', 'global.anthropic.claude-opus-5-5'],
    graph: {
      vpc: graphStack.vpc,
      clientSecurityGroup: graphStack.clientSecurityGroup,
      endpoint: graphStack.cluster.attrEndpoint,
      clusterResourceId: graphStack.cluster.attrClusterResourceId,
    },
    webAssetPath: web,
    localOrigins: ['http://localhost:4400'],
    remoteMcp: true,
    mcpAllowedOrigins: ['https://browser.example'],
    webAclArn: edgeStack.webAclArn,
  };
  const appStack = new AppStack(cdk, 'App', props);
  // An install with an ID, as a CloudShell one is (KNORIA_INSTALL_ID): main.ts gives it no
  // local origin; its remote MCP is on, as every install's is by default.
  const configured = withSettings(
    {
      ...ANSWERING,
      KNORIA_DOCUMENT_CALCULATIONS: '0',
      KNORIA_DOCUMENT_BEARINGS: '0',
      KNORIA_READ_REFERENCES: '0',
    },
    () =>
      new AppStack(cdk, 'Configured', {
        ...props,
        names: installNames('apne2', env.region),
        localOrigins: [],
        commit: 'evaluation-smoke-commit',
        originCheck: 'report',
        specEngine: 'plan',
        splitQuestions: true,
        fileUploads: true,
        sourceContext: true,
        realtime: true,
        ontopTranslator: Lambda.fromFunctionName(graphStack, 'SmokeTranslator', 'smoke-translator'),
      }),
  );
  // The default install: LanceDB on an S3 Express One Zone directory bucket; and the one
  // Data deploy that keeps the OpenSearch collection while App moves off it.
  const lanceStack = new DataStack(cdk, 'LanceData', {
    env,
    searchBackend: 'lancedb',
    searchBucketName: 'knoria-search--apne2-az3--x-s3',
    searchAzId: 'apne2-az3',
  });
  const retiringStack = new DataStack(cdk, 'RetiringData', {
    env,
    searchBackend: 'lancedb',
    keepOpenSearch: true,
    searchBucketName: 'knoria-search--apne2-az3--x-s3',
    searchAzId: 'apne2-az3',
  });
  const lanceAppStack = new AppStack(cdk, 'LanceApp', {
    ...props,
    table: lanceStack.table,
    mcpAuthorization: lanceStack.mcpAuthorization,
    mcpSigningKey: lanceStack.mcpSigningKey,
    mcpLoginKey: lanceStack.mcpLoginKey,
    artifacts: lanceStack.artifacts,
    datalake: lanceStack.datalake,
    documents: lanceStack.documents,
    accessLogs: lanceStack.accessLogs,
    copies: lanceStack.copies,
    searchBackend: 'lancedb',
    searchCollectionArn: undefined,
    searchEndpoint: undefined,
    searchBucketName: 'knoria-search--apne2-az3--x-s3',
    searchLock: lanceStack.searchLock,
  });
  // The default install: an S3 vector bucket, an index per kind and project in it.
  const vectorStack = new DataStack(cdk, 'VectorData', {
    env,
    searchBackend: 's3vectors',
    searchVectorBucketName: 'knoria-apne2-search',
  });
  const vectorAppStack = new AppStack(cdk, 'VectorApp', {
    ...props,
    table: vectorStack.table,
    mcpAuthorization: vectorStack.mcpAuthorization,
    mcpSigningKey: vectorStack.mcpSigningKey,
    mcpLoginKey: vectorStack.mcpLoginKey,
    artifacts: vectorStack.artifacts,
    datalake: vectorStack.datalake,
    documents: vectorStack.documents,
    accessLogs: vectorStack.accessLogs,
    copies: vectorStack.copies,
    searchBackend: 's3vectors',
    searchCollectionArn: undefined,
    searchEndpoint: undefined,
    searchVectorBucketName: 'knoria-apne2-search',
  });
  // An install that turns its remote MCP off (KNORIA_REMOTE_MCP=0).
  const mcpOff = new AppStack(cdk, 'McpOff', {
    ...props,
    names: installNames('apne3', env.region),
    localOrigins: [],
    remoteMcp: false,
  });
  rotatingApp = Template.fromStack(
    new AppStack(cdk, 'Rotating', { ...props, originCheck: 'report' }),
  );
  data = Template.fromStack(dataStack);
  lanceData = Template.fromStack(lanceStack);
  retiringData = Template.fromStack(retiringStack);
  lanceApp = Template.fromStack(lanceAppStack);
  vectorData = Template.fromStack(vectorStack);
  vectorApp = Template.fromStack(vectorAppStack);
  graph = Template.fromStack(graphStack);
  app = Template.fromStack(appStack);
  configuredApp = Template.fromStack(configured);
  mcpOffApp = Template.fromStack(mcpOff);
  edge = Template.fromStack(edgeStack);
  // Synthesizing the stacks takes a few seconds alone and more than vitest's 10 s hook
  // default when other suites load the machine: a gate red only under load is ignored.
}, 60_000);

afterAll(() => {
  if (savedMembershipWrites === undefined) delete process.env.KNORIA_MEMBERSHIP_WRITES;
  else process.env.KNORIA_MEMBERSHIP_WRITES = savedMembershipWrites;
});

describe('data', () => {
  test('MCP signing keys deny Sign to every principal except the authorization role', () => {
    const keys = Object.values(data.findResources('AWS::KMS::Key')).filter(
      (key) => key.Properties.KeyUsage === 'SIGN_VERIFY',
    );
    expect(keys.length).toBeGreaterThan(0);
    for (const key of keys) {
      const denial = key.Properties.KeyPolicy.Statement.find(
        (statement: { Effect: string; Action: string | string[] }) =>
          statement.Effect === 'Deny' && [statement.Action].flat().includes('kms:Sign'),
      );
      expect(denial).toBeDefined();
      expect(JSON.stringify(denial.Condition.ArnNotEquals['aws:PrincipalArn'])).toContain(
        `Knoria-App-McpAuth-${env.region}`,
      );
    }
  });
  test('search is one NextGen vector collection, encrypted, scaling to zero, no S3 Vectors left', () => {
    data.resourceCountIs('AWS::S3Vectors::VectorBucket', 0);
    data.resourceCountIs('AWS::S3Vectors::Index', 0);
    data.resourceCountIs('AWS::OpenSearchServerless::Collection', 1);
    data.hasResourceProperties('AWS::OpenSearchServerless::Collection', {
      Name: 'knoria-search',
      Type: 'VECTORSEARCH',
      CollectionGroupName: 'knoria-search-group',
    });
    data.hasResourceProperties('AWS::OpenSearchServerless::CollectionGroup', {
      Generation: 'NEXTGEN',
      StandbyReplicas: 'ENABLED',
      CapacityLimits: {
        MinIndexingCapacityInOcu: 0,
        MinSearchCapacityInOcu: 0,
        MaxIndexingCapacityInOcu: 4,
        MaxSearchCapacityInOcu: 4,
      },
    });
    const policies = Object.values(
      data.findResources('AWS::OpenSearchServerless::SecurityPolicy'),
    ).map((p) => ({ type: p.Properties.Type, policy: JSON.parse(p.Properties.Policy) }));
    const encryption = policies.find((p) => p.type === 'encryption');
    expect(encryption?.policy.AWSOwnedKey).toBe(true);
    const network = policies.find((p) => p.type === 'network');
    // SigV4 and the data access policy guard the data API; no dashboards are opened.
    expect(network?.policy).toEqual([
      {
        Rules: [{ ResourceType: 'collection', Resource: ['collection/knoria-search'] }],
        AllowFromPublic: true,
      },
    ]);
  });

  test('every bucket logs its access to the access logs bucket, a prefix each', () => {
    const buckets = data.findResources('AWS::S3::Bucket');
    const [logsId] = Object.entries(buckets).find(
      ([, b]) => b.Metadata?.checkov?.skip?.[0]?.id === 'CKV_AWS_18',
    )!;
    const logs = buckets[logsId];
    expect(logs.DeletionPolicy).toBe('Retain');
    expect(logs.Properties.OwnershipControls.Rules).toEqual([
      { ObjectOwnership: 'BucketOwnerPreferred' },
    ]);
    expect(logs.Properties.BucketEncryption.ServerSideEncryptionConfiguration).toEqual([
      { ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' } },
    ]);
    expect(logs.Properties.LifecycleConfiguration.Rules).toEqual([
      { ExpirationInDays: 90, Status: 'Enabled' },
    ]);
    expect(logs.Properties.LoggingConfiguration).toBeUndefined();
    const prefixes = Object.entries(buckets)
      .filter(([id]) => id !== logsId)
      .map(([, b]) => {
        expect(b.Properties.LoggingConfiguration.DestinationBucketName).toEqual({ Ref: logsId });
        return b.Properties.LoggingConfiguration.LogFilePrefix;
      });
    expect(prefixes.sort()).toEqual(['artifacts/', 'copies/', 'datalake/', 'documents/']);
    // Delivered by the bucket policy, from this account's buckets only; no ACL grant.
    data.hasResourceProperties('AWS::S3::BucketPolicy', {
      Bucket: { Ref: logsId },
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Principal: { Service: 'logging.s3.amazonaws.com' },
            Action: 's3:PutObject',
            Condition: { StringEquals: { 'aws:SourceAccount': '123456789012' } },
          }),
        ]),
      },
    });
    expect(logs.Properties.AccessControl).toBeUndefined();
  });

  test('captured catalogs go to a versioned, retained bucket', () => {
    data.hasResource('AWS::S3::Bucket', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({ VersioningConfiguration: { Status: 'Enabled' } }),
    });
  });

  test('documents live in a versioned bucket of their own whose old versions go after 30 days', () => {
    // A document overwritten or deleted by mistake can be had back for 30 days; one a
    // person deletes loses every version at once (S3DocumentFiles.delete_prefix).
    data.hasResource('AWS::S3::Bucket', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({
        VersioningConfiguration: { Status: 'Enabled' },
        LifecycleConfiguration: {
          Rules: [
            Match.objectLike({
              NoncurrentVersionExpiration: { NoncurrentDays: 30 },
              ExpiredObjectDeleteMarker: true,
              Status: 'Enabled',
            }),
          ],
        },
        CorsConfiguration: {
          CorsRules: [Match.objectLike({ AllowedMethods: ['PUT', 'GET'] })],
        },
      }),
    });
  });

  test('besides documents, only uploads and prepared JSON lose their old versions after they expire', () => {
    // Documents have a rule of their own (above): what a person deletes goes at once. The
    // access logs expire after 90 days (their own test): logs, no data of anyone's.
    const rules = Object.entries(data.findResources('AWS::S3::Bucket'))
      .filter(([id]) => !id.startsWith('Documents') && !id.startsWith('AccessLogs'))
      .flatMap(([, b]) => b.Properties.LifecycleConfiguration?.Rules ?? []);
    const forgetting = rules.filter(
      (r) => r.NoncurrentVersionExpiration || r.NoncurrentVersionExpirationInDays,
    );
    expect(forgetting).toEqual([
      {
        Prefix: 'uploads/',
        ExpirationInDays: 7,
        NoncurrentVersionExpiration: { NoncurrentDays: 30 },
        Status: 'Enabled',
      },
      // An import reads it within 6 days of its preparation (csv_import.PREPARED_USABLE).
      {
        Prefix: 'json-prepared/',
        ExpirationInDays: 7,
        NoncurrentVersionExpiration: { NoncurrentDays: 1 },
        Status: 'Enabled',
      },
    ]);
    // Every rule is scoped to these prefixes: none reaches the rest of the bucket.
    expect(rules.map((r) => r.Prefix)).toEqual(['uploads/', 'json-prepared/']);
    // The import's own bound is short of the expiry by at least a day.
    const usable = readFileSync(
      path.join(repoRoot, 'packages/application/projects/csv_import.py'),
      'utf8',
    ).match(/^PREPARED_USABLE = timedelta\(days=(\d+)\)$/m);
    expect(Number(usable![1])).toBeLessThanOrEqual(7 - 1);
  });

  test('the table is protected and has the user index', () => {
    data.hasResource('AWS::DynamoDB::GlobalTable', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({
        GlobalSecondaryIndexes: [Match.objectLike({ IndexName: 'GSI1' })],
        Replicas: [
          Match.objectLike({
            DeletionProtectionEnabled: true,
            PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
          }),
        ],
      }),
    });
  });
});

test('file writers are opt-in and have a separate import workflow', () => {
  const [, api] = lambdaNamed('Api');
  expect(api.Properties.Environment.Variables.KNORIA_FILE_UPLOADS).toBe('0');
  const [, enabled] = lambdaNamed('Api', configuredApp);
  expect(enabled.Properties.Environment.Variables.KNORIA_FILE_UPLOADS).toBe('1');
  expect(
    enabled.Properties.Environment.Variables.KNORIA_FILE_IMPORT_STATE_MACHINE_ARN,
  ).toBeDefined();
  const machines = app.findResources('AWS::StepFunctions::StateMachine');
  const file = Object.entries(machines).find(([id]) => id.startsWith('FileImport'));
  expect(file).toBeDefined();
  const encoded = JSON.stringify(file![1]);
  expect(encoded).toContain('import_id');
  expect(encoded).toContain('FileRecordFailure');
  expect(encoded).toContain('StartFileAnalysis');
  expect(file![1].Properties.LoggingConfiguration.IncludeExecutionData).toBe(false);
});

describe('app', () => {
  test('the alarms topic is encrypted with a key CloudWatch of this account may use', () => {
    const [topic] = Object.values(
      app.findResources('AWS::SNS::Topic', {
        Properties: { DisplayName: 'Knoria alarms' },
      }),
    );
    const keyId = topic.Properties.KmsMasterKeyId['Fn::GetAtt'][0];
    const key = app.findResources('AWS::KMS::Key')[keyId];
    expect(key.Properties.EnableKeyRotation).toBe(true);
    expect(key.Properties.KeyPolicy.Statement).toContainEqual(
      expect.objectContaining({
        Effect: 'Allow',
        Principal: { Service: 'cloudwatch.amazonaws.com' },
        Action: ['kms:Decrypt', 'kms:GenerateDataKey*'],
        Condition: { StringEquals: { 'aws:SourceAccount': '123456789012' } },
      }),
    );
  });

  test("the alarms topic is published to over TLS only, by this account's alarms", () => {
    const [[topic]] = Object.entries(
      app.findResources('AWS::SNS::Topic', {
        Properties: { DisplayName: 'Knoria alarms' },
      }),
    );
    // The topic's one policy, in place of SNS's default (any principal acting for the account).
    const policies = Object.values(app.findResources('AWS::SNS::TopicPolicy')).filter(
      (p) => JSON.stringify(p.Properties.Topics) === JSON.stringify([{ Ref: topic }]),
    );
    expect(policies).toHaveLength(1);
    const statements = policies[0].Properties.PolicyDocument.Statement;
    expect(statements).toHaveLength(2);
    expect(statements).toContainEqual({
      Sid: 'AllowPublishThroughSSLOnly',
      Effect: 'Deny',
      Principal: '*',
      Action: 'sns:Publish',
      Resource: { Ref: topic },
      Condition: { Bool: { 'aws:SecureTransport': 'false' } },
    });
    const allow = statements.find((s: { Effect: string }) => s.Effect === 'Allow');
    expect(allow).toMatchObject({
      Principal: { Service: 'cloudwatch.amazonaws.com' },
      Action: 'sns:Publish',
      Resource: { Ref: topic },
      Condition: { StringEquals: { 'aws:SourceAccount': '123456789012' } },
    });
    expect(JSON.stringify(allow.Condition.ArnLike['aws:SourceArn'])).toMatch(
      /:cloudwatch:ap-northeast-2:123456789012:alarm:\*/,
    );
  });

  test('every App queue is reached over TLS only', () => {
    for (const template of [app, configuredApp]) {
      const policies = Object.values(template.findResources('AWS::SQS::QueuePolicy'));
      const queues = Object.keys(template.findResources('AWS::SQS::Queue'));
      expect(queues.filter((id) => id.includes('AuditFailures'))).toHaveLength(1);
      for (const queue of queues) {
        const statements = policies
          .filter((p) => JSON.stringify(p.Properties.Queues) === JSON.stringify([{ Ref: queue }]))
          .flatMap((p) => p.Properties.PolicyDocument.Statement);
        expect(statements).toContainEqual({
          Effect: 'Deny',
          Principal: { AWS: '*' },
          Action: 'sqs:*',
          Resource: { 'Fn::GetAtt': [queue, 'Arn'] },
          Condition: { Bool: { 'aws:SecureTransport': 'false' } },
        });
      }
    }
  });

  test('the site bucket and CloudFront log to the access logs bucket', () => {
    app.hasResourceProperties('AWS::S3::Bucket', {
      LoggingConfiguration: {
        DestinationBucketName: { 'Fn::ImportValue': Match.stringLikeRegexp('RefAccessLogs') },
        LogFilePrefix: 'site/',
      },
    });
    app.hasResourceProperties('AWS::CloudFront::Distribution', {
      DistributionConfig: Match.objectLike({
        Logging: Match.objectLike({ Prefix: 'cloudfront/' }),
      }),
    });
  });

  test('every App bucket logs its access to the access logs bucket, a prefix each', () => {
    // The install's App holds the managed connections' bucket beside the site's.
    const prefixes = Object.values(configuredApp.findResources('AWS::S3::Bucket')).map((b) => {
      expect(b.Properties.LoggingConfiguration.DestinationBucketName).toEqual({
        'Fn::ImportValue': expect.stringMatching(/RefAccessLogs/),
      });
      return b.Properties.LoggingConfiguration.LogFilePrefix;
    });
    expect(prefixes.sort()).toEqual(['connections/', 'site/']);
  });

  test('source context is opt-in, waits durably, and submits only pinned analysis IDs', () => {
    const [, api] = lambdaNamed('Api');
    const [, enabled] = lambdaNamed('Api', configuredApp);
    const [, worker] = lambdaNamed('AnalysisWorker');
    expect(api.Properties.Environment.Variables.KNORIA_SOURCE_CONTEXT).toBe('0');
    expect(enabled.Properties.Environment.Variables.KNORIA_SOURCE_CONTEXT).toBe('1');
    expect(
      api.Properties.Environment.Variables.KNORIA_SOURCE_CONTEXT_STATE_MACHINE_ARN,
    ).toBeDefined();
    expect(
      worker.Properties.Environment.Variables.KNORIA_SOURCE_CONTEXT_STATE_MACHINE_ARN,
    ).toBeUndefined();
    const machines = Object.entries(app.findResources('AWS::StepFunctions::StateMachine'));
    const [, machine] = machines.find(([id]) => id.startsWith('SourceContext'))!;
    expect(machine.Properties.StateMachineType ?? 'STANDARD').toBe('STANDARD');
    expect(machine.Properties.LoggingConfiguration.IncludeExecutionData).toBe(false);
    const definition = JSON.stringify(machine.Properties.DefinitionString);
    for (const state of [
      'context_prepare',
      'context_apply',
      'WaitForContextDocuments',
      'WaitForContextSource',
      'StartContextAnalysis',
    ])
      expect(definition).toContain(state);
    expect(definition).toContain('StepFunctions.ExecutionAlreadyExists');
    expect(definition).not.toContain('material_refs');
    expect(definition).not.toContain('bindings');
  });

  test('scanned pages are read for their lines by a container image on arm64', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      PackageType: 'Image',
      Architectures: ['arm64'],
    });
  });

  test('a document is prepared, its batches extracted in parallel, then published', () => {
    const machines = app.findResources('AWS::StepFunctions::StateMachine');
    const definitions = Object.values(machines).map((m) => JSON.stringify(m.Properties));
    const documents = definitions.find((d) => d.includes('document_prepare'));
    expect(documents).toBeDefined();
    for (const action of ['document_extract', 'document_publish', 'document_fail']) {
      expect(documents).toContain(action);
    }
  });

  test('jobs live no longer than the deadlines the API reads assume, and a question is never retried', () => {
    // application/analysis/deadlines.py reads a job past these as stopped for certain.
    const source = readFileSync(
      path.join(repoRoot, 'packages/application/analysis/deadlines.py'),
      'utf8',
    );
    const limit = (name: string) => Number(source.match(new RegExp(`^${name} = (\\d+)`, 'm'))![1]);
    const worker = lambdaNamed('AnalysisWorker');
    expect(worker[1].Properties.Timeout).toBe(limit('WORKER_TIMEOUT_SECONDS'));
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_api.lambda_handler.handler',
      Timeout: limit('API_TIMEOUT_SECONDS'),
    });
    app.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
      FunctionName: { Ref: worker[0] },
      MaximumRetryAttempts: 0,
    });
    const machines = Object.values(app.findResources('AWS::StepFunctions::StateMachine'));
    expect(machines.length).toBeGreaterThanOrEqual(3);
    for (const machine of machines) {
      const definition = JSON.stringify(machine.Properties.DefinitionString);
      const name = definition.includes('CollectionWork')
        ? 'COLLECTION_TIMEOUT_SECONDS'
        : definition.includes('DocumentQueueTake')
          ? 'QUEUE_TURN_TIMEOUT_SECONDS'
          : 'PIPELINE_TIMEOUT_SECONDS';
      expect(definition).toContain(`\\"TimeoutSeconds\\":${limit(name)}`);
    }
  });

  test('projects left deleting are erased again by the operator worker every half hour', () => {
    const [worker] = lambdaNamed('OperatorWorker');
    app.hasResourceProperties('AWS::Events::Rule', {
      ScheduleExpression: 'rate(30 minutes)',
      Targets: Match.arrayWith([
        Match.objectLike({
          Arn: { 'Fn::GetAtt': [worker, 'Arn'] },
          Input: JSON.stringify({ action: 'redrive_erasures' }),
        }),
      ]),
    });
  });

  test('operator dispatch has no application invoke grant and retains its own result environment', () => {
    const [operatorId, operator] = lambdaNamed('OperatorWorker');
    const [workerId, worker] = lambdaNamed('AnalysisWorker');
    expect(operator.Properties.Handler).toBe('knoria_worker.operator_worker.handler');
    expect(operator.Properties.Timeout).toBe(900);
    // Customer role trust is unchanged; only invocation authority is separated here.
    expect(operator.Properties.Role).toEqual(worker.Properties.Role);
    const env = operator.Properties.Environment.Variables;
    expect(env.KNORIA_ARTIFACT_BUCKET).toEqual(
      worker.Properties.Environment.Variables.KNORIA_ARTIFACT_BUCKET,
    );
    expect(env.KNORIA_TRUSTED_ROLES).toEqual(
      worker.Properties.Environment.Variables.KNORIA_TRUSTED_ROLES,
    );
    expect(env.KNORIA_GRAPH_LOADER_FUNCTION_NAME).toEqual(
      worker.Properties.Environment.Variables.KNORIA_GRAPH_LOADER_FUNCTION_NAME,
    );
    expect(env.KNORIA_QUESTION_FUNCTION_NAME).toEqual({ Ref: workerId });
    app.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
      FunctionName: { Ref: operatorId },
      MaximumRetryAttempts: 0,
    });
    const statements = Object.values(app.findResources('AWS::IAM::Policy'))
      .flatMap((policy) => policy.Properties.PolicyDocument.Statement)
      .filter((statement) =>
        [statement.Action]
          .flat()
          .some((action: string) => ['*', 'lambda:*', 'lambda:InvokeFunction'].includes(action)),
      );
    for (const statement of statements) {
      expect(JSON.stringify(statement.Resource)).not.toContain(operatorId);
      expect([statement.Resource].flat()).not.toContain('*');
    }
    const permissions = Object.values(app.findResources('AWS::Lambda::Permission')).filter(
      (permission) => JSON.stringify(permission.Properties.FunctionName).includes(operatorId),
    );
    expect(permissions).toHaveLength(1);
    expect(permissions[0].Properties.Principal).toBe('events.amazonaws.com');
    expect(JSON.stringify(permissions[0].Properties.SourceArn)).toContain('EraseRedrive');
  });

  test.each([false, true])(
    'API and evaluation worker use the same fingerprint settings (configured: %s)',
    (configured) => {
      const template = configured ? configuredApp : app;
      const [, api] = lambdaNamed('ApiFunction', template);
      const [, evaluation] = lambdaNamed('EvaluationWorker', template);
      const source = readFileSync(
        path.join(repoRoot, 'packages/adapters/execution/evaluations.py'),
        'utf8',
      );
      const settings = new Set([
        ...[...source.matchAll(/settings\.(\w+)/g)].map((match) => match[1]),
        'spec_engine',
        'split_questions',
        'llm_model_id',
        'question_models',
        // The answer path (the agent's or the engine's) the API records for a run.
        'agent_chat',
      ]);
      expect(settings.size).toBeGreaterThanOrEqual(9);
      for (const setting of settings) {
        const name = `KNORIA_${setting.toUpperCase()}`;
        expect(evaluation.Properties.Environment.Variables[name], name).toEqual(
          api.Properties.Environment.Variables[name],
        );
      }
      if (configured) {
        expect(evaluation.Properties.Environment.Variables).toMatchObject({
          KNORIA_COMMIT: 'evaluation-smoke-commit',
          KNORIA_SPEC_ENGINE: 'plan',
          KNORIA_SPLIT_QUESTIONS: '1',
          KNORIA_ONTOP_FUNCTION_NAME: expect.anything(),
        });
        expect(
          JSON.stringify(evaluation.Properties.Environment.Variables.KNORIA_ONTOP_FUNCTION_NAME),
        ).toContain('smoke-translator');
      }
    },
  );

  test.each(['KNORIA_DOCUMENT_CALCULATIONS', 'KNORIA_DOCUMENT_BEARINGS', 'KNORIA_READ_REFERENCES'])(
    '%s defaults on and can be disabled on the analysis worker',
    (name) => {
      const setting = (id: string, template: Template) =>
        lambdaNamed(id, template)[1].Properties.Environment.Variables[name];
      expect(setting('AnalysisWorker', app)).toBe('1');
      expect(setting('AnalysisWorker', configuredApp)).toBe('0');
      expect(setting('ApiFunction', app)).toBeUndefined();
    },
  );

  test('what only answering a question reads is set where one is answered, never on the API', () => {
    const answers = [
      'AnalysisWorker',
      'OperatorWorker',
      'EvaluationWorker',
      'ChatQuestionWorker',
      'McpQuestionWorker',
    ];
    const names = Object.keys(ANSWERING);
    const held = (id: string, template: Template) =>
      Object.entries(lambdaNamed(id, template)[1].Properties.Environment.Variables).filter(
        ([name]) => names.includes(name),
      );
    for (const id of answers) {
      expect(Object.fromEntries(held(id, configuredApp)), id).toEqual(ANSWERING);
      // Not set: not sent, so a function's own default is the one there is.
      expect(held(id, app), id).toEqual([]);
    }
    // The API's environment is near Lambda's 4 KB (2026-12-23: refused at 4,147 bytes).
    for (const id of ['ApiFunction', 'JsonPrepareWorker', 'GraphLoader']) {
      expect(held(id, configuredApp), id).toEqual([]);
    }
  });

  test('registered evaluations have a bounded dedicated worker and no asynchronous retries', () => {
    const [id, evaluation] = lambdaNamed('EvaluationWorker');
    const [workerId] = lambdaNamed('AnalysisWorker');
    expect(evaluation.Properties).toMatchObject({
      Handler: 'knoria_evaluation_worker.handler.handler',
      ReservedConcurrentExecutions: 2,
      Timeout: 900,
      MemorySize: 8192,
    });
    expect(id).not.toBe(workerId);
    app.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
      FunctionName: { Ref: id },
      MaximumRetryAttempts: 0,
    });
    const [, api] = lambdaNamed('ApiFunction');
    expect(api.Properties.Environment.Variables.KNORIA_EVALUATION_FUNCTION_NAME).toEqual({
      Ref: id,
    });
  });

  test.each([false, true])(
    'every membership reader declares v1 before writer activation (configured: %s)',
    (configured) => {
      const template = configured ? configuredApp : app;
      const readers = [
        'ApiFunction',
        'AnalysisWorker',
        'OperatorWorker',
        'EvaluationWorker',
        'JsonPrepareWorker',
        'GraphLoader',
        'ChatQuestionWorker',
        'McpQuestionWorker',
        'McpFunction',
      ];
      for (const name of readers) {
        const [, reader] = lambdaNamed(name, template);
        expect(reader.Properties.Environment.Variables.KNORIA_MEMBERSHIP_READER_VERSION, name).toBe(
          '1',
        );
        expect(reader.Properties.Environment.Variables.KNORIA_MEMBERSHIP_WRITES, name).toBe('0');
        // The knowledge search on for questions; meaning links written only once the
        // release a rollback goes to reads them (reader first).
        const variables = reader.Properties.Environment.Variables;
        if (name !== 'McpFunction') {
          expect(variables.KNORIA_KNOWLEDGE_SEARCH, name).toBe('1');
          expect(variables.KNORIA_KNOWLEDGE_SELECTION, name).toBe('all');
          expect(variables.KNORIA_MEANING_WRITES, name).toBe('0');
          expect(variables.KNORIA_JOIN_WRITES, name).toBe('0');
        }
      }
      const runtimes = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'));
      expect(runtimes).toHaveLength(3);
      for (const runtime of runtimes) {
        expect(
          runtime.Properties.EnvironmentVariables.KNORIA_MEMBERSHIP_READER_VERSION,
          runtime.Properties.AgentRuntimeName,
        ).toBe('1');
        expect(runtime.Properties.EnvironmentVariables.KNORIA_MEMBERSHIP_WRITES).toBe('0');
      }
      const [, api] = lambdaNamed('ApiFunction', template);
      expect(api.Properties.Environment.Variables.KNORIA_SPEC_ENGINE).toBe(
        configured ? 'plan' : 'llm',
      );
    },
  );

  test.each(['true', 'yes', 'on', ' 1 ', '', 'TRUE'])(
    'membership synthesis rejects non-protocol write flag %j',
    (value) => {
      const previous = process.env.KNORIA_MEMBERSHIP_WRITES;
      try {
        process.env.KNORIA_MEMBERSHIP_WRITES = value;
        expect(() => new AppStack(new App(), 'BadMembershipFlag', {} as AppStackProps)).toThrow(
          'KNORIA_MEMBERSHIP_WRITES must be exactly 0 or 1',
        );
      } finally {
        if (previous === undefined) delete process.env.KNORIA_MEMBERSHIP_WRITES;
        else process.env.KNORIA_MEMBERSHIP_WRITES = previous;
      }
    },
  );

  test('JSON preparation has a bounded worker of its own, invoked by the API alone', () => {
    const [id, json] = lambdaNamed('JsonPrepareWorker');
    const [workerId, worker] = lambdaNamed('AnalysisWorker');
    expect(json.Properties).toMatchObject({
      Handler: 'knoria_worker.json_worker.handler',
      ReservedConcurrentExecutions: 2,
      Timeout: 900,
      MemorySize: 2048,
      EphemeralStorage: { Size: 4096 },
    });
    expect(id).not.toBe(workerId);
    // A large source's publish writes its version beside 1.6 GB of what it read.
    expect(worker.Properties.MemorySize).toBe(4096);
    expect(json.Properties.Role).toEqual(worker.Properties.Role);
    expect(json.Properties.LoggingConfig.LogGroup).not.toEqual(
      worker.Properties.LoggingConfig.LogGroup,
    );
    app.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
      FunctionName: { Ref: id },
      MaximumRetryAttempts: 0,
      MaximumEventAgeInSeconds: 1200,
    });
    const [, api] = lambdaNamed('ApiFunction');
    expect(api.Properties.Environment.Variables.KNORIA_JSON_FUNCTION_NAME).toEqual({ Ref: id });
    // The settings it prepares with are the API's and the shared worker's.
    for (const name of [
      'KNORIA_TABLE_NAME',
      'KNORIA_ARTIFACT_BUCKET',
      'KNORIA_DATALAKE_BUCKET',
      'KNORIA_CSV_WORKGROUP',
      'KNORIA_CSV_QUERY_OUTPUT',
    ]) {
      expect(json.Properties.Environment.Variables[name], name).toEqual(
        api.Properties.Environment.Variables[name],
      );
    }
    // What it adds to IAM: the API's invoke of it, and the shared role's writes to its logs.
    const naming = Object.entries(app.findResources('AWS::IAM::Policy')).flatMap(([policy, p]) =>
      p.Properties.PolicyDocument.Statement.filter((s: { Resource: unknown }) =>
        JSON.stringify(s.Resource).includes('"JsonPrepareWorker'),
      ).map((s: object) => ({ policy: policy.replace(/[0-9A-F]{8}$/, ''), ...s })),
    );
    expect(naming).toEqual([
      expect.objectContaining({
        policy: 'DbAccessRolePolicy',
        Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
      }),
      {
        policy: 'PrepareJsonFiles',
        Action: 'lambda:InvokeFunction',
        Effect: 'Allow',
        Resource: { 'Fn::GetAtt': [id, 'Arn'] },
      },
    ]);
    const [, invoke] = Object.entries(app.findResources('AWS::IAM::Policy')).find(([policy]) =>
      policy.startsWith('PrepareJsonFiles'),
    )!;
    expect(invoke.Properties.Roles).toEqual([
      { Ref: expect.stringMatching(/^ApiFunctionServiceRole/) },
    ]);
  });

  test("the first-screen chatbot's questions have an ask-only worker of their own, not the remote MCP's", () => {
    const [id, chat] = lambdaNamed('ChatQuestionWorker');
    const [mcpId, mcp] = lambdaNamed('McpQuestionWorker');
    const [workerId, worker] = lambdaNamed('AnalysisWorker');
    expect(chat.Properties).toMatchObject({
      Handler: 'knoria_worker.question_worker.handler',
      ReservedConcurrentExecutions: 20,
      Timeout: 900,
      MemorySize: 2048,
      TracingConfig: { Mode: 'Active' },
    });
    expect(chat.Properties.Role).toEqual(worker.Properties.Role);
    expect(chat.Properties.Environment.Variables).toEqual(mcp.Properties.Environment.Variables);
    expect(chat.Properties.Environment.Variables.KNORIA_QUESTION_FUNCTION_NAME).toEqual({
      Ref: workerId,
    });
    const logs = new Set(
      [chat, mcp, worker].map((f) => JSON.stringify(f.Properties.LoggingConfig.LogGroup)),
    );
    expect(logs.size).toBe(3);
    for (const fn of [id, mcpId]) {
      app.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
        FunctionName: { Ref: fn },
        MaximumRetryAttempts: 0,
        MaximumEventAgeInSeconds: 900,
      });
    }
    // An event either worker drops unrun (throttled past its age) is alarmed.
    const alarms = Object.values(app.findResources('AWS::CloudWatch::Alarm')).filter(
      (a) => a.Properties.MetricName === 'AsyncEventsDropped',
    );
    expect(alarms.map((a) => a.Properties.Dimensions[0].Value.Ref).sort()).toEqual(
      [id, mcpId, lambdaNamed('OperatorWorker')[0]].sort(),
    );
    // What it adds to IAM: the answerer's invoke of it, and the shared role's writes to
    // its logs. The remote MCP's role still invokes only its own question worker.
    const naming = Object.entries(app.findResources('AWS::IAM::Policy')).flatMap(([policy, p]) =>
      p.Properties.PolicyDocument.Statement.filter((s: { Resource: unknown }) =>
        JSON.stringify(s.Resource).includes('"ChatQuestion'),
      ).map((s: object) => ({ policy: policy.replace(/[0-9A-F]{8}$/, ''), ...s })),
    );
    expect(naming).toEqual([
      expect.objectContaining({
        policy: 'DbAccessRolePolicy',
        Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
      }),
      expect.objectContaining({
        policy: expect.stringMatching(/^AnswererExecutionRole/),
        Action: 'lambda:InvokeFunction',
        Resource: { 'Fn::GetAtt': [id, 'Arn'] },
      }),
    ]);
  });

  test('the reserved concurrency in all leaves the account its unreserved 100', () => {
    const reserved = Object.values(app.findResources('AWS::Lambda::Function')).map(
      (f) => f.Properties.ReservedConcurrentExecutions ?? 0,
    );
    // API 50, chatbot questions 20, MCP 5, MCP questions 4, evaluation 2, JSON 2,
    // Office rendering 4: the account needs a concurrency limit of at least 200, including the isolated MCP authority and management functions.
    expect(reserved.reduce((a, b) => a + b, 0)).toBe(100);
  });

  test('the user pool cannot be deleted with the stack by mistake', () => {
    app.hasResourceProperties('AWS::Cognito::UserPool', { DeletionProtection: 'ACTIVE' });
  });

  test('the hosted sign-in is Managed Login in the app palette, with no logo', () => {
    app.hasResourceProperties('AWS::Cognito::UserPoolDomain', { ManagedLoginVersion: 2 });
    app.hasResourceProperties('AWS::Cognito::ManagedLoginBranding', {
      UseCognitoProvidedValues: false,
      Assets: [],
      Settings: Match.objectLike({
        categories: Match.objectLike({ global: Match.objectLike({ colorSchemeMode: 'DARK' }) }),
        components: Match.objectLike({
          pageBackground: Match.objectLike({ darkMode: { color: '0b1216ff' } }),
          form: Match.objectLike({ logo: Match.objectLike({ enabled: false }) }),
        }),
      }),
    });
  });

  test("the hosted sign-in's primary button reads at WCAG AA in every state, on either text colour", () => {
    const [branding] = Object.values(app.findResources('AWS::Cognito::ManagedLoginBranding'));
    const button = branding.Properties.Settings.components.primaryButton;
    expect(button.darkMode).toEqual(PRIMARY_BUTTON);
    expect(button.lightMode).toEqual(PRIMARY_BUTTON);
    expect(button.darkMode.defaults).toEqual({
      backgroundColor: '9dc9d4ff',
      textColor: '0b1216ff',
    });
    // Cognito refuses a text colour for the disabled state (UnknownProperty).
    expect(button.darkMode.disabled).not.toHaveProperty('textColor');
    for (const [state, colours] of Object.entries(PRIMARY_BUTTON)) {
      const texts = 'textColor' in colours ? [colours.textColor, ...BUTTON_TEXT] : BUTTON_TEXT;
      for (const text of texts) {
        expect(contrast(colours.backgroundColor, text), `${state} ${text}`).toBeGreaterThanOrEqual(
          4.5,
        );
      }
    }
  });

  test('the existing web sign-in keeps its pool, client and domain', async () => {
    // The MCP resource and client are additional identities, checked separately below.
    // The existing pool, web client and domain must keep their logical IDs and settings.
    const identity = Object.fromEntries(
      Object.entries(app.toJSON().Resources as Record<string, { Type: string }>).filter(
        ([id, r]) =>
          r.Type.startsWith('AWS::Cognito::') &&
          r.Type !== 'AWS::Cognito::ManagedLoginBranding' &&
          !id.startsWith('Mcp'),
      ),
    );
    expect(
      Object.values(identity)
        .map((r) => r.Type)
        .sort(),
    ).toEqual([
      'AWS::Cognito::UserPool',
      'AWS::Cognito::UserPoolClient',
      'AWS::Cognito::UserPoolDomain',
    ]);
    await expect(JSON.stringify(identity, null, 2) + '\n').toMatchFileSnapshot(
      './__snapshots__/cognito-identity.snap',
    );
  });

  test('MCP has its own narrow role and invokes only the question-only worker', () => {
    const [apiId, api] = lambdaNamed('ApiFunction');
    const [mcpId, mcp] = lambdaNamed('McpFunction');
    const variables = mcp.Properties.Environment.Variables;
    expect(mcp.Properties.Role).not.toEqual(api.Properties.Role);
    expect(JSON.stringify(mcp.Properties.Role)).toContain('McpExecutionRole');
    expect(mcp.Properties.Handler).toBe('knoria_mcp.lambda_handler.handler');
    expect(mcp.Properties.Timeout).toBe(28);
    expect(mcp.Properties.ReservedConcurrentExecutions).toBe(5);
    for (const name of [
      'KNORIA_AUTH_MODE',
      'KNORIA_TABLE_NAME',
      'KNORIA_ARTIFACT_BUCKET',
      'KNORIA_DOCUMENT_BUCKET',
      'KNORIA_STOP_QUESTIONS',
      'KNORIA_ORIGIN_CHECK',
    ]) {
      expect(variables[name], name).toEqual(api.Properties.Environment.Variables[name]);
    }
    const clients = app.findResources('AWS::Cognito::UserPoolClient');
    expect(Object.keys(clients)).toHaveLength(2);
    const mcpClientId = Object.keys(clients).find((id) =>
      id.startsWith('McpAuthorizationLoginClient'),
    )!;
    expect(variables.KNORIA_MCP_CLIENT_ID).toBeUndefined();
    expect(JSON.stringify(variables.KNORIA_MCP_SIGNING_KIDS)).toContain('McpSigningKey');
    expect(variables.KNORIA_MCP_SCOPE).toBe('mcp:access');
    const client = clients[mcpClientId].Properties;
    expect(client.AllowedOAuthFlows).toEqual(['code']);
    expect(client.AllowedOAuthScopes).toEqual(['openid']);
    expect(client.GenerateSecret).toBe(true);
    expect(client.CallbackURLs).toHaveLength(1);
    expect(JSON.stringify(client.CallbackURLs[0])).toContain('/oauth/mcp/callback');
    expect(variables.KNORIA_MCP_ALLOWED_ORIGINS).toBe('https://browser.example');
    expect(variables.KNORIA_SOURCE_FUNCTION_NAME).toBeUndefined();
    expect(variables.KNORIA_GRAPH_READER_FUNCTION_NAME).toBeUndefined();
    const [questionWorkerId, questionWorker] = lambdaNamed('McpQuestionWorker');
    const [mainWorkerId, mainWorker] = lambdaNamed('AnalysisWorker');
    expect(variables.KNORIA_QUESTION_FUNCTION_NAME).toEqual({ Ref: questionWorkerId });
    expect(questionWorker.Properties.Role).toEqual(mainWorker.Properties.Role);
    expect(questionWorker.Properties.Handler).toBe('knoria_worker.question_worker.handler');
    expect(questionWorker.Properties.Timeout).toBe(900);
    expect(questionWorker.Properties.ReservedConcurrentExecutions).toBe(4);
    expect(questionWorker.Properties.Environment.Variables.KNORIA_QUESTION_FUNCTION_NAME).toEqual({
      Ref: mainWorkerId,
    });
    const integrations = Object.values(app.findResources('AWS::ApiGatewayV2::Integration'));
    expect(
      integrations.some((i) => JSON.stringify(i.Properties.IntegrationUri).includes(mcpId)),
    ).toBe(true);
    expect(
      integrations.some((i) => JSON.stringify(i.Properties.IntegrationUri).includes(apiId)),
    ).toBe(true);
    for (const name of ['McpUrl', 'McpClientId', 'McpIssuer', 'McpScope']) {
      expect(app.toJSON().Outputs[name]).toBeDefined();
    }
  });

  test('the web API has no OAuth state writes and invokes only explicit management commands', () => {
    const statements = Object.values(app.findResources('AWS::IAM::Policy'))
      .filter((policy) =>
        JSON.stringify(policy.Properties.Roles).includes('ApiFunctionServiceRole'),
      )
      .flatMap((policy) => policy.Properties.PolicyDocument.Statement);
    const state = statements.filter((statement: { Action: string | string[] }) =>
      [statement.Action].flat().some((action) => action.startsWith('dynamodb:')),
    );
    expect(JSON.stringify(state)).not.toContain('McpAuthorization');
    const [, api] = lambdaNamed('ApiFunction');
    expect(
      JSON.stringify(api.Properties.Environment.Variables.KNORIA_MCP_MANAGEMENT_FUNCTION_NAME),
    ).toContain('McpAuthorizationManagement');
    expect(api.Properties.Environment.Variables.KNORIA_MCP_AUTH_TABLE_NAME).toBeUndefined();
    expect(
      JSON.stringify(
        statements.filter((statement: { Action: string | string[] }) =>
          [statement.Action].flat().includes('lambda:InvokeFunction'),
        ),
      ),
    ).not.toContain('McpAuthorizationFunction');
    const [, management] = lambdaNamed('McpAuthorizationManagement');
    expect(management.Properties.Handler).toBe('knoria_mcp.oauth_management.handler');
    expect(management.Properties.ReservedConcurrentExecutions).toBe(2);
    expect(management.Properties.Environment.Variables.KNORIA_ORIGIN_SECRET).toBeUndefined();
    const [, authority] = lambdaNamed('McpAuthorizationFunction');
    expect(authority.Properties.Environment.Variables.KNORIA_MCP_CIMD_HOSTS).toBe('[]');
    expect(
      statements.some(
        (statement: { Action: string | string[]; Resource: unknown }) =>
          [statement.Action].flat().includes('lambda:InvokeFunction') &&
          JSON.stringify(statement.Resource).includes('McpAuthorizationManagement'),
      ),
    ).toBe(true);
  });

  test('the MCP endpoint has the CPU a cold start needs within a client tool-listing timeout', () => {
    const [, mcp] = lambdaNamed('McpFunction');
    expect(mcp.Properties.MemorySize).toBe(2048);
  });

  test('every MCP authorization process that reads settings gets the Cognito settings they require', () => {
    // application.settings refuses to start in cognito mode without region, pool and client
    // (without the client, all three returned 500).
    for (const name of [
      'McpAuthorizationFunction',
      'McpAuthorizationManagement',
      'McpAuthorizationIdentitySync',
    ]) {
      const variables = lambdaNamed(name)[1].Properties.Environment.Variables;
      expect(variables.KNORIA_AUTH_MODE).toBe('cognito');
      for (const key of [
        'KNORIA_COGNITO_REGION',
        'KNORIA_COGNITO_USER_POOL_ID',
        'KNORIA_COGNITO_CLIENT_ID',
      ]) {
        expect(variables[key], `${name} ${key}`).toBeTruthy();
      }
    }
    for (const [id, fn] of Object.entries(app.findResources('AWS::Lambda::Function'))) {
      const variables = fn.Properties.Environment?.Variables ?? {};
      if (variables.KNORIA_COGNITO_USER_POOL_ID && variables.KNORIA_AUTH_MODE !== 'dev') {
        expect(variables.KNORIA_COGNITO_CLIENT_ID, `${id} KNORIA_COGNITO_CLIENT_ID`).toBeTruthy();
        expect(variables.KNORIA_COGNITO_REGION, `${id} KNORIA_COGNITO_REGION`).toBeTruthy();
      }
    }
  });

  test('a password needs at least eight characters of four kinds; a temporary one lapses when the invitation says', () => {
    const [pool] = Object.values(app.findResources('AWS::Cognito::UserPool'));
    const policy = pool.Properties.Policies.PasswordPolicy;
    expect(policy).toEqual({
      MinimumLength: 8,
      RequireLowercase: true,
      RequireUppercase: true,
      RequireNumbers: true,
      RequireSymbols: true,
      TemporaryPasswordValidityDays: 7,
    });
    const invitation = JSON.stringify(
      pool.Properties.AdminCreateUserConfig.InviteMessageTemplate.EmailMessage,
    );
    expect(invitation).toContain(
      `임시 비밀번호는 ${policy.TemporaryPasswordValidityDays}일 뒤 만료`,
    );
    expect(invitation).toContain(`expires in ${policy.TemporaryPasswordValidityDays} days`);
    // A CloudShell install's first sign-in is made with this temporary password, so it passes.
    const install = readFileSync(path.join(repoRoot, 'scripts/cloudshell/install.sh'), 'utf8');
    const temporary = /^TEMP_PASSWORD="([^"]+)"$/m.exec(install)![1];
    expect(temporary.length).toBeGreaterThanOrEqual(policy.MinimumLength);
    for (const kind of [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/]) expect(temporary).toMatch(kind);
  });

  test('sign-ins are watched for threats on the Plus plan, audit only to begin with', () => {
    const [pool] = Object.values(app.findResources('AWS::Cognito::UserPool'));
    expect(pool.Properties.UserPoolTier).toBe('PLUS');
    expect(pool.Properties.UserPoolAddOns).toEqual({ AdvancedSecurityMode: 'AUDIT' });
    // Why audit only, for cdk-nag's COG3 (which asks for full function), with AWS's page.
    const [cog3] = pool.Metadata.cdk_nag.rules_to_suppress;
    expect(cog3.id).toBe('AwsSolutions-COG3');
    expect(cog3.reason).toContain('https://docs.aws.amazon.com/cognito/');
  });

  test('users are created by administrators and sign in with a username or email', () => {
    app.hasResourceProperties('AWS::Cognito::UserPool', {
      AdminCreateUserConfig: { AllowAdminCreateUserOnly: true },
      AliasAttributes: ['email'],
      UsernameAttributes: Match.absent(),
      UsernameConfiguration: { CaseSensitive: false },
    });
  });

  test("the API's stage writes an access log that holds no query string, header or body", () => {
    const [stage] = Object.values(app.findResources('AWS::ApiGatewayV2::Stage')).filter(
      (r) => r.Properties.StageName === '$default',
    );
    const format = JSON.parse(stage.Properties.AccessLogSettings.Format);
    expect(Object.keys(format)).toContain('ip');
    expect(stage.Properties.AccessLogSettings.Format).not.toMatch(
      /querystring|header|requestBody|authorizer/i,
    );
    app.hasResourceProperties('AWS::Logs::LogGroup', { RetentionInDays: 30 });
  });

  test('the API runs on Python 3.14 arm64 with Cognito auth', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Runtime: 'python3.14',
      Architectures: ['arm64'],
      Handler: 'knoria_api.lambda_handler.handler',
      Environment: {
        Variables: Match.objectLike({
          KNORIA_AUTH_MODE: 'cognito',
          KNORIA_COGNITO_USER_POOL_ID: Match.anyValue(),
          KNORIA_COGNITO_CLIENT_ID: Match.anyValue(),
          KNORIA_TABLE_NAME: Match.anyValue(),
        }),
      },
    });
  });

  test('the answer path has one compiler: no switch or shadow of it in the environment', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Environment: {
        Variables: Match.objectLike({
          KNORIA_PLAN_SHADOW: Match.absent(),
          KNORIA_PLAN_SHAPES: Match.absent(),
        }),
      },
    });
  });

  test("the erasure sweep erases again what an owner's deletion left, unless local.env says otherwise", () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Environment: { Variables: Match.objectLike({ KNORIA_ERASE_REDRIVE: 'on' }) },
    });
  });

  test("a deleted project's failed erasure is alarmed from the Knoria metric", () => {
    app.hasResourceProperties('AWS::CloudWatch::Alarm', {
      Namespace: 'Knoria',
      MetricName: 'ProjectEraseFailed',
      Statistic: 'Sum',
      Period: 3600,
      Threshold: 1,
    });
  });

  test('the models a question may be picked to answer with are granted to the worker and the answerer alone', () => {
    const profile = (model: string) =>
      `arn:aws:bedrock:ap-northeast-2:123456789012:inference-profile/${model}`;
    const policies = Object.entries(app.findResources('AWS::IAM::Policy'));
    const resourcesOf = (id: string) =>
      policies
        .filter(([name]) => name.startsWith(id))
        .flatMap(([, p]) => p.Properties.PolicyDocument.Statement)
        .flatMap((s: { Resource: unknown }) => [s.Resource].flat());
    // The default, to the API and the worker, as before.
    expect(resourcesOf('InvokeModel')).toEqual([
      profile('global.anthropic.claude-sonnet-5-5'),
      'arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5',
    ]);
    // The other, to the worker alone: the API answers no question itself.
    const [[, picked]] = policies.filter(([name]) => name.startsWith('InvokeQuestionModels'));
    expect(JSON.stringify(picked.Properties.Roles)).toContain('text2sql-api-role');
    expect(picked.Properties.Roles).toHaveLength(1);
    expect(resourcesOf('InvokeQuestionModels')).toEqual([
      profile('global.anthropic.claude-opus-5-5'),
      'arn:aws:bedrock:*::foundation-model/anthropic.claude-opus-5-5',
    ]);
    // The opt-in orchestrator can call only the same Claude question models, and the Nova
    // embeddings of agent chat's semantic document search (that one model's ARN, no other).
    const invoking = policies
      .filter(([, p]) => JSON.stringify(p.Properties.Roles).includes('AnswererExecutionRole'))
      .flatMap(([, p]) => p.Properties.PolicyDocument.Statement)
      .filter((s: { Action: string | string[] }) =>
        [s.Action].flat().includes('bedrock:InvokeModel'),
      );
    expect(invoking).toHaveLength(2);
    const embeddings = invoking.filter((s: { Resource: unknown }) =>
      JSON.stringify(s.Resource).includes('nova'),
    );
    expect(embeddings).toHaveLength(1);
    expect(embeddings[0].Action).toBe('bedrock:InvokeModel');
    expect(JSON.stringify(embeddings[0].Resource)).toBe(
      JSON.stringify({
        'Fn::Join': [
          '',
          [
            'arn:',
            { Ref: 'AWS::Partition' },
            ':bedrock:us-east-1::foundation-model/amazon.nova-2-multimodal-embeddings-v1:0',
          ],
        ],
      }),
    );
    const answerer = invoking.filter((s: unknown) => !embeddings.includes(s));
    expect(answerer[0].Resource).toEqual([
      profile('global.anthropic.claude-sonnet-5-5'),
      'arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5',
      profile('global.anthropic.claude-opus-5-5'),
      'arn:aws:bedrock:*::foundation-model/anthropic.claude-opus-5-5',
    ]);
    expect([answerer[0].Action].flat()).toEqual([
      'bedrock:InvokeModel',
      'bedrock:InvokeModelWithResponseStream',
    ]);
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Environment: {
        Variables: Match.objectLike({
          KNORIA_QUESTION_MODELS:
            'global.anthropic.claude-sonnet-5-5,global.anthropic.claude-opus-5-5',
          KNORIA_STOP_QUESTIONS: '0',
        }),
      },
    });
  });

  test('questions are not split unless local.env turns it on', () => {
    for (const handler of [
      'knoria_api.lambda_handler.handler',
      'knoria_worker.analysis_worker.handler',
    ]) {
      app.hasResourceProperties('AWS::Lambda::Function', {
        Handler: handler,
        Environment: { Variables: Match.objectLike({ KNORIA_SPLIT_QUESTIONS: '0' }) },
      });
    }
  });

  test('CloudFront sends /api/* to the API uncached and never rewrites API errors', () => {
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const config = distribution.Properties.DistributionConfig;
    expect(config.CustomErrorResponses).toBeUndefined();
    const oauthPaths = ['/oauth/mcp/*', '/.well-known/oauth-authorization-server'];
    const oauth = config.CacheBehaviors.filter((b: { PathPattern: string }) =>
      oauthPaths.includes(b.PathPattern),
    );
    expect(oauth).toHaveLength(2);
    for (const behavior of oauth) {
      expect(behavior.CachePolicyId).toBe('4135ea2d-6df8-44a3-9df3-4b5a84be39ad');
      expect(behavior.FunctionAssociations).toBeUndefined();
      expect(JSON.stringify(behavior.OriginRequestPolicyId)).toContain(
        'McpAuthorizationOriginRequest',
      );
    }
    expect(
      config.CacheBehaviors.filter(
        (b: { PathPattern: string }) => !oauthPaths.includes(b.PathPattern),
      ),
    ).toEqual([
      expect.objectContaining({
        PathPattern: '/api/*',
        AllowedMethods: expect.arrayContaining(['POST', 'DELETE']),
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad', // Managed-CachingDisabled
      }),
      expect.objectContaining({
        PathPattern: '/steward/*',
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad',
        FunctionAssociations: [expect.objectContaining({ EventType: 'viewer-request' })],
      }),
      expect.objectContaining({
        PathPattern: '/answerer/*',
        AllowedMethods: expect.arrayContaining(['POST']),
        ViewerProtocolPolicy: 'https-only',
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad',
        FunctionAssociations: [expect.objectContaining({ EventType: 'viewer-request' })],
      }),
      expect.objectContaining({
        PathPattern: '/evaluator/*',
        AllowedMethods: expect.arrayContaining(['POST']),
        ViewerProtocolPolicy: 'https-only',
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad',
        FunctionAssociations: [expect.objectContaining({ EventType: 'viewer-request' })],
      }),
      expect.objectContaining({
        PathPattern: '/.well-known/oauth-protected-resource/*',
        AllowedMethods: ['GET', 'HEAD', 'OPTIONS'],
        ViewerProtocolPolicy: 'https-only',
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad',
        TargetOriginId: config.CacheBehaviors[0].TargetOriginId,
      }),
    ]);
  });

  test("the connection start path is the API's behavior, first, with the password field encrypted", () => {
    const [distribution] = Object.values(
      configuredApp.findResources('AWS::CloudFront::Distribution'),
    );
    const config = distribution.Properties.DistributionConfig;
    const [start, api] = config.CacheBehaviors;
    // Ahead of /api/*: CloudFront takes the first pattern a path matches.
    expect([start.PathPattern, api.PathPattern]).toEqual([PASSWORD_PATH, '/api/*']);
    const [configId] = Object.keys(
      configuredApp.findResources('AWS::CloudFront::FieldLevelEncryptionConfig'),
    );
    expect(start.FieldLevelEncryptionId).toEqual({ 'Fn::GetAtt': [configId, 'Id'] });
    expect(
      config.CacheBehaviors.filter(
        (b: { FieldLevelEncryptionId?: unknown }) => b.FieldLevelEncryptionId,
      ),
    ).toHaveLength(1);
    // The API's behavior otherwise: its origin (with the origin secret), policies, headers.
    const without = (behavior: Record<string, unknown>, ...keys: string[]) =>
      Object.fromEntries(Object.entries(behavior).filter(([key]) => !keys.includes(key)));
    expect(without(start, 'PathPattern', 'FieldLevelEncryptionId')).toEqual(
      without(api, 'PathPattern'),
    );
    // What CloudFront asks of a behavior with field-level encryption: HTTPS to the viewer
    // and to the origin, and every method.
    expect(start.ViewerProtocolPolicy).toBe('https-only');
    expect([...start.AllowedMethods].sort()).toEqual(
      ['DELETE', 'GET', 'HEAD', 'OPTIONS', 'PATCH', 'POST', 'PUT'].sort(),
    );
    const origin = config.Origins.find((o: { Id: string }) => o.Id === start.TargetOriginId);
    expect(origin.CustomOriginConfig.OriginProtocolPolicy).toBe('https-only');
    expect(JSON.stringify(origin.DomainName)).toContain('execute-api');
    // No install ID (the laptop's release path): no connections, nothing to encrypt.
    expect(app.findResources('AWS::CloudFront::FieldLevelEncryptionConfig')).toEqual({});
    expect(app.findResources('AWS::CloudFront::FieldLevelEncryptionProfile')).toEqual({});
  });

  test('the password keys decrypt for the provisioner alone, in their policies and in IAM', () => {
    const keys = Object.entries(configuredApp.findResources('AWS::KMS::Key')).filter(
      ([, key]) =>
        key.Properties.KeySpec === 'RSA_2048' && key.Properties.KeyUsage === 'ENCRYPT_DECRYPT',
    );
    expect(keys).toHaveLength(1);
    const [[keyId, key]] = keys;
    const [provisioner] = Object.keys(configuredApp.findResources('AWS::IAM::Role')).filter((id) =>
      id.startsWith('ManagedConnectionsProvisionerServiceRole'),
    );
    expect(key.Properties.KeyPolicy.Statement).toContainEqual(
      expect.objectContaining({
        Effect: 'Deny',
        Principal: { AWS: '*' },
        Action: ['kms:Decrypt', 'kms:ReEncrypt*'],
        Condition: {
          ArnNotEquals: { 'aws:PrincipalArn': { 'Fn::GetAtt': [provisioner, 'Arn'] } },
        },
      }),
    );
    // Nor does IAM grant any other role a decrypt on it, or any action on "*" of KMS's.
    const granting = Object.values(configuredApp.findResources('AWS::IAM::Policy')).filter((p) =>
      (p.Properties.PolicyDocument.Statement as { Action: string | string[]; Resource: unknown }[])
        .filter((s) =>
          [s.Action].flat().some((a) => a.startsWith('kms:') && a !== 'kms:GetPublicKey'),
        )
        .some((s) => JSON.stringify(s.Resource).includes(keyId)),
    );
    expect(granting.map((p) => p.Properties.Roles)).toEqual([[{ Ref: provisioner }]]);
    const [fn] = Object.values(configuredApp.findResources('AWS::Lambda::Function')).filter(
      (f) => f.Properties.Handler === 'knoria_worker.connection_provisioner.handler',
    );
    expect(fn.Properties.Environment.Variables).toMatchObject({
      KNORIA_PASSWORD_PROVIDER: 'knoria-connections',
      KNORIA_PASSWORD_KEYS: {
        'Fn::Join': ['', ['knoria-apne2-conn-password-1=', { 'Fn::GetAtt': [keyId, 'Arn'] }]],
      },
    });
  });

  test('/answerer/* reaches AgentCore as its own path, read within the heartbeat', () => {
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const config = distribution.Properties.DistributionConfig;
    const route = config.CacheBehaviors.find(
      (b: { PathPattern: string }) => b.PathPattern === '/answerer/*',
    );
    const origin = config.Origins.find((o: { Id: string }) => o.Id === route.TargetOriginId);
    expect(origin.DomainName).toBe('bedrock-agentcore.ap-northeast-2.amazonaws.com');
    expect(origin.CustomOriginConfig.OriginReadTimeout).toBe(60);
    // No origin secret: the runtime checks the Cognito token itself (and again in its code).
    expect(origin.OriginCustomHeaders).toBeUndefined();
    const [fnId] = route.FunctionAssociations[0].FunctionARN['Fn::GetAtt'];
    const code = app.toJSON().Resources[fnId].Properties.FunctionCode as string;
    expect(code).toContain("request.uri.replace(/^\\/answerer/, '')");
  });

  function runtimeNamed(name: string) {
    const found = Object.entries(app.findResources('AWS::BedrockAgentCore::Runtime')).find(
      ([, r]) => r.Properties.AgentRuntimeName === name,
    );
    expect(found).toBeDefined();
    return found!;
  }

  // The statements of the policies attached to a role whose logical id starts with `role`.
  function statementsOf(role: string) {
    return Object.values(app.findResources('AWS::IAM::Policy'))
      .filter((p) => JSON.stringify(p.Properties.Roles).includes(role))
      .flatMap(
        (p) =>
          p.Properties.PolicyDocument.Statement as {
            Action: string | string[];
            Resource: unknown;
          }[],
      );
  }

  test('the answerer runs on AgentCore beside the steward, admitting the same web client', () => {
    const [, steward] = runtimeNamed('knoria_steward');
    const [, answerer] = runtimeNamed('knoria_answerer');
    const props = answerer.Properties;
    expect(props.NetworkConfiguration).toEqual({ NetworkMode: 'PUBLIC' });
    const jwt = props.AuthorizerConfiguration.CustomJWTAuthorizer;
    expect(jwt.AllowedClients).toHaveLength(1);
    expect(props.AuthorizerConfiguration).toEqual(steward.Properties.AuthorizerConfiguration);
    expect(props.RequestHeaderConfiguration).toEqual({
      RequestHeaderAllowlist: ['Authorization'],
    });
    // The API's and the worker's settings, and the worker it runs every query in.
    const variables = props.EnvironmentVariables;
    for (const [name, value] of Object.entries(steward.Properties.EnvironmentVariables)) {
      if (
        [
          'KNORIA_QUESTION_FUNCTION_NAME',
          'KNORIA_GRAPH_READER_FUNCTION_NAME',
          'KNORIA_ONTOP_FUNCTION_NAME',
        ].includes(name)
      )
        continue;
      expect(variables[name]).toEqual(value);
    }
    const worker = lambdaNamed('ChatQuestionWorker');
    expect(variables.KNORIA_QUESTION_FUNCTION_NAME).toEqual({ Ref: worker[0] });
    expect(variables.KNORIA_GRAPH_READER_FUNCTION_NAME).toBeUndefined();
    // It never reaches a customer account itself: no source worker, no trusted roles.
    expect(variables.KNORIA_SOURCE_FUNCTION_NAME).toBeUndefined();
    expect(variables.KNORIA_TRUSTED_ROLES).toBeUndefined();
  });

  // The answerer's statements, in every policy of its role.
  function answererStatements() {
    return Object.entries(app.findResources('AWS::IAM::Policy'))
      .filter(([, p]) => JSON.stringify(p.Properties.Roles).includes('AnswererExecutionRole'))
      .flatMap(
        ([, p]) =>
          p.Properties.PolicyDocument.Statement as {
            Action: string | string[];
            Resource: unknown;
          }[],
      );
  }
  const resourcesOf = (
    statements: { Action: string | string[]; Resource: unknown }[],
    action: string,
  ) =>
    statements
      .filter((s) => [s.Action].flat().includes(action))
      .flatMap((s) => [s.Resource].flat())
      .map((r) => JSON.stringify(r));

  test("the answerer uses its own role and invokes only the chatbot's ask-only question worker", () => {
    const [, answerer] = runtimeNamed('knoria_answerer');
    const role = JSON.stringify(answerer.Properties.RoleArn);
    expect(role).not.toContain('text2sql-api-role');
    expect(role).toContain('AnswererExecutionRole');
    const statements = answererStatements();
    const actions = statements.flatMap((s) => [s.Action].flat());
    expect(actions.filter((a) => a.startsWith('sts:'))).toEqual([]);
    expect(actions.filter((a) => /^(athena|glue):/.test(a))).toEqual([]);
    // Not the remote MCP's question worker: external agents keep their concurrency.
    expect(resourcesOf(statements, 'lambda:InvokeFunction')).toEqual([
      JSON.stringify({ 'Fn::GetAtt': [lambdaNamed('ChatQuestionWorker')[0], 'Arn'] }),
    ]);
    // It writes and deletes only a question's body.
    const writes = [
      ...resourcesOf(statements, 's3:PutObject'),
      ...resourcesOf(statements, 's3:DeleteObject'),
    ];
    expect(new Set(writes).size).toBe(1);
    for (const resource of writes) expect(resource).toMatch(/\/projects\/\*\/questions\/\*"/);
    // The question models, and the Nova embeddings' InvokeModel (the test above).
    expect(actions.filter((a) => a.startsWith('bedrock:')).sort()).toEqual([
      'bedrock:InvokeModel',
      'bedrock:InvokeModel',
      'bedrock:InvokeModelWithResponseStream',
    ]);
    // Agent chat's document search reaches the search collection (its data policy: reads).
    expect(actions.filter((a) => a.startsWith('aoss:'))).toEqual(['aoss:APIAccessAll']);
    expect(actions.filter((a) => a.startsWith('s3vectors:'))).toEqual([]);
    expect(actions).not.toContain('dynamodb:DeleteItem');
    expect(actions).not.toContain('dynamodb:ConditionCheckItem');
    // It reads knowledge, questions and documents, and the prompt set it is pinned to
    // (core/prompts), not the whole artifacts bucket the previous image (which answered
    // in place) read.
    for (const resource of resourcesOf(statements, 's3:GetObject'))
      expect(resource).toMatch(
        /\/(?:projects\/\*\/(?:(knowledge|questions|documents)\/\*|sources\/\*\/context\/\*\/revision\.json|document-collections\/\*\/imports\/\*\/(?:manifest\.json|summary\.json|proposals\.json|tables\/\*))|prompts\/sets\/\*)"/,
      );
  });

  test('config.json names the answerer, and the web streams from it only when answerStream is set', () => {
    const [deployment] = Object.values(app.findResources('Custom::CDKBucketDeployment'));
    const [answerer] = runtimeNamed('knoria_answerer');
    expect(JSON.stringify(deployment.Properties.SourceMarkers)).toContain(
      JSON.stringify({ 'Fn::GetAtt': [answerer, 'AgentRuntimeArn'] }),
    );
    expect(app.toJSON().Outputs.McpClientId.Value).toBe('knoria-quick');
    expect(deployment.DependsOn).toEqual(
      expect.arrayContaining([
        lambdaNamed('ApiFunction')[0],
        lambdaNamed('McpFunction')[0],
        lambdaNamed('McpQuestionWorker')[0],
        lambdaNamed('ChatQuestionWorker')[0],
        answerer,
      ]),
    );
  });

  test('the steward runs on AgentCore, admitting only the web client, and measures through the worker', () => {
    const [, runtime] = runtimeNamed('knoria_steward');
    const props = runtime.Properties;
    expect(props.AgentRuntimeName).toBe('knoria_steward');
    expect(props.NetworkConfiguration).toEqual({ NetworkMode: 'PUBLIC' });
    const jwt = props.AuthorizerConfiguration.CustomJWTAuthorizer;
    expect(jwt.AllowedClients).toHaveLength(1);
    expect(props.EnvironmentVariables).toEqual(
      expect.objectContaining({
        KNORIA_AUTH_MODE: 'cognito',
        KNORIA_QUESTION_FUNCTION_NAME: expect.anything(),
      }),
    );
    // It runs as a role of its own, not the role customer accounts trust.
    expect(JSON.stringify(props.RoleArn)).not.toContain('text2sql-api-role');
  });

  test('only the analysis, operator, evaluation-only, two question-only and JSON workers share the customer-trusted role', () => {
    const trusted = Object.entries(app.findResources('AWS::Lambda::Function'))
      .filter(([, fn]) => JSON.stringify(fn.Properties.Role).includes('role/text2sql-api-role'))
      .map(([id]) => id)
      .sort();
    expect(trusted).toEqual(
      [
        lambdaNamed('AnalysisWorker')[0],
        lambdaNamed('OperatorWorker')[0],
        lambdaNamed('EvaluationWorker')[0],
        lambdaNamed('McpQuestionWorker')[0],
        lambdaNamed('ChatQuestionWorker')[0],
        lambdaNamed('JsonPrepareWorker')[0],
      ].sort(),
    );
    const roles = Object.values(app.findResources('AWS::IAM::Role'));
    expect(roles.some((r) => r.Properties.RoleName === 'text2sql-api-role')).toBe(false);
  });

  test('registration can read session uploads and versioned document analyses without listing either bucket', () => {
    const statements = statementsOf('EvaluatorExecutionRole');
    const actions = statements.flatMap((s) => [s.Action].flat());
    expect(actions.filter((a) => a.startsWith('s3:List'))).toEqual([]);
    expect(actions.filter((a) => /^(lambda|athena|glue|sts):/.test(a))).toEqual([]);
    const reads = statements
      .filter((s) => [s.Action].flat().some((a) => a.startsWith('s3:GetObject')))
      .flatMap((s) => [s.Resource].flat());
    const paths = reads.map((resource) => JSON.stringify(resource));
    expect(paths).toHaveLength(4);
    expect(paths.filter((path) => path.includes('/projects/*/evaluation-imports/*'))).toHaveLength(
      3,
    );
    expect(
      paths.filter((path) => path.includes('/projects/*/documents/*/analysis/v*.json')),
    ).toHaveLength(1);
  });
  test('a trusted role reaches the worker with the one project it serves', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Environment: {
        Variables: Match.objectLike({
          KNORIA_TRUSTED_ROLES: 'arn:aws:iam::210987654321:role/Legacy=project-legacy',
        }),
      },
    });
  });

  test('customer accounts and the graph are out of the API role reach', () => {
    const policies = Object.values(app.findResources('AWS::IAM::Policy'));
    const api = JSON.stringify(
      policies
        .filter((p) => JSON.stringify(p.Properties.Roles).includes('ApiFunctionServiceRole'))
        .flatMap((p) => p.Properties.PolicyDocument.Statement),
    );
    expect(api).toContain('states:StartExecution');
    expect(api).not.toContain('sts:AssumeRole');
    expect(api).not.toContain('neptune-db');
    expect(api).not.toContain('glue:DeleteDatabase');
    expect(api).not.toContain('athena:ListQueryExecutions');
    // The worker erasing a deleted project finds its older query results by the history.
    const erase = app.findResources('AWS::IAM::Policy');
    const [eraseCsv] = Object.entries(erase).filter(([id]) => id.startsWith('EraseCsvDatabases'));
    expect(JSON.stringify(eraseCsv[1].Properties.PolicyDocument)).toContain(
      'athena:BatchGetQueryExecution',
    );
    // DeleteDatabase is refused without the database's functions, knoria's own alone.
    expect(JSON.stringify(eraseCsv[1].Properties.PolicyDocument)).toContain(
      ':userDefinedFunction/knoria_*/*',
    );
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_api.lambda_handler.handler',
      Environment: {
        Variables: Match.objectLike({ KNORIA_SOURCE_FUNCTION_NAME: Match.anyValue() }),
      },
    });
  });

  test('analysis runs as a state machine over the worker, profiling tables in parallel', () => {
    const [machine] = Object.values(app.findResources('AWS::StepFunctions::StateMachine'));
    const definition = JSON.stringify(machine.Properties.DefinitionString);
    for (const action of [
      'prepare',
      'profile',
      'link',
      'interpret',
      'publish',
      'finalize',
      'fail',
    ]) {
      expect(definition).toContain(`\\"action\\":\\"${action}\\"`);
    }
    // Profiling shares the customer's Athena; interpretation waits on the model.
    expect(definition).toContain('\\"MaxConcurrency\\":8');
    expect(definition).toContain('\\"MaxConcurrency\\":16');
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Timeout: 900,
      Environment: {
        Variables: Match.objectLike({
          KNORIA_AUTH_MODE: 'cognito',
          KNORIA_TABLE_NAME: Match.anyValue(),
        }),
      },
    });
  });

  test('a throttled worker is asked again, and a table whose stage crashed fails alone', () => {
    // The definition as Step Functions reads it: the ARNs CloudFormation fills in, blank.
    const parsed = Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map((m) => {
      const body = m.Properties.DefinitionString;
      const parts = body['Fn::Join'] ? body['Fn::Join'][1] : [body];
      return JSON.parse(parts.map((p: unknown) => (typeof p === 'string' ? p : 'ARN')).join(''));
    });
    type State = { Type: string; Resource?: string; Retry?: { ErrorEquals: string[] }[] };
    const tasks: [string, State][] = [];
    const walk = (states: Record<string, State & Record<string, unknown>>) => {
      for (const [name, state] of Object.entries(states)) {
        // A Lambda asked for its payload alone is named by its ARN (filled in: 'ARN').
        const lambda = state.Resource === 'ARN' || String(state.Resource).includes('lambda:invoke');
        if (state.Type === 'Task' && lambda) tasks.push([name, state]);
        for (const branch of (state.Branches as { States: never }[] | undefined) ?? [])
          walk(branch.States);
        const items = (state.ItemProcessor ?? state.Iterator) as { States: never } | undefined;
        if (items) walk(items.States);
      }
    };
    for (const definition of parsed) walk(definition.States);
    expect(tasks.length).toBeGreaterThan(10);
    for (const [name, task] of tasks) {
      const retried = (task.Retry ?? []).flatMap((r) => r.ErrorEquals);
      expect(retried, name).toContain('Lambda.TooManyRequestsException');
    }
    const byName = Object.fromEntries(tasks);
    // A failure task whose read of the run failed on the way asks again (RunReadFailed).
    const recorded = (byName.RecordFailure.Retry ?? []).flatMap((r) => r.ErrorEquals);
    expect(recorded).toContain('RunReadFailed');
    for (const [stage, failed] of [
      ['Profile', 'ProfileFailed'],
      ['Interpret', 'InterpretFailed'],
    ]) {
      const catches = (byName[stage] as { Catch?: { Next: string }[] }).Catch ?? [];
      expect(
        catches.map((c) => c.Next),
        stage,
      ).toEqual([failed]);
    }
  });

  // The analysis machine's definition, its Lambda ARNs read as 'ARN'.
  const analysisDefinition = () => {
    const [body] = Object.values(app.findResources('AWS::StepFunctions::StateMachine'))
      .map((m) => m.Properties.DefinitionString)
      .filter((d) => JSON.stringify(d).includes('\\"action\\":\\"publish\\"'));
    const parts = body['Fn::Join'] ? body['Fn::Join'][1] : [body];
    return JSON.parse(parts.map((p: unknown) => (typeof p === 'string' ? p : 'ARN')).join(''));
  };
  const deadlines = readFileSync(
    path.join(repoRoot, 'packages/application/analysis/deadlines.py'),
    'utf8',
  );
  const limit = (name: string) => Number(deadlines.match(new RegExp(`^${name} = (\\d+)`, 'm'))![1]);

  test('republication starts at saved publication, keeps its own failure record and bounds rounds', () => {
    const definition = analysisDefinition();
    expect(definition.StartAt).toBe('AnalysisOperation');
    expect(definition.States.AnalysisOperation.Default).toBe('Pipeline');
    expect(definition.States.AnalysisOperation.Choices[0].Next).toBe('Republication');
    const republication = definition.States.Republication;
    const states = republication.Branches[0].States;
    expect(states.RepublishFirst.Next).toBe('RepublishSaved');
    expect(states.RepublishSaved.Parameters.action).toBe('republish_publish');
    expect(states.RepublishSaved.Parameters['job_id.$']).toBe('$$.Execution.Input.job_id');
    expect(states.Republished.Choices[0].And).toContainEqual({
      Variable: '$.publish.round',
      NumericLessThan: PUBLISH_ROUNDS,
    });
    expect(states.Republished.Default).toBe('LoadRepublishedGraph');
    expect(states.LoadRepublishedGraph.Next).toBe('FinishRepublication');
    expect(states.FinishRepublication.Parameters.action).toBe('republish_finish');
    expect(republication.Catch[0].Next).toBe('RecordRepublicationFailure');
    expect(definition.States.RecordRepublicationFailure.Parameters.action).toBe('republish_fail');
    expect(JSON.stringify(states)).not.toContain('"action":"interpret"');
    expect(JSON.stringify(states)).not.toContain('"action":"prepare"');
  });

  test('a link and a publish run in rounds that fit the machine, beside the stages around them', () => {
    expect(LINK_ROUNDS).toBe(limit('LINK_ROUNDS'));
    expect(PUBLISH_ROUNDS).toBe(limit('PUBLISH_ROUNDS'));
    // Every round a whole worker invocation, and a quarter hour for the other stages
    // (prepare, profile, interpret, the graph, finalize), within the machine.
    expect((LINK_ROUNDS + PUBLISH_ROUNDS) * limit('WORKER_TIMEOUT_SECONDS')).toBeLessThanOrEqual(
      limit('PIPELINE_TIMEOUT_SECONDS') - 15 * 60,
    );
  });

  test('a link that stopped for its time is run again, its rounds bounded, then failed said why', () => {
    const definition = analysisDefinition();
    type State = Record<string, unknown> & { Type: string; Next?: string };
    const [branch] = definition.States.Pipeline.Branches as { States: Record<string, State> }[];
    const states = branch.States;
    expect(states.ProfileTables.Next).toBe('LinkFirst');
    expect(states.LinkFirst).toMatchObject({
      Type: 'Pass',
      Result: { round: 0 },
      ResultPath: '$.link',
      Next: 'Link',
    });
    expect(states.Link).toMatchObject({
      Parameters: { action: 'link', 'round.$': '$.link.round' },
      ResultPath: '$.link',
      Next: 'Linked',
    });
    const choice = states.Linked as State & { Choices: Record<string, unknown>[]; Default: string };
    expect(choice.Type).toBe('Choice');
    // A result without "continue" (a worker from before link rounds linked whole) is done.
    const going = {
      And: [
        { Variable: '$.link.continue', IsPresent: true },
        { Variable: '$.link.continue', BooleanEquals: true },
      ],
    };
    expect(choice.Choices).toEqual([
      { And: [going, { Variable: '$.link.round', NumericLessThan: LINK_ROUNDS }], Next: 'Link' },
      { ...going, Next: 'LinkUnfinished' },
    ]);
    expect(choice.Default).toBe('InterpretTables');
    expect(states.LinkUnfinished).toMatchObject({ Type: 'Fail', Error: 'LinkUnfinished' });
    expect(String(states.LinkUnfinished.Cause)).toMatch(/^\[analysis\.link_unfinished\] /);
  });

  test('a publish that stopped for its time is run again, its rounds bounded, then failed said why', () => {
    const definition = analysisDefinition();
    type State = Record<string, unknown> & { Type: string; Next?: string };
    const [branch] = definition.States.Pipeline.Branches as { States: Record<string, State> }[];
    const states = branch.States;
    expect(states.PublishFirst).toMatchObject({
      Type: 'Pass',
      Result: { round: 0 },
      ResultPath: '$.publish',
      Next: 'Publish',
    });
    expect(states.Publish).toMatchObject({
      Parameters: { action: 'publish', 'round.$': '$.publish.round' },
      ResultPath: '$.publish',
      Next: 'Published',
    });
    const choice = states.Published as State & {
      Choices: Record<string, unknown>[];
      Default: string;
    };
    expect(choice.Type).toBe('Choice');
    const going = { Variable: '$.publish.continue', BooleanEquals: true };
    expect(choice.Choices).toEqual([
      {
        And: [going, { Variable: '$.publish.round', NumericLessThan: PUBLISH_ROUNDS }],
        Next: 'Publish',
      },
      { ...going, Next: 'PublishUnfinished' },
    ]);
    expect(choice.Default).toBe('LoadGraph');
    expect(states.PublishUnfinished).toMatchObject({ Type: 'Fail', Error: 'PublishUnfinished' });
    // Coded, as the run's error is read (analysis._failure_message, web lib/jobs.ts).
    expect(String(states.PublishUnfinished.Cause)).toMatch(/^\[analysis\.publish_unfinished\] /);
    // A Fail in the branch fails the Parallel, whose catch writes the run failed.
    const catches = (definition.States.Pipeline.Catch as { Next: string }[]).map((c) => c.Next);
    expect(catches).toEqual(['RecordFailure']);
  });

  test('CSV imports run as their own state machine that starts the analysis', () => {
    const machines = Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map((m) =>
      JSON.stringify(m.Properties.DefinitionString),
    );
    const csv = machines.find((d) => d.includes('csv_import_table'));
    expect(csv).toBeDefined();
    expect(csv).toContain('states:startExecution');
    app.hasResourceProperties('AWS::Athena::WorkGroup', {
      Name: 'knoria',
      WorkGroupConfiguration: Match.objectLike({
        // A CTAS naming its external_location is refused where the workgroup enforces.
        EnforceWorkGroupConfiguration: false,
        BytesScannedCutoffPerQuery: 10 * 1024 ** 3,
      }),
    });
  });

  test('Glue access for CSV sources is limited to knoria_ databases', () => {
    const policies = Object.values(app.findResources('AWS::IAM::Policy'));
    const glue = policies
      .flatMap((p) => p.Properties.PolicyDocument.Statement)
      .filter((s) => [s.Action].flat().some((a: string) => a.startsWith('glue:')));
    expect(JSON.stringify(glue)).toContain('database/knoria_*');
    expect(JSON.stringify(glue)).not.toContain('database/*"');
  });

  test('the graph loader runs inside the graph VPC with Neptune data access', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.graph_loader.handler',
      VpcConfig: Match.objectLike({ SecurityGroupIds: Match.anyValue() }),
    });
    const statements = Object.values(app.findResources('AWS::IAM::Policy')).flatMap(
      (p) => p.Properties.PolicyDocument.Statement,
    );
    expect(JSON.stringify(statements)).toContain('neptune-db:WriteDataViaQuery');
  });

  test('answers read the graph through a reader that may only read it', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.graph_reader.handler',
      VpcConfig: Match.objectLike({ SecurityGroupIds: Match.anyValue() }),
    });
    const reader = Object.values(app.findResources('AWS::IAM::Policy')).filter((p) =>
      JSON.stringify(p.Properties.Roles).includes('GraphReaderServiceRole'),
    );
    const actions = JSON.stringify(reader.flatMap((p) => p.Properties.PolicyDocument.Statement));
    expect(actions).toContain('neptune-db:ReadDataViaQuery');
    expect(actions).not.toContain('WriteDataViaQuery');
    expect(actions).not.toContain('DeleteDataViaQuery');
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Environment: {
        Variables: Match.objectLike({ KNORIA_GRAPH_READER_FUNCTION_NAME: Match.anyValue() }),
      },
    });
  });

  test('the API can start analyses', () => {
    app.hasResourceProperties('AWS::IAM::Policy', {
      Roles: [Match.objectLike({ Ref: Match.stringLikeRegexp('ApiFunctionServiceRole') })],
      PolicyDocument: {
        Statement: Match.arrayWith([Match.objectLike({ Action: 'states:StartExecution' })]),
      },
    });
  });

  test('the API has a request ceiling', () => {
    app.hasResourceProperties('AWS::ApiGatewayV2::Stage', {
      DefaultRouteSettings: { ThrottlingRateLimit: 50, ThrottlingBurstLimit: 50 },
    });
  });

  test('only CloudFront reaches the API: its origin carries a secret the API checks, and the API has a concurrency of its own', () => {
    const [secretId] = Object.keys(app.findResources('AWS::SecretsManager::Secret'));
    expect(secretId).toMatch(/^OriginVerify/);
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const origins = distribution.Properties.DistributionConfig.Origins;
    const api = origins.filter((o: { OriginCustomHeaders?: unknown[] }) => o.OriginCustomHeaders);
    expect(api).toHaveLength(1); // the API's alone: not the site's, not the steward's
    expect(api[0].OriginCustomHeaders).toEqual([
      { HeaderName: 'x-knoria-origin', HeaderValue: expect.anything() },
    ]);
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_api.lambda_handler.handler',
      ReservedConcurrentExecutions: 50,
      Environment: {
        Variables: Match.objectLike({
          KNORIA_ORIGIN_DIGEST: Match.anyValue(),
          KNORIA_ORIGIN_SECRET: Match.absent(),
          KNORIA_ORIGIN_CHECK: 'enforce',
        }),
      },
    });
    const [, worker] = lambdaNamed('AnalysisWorker');
    expect(Object.keys(worker.Properties.Environment.Variables)).not.toContain(
      'KNORIA_ORIGIN_SECRET',
    );
  });

  test('the API receives only a digest of the exact origin secret version used by CloudFront', () => {
    const [digestId] = Object.entries(app.toJSON().Resources).find(([, value]) => {
      const resource = value as { Properties?: { SecretArn?: unknown } };
      return resource.Properties?.SecretArn !== undefined;
    })!;
    const [, api] = lambdaNamed('ApiFunction');
    expect(api.Properties.Environment.Variables.KNORIA_ORIGIN_SECRET).toBeUndefined();
    expect(JSON.stringify(api.Properties.Environment.Variables.KNORIA_ORIGIN_DIGEST)).toContain(
      digestId,
    );
    expect(JSON.stringify(api.Properties.Environment.Variables.KNORIA_ORIGIN_DIGEST)).toContain(
      'Digest',
    );
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const origin = distribution.Properties.DistributionConfig.Origins.find(
      (item: { OriginCustomHeaders?: unknown }) => item.OriginCustomHeaders,
    );
    expect(JSON.stringify(origin.OriginCustomHeaders)).toContain(digestId);
    expect(JSON.stringify(origin.OriginCustomHeaders)).toContain('VersionId');
    for (const prefix of ['McpFunction', 'McpAuthorizationFunction']) {
      const [, receiver] = lambdaNamed(prefix);
      expect(receiver.Properties.Environment.Variables.KNORIA_ORIGIN_SECRET).toBeUndefined();
      expect(receiver.Properties.Environment.Variables.KNORIA_ORIGIN_DIGEST).toEqual(
        api.Properties.Environment.Variables.KNORIA_ORIGIN_DIGEST,
      );
      expect(receiver.Properties.Environment.Variables.KNORIA_ORIGIN_CHECK).toBe('enforce');
    }
    const [, generator] = lambdaNamed('OriginDigestFunction');
    const roleId = generator.Properties.Role['Fn::GetAtt'][0];
    const statements = Object.values(app.findResources('AWS::IAM::Policy'))
      .filter((policy) =>
        policy.Properties.Roles.some((role: { Ref?: string }) => role.Ref === roleId),
      )
      .flatMap((policy) => policy.Properties.PolicyDocument.Statement);
    const reads = statements.filter((statement: { Action: string | string[] }) =>
      [statement.Action].flat().some((action) => action.startsWith('secretsmanager:')),
    );
    expect(reads).toHaveLength(1);
    expect(reads[0].Action).toBe('secretsmanager:GetSecretValue');
    expect(JSON.stringify(reads[0].Resource)).toContain('OriginVerify');
  });

  test('all origin-checked receivers support the configured rotation report window', () => {
    for (const prefix of ['ApiFunction', 'McpFunction', 'McpAuthorizationFunction']) {
      const [, receiver] = lambdaNamed(prefix, rotatingApp);
      expect(receiver.Properties.Environment.Variables.KNORIA_ORIGIN_CHECK).toBe('report');
      expect(receiver.Properties.Environment.Variables.KNORIA_ORIGIN_SECRET).toBeUndefined();
    }
  });

  test('a flood the stage lets through cannot take every API execution', () => {
    // The API's own measure over 14 days: at most 14 at once, p99 0.54 s. The
    // stage admits at most its burst at once and its rate a second; the function holds
    // more than both, so what the stage lets through never finds it full.
    const stage = Object.values(app.findResources('AWS::ApiGatewayV2::Stage')).find(
      (stage) => stage.Properties.StageName === '$default',
    )!;
    const { ThrottlingRateLimit: rate, ThrottlingBurstLimit: burst } =
      stage.Properties.DefaultRouteSettings;
    const api = Object.values(app.findResources('AWS::Lambda::Function')).find(
      (f) => f.Properties.Handler === 'knoria_api.lambda_handler.handler',
    );
    const reserved = api!.Properties.ReservedConcurrentExecutions;
    expect(burst).toBeLessThanOrEqual(reserved);
    expect(rate).toBeLessThanOrEqual(reserved);
    expect(reserved).toBeGreaterThanOrEqual(3 * 14);
  });

  test('report mode alarms even without traffic and enforce clears the configured warning', () => {
    for (const [template, state] of [
      [rotatingApp, 1],
      [app, 0],
    ] as const) {
      const alarms = template.findResources('AWS::CloudWatch::Alarm');
      const alarm = Object.entries(alarms).find(([id]) =>
        id.includes('OriginVerificationDisabled'),
      )![1];
      expect(
        alarm.Properties.Metrics.find((entry: { Expression?: string }) => entry.Expression)
          ?.Expression,
      ).toBe(`FILL(requests, 0) * 0 + ${state}`);
      expect(alarm.Properties.Threshold).toBe(1);
      expect(alarm.Properties.EvaluationPeriods).toBe(1);
      expect(alarm.Properties.AlarmActions).toHaveLength(1);
      expect(
        alarm.Properties.Metrics.find((entry: { MetricStat?: unknown }) => entry.MetricStat)
          ?.MetricStat.Period,
      ).toBe(60);
    }
  });

  test('a rotated origin secret is taken by CloudFront and the API together, by its version', () => {
    const stack = new Stack(new App(), 'Rotated', { env });
    const secret = new Secret(stack, 'S');
    expect(JSON.stringify(stack.resolve(originSecret(secret, 'v-2')))).toContain(':v-2}}');
    expect(JSON.stringify(stack.resolve(originSecret(secret)))).not.toContain('v-2');
  });

  test('the worker knows the OCR image it reads pages with, by its sources', () => {
    app.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'knoria_worker.analysis_worker.handler',
      Environment: { Variables: Match.objectLike({ KNORIA_OCR_READER: ocrReader(repoRoot) }) },
    });
    expect(ocrReader(repoRoot)).toMatch(/^ocr-[0-9a-f]{12}$/);
  });

  test('Office rendering holds no access to documents: the worker signs its links', () => {
    const [id, fn] = lambdaNamed('DocumentRenderer');
    expect(fn.Properties.Architectures).toEqual(['arm64']);
    expect(fn.Properties.Timeout).toBe(300);
    expect(fn.Properties.MemorySize).toBe(4096);
    expect(fn.Properties.ReservedConcurrentExecutions).toBe(4);
    expect(fn.Properties.Environment.Variables.KNORIA_RENDERER_VERSION).toBe(
      rendererReader(repoRoot),
    );
    expect(fn.Properties.Environment.Variables.KNORIA_DOCUMENT_BUCKET).toBeUndefined();
    const role = JSON.stringify(fn.Properties.Role).match(
      /DocumentRendererServiceRole[A-Za-z0-9]*/,
    )?.[0];
    expect(role).toBeTruthy();
    const statements = Object.values(app.findResources('AWS::IAM::Policy'))
      .filter((p) => JSON.stringify(p.Properties.Roles).includes(role!))
      .flatMap((p) => p.Properties.PolicyDocument.Statement)
      .filter((s) => [s.Action].flat().some((action: string) => action.startsWith('s3:')));
    expect(statements).toEqual([]);
    // In the isolated subnets: no path out but the S3 gateway its links go through.
    expect(fn.Properties.VpcConfig.SubnetIds.length).toBeGreaterThan(0);
    expect(fn.Properties.VpcConfig.SecurityGroupIds.length).toBe(1);
    expect(id).toContain('DocumentRenderer');
  });

  test('document embeddings grant only the fixed Nova model to API, worker, MCP and the answerer', () => {
    const [policy] = Object.entries(app.findResources('AWS::IAM::Policy'))
      .filter(([id]) => id.startsWith('InvokeDocumentEmbeddings'))
      .map(([, value]) => value);
    expect(policy.Properties.Roles).toHaveLength(4);
    expect(JSON.stringify(policy.Properties.Roles)).toContain('AnswererExecutionRole');
    const [statement] = policy.Properties.PolicyDocument.Statement;
    expect(statement.Action).toBe('bedrock:InvokeModel');
    const resource = JSON.stringify(statement.Resource);
    expect(resource).toContain(
      'bedrock:us-east-1::foundation-model/amazon.nova-2-multimodal-embeddings-v1:0',
    );
    expect(resource).not.toContain('*');
  });

  test('the search collection: IAM admits four roles; its data policy lets the worker write, the API delete, all read', () => {
    const [access] = Object.entries(app.findResources('AWS::IAM::Policy'))
      .filter(([id]) => id.startsWith('SearchCollectionAccess'))
      .map(([, value]) => value);
    const [statement] = access.Properties.PolicyDocument.Statement;
    expect(access.Properties.PolicyDocument.Statement).toHaveLength(1);
    expect(statement.Action).toBe('aoss:APIAccessAll');
    expect(statement.Resource).toEqual({
      'Fn::ImportValue': expect.stringContaining('SearchCollection'),
    });
    const roles = JSON.stringify(access.Properties.Roles);
    for (const role of [
      'ApiFunctionServiceRole',
      'text2sql-api-role',
      'McpExecutionRole',
      'AnswererExecutionRole',
    ])
      expect(roles).toContain(role);
    // No other policy names the collection, and nothing names S3 Vectors any more.
    const others = Object.entries(app.findResources('AWS::IAM::Policy')).filter(
      ([id, p]) =>
        !id.startsWith('SearchCollectionAccess') && /aoss:|s3vectors/.test(JSON.stringify(p)),
    );
    expect(others).toEqual([]);
    const [data] = Object.values(app.findResources('AWS::OpenSearchServerless::AccessPolicy'));
    expect(data.Properties.Type).toBe('data');
    // The policy names the roles by their ARNs (tokens): read with each token as a string.
    const flat = (value: unknown): string =>
      typeof value === 'string'
        ? value
        : Array.isArray(value)
          ? value.map(flat).join('')
          : value && typeof value === 'object' && 'Fn::Join' in value
            ? (value['Fn::Join'] as [string, unknown[]])[1].map(flat).join('')
            : 'TOKEN';
    const rules = JSON.parse(flat(data.Properties.Policy)) as Array<{
      Rules: Array<{ ResourceType: string; Resource: string[]; Permission: string[] }>;
      Principal: unknown[];
    }>;
    const [worker, api, readers] = rules;
    expect(worker.Rules[0].Permission.sort()).toEqual([
      'aoss:CreateIndex',
      'aoss:DescribeIndex',
      'aoss:ReadDocument',
      'aoss:UpdateIndex',
      'aoss:WriteDocument',
    ]);
    expect(api.Rules[0].Permission.sort()).toEqual([
      'aoss:DescribeIndex',
      'aoss:ReadDocument',
      'aoss:WriteDocument',
    ]);
    expect(readers.Rules[0].Permission.sort()).toEqual(['aoss:DescribeIndex', 'aoss:ReadDocument']);
    for (const rule of rules) expect(rule.Rules[0].Resource).toEqual(['index/knoria-search/*']);
    for (const name of ['Api', 'AnalysisWorker']) {
      const [, fn] = lambdaNamed(name);
      expect(fn.Properties.Environment.Variables.KNORIA_SEARCH_ENDPOINT).toEqual({
        'Fn::ImportValue': expect.stringContaining('SearchCollection'),
      });
      expect(fn.Properties.Environment.Variables.KNORIA_DOCUMENT_VECTOR_INDEX_ARN).toBeUndefined();
    }
  });

  test('the scanned pages of a document are read one an item, then cut into batches', () => {
    const definition = JSON.stringify(
      Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map(
        (m) => m.Properties.DefinitionString,
      ),
    );
    for (const action of ['document_read_page', 'document_batches']) {
      expect(definition).toContain(`\\"action\\":\\"${action}\\"`);
    }
    // In waves of what the shared model calls give (document_wave over $.unread).
    expect(definition).toContain('\\"items.$\\":\\"$.unread\\"');
  });

  test('a document batch whose extraction crashed fails alone', () => {
    const definition = JSON.stringify(
      Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map(
        (m) => m.Properties.DefinitionString,
      ),
    );
    expect(definition).toContain('\\"action\\":\\"document_extract_failed\\"');
    // The item's catch goes to the failed batch's task.
    expect(definition).toContain(
      '\\"ResultPath\\":\\"$.error\\",\\"Next\\":\\"DocumentExtractFailed\\"',
    );
  });

  test('a web source runs in the collection machine: its crawl in rounds that fit it, then its import', () => {
    const definitions = Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map(
      (m) => {
        const body = m.Properties.DefinitionString;
        const parts = body['Fn::Join'] ? body['Fn::Join'][1] : [body];
        return JSON.parse(
          parts.map((part: unknown) => (typeof part === 'string' ? part : 'ARN')).join(''),
        );
      },
    );
    const collection = definitions.find((d) => d.StartAt === 'CollectionWork');
    const stages = JSON.stringify(collection);
    for (const action of [
      'web_preview',
      'web_crawl',
      'web_assemble',
      'web_confirm',
      'web_fail',
      'web_summarize',
    ]) {
      expect(stages).toContain(`"action":"${action}"`);
    }
    expect(WEB_ROUNDS).toBe(limit('WEB_ROUNDS'));
    expect(WEB_SUMMARY_ROUNDS).toBe(limit('WEB_SUMMARY_ROUNDS'));
    expect(WEB_SUMMARY_ROUNDS * limit('WORKER_TIMEOUT_SECONDS')).toBeLessThanOrEqual(
      limit('COLLECTION_TIMEOUT_SECONDS'),
    );
    // Every round a whole worker run, and a quarter hour for the import's own stages.
    expect(WEB_ROUNDS * limit('WORKER_TIMEOUT_SECONDS')).toBeLessThanOrEqual(
      limit('COLLECTION_TIMEOUT_SECONDS') - 15 * 60,
    );
    expect(limit('WEB_ROUND_SECONDS')).toBeLessThan(limit('WORKER_TIMEOUT_SECONDS') - 120);
    // The crawl's rounds are bounded, then it fails said why.
    expect(stages).toContain('web.crawl_unfinished');
  });

  test('documents are analyzed one at a time from one FIFO queue, their pages thirty at once', () => {
    const definitions = Object.values(app.findResources('AWS::StepFunctions::StateMachine')).map(
      (m) => {
        const body = m.Properties.DefinitionString;
        const parts = body['Fn::Join'] ? body['Fn::Join'][1] : [body];
        return JSON.parse(
          parts.map((part: unknown) => (typeof part === 'string' ? part : 'ARN')).join(''),
        );
      },
    );
    const collection = definitions.find((d) => d.StartAt === 'CollectionWork');
    expect(collection.TimeoutSeconds).toBe(limit('COLLECTION_TIMEOUT_SECONDS'));
    const stages = JSON.stringify(collection);
    for (const action of ['collection_prepare', 'collection_enqueue', 'collection_finish']) {
      expect(stages).toContain(`"action":"${action}"`);
    }
    // No map over documents: the queue's turns run them.
    expect(stages).not.toContain('startExecution.sync');
    const turns = definitions.find((d) => d.StartAt === 'DocumentQueueTake');
    expect(turns.TimeoutSeconds).toBe(limit('QUEUE_TURN_TIMEOUT_SECONDS'));
    expect(turns.States.DocumentQueueTake.Parameters.MaxNumberOfMessages).toBe(1);
    expect(turns.States.DocumentQueueAnalyze.Resource).toContain('startExecution.sync:2');
    expect(turns.States.DocumentQueueClaim.Parameters['project_id.$']).toBe('$.job.project_id');
    const [queue] = Object.values(app.findResources('AWS::SQS::Queue')).filter(
      (q) => q.Properties.RedrivePolicy,
    );
    expect(queue.Properties.FifoQueue).toBe(true);
    expect(queue.Properties.MessageRetentionPeriod).toBe(limit('QUEUE_TIMEOUT_SECONDS'));
    expect(queue.Properties.VisibilityTimeout).toBeGreaterThan(limit('QUEUE_TURN_TIMEOUT_SECONDS'));
    expect(queue.Properties.RedrivePolicy.maxReceiveCount).toBe(5);
    const documents = definitions.find((d) =>
      JSON.stringify(d).includes('"action":"document_prepare"'),
    );
    const pipeline = documents.States.DocumentPipeline.Branches[0].States;
    // In waves, each as wide as the stage's shared model calls give it now (document_wave).
    for (const map of ['ReadPages', 'AnalyzePages', 'ExtractBatches']) {
      expect(pipeline[map].MaxConcurrencyPath).toBe('$.wave.width');
      expect(pipeline[map].ItemsPath).toBe('$.wave.items');
      expect(pipeline[`${map}Wave`].Parameters.action).toBe('document_wave');
      expect(pipeline[`${map}Waves`].Choices[0].Next).toBe(`${map}Wave`);
    }
    // A recording is transcribed first, asked after every 20 seconds until it is in;
    // anything else is prepared at once.
    expect(documents.States.DocumentPipeline.Branches[0].StartAt).toBe('DocumentIsRecording');
    expect(pipeline.DocumentIsRecording.Choices[0].Next).toBe('DocumentTranscribe');
    expect(pipeline.DocumentIsRecording.Default).toBe('DocumentPrepare');
    expect(pipeline.DocumentTranscribe.Parameters.action).toBe('document_transcribe');
    expect(pipeline.DocumentTranscribed.Choices[0].Next).toBe('DocumentPrepare');
    expect(pipeline.DocumentTranscribed.Default).toBe('DocumentTranscribeWait');
    expect(pipeline.DocumentTranscribeWait).toMatchObject({
      Seconds: 20,
      Next: 'DocumentTranscribe',
    });
    const transcribing = Object.values(app.findResources('AWS::IAM::Policy'))
      .flatMap((policy) => policy.Properties.PolicyDocument.Statement)
      .filter((statement) => JSON.stringify(statement.Action).includes('transcribe:'));
    expect(transcribing).toHaveLength(1);
    expect(JSON.stringify(transcribing[0].Resource)).toContain('transcription-job/knoria-*');
    const retried = pipeline.AnalyzePages.ItemProcessor.States.DocumentAnalyzePage.Retry;
    expect(
      retried.some((r: { ErrorEquals: string[] }) => r.ErrorEquals.includes('ThrottlingException')),
    ).toBe(true);
  });

  test('failures are alarmed, functions traced and runs logged', () => {
    const alarms = Object.values(app.findResources('AWS::CloudWatch::Alarm'));
    // Errors and throttles of twelve functions, the question/operator workers' dropped
    // async invocations, seven kinds of run, the API's 5xx, and the answers' failed share,
    // latency and model cost, the progress stream's lag, and the analysis queue's dead
    // letters, and a deleted project's erasure that failed.
    // Also warn while origin verification is disabled for rotation.
    expect(alarms).toHaveLength(16 * 2 + 3 + 7 + 1 + 3 + 1 + 1 + 1 + 1 + 1);
    expect(alarms.every((a) => JSON.stringify(a.Properties.AlarmActions).includes('Alarms'))).toBe(
      true,
    );
    const functions = Object.values(app.findResources('AWS::Lambda::Function')).filter((f) =>
      String(f.Properties.Handler ?? '').startsWith('knoria_api'),
    );
    expect(functions.every((f) => f.Properties.TracingConfig?.Mode === 'Active')).toBe(true);
    const machines = Object.values(app.findResources('AWS::StepFunctions::StateMachine'));
    expect(machines).toHaveLength(7);
    for (const machine of machines) {
      expect(machine.Properties.TracingConfiguration).toEqual({ Enabled: true });
      expect(machine.Properties.LoggingConfiguration.Level).toBe('ERROR');
      expect(machine.Properties.LoggingConfiguration.IncludeExecutionData).toBe(false);
    }
  });

  test("the answers' failures, latency and cost are alarmed from the Knoria metrics", () => {
    const alarms = app.findResources('AWS::CloudWatch::Alarm');
    const named = (id: string) => {
      const found = Object.entries(alarms).filter(([key]) => key.includes(id));
      expect(found).toHaveLength(1);
      return found[0][1].Properties;
    };
    const failed = named('AnswerFailureRate');
    expect(failed.Threshold).toBe(25);
    const expression = failed.Metrics.find((m: { Expression?: string }) => m.Expression);
    expect(expression.Expression).toBe('IF(questions >= 3, 100 * failed / questions, 0)');
    const read = failed.Metrics.filter((m: { MetricStat?: unknown }) => m.MetricStat);
    expect(read.map((m: { Id: string }) => m.Id).sort()).toEqual(['failed', 'questions']);
    for (const m of read) {
      expect(m.MetricStat.Metric.Namespace).toBe('Knoria');
      expect(m.MetricStat.Metric.Dimensions).toBeUndefined();
      expect(m.MetricStat).toMatchObject({ Period: 3600, Stat: 'Sum' });
    }
    expect(named('AnswerLatencyP90')).toMatchObject({
      Namespace: 'Knoria',
      MetricName: 'AnswerMs',
      ExtendedStatistic: 'p90',
      Period: 3600,
      Threshold: 180_000,
      EvaluateLowSampleCountPercentile: 'evaluate',
    });
    expect(named('ModelCostHour')).toMatchObject({
      Namespace: 'Knoria',
      MetricName: 'ModelUsd',
      Statistic: 'Sum',
      Period: 3600,
      Threshold: 20,
      TreatMissingData: 'notBreaching',
    });
    // In all: no dimension, so no project, person or customer value names one.
    expect(named('ModelCostHour').Dimensions).toBeUndefined();
    expect(named('AnswerLatencyP90').Dimensions).toBeUndefined();
    const [dashboard] = Object.values(app.findResources('AWS::CloudWatch::Dashboard'));
    expect(dashboard.Properties.DashboardName).toBe('Knoria');
  });

  test('every response of the distribution carries the security headers, behind the web ACL', () => {
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const config = distribution.Properties.DistributionConfig;
    // Read across regions from the edge stack, not written in.
    expect(JSON.stringify(config.WebACLId)).toContain('ExportsReader');
    const [policyId] = Object.keys(app.findResources('AWS::CloudFront::ResponseHeadersPolicy'));
    for (const behavior of [config.DefaultCacheBehavior, ...config.CacheBehaviors]) {
      if (
        ['/oauth/mcp/*', '/.well-known/oauth-authorization-server'].includes(behavior.PathPattern)
      ) {
        expect(JSON.stringify(behavior.ResponseHeadersPolicyId)).toContain(
          'McpAuthorizationHeaders',
        );
        const policy =
          app.toJSON().Resources[behavior.ResponseHeadersPolicyId.Ref].Properties
            .ResponseHeadersPolicyConfig;
        expect(policy.SecurityHeadersConfig.ContentSecurityPolicy.Override).toBe(false);
        expect(policy.SecurityHeadersConfig.ReferrerPolicy.ReferrerPolicy).toBe('same-origin');
      } else expect(behavior.ResponseHeadersPolicyId).toEqual({ Ref: policyId });
    }
    app.hasResourceProperties('AWS::CloudFront::ResponseHeadersPolicy', {
      ResponseHeadersPolicyConfig: Match.objectLike({
        SecurityHeadersConfig: {
          StrictTransportSecurity: {
            AccessControlMaxAgeSec: 365 * 24 * 3600,
            IncludeSubdomains: true,
            Override: true,
          },
          ContentTypeOptions: { Override: true },
          FrameOptions: { FrameOption: 'DENY', Override: true },
          ReferrerPolicy: { ReferrerPolicy: 'strict-origin-when-cross-origin', Override: true },
          ContentSecurityPolicy: { ContentSecurityPolicy: Match.anyValue(), Override: true },
        },
      }),
    });
  });

  test('the content security policy is enforced and names what the app reaches', () => {
    const [policy] = Object.values(app.findResources('AWS::CloudFront::ResponseHeadersPolicy'));
    const config = policy.Properties.ResponseHeadersPolicyConfig;
    // Enforced, not report-only, and no Reporting-Endpoints: no custom header at all.
    expect(config.CustomHeadersConfig).toBeUndefined();
    const csp = JSON.stringify(config.SecurityHeadersConfig.ContentSecurityPolicy);
    for (const directive of [
      "script-src 'self';",
      "style-src 'self';",
      "frame-ancestors 'none';",
      "object-src 'none';",
      'https://cognito-idp.ap-northeast-2.amazonaws.com ',
      '.auth.ap-northeast-2.amazoncognito.com',
      // Violations go to the API by report-uri alone, the policy's last directive.
      "form-action 'self'; report-uri /api/csp-report\"",
    ]) {
      expect(csp).toContain(directive);
    }
    // A report-to group would make Chrome skip report-uri.
    expect(csp).not.toContain('report-to');
    expect(csp).not.toContain('unsafe-inline');
    expect(csp).not.toContain('unsafe-eval');
    expect(csp).not.toContain('*');
  });

  test('the local dev server is an allowed OAuth callback', () => {
    app.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      CallbackURLs: Match.arrayWith(['http://localhost:4400/']),
      AllowedOAuthFlows: ['code'],
    });
  });

  test("an install's web client returns to the app's URL alone", () => {
    const clients = Object.entries(configuredApp.findResources('AWS::Cognito::UserPoolClient'));
    // The web's own, and the remote MCP's sign-in client (it returns to the app's URL too).
    const web = clients.filter(([id]) => !id.startsWith('McpAuthorization')).map(([, c]) => c);
    expect(web).toHaveLength(1);
    expect(web[0].Properties.CallbackURLs).toHaveLength(1);
    expect(web[0].Properties.LogoutURLs).toHaveLength(1);
    for (const [, client] of clients)
      expect(JSON.stringify(client.Properties)).not.toContain('localhost');
  });

  test('an install with an ID has the remote MCP by default, naming no callback', () => {
    const functions = configuredApp.findResources('AWS::Lambda::Function');
    expect(Object.keys(functions).some((id) => id.startsWith('McpFunction'))).toBe(true);
    const outputs = Object.keys(configuredApp.findOutputs('*'));
    for (const name of ['McpUrl', 'McpClientId', 'McpIssuer', 'McpScope'])
      expect(outputs).toContain(name);
    const routes = Object.values(configuredApp.findResources('AWS::ApiGatewayV2::Route'));
    expect(routes.map((r) => r.Properties.RouteKey)).toContain('ANY /api/mcp');
  });

  test('an install that turns the remote MCP off has none, its web chat stays', () => {
    const functions = mcpOffApp.findResources('AWS::Lambda::Function');
    expect(Object.keys(functions).some((id) => id.startsWith('McpFunction'))).toBe(false);
    expect(Object.keys(functions).some((id) => id.startsWith('ChatQuestionWorker'))).toBe(true);
    mcpOffApp.resourceCountIs('AWS::Cognito::UserPoolResourceServer', 0);
    const outputs = Object.keys(mcpOffApp.findOutputs('*'));
    expect(outputs.filter((key) => key.startsWith('Mcp'))).toEqual([]);
    expect(outputs).toContain('AppUrl');
    const routes = Object.values(mcpOffApp.findResources('AWS::ApiGatewayV2::Route'));
    expect(routes.map((r) => r.Properties.RouteKey)).not.toContain('ANY /api/mcp');
  });

  test('the API names the worker role a customer role trusts, as the install names it', () => {
    for (const [template, role] of [
      [app, 'text2sql-api-role'],
      [configuredApp, 'Knoria-apne2-Worker'],
    ] as const) {
      const [, api] = lambdaNamed('Api', template);
      const arn = JSON.stringify(api.Properties.Environment.Variables.KNORIA_WORKER_ROLE_ARN);
      expect(arn).toContain(`:role/${role}`);
    }
  });
});

describe('graph', () => {
  test('the graph keeps a week of backups', () => {
    graph.hasResourceProperties('AWS::Neptune::DBCluster', { BackupRetentionPeriod: 7 });
  });

  test('Neptune is serverless at the 1 NCU floor, IAM-authenticated, encrypted and protected', () => {
    graph.hasResource('AWS::Neptune::DBCluster', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({
        IamAuthEnabled: true,
        StorageEncrypted: true,
        DeletionProtection: true,
        ServerlessScalingConfiguration: { MinCapacity: 1, MaxCapacity: 2.5 },
      }),
    });
    graph.hasResourceProperties('AWS::Neptune::DBInstance', { DBInstanceClass: 'db.serverless' });
  });

  test('the VPC has no NAT and only free gateway endpoints', () => {
    graph.resourceCountIs('AWS::EC2::NatGateway', 0);
    graph.resourceCountIs('AWS::EC2::InternetGateway', 0);
    const endpoints = Object.values(graph.findResources('AWS::EC2::VPCEndpoint'));
    expect(endpoints.every((e) => e.Properties.VpcEndpointType !== 'Interface')).toBe(true);
    expect(endpoints).toHaveLength(2);
  });

  test('Neptune accepts connections only from graph clients on 8182', () => {
    graph.hasResourceProperties('AWS::EC2::SecurityGroup', {
      GroupDescription: 'Neptune: reachable from graph clients only',
      SecurityGroupIngress: [
        Match.objectLike({ FromPort: 8182, ToPort: 8182, SourceSecurityGroupId: Match.anyValue() }),
      ],
    });
  });
});

describe('edge', () => {
  test('the web ACL is for CloudFront and admits what no rule blocks', () => {
    edge.hasResourceProperties('AWS::WAFv2::WebACL', {
      Scope: 'CLOUDFRONT',
      DefaultAction: { Allow: {} },
    });
  });

  test('bad addresses, bursts, known bad inputs and the common attacks are blocked', () => {
    const [acl] = Object.values(edge.findResources('AWS::WAFv2::WebACL'));
    const rules = acl.Properties.Rules as Array<Record<string, any>>;
    expect(rules.map((r) => [r.Priority, r.Name])).toEqual([
      [0, 'AWSManagedRulesAmazonIpReputationList'],
      [1, 'RequestsPerIp'],
      [2, 'AWSManagedRulesKnownBadInputsRuleSet'],
      [4, 'McpAuthorizationPerIp'],
      [3, 'AWSManagedRulesCommonRuleSet'],
      [5, 'LoopbackUrlsOutsideMcpAuthorization'],
    ]);
    expect(rules[1].Statement.RateBasedStatement).toEqual({
      Limit: REQUESTS_PER_IP_PER_5_MIN,
      EvaluationWindowSec: 300,
      AggregateKeyType: 'IP',
    });
    expect(rules[1].Action).toEqual({ Block: { CustomResponse: { ResponseCode: 429 } } });
    for (const rule of rules.filter((r) => r.Statement.ManagedRuleGroupStatement)) {
      expect(rule.OverrideAction).toEqual({ None: {} });
      expect(rule.Statement.ManagedRuleGroupStatement.VendorName).toBe('AWS');
    }
  });

  test('a large API body is counted, not blocked', () => {
    const [acl] = Object.values(edge.findResources('AWS::WAFv2::WebACL'));
    const common = (acl.Properties.Rules as Array<Record<string, any>>).find(
      (r) => r.Name === 'AWSManagedRulesCommonRuleSet',
    );
    expect(common?.Statement.ManagedRuleGroupStatement.RuleActionOverrides).toEqual([
      { Name: 'SizeRestrictions_BODY', ActionToUse: { Count: {} } },
      { Name: 'EC2MetaDataSSRF_BODY', ActionToUse: { Count: {} } },
      { Name: 'EC2MetaDataSSRF_QUERYARGUMENTS', ActionToUse: { Count: {} } },
      { Name: 'GenericRFI_BODY', ActionToUse: { Count: {} } },
      { Name: 'GenericRFI_QUERYARGUMENTS', ActionToUse: { Count: {} } },
    ]);
  });

  test('loopback URLs pass only to the MCP authorization server and stay blocked elsewhere', () => {
    // EC2MetaDataSSRF_BODY/QUERYARGUMENTS refused Claude Code's DCR and
    // authorize, whose callbacks are http://localhost:<port>/ (RFC 8252).
    const [acl] = Object.values(edge.findResources('AWS::WAFv2::WebACL'));
    const rule = (acl.Properties.Rules as Array<Record<string, any>>).find(
      (r) => r.Name === 'LoopbackUrlsOutsideMcpAuthorization',
    );
    expect(rule?.Action).toEqual({ Block: {} });
    const [labels, outside] = rule?.Statement.AndStatement.Statements;
    expect(
      labels.OrStatement.Statements.map(
        (s: { LabelMatchStatement: { Key: string } }) => s.LabelMatchStatement.Key,
      ),
    ).toEqual([
      'awswaf:managed:aws:core-rule-set:EC2MetaDataSSRF_Body',
      'awswaf:managed:aws:core-rule-set:EC2MetaDataSSRF_QueryArguments',
      'awswaf:managed:aws:core-rule-set:GenericRFI_Body',
      'awswaf:managed:aws:core-rule-set:GenericRFI_QueryArguments',
    ]);
    expect(outside.NotStatement.Statement.ByteMatchStatement).toMatchObject({
      PositionalConstraint: 'STARTS_WITH',
      SearchString: '/oauth/mcp/',
    });
  });

  test('CSP reports skip the common rule set, and only they do', () => {
    const [acl] = Object.values(edge.findResources('AWS::WAFv2::WebACL'));
    const rules = acl.Properties.Rules as Array<Record<string, any>>;
    const common = rules.find((r) => r.Name === 'AWSManagedRulesCommonRuleSet');
    expect(common?.Statement.ManagedRuleGroupStatement.ScopeDownStatement).toEqual({
      NotStatement: {
        Statement: {
          ByteMatchStatement: {
            FieldToMatch: { UriPath: {} },
            PositionalConstraint: 'EXACTLY',
            SearchString: '/api/csp-report',
            TextTransformations: [{ Priority: 0, Type: 'NONE' }],
          },
        },
      },
    });
    // Bad addresses, bursts and known bad inputs still apply to them.
    for (const rule of rules.filter((r) => r.Name !== 'AWSManagedRulesCommonRuleSet')) {
      expect(JSON.stringify(rule)).not.toContain('csp-report');
    }
  });
});

// Actions CDK grants for its own constructs (X-Ray tracing, a Lambda's logs), which no
// call of our code makes: what the reverse check below leaves to CDK.
const CDK_OWN = new Set([
  'xray:PutTraceSegments',
  'xray:PutTelemetryRecords',
  // The worker's role is imported: its Lambda's logs are granted to it by hand.
  'logs:CreateLogStream',
  'logs:PutLogEvents',
]);

describe('the worker and the API are granted every AWS call their code makes', () => {
  // docs/operations/iam/aws-calls.txt lists each call, its IAM actions and who makes it; the Python
  // test keeps it complete against the code. moto enforces no IAM, so this is where a
  // permission missing is seen: before a deploy, not by the first cycle that needs it.
  const lines = readFileSync(path.join(repoRoot, 'docs/operations/iam/aws-calls.txt'), 'utf-8')
    .split('\n')
    .filter((l) => l.trim() && !l.startsWith('#'))
    .map((l) => l.split('|').map((part) => part.trim()));

  // Each backend's calls are checked on an install of it: the default App is OpenSearch's
  // here (its aoss lines), the vector App S3 Vectors' (its s3vectors lines).
  const of = (template: Template) => (line: string[]) =>
    template === vectorApp ? !line[0].startsWith('aoss ') : !line[0].startsWith('s3vectors ');

  function granted(role: (roles: unknown[]) => boolean, template: Template = app): string[] {
    const actions: string[] = [];
    for (const resource of Object.values(template.toJSON().Resources) as {
      Type: string;
      Properties: {
        Roles?: unknown[];
        PolicyDocument: { Statement: { Action: string | string[]; Effect: string }[] };
      };
    }[]) {
      if (resource.Type !== 'AWS::IAM::Policy' || !role(resource.Properties.Roles ?? [])) continue;
      for (const statement of resource.Properties.PolicyDocument.Statement) {
        if (statement.Effect !== 'Allow') continue;
        actions.push(...[statement.Action].flat());
      }
    }
    return actions;
  }

  const matches = (pattern: string, action: string) =>
    new RegExp(`^${pattern.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*')}$`).test(
      action,
    );

  test.each([
    ['worker', 'opensearch'],
    ['api', 'opensearch'],
    ['worker', 's3vectors'],
    ['api', 's3vectors'],
  ] as const)('%s (%s)', (who, backend) => {
    const template = backend === 's3vectors' ? vectorApp : app;
    const roles = {
      // The worker's role is imported by name (managed outside CDK); CDK adds its statements.
      worker: granted((r) => r.includes('text2sql-api-role'), template),
      api: granted(
        (r) => r.some((x) => JSON.stringify(x).includes('ApiFunctionServiceRole')),
        template,
      ),
    };

    const missing = lines
      .filter(of(template))
      .filter(([, , by]) => by.split(/\s+/).includes(who))
      .flatMap(([call, actions]) =>
        actions
          .split(/\s+/)
          // "-" means the operation needs no IAM grant (GetCallerIdentity).
          .filter((a) => a !== '-')
          .filter((a) => !roles[who].some((g) => matches(g, a)))
          .map((a) => `${call}: ${a}`),
      );
    expect(missing).toEqual([]);
  });

  // The other way: a granted action no listed call of that role needs is a permission
  // the role holds for nothing. CDK's own grants for its constructs are named here.
  test.each([
    ['worker', 'opensearch'],
    ['api', 'opensearch'],
    ['worker', 's3vectors'],
    ['api', 's3vectors'],
  ] as const)('%s (%s) is granted nothing its calls do not need', (who, backend) => {
    const template = backend === 's3vectors' ? vectorApp : app;
    const roles = {
      worker: granted((r) => r.includes('text2sql-api-role'), template),
      api: granted(
        (r) => r.some((x) => JSON.stringify(x).includes('ApiFunctionServiceRole')),
        template,
      ),
    };
    const needed = lines
      .filter(of(template))
      .filter(([, , by]) => by.split(/\s+/).includes(who))
      .flatMap(([, actions]) => actions.split(/\s+/));
    const unused = [...new Set(roles[who])]
      .filter((g) => !CDK_OWN.has(g))
      .filter((g) => !needed.some((a) => matches(g, a)))
      .sort();
    expect(unused).toEqual([]);
  });
});

// The roles narrower than their code's classes: granted docs/operations/iam/narrow-roles.json's actions
// and CDK's own for the construct, and nothing else (packages/adapters/tests/test_narrow_roles.py
// keeps the file up with the code).
test('realtime observes retained data and keeps ephemeral subscriptions in its own table', () => {
  data.hasResourceProperties('AWS::DynamoDB::GlobalTable', {
    StreamSpecification: { StreamViewType: 'NEW_IMAGE' },
  });
  app.hasResource('AWS::DynamoDB::GlobalTable', {
    DeletionPolicy: 'Delete',
    Properties: Match.objectLike({
      TimeToLiveSpecification: { AttributeName: 'expires_at', Enabled: true },
    }),
  });
  app.hasResourceProperties('AWS::ApiGatewayV2::Api', {
    ProtocolType: 'WEBSOCKET',
    RouteSelectionExpression: '$request.body.action',
  });
  app.hasResourceProperties('AWS::Lambda::EventSourceMapping', {
    Enabled: false,
    FunctionResponseTypes: ['ReportBatchItemFailures'],
    StartingPosition: 'LATEST',
    BisectBatchOnFunctionError: true,
    MaximumRetryAttempts: 5,
    MaximumRecordAgeInSeconds: 300,
  });
  configuredApp.hasResourceProperties('AWS::Lambda::EventSourceMapping', { Enabled: true });
  // One role per function: the routes' and delivery's (each one's actions: the narrow test below).
  const functions = Object.values(app.findResources('AWS::Lambda::Function'));
  const roleOf = (handler: string) =>
    JSON.stringify(
      functions.find((f) => f.Properties.Handler === `knoria_worker.realtime_worker.${handler}`)!
        .Properties.Role,
    );
  expect(roleOf('handler')).toContain('RealtimeRouterRole');
  expect(roleOf('fanout')).toContain('RealtimeFanoutRole');
  // The attributes the access reads project (adapters/persistence/realtime_access.py), the
  // keys beside them: IAM refuses a GetItem projecting one it does not list, and with it
  // every subscription and heartbeat (as the member's scope_rows once was).
  const access = readFileSync(
    path.join(repoRoot, 'packages/adapters/persistence/realtime_access.py'),
    'utf8',
  );
  const names = Object.fromEntries(
    [...access.matchAll(/"(#\w+)": "(\w+)"/g)].map((m) => [m[1], m[2]]),
  );
  const projected = [...access.matchAll(/ProjectionExpression="([^"]+)"/g)].flatMap((m) =>
    m[1].split(',').map((a) => names[a.trim()] ?? a.trim()),
  );
  expect(projected).toContain('scope_rows');
  for (const role of ['RealtimeRouterRole', 'RealtimeFanoutRole']) {
    const statements = Object.values(app.findResources('AWS::IAM::Policy'))
      .filter((p) => JSON.stringify(p.Properties.Roles).includes(role))
      .flatMap((p) => p.Properties.PolicyDocument.Statement);
    const read = statements.find((s) => s.Condition?.['ForAllValues:StringEquals']);
    expect(read.Action).toBe('dynamodb:GetItem');
    expect(read.Condition['ForAllValues:StringLike']).toEqual({
      'dynamodb:LeadingKeys': ['PROJECT#*'],
    });
    // The list holds only for a read that names its attributes: one naming none reads all.
    expect(read.Condition.StringEqualsIfExists).toEqual({
      'dynamodb:Select': 'SPECIFIC_ATTRIBUTES',
    });
    expect([...read.Condition['ForAllValues:StringEquals']['dynamodb:Attributes']].sort()).toEqual(
      [...new Set(['PK', 'SK', ...projected])].sort(),
    );
    const manage = statements.find((s) =>
      [s.Action].flat().includes('execute-api:ManageConnections'),
    );
    expect(JSON.stringify(manage.Resource)).toContain('/live/*/@connections/*');
    const writes = statements.filter((s) =>
      [s.Action]
        .flat()
        .some((a: string) => ['dynamodb:PutItem', 'dynamodb:DeleteItem'].includes(a)),
    );
    expect(writes).toHaveLength(1);
    expect(JSON.stringify(writes[0].Resource)).toContain('RealtimeConnections');
    expect(JSON.stringify(writes)).not.toContain('Fn::ImportValue');
  }
});

const narrow = JSON.parse(
  readFileSync(path.join(repoRoot, 'docs/operations/iam/narrow-roles.json'), 'utf-8'),
);
test.each([
  'graph',
  'steward',
  'answerer',
  'evaluator',
  'mcp',
  'realtime_router',
  'realtime_fanout',
  'mcp_auth',
  'mcp_audit',
  'mcp_identity_sync',
  'mcp_management',
])('the %s role is granted what it does and nothing else', (who) => {
  const spec = narrow[who] as { role: string; actions: string[]; own: string[] };
  // The role's search actions are its backend's: the default App is OpenSearch's here.
  expect(grantedTo(spec.role, app)).toEqual(
    [...new Set([...spec.actions, ...spec.own])].filter((a) => !a.startsWith('s3vectors:')).sort(),
  );
});

// JDBC connections Knoria makes (way B): an install's only, in two roles of their own.
test.each(['discovery', 'provisioner'])(
  'the managed connections %s role is granted what it does and nothing else',
  (who) => {
    const spec = narrow[who] as { role: string; actions: string[]; own: string[] };
    expect(grantedTo(spec.role, configuredApp)).toEqual(
      [...new Set([...spec.actions, ...spec.own])].sort(),
    );
    expect(grantedTo(spec.role, app)).toEqual([]); // no install id: not made
  },
);

// Every IAM grant on Resource "*" says why where it is granted: its policy (or role) carries
// the reason, in cdk-nag's AwsSolutions-IAM5 suppression format, naming each such action.
test.each([
  'data',
  'graph',
  'edge',
  'app',
  'configuredApp',
  'mcpOffApp',
  'rotatingApp',
  'lanceData',
  'retiringData',
  'lanceApp',
  'vectorData',
  'vectorApp',
])('every grant on Resource * in the %s template says why', (name) => {
  const templates: Record<string, Template> = {
    data,
    graph,
    edge,
    app,
    configuredApp,
    mcpOffApp,
    rotatingApp,
    lanceData,
    retiringData,
    lanceApp,
    vectorData,
    vectorApp,
  };
  expect(unexplainedWildcards(templates[name])).toEqual([]);
});

test('a wildcard grant needs an HTTPS documentation page hosted by AWS', () => {
  const action = 'xray:PutTraceSegments';
  const missing = (doc: string) =>
    unexplainedWildcards(
      Template.fromJSON({
        Resources: {
          Grant: {
            Type: 'AWS::IAM::ManagedPolicy',
            Properties: {
              PolicyDocument: { Statement: [{ Effect: 'Allow', Action: action, Resource: '*' }] },
            },
            Metadata: {
              cdk_nag: {
                rules_to_suppress: [
                  {
                    id: 'AwsSolutions-IAM5',
                    applies_to: ['Resource::*'],
                    reason: `${action}: tracing (${doc}).`,
                  },
                ],
              },
            },
          },
        },
      }),
    );
  expect(missing('https://docs.aws.amazon.com/xray/latest/devguide/')).toEqual([]);
  expect(missing('https://example.org/?ref=https://docs.aws.amazon.com/xray/')).toEqual([
    `Grant ${action}`,
  ]);
});

test('a role the provisioner makes carries the boundary, and it passes only its connectors', () => {
  const policies = Object.values(configuredApp.findResources('AWS::IAM::Policy'))
    .filter((p) =>
      JSON.stringify(p.Properties.Roles).includes('ManagedConnectionsProvisionerServiceRole'),
    )
    .flatMap((p) => p.Properties.PolicyDocument.Statement);
  const role = policies.find((s) => [s.Action].flat().includes('iam:CreateRole'));
  expect(JSON.stringify(role.Resource)).toContain(':role/knoria-apne2-conn-*');
  expect(JSON.stringify(role.Condition)).toContain('iam:PermissionsBoundary');
  const pass = policies.find((s) => [s.Action].flat().includes('iam:PassRole'));
  expect(JSON.stringify(pass.Resource)).toContain(':role/knoria-apne2-conn-*-connector');
  expect(pass.Condition).toEqual({
    StringEquals: { 'iam:PassedToService': 'lambda.amazonaws.com' },
  });
  const create = policies.find((s) => [s.Action].flat().includes('lambda:CreateFunction'));
  expect(create.Condition).toEqual({
    'ForAnyValue:StringEquals': {
      'aws:CalledVia': ['athena.amazonaws.com', 'cloudformation.amazonaws.com'],
    },
  });
  expect(policies.some((s) => [s.Action].flat().includes('lambda:UpdateFunctionCode'))).toBe(false);
  const deleteGroup = policies.find((s) => [s.Action].flat().includes('ec2:DeleteSecurityGroup'));
  expect(deleteGroup.Condition).toEqual({
    StringEquals: { 'aws:ResourceTag/knoria:install': 'apne2' },
  });
  configuredApp.hasResourceProperties('AWS::IAM::ManagedPolicy', {
    ManagedPolicyName: 'knoria-apne2-conn-boundary',
  });
  // A connector reads its query's status in the install's workgroup alone, as its readers
  // start them there: nothing of Athena's on "*".
  const [boundary] = Object.values(configuredApp.findResources('AWS::IAM::ManagedPolicy')).filter(
    (p) => p.Properties.ManagedPolicyName === 'knoria-apne2-conn-boundary',
  );
  const athena = (
    boundary.Properties.PolicyDocument.Statement as { Action: string[]; Resource: unknown }[]
  ).filter((s) => [s.Action].flat().some((a) => String(a).startsWith('athena:')));
  expect(athena.some((s) => [s.Resource].flat().includes('*'))).toBe(false);
  const status = athena.filter((s) => [s.Action].flat().includes('athena:GetQueryExecution'));
  expect(JSON.stringify(status.map((s) => s.Resource))).toContain(':workgroup/knoria-apne2-conn');
  configuredApp.hasResourceProperties('AWS::Athena::WorkGroup', { Name: 'knoria-apne2-conn' });
});

test.each(['answerer', 'mcp'])('the %s role searches S3 Vectors on an install of it', (who) => {
  const spec = narrow[who] as { role: string; actions: string[]; own: string[] };
  expect(grantedTo(spec.role, vectorApp)).toEqual(
    [...new Set([...spec.actions, ...spec.own])].filter((a) => !a.startsWith('aoss:')).sort(),
  );
});

function grantedTo(role: string, template: Template): string[] {
  const granted = new Set<string>();
  for (const resource of Object.values(template.toJSON().Resources) as {
    Type: string;
    Properties: {
      Roles?: unknown[];
      PolicyDocument: { Statement: { Action: string | string[] }[] };
    };
  }[]) {
    if (resource.Type !== 'AWS::IAM::Policy') continue;
    if (!(resource.Properties.Roles ?? []).some((r) => JSON.stringify(r).includes(role))) continue;
    for (const s of resource.Properties.PolicyDocument.Statement)
      for (const a of [s.Action].flat()) granted.add(a);
  }
  return [...granted].sort();
}

test('the CSV scoped reader reads CSV data alone, and only the worker may assume it', () => {
  const roles = app.findResources('AWS::IAM::Role');
  const [reader] = Object.entries(roles).filter(([id]) => id.startsWith('CsvScopedReader'));
  expect(reader).toBeDefined();
  const trust = JSON.stringify(reader[1].Properties.AssumeRolePolicyDocument);
  expect(trust).toContain('text2sql-api-role');
  const granted = Object.values(app.findResources('AWS::IAM::Policy'))
    .filter((p) => JSON.stringify(p.Properties.Roles).includes(reader[0]))
    .flatMap((p) => p.Properties.PolicyDocument.Statement)
    .flatMap((s: { Action: string | string[] }) => [s.Action].flat());
  // Reads and query results: nothing that deletes or creates.
  expect(granted.filter((a: string) => /Delete|Create|BatchCreate/.test(a))).toEqual([]);
  expect(granted).toContain('athena:StartQueryExecution');
});

test('a copied warehouse is kept private, encrypted, owned by us, and unversioned', () => {
  const buckets = data.findResources('AWS::S3::Bucket');
  const [copies] = Object.entries(buckets).filter(([id]) => id.startsWith('Copies'));
  expect(copies).toBeDefined();
  const props = copies[1].Properties;
  expect(props.PublicAccessBlockConfiguration).toEqual({
    BlockPublicAcls: true,
    BlockPublicPolicy: true,
    IgnorePublicAcls: true,
    RestrictPublicBuckets: true,
  });
  expect(JSON.stringify(props.BucketEncryption)).toContain('AES256');
  expect(props.OwnershipControls.Rules).toEqual([{ ObjectOwnership: 'BucketOwnerEnforced' }]);
  expect(props.VersioningConfiguration).toBeUndefined();
  // TLS only: the bucket policy denies a request not over TLS.
  const policies = Object.values(data.findResources('AWS::S3::BucketPolicy'));
  const own = policies.filter((p) => JSON.stringify(p.Properties.Bucket).includes(copies[0]));
  expect(JSON.stringify(own)).toContain('aws:SecureTransport');
});

test("a copy's query results go to its project's folder, which the workgroup does not override", () => {
  // Enforced, Athena writes to the workgroup root, outside the scoped session's grant.
  app.hasResourceProperties('AWS::Athena::WorkGroup', {
    Name: 'knoria-copy',
    WorkGroupConfiguration: Match.objectLike({
      EnforceWorkGroupConfiguration: false,
      BytesScannedCutoffPerQuery: 100 * 1024 ** 3,
    }),
  });
});

test('the copy reader reads the copies alone, and only the worker may assume it', () => {
  const roles = app.findResources('AWS::IAM::Role');
  const [reader] = Object.entries(roles).filter(([id]) => id.startsWith('CopyScopedReader'));
  expect(reader).toBeDefined();
  expect(JSON.stringify(reader[1].Properties.AssumeRolePolicyDocument)).toContain(
    'text2sql-api-role',
  );
  const statements = Object.values(app.findResources('AWS::IAM::Policy'))
    .filter((p) => JSON.stringify(p.Properties.Roles).includes(reader[0]))
    .flatMap((p) => p.Properties.PolicyDocument.Statement);
  const granted = statements.flatMap((s: { Action: string | string[] }) => [s.Action].flat());
  expect(granted.filter((a: string) => /Delete|Create|BatchCreate/.test(a))).toEqual([]);
  // Its Glue reach is the copies' databases alone, never the CSV ones (knoria_*).
  const glue = JSON.stringify(
    statements.filter((s: { Action: string | string[] }) =>
      [s.Action].flat().some((a) => a.startsWith('glue:')),
    ),
  );
  expect(glue).toContain('database/kcopy_*');
  expect(glue).not.toContain('knoria_*');
});

describe('the steward image context', () => {
  // A tree shaped like the repository: what the Dockerfile copies, and what it does not.
  function tree(): string {
    const root = mkdtempSync(path.join(tmpdir(), 'steward-context-'));
    const files = {
      'pyproject.toml': 'p',
      'uv.lock': 'u',
      'pnpm-lock.yaml': 'l',
      'package.json': '{}',
      '.git/HEAD': 'h',
      '.gitlab-ci.yml': 'g',
      'docs/a.md': 'd',
      'scripts/s.py': 's',
      'packages/core/c.py': 'c',
      'packages/application/f.py': 'f',
      'packages/adapters/a.py': 'a',
      'packages/mcp_contract/m.py': 'm',
      'packages/core/__pycache__/c.pyc': 'x',
      'packages/apps/api/src/a.py': 'a',
      'packages/apps/api/tests/test_a.py': 't',
      'packages/apps/api/tests/fixtures/f.json': '{}',
      'packages/core/tests/test_c.py': 't',
      'packages/apps/steward/Dockerfile': 'FROM scratch',
      'packages/apps/steward/src/s.py': 's',
      'packages/apps/web/src/w.ts': 'w',
      'packages/infra/i.ts': 'i',
    };
    for (const [name, text] of Object.entries(files)) {
      mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
      writeFileSync(path.join(root, name), text);
    }
    return root;
  }
  const print = (root: string) => FileSystem.fingerprint(root, { exclude: stewardContext(root) });

  test('holds exactly what the Dockerfile copies', () => {
    const root = tree();
    const staged = mkdtempSync(path.join(tmpdir(), 'steward-staged-'));
    FileSystem.copyDirectory(root, staged, { exclude: stewardContext(root) });
    for (const kept of [
      'pyproject.toml',
      'uv.lock',
      'packages/core/c.py',
      'packages/application/f.py',
      'packages/adapters/a.py',
      'packages/mcp_contract/m.py',
      'packages/apps/api/src/a.py',
      'packages/apps/steward/Dockerfile',
      'packages/apps/steward/src/s.py',
    ]) {
      expect(existsSync(path.join(staged, kept))).toBe(true);
    }
    for (const left of [
      'pnpm-lock.yaml',
      '.git',
      '.gitlab-ci.yml',
      'docs',
      'scripts',
      'packages/apps/web',
      'packages/infra',
    ]) {
      expect(existsSync(path.join(staged, left))).toBe(false);
    }
    expect(existsSync(path.join(staged, 'packages/core/__pycache__'))).toBe(false);
    expect(existsSync(path.join(staged, 'packages/apps/api/tests'))).toBe(false);
    expect(existsSync(path.join(staged, 'packages/core/tests'))).toBe(false);
  });

  test('a web, docs, lockfile or cache change does not rebuild it; a copied file does', () => {
    const root = tree();
    const before = print(root);
    for (const name of [
      'packages/apps/web/src/w.ts',
      'docs/a.md',
      'pnpm-lock.yaml',
      '.git/HEAD',
      'packages/core/__pycache__/c.pyc',
      'packages/apps/api/tests/test_a.py',
      'packages/apps/api/tests/fixtures/f.json',
    ]) {
      writeFileSync(path.join(root, name), 'changed');
    }
    expect(print(root)).toBe(before);
    writeFileSync(path.join(root, 'packages/core/c.py'), 'changed');
    expect(print(root)).not.toBe(before);
  });
});

describe('the answerer image context', () => {
  function tree(): string {
    const root = mkdtempSync(path.join(tmpdir(), 'answerer-context-'));
    const files = {
      'pyproject.toml': 'p',
      'uv.lock': 'u',
      'pnpm-lock.yaml': 'l',
      'docs/a.md': 'd',
      'packages/core/c.py': 'c',
      'packages/application/f.py': 'f',
      'packages/adapters/a.py': 'a',
      'packages/mcp_contract/m.py': 'm',
      'packages/apps/api/src/a.py': 'a',
      'packages/apps/api/tests/test_a.py': 't',
      'packages/apps/answerer/Dockerfile': 'FROM scratch',
      'packages/apps/answerer/src/m.py': 'm',
      'packages/apps/answerer/tests/test_m.py': 't',
      'packages/apps/steward/src/s.py': 's',
      'packages/apps/web/src/w.ts': 'w',
    };
    for (const [name, text] of Object.entries(files)) {
      mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
      writeFileSync(path.join(root, name), text);
    }
    return root;
  }

  test('holds exactly what its Dockerfile copies: not the steward, not the web', () => {
    const root = tree();
    const staged = mkdtempSync(path.join(tmpdir(), 'answerer-staged-'));
    FileSystem.copyDirectory(root, staged, { exclude: answererContext(root) });
    for (const kept of [
      'pyproject.toml',
      'uv.lock',
      'packages/core/c.py',
      'packages/application/f.py',
      'packages/adapters/a.py',
      'packages/mcp_contract/m.py',
      'packages/apps/api/src/a.py',
      'packages/apps/answerer/Dockerfile',
      'packages/apps/answerer/src/m.py',
    ]) {
      expect(existsSync(path.join(staged, kept))).toBe(true);
    }
    for (const left of [
      'pnpm-lock.yaml',
      'docs',
      'packages/apps/steward',
      'packages/apps/web',
      'packages/apps/api/tests',
      'packages/apps/answerer/tests',
    ]) {
      expect(existsSync(path.join(staged, left))).toBe(false);
    }
    // What the Dockerfile copies is what the context holds.
    const dockerfile = readFileSync(
      path.join(repoRoot, 'packages/apps/answerer/Dockerfile'),
      'utf-8',
    );
    const copied = [...dockerfile.matchAll(/^COPY (?!--)(.+) \S+$/gm)].flatMap((m) =>
      m[1].split(' '),
    );
    expect(copied.sort()).toEqual(
      [
        'pyproject.toml',
        'uv.lock',
        'packages/core',
        'packages/application',
        'packages/adapters',
        'packages/mcp_contract',
        'packages/apps/api',
        'packages/apps/answerer',
      ].sort(),
    );
  });

  test('a steward-only change does not rebuild it; an answerer file does', () => {
    const root = tree();
    const print = () => FileSystem.fingerprint(root, { exclude: answererContext(root) });
    const before = print();
    writeFileSync(path.join(root, 'packages/apps/steward/src/s.py'), 'changed');
    writeFileSync(path.join(root, 'packages/apps/answerer/tests/test_m.py'), 'changed');
    expect(print()).toBe(before);
    writeFileSync(path.join(root, 'packages/apps/answerer/src/m.py'), 'changed');
    expect(print()).not.toBe(before);
  });
});

/** WCAG 2 contrast ratio of two RRGGBB(AA) colours, opaque. */
function contrast(a: string, b: string) {
  const luminance = (hex: string) => {
    const [r, g, bl] = [0, 2, 4].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe('the MCP contract is bundled only where it is served or consumed', () => {
  test('the workers depend on no MCP; the API, the answerer, MCP and evaluations do', () => {
    // Every Lambda but the API's, the MCP endpoint's and the evaluation worker's is
    // knoria-worker's bundle.
    expect(workspaceDependencies(repoRoot, 'knoria-worker')).not.toContain('knoria-mcp-contract');
    expect(workspaceDependencies(repoRoot, 'knoria-evaluation-worker')).toContain(
      'knoria-mcp-contract',
    );
    expect(workspaceDependencies(repoRoot, 'knoria-adapters')).not.toContain('knoria-mcp-contract');
    for (const pkg of ['knoria-api', 'knoria-answerer', 'knoria-mcp'])
      expect(workspaceDependencies(repoRoot, pkg)).toContain('knoria-mcp-contract');
    const adapters = readFileSync(path.join(repoRoot, 'packages/adapters/pyproject.toml'), 'utf-8');
    expect(adapters).not.toMatch(/"(mcp|httpx)[>=<]/);
  });

  test('a function whose package imports a workspace package its bundle leaves out is refused', () => {
    const stack = new Stack(new App({ context: { 'aws:cdk:bundling-stacks': [] } }), 'Bundle', {
      env,
    });
    expect(
      () =>
        new PythonFunction(stack, 'Api', {
          repoRoot,
          uvPackage: 'knoria-api',
          handler: 'knoria_api.lambda_handler.handler',
        }),
    ).toThrow(/knoria-mcp-contract/);
  });
});

describe('install names', () => {
  test("with no install ID, every name is the deployed production install's", () => {
    const legacy = installNames(undefined, 'ap-northeast-2');
    expect(legacy).toMatchObject({
      edgeStack: 'Knoria-Edge',
      dataStack: 'Knoria-Data',
      graphStack: 'Knoria-Graph',
      ontopStack: 'Knoria-Ontop',
      appStack: 'Knoria-App',
      workerRole: 'text2sql-api-role',
      dashboard: 'Knoria',
      cognitoDomainPrefix: 'knoria-login',
      csvWorkgroup: 'knoria',
      copyWorkgroup: 'knoria-copy',
      csvDatabasePrefix: 'knoria_',
      copyDatabasePrefix: 'kcopy_',
      metricNamespace: 'Knoria',
      ontopDomain: 'knoria.internal',
      tags: {},
      environment: {},
    });
    expect(legacy.id).toBeUndefined();
  });

  test('an install ID names everything an account or region holds once', () => {
    expect(installNames('acme2', 'eu-west-1')).toEqual({
      id: 'acme2',
      edgeStack: 'Knoria-acme2-Edge',
      dataStack: 'Knoria-acme2-Data',
      graphStack: 'Knoria-acme2-Graph',
      ontopStack: 'Knoria-acme2-Ontop',
      appStack: 'Knoria-acme2-App',
      workerRole: 'Knoria-acme2-Worker',
      dashboard: 'Knoria-acme2',
      cognitoDomainPrefix: 'knoria-login-acme2',
      csvWorkgroup: 'knoria-acme2',
      copyWorkgroup: 'knoria-acme2-copy',
      searchCollection: 'knoria-acme2-search',
      runtimes: {
        steward: 'knoria_acme2_steward',
        evaluator: 'knoria_acme2_evaluator',
        answerer: 'knoria_acme2_answerer',
      },
      csvDatabasePrefix: 'knoriaacme2_',
      copyDatabasePrefix: 'kcopyacme2_',
      metricNamespace: 'Knoria/acme2',
      ontopDomain: 'knoria-acme2.internal',
      tags: { 'knoria:install': 'acme2', 'knoria:region': 'eu-west-1' },
      environment: {
        KNORIA_CSV_DATABASE_PREFIX: 'knoriaacme2_',
        KNORIA_COPY_DATABASE_PREFIX: 'kcopyacme2_',
        KNORIA_METRIC_NAMESPACE: 'Knoria/acme2',
      },
    });
  });

  test('the longest ID fits every limit', () => {
    const names = installNames('abcdefghijkl', 'ap-southeast-2');
    expect(names.workerRole.length).toBeLessThanOrEqual(64);
    // Cognito: 63 at most, with the account appended.
    expect(`${names.cognitoDomainPrefix}-123456789012`.length).toBeLessThanOrEqual(63);
    for (const runtime of Object.values(names.runtimes)) {
      expect(runtime).toMatch(/^[a-zA-Z][a-zA-Z0-9_]{0,47}$/);
    }
    // Athena workgroups: 128; Glue databases: 255, lowercase, letters digits and _.
    expect(names.copyWorkgroup.length).toBeLessThanOrEqual(128);
    expect(names.copyDatabasePrefix).toMatch(/^[a-z0-9_]+$/);
  });

  test.each([
    ['a', 'lowercase letters and digits'],
    ['1abc', 'lowercase letters and digits'],
    ['Acme', 'lowercase letters and digits'],
    ['ac-me', 'lowercase letters and digits'],
    ['ac_me', 'lowercase letters and digits'],
    ['abcdefghijklm', 'lowercase letters and digits'],
    ['copy', 'reserved'],
    ['app', 'reserved'],
    ['myaws', 'Cognito refuses'],
    ['amazonx', 'Cognito refuses'],
  ])('install ID %s is refused (%s)', (id, why) => {
    expect(() => installNames(id, 'us-east-1')).toThrow(why);
  });

  test("no install's Glue prefix begins another's, nor the legacy one's", () => {
    const prefixes = [undefined, 'ab', 'abc', 'kcopy', 'knoria1']
      .map((id) => installNames(id, 'us-east-1'))
      .flatMap((n) => [n.csvDatabasePrefix, n.copyDatabasePrefix]);
    for (const a of prefixes) {
      for (const b of prefixes) if (a !== b) expect(b.startsWith(a)).toBe(false);
    }
  });

  test('with no install ID, the template takes the legacy names and no install setting', () => {
    const [dashboard] = Object.values(app.findResources('AWS::CloudWatch::Dashboard'));
    expect(dashboard.Properties.DashboardName).toBe('Knoria');
    app.hasResourceProperties('AWS::Cognito::UserPoolDomain', {
      Domain: 'knoria-login-123456789012',
    });
    const text = JSON.stringify(app.toJSON());
    expect(text).not.toContain('KNORIA_CSV_DATABASE_PREFIX');
    expect(text).not.toContain('KNORIA_METRIC_NAMESPACE');
    expect(text).not.toContain('knoria:install');
  });

  test("an install's template takes its names, and its functions are told the runtime ones", () => {
    const [dashboard] = Object.values(configuredApp.findResources('AWS::CloudWatch::Dashboard'));
    expect(dashboard.Properties.DashboardName).toBe('Knoria-apne2');
    configuredApp.hasResourceProperties('AWS::Cognito::UserPoolDomain', {
      Domain: 'knoria-login-apne2-123456789012',
    });
    for (const name of ['knoria-apne2', 'knoria-apne2-copy']) {
      configuredApp.hasResourceProperties('AWS::Athena::WorkGroup', { Name: name });
    }
    const runtimes = Object.values(
      configuredApp.findResources('AWS::BedrockAgentCore::Runtime'),
    ).map((r) => r.Properties.AgentRuntimeName);
    expect(runtimes.sort()).toEqual([
      'knoria_apne2_answerer',
      'knoria_apne2_evaluator',
      'knoria_apne2_steward',
    ]);
    // The alarms read the install's own metrics.
    const namespaces = new Set(
      Object.values(configuredApp.findResources('AWS::CloudWatch::Alarm'))
        .map((a) => a.Properties.Namespace)
        .filter(Boolean),
    );
    expect([...namespaces].filter((n) => String(n).startsWith('Knoria'))).toEqual(['Knoria/apne2']);
    // Every policy the worker holds is on the install's role, its Glue grants on its prefixes.
    const workerPolicies = Object.values(configuredApp.findResources('AWS::IAM::Policy')).filter(
      (p) => JSON.stringify(p.Properties.Roles ?? []).includes('Knoria-apne2-Worker'),
    );
    expect(workerPolicies.length).toBeGreaterThan(5);
    const text = JSON.stringify(configuredApp.toJSON());
    expect(text).not.toContain('text2sql-api-role');
    expect(text).not.toMatch(/:database\/(knoria|kcopy)_/);
    expect(text).toContain(':database/knoriaapne2_*');
    expect(text).toContain(':database/kcopyapne2_*');
    // Each function that calls a model (and so says its cost metrics) is told the
    // prefixes and namespace.
    let told = 0;
    for (const [id, fn] of Object.entries(configuredApp.findResources('AWS::Lambda::Function'))) {
      const variables = fn.Properties.Environment?.Variables ?? {};
      if (!('KNORIA_LLM_MODEL_ID' in variables)) continue;
      told += 1;
      expect([id, variables.KNORIA_METRIC_NAMESPACE]).toEqual([id, 'Knoria/apne2']);
      expect([id, variables.KNORIA_COPY_DATABASE_PREFIX]).toEqual([id, 'kcopyapne2_']);
    }
    expect(told).toBeGreaterThan(5);
    for (const r of Object.values(configuredApp.findResources('AWS::BedrockAgentCore::Runtime'))) {
      expect(r.Properties.EnvironmentVariables.KNORIA_METRIC_NAMESPACE).toBe('Knoria/apne2');
    }
  });
});

describe('search on LanceDB (the default install)', () => {
  test('its data is a directory bucket in one zone and a commit lock, no collection', () => {
    lanceData.resourceCountIs('AWS::OpenSearchServerless::Collection', 0);
    lanceData.hasResource('AWS::S3Express::DirectoryBucket', {
      DeletionPolicy: 'Retain',
      Properties: {
        BucketName: 'knoria-search--apne2-az3--x-s3',
        DataRedundancy: 'SingleAvailabilityZone',
        LocationName: 'apne2-az3',
      },
    });
    lanceData.hasResourceProperties('AWS::DynamoDB::GlobalTable', {
      KeySchema: [
        { AttributeName: 'base_uri', KeyType: 'HASH' },
        { AttributeName: 'version', KeyType: 'RANGE' },
      ],
    });
    // Moving off OpenSearch: one Data deploy keeps the collection beside the bucket.
    retiringData.resourceCountIs('AWS::OpenSearchServerless::Collection', 1);
    retiringData.resourceCountIs('AWS::S3Express::DirectoryBucket', 1);
    // ...and its exports, which the App still running on it imports until it moves.
    const exported = JSON.stringify(retiringData.toJSON().Outputs);
    expect(exported).toContain('SearchCollection');
    expect(exported).toContain('CollectionEndpoint');
  });

  test('its service has the bucket sessions and the lock, and every searcher may invoke it', () => {
    const functions = lanceApp.findResources('AWS::Lambda::Function');
    const [id, service] = Object.entries(functions).find(([name]) =>
      name.startsWith('SearchService'),
    )!;
    expect(service.Properties.PackageType).toBe('Image');
    expect(service.Properties.Architectures).toEqual(['arm64']);
    expect(JSON.stringify(service.Properties.Environment.Variables.KNORIA_SEARCH_URI)).toContain(
      's3+ddb://knoria-search--apne2-az3--x-s3?ddbTableName=',
    );
    const policies = Object.values(lanceApp.findResources('AWS::IAM::Policy'));
    const text = (p: any) => JSON.stringify(p.Properties.PolicyDocument);
    const own = policies.filter((p) =>
      JSON.stringify(p.Properties.Roles).includes(id.slice(0, 13)),
    );
    expect(own.some((p) => text(p).includes('s3express:CreateSession'))).toBe(true);
    const invoke = Object.entries(lanceApp.findResources('AWS::IAM::Policy')).find(([name]) =>
      name.startsWith('SearchServiceInvoke'),
    )![1];
    expect(invoke.Properties.Roles).toHaveLength(4);
    expect(text(invoke)).toContain('lambda:InvokeFunction');
    // No collection grant is left, and the processes say the backend and the function.
    expect(policies.some((p) => text(p).includes('aoss:'))).toBe(false);
    lanceApp.resourceCountIs('AWS::OpenSearchServerless::AccessPolicy', 0);
    const [, api] = lambdaNamed('ApiFunction', lanceApp);
    expect(api.Properties.Environment.Variables.KNORIA_SEARCH_BACKEND).toBe('lancedb');
    expect(api.Properties.Environment.Variables.KNORIA_SEARCH_ENDPOINT).toBeUndefined();
    // No empty value is sent (a Lambda's environment is at most 4 KB, and an unset
    // setting reads as its empty default), and the state machines are named, their ARNs'
    // common part said once.
    const variables = api.Properties.Environment.Variables;
    expect(Object.entries(variables).filter(([, v]) => v === '')).toEqual([]);
    expect(JSON.stringify(variables.KNORIA_ANALYSIS_STATE_MACHINE_ARN)).toContain('Name');
    expect(JSON.stringify(variables.KNORIA_STATE_MACHINE_PREFIX)).toContain(':stateMachine:');
    expect(
      JSON.stringify(api.Properties.Environment.Variables.KNORIA_SEARCH_FUNCTION_NAME),
    ).toContain('SearchService');
  });
});

describe('an install searching with S3 Vectors (the default)', () => {
  test('keeps one vector bucket, retained with the stack, and no other search store', () => {
    vectorData.hasResource('AWS::S3Vectors::VectorBucket', {
      DeletionPolicy: 'Retain',
      Properties: { VectorBucketName: 'knoria-apne2-search' },
    });
    vectorData.resourceCountIs('AWS::OpenSearchServerless::Collection', 0);
    vectorData.resourceCountIs('AWS::S3Express::DirectoryBucket', 0);
  });

  test('names the bucket to every searching process and runs no search service', () => {
    const [, api] = lambdaNamed('ApiFunction', vectorApp);
    const variables = api.Properties.Environment.Variables;
    expect(variables.KNORIA_SEARCH_BACKEND).toBe('s3vectors');
    expect(variables.KNORIA_SEARCH_VECTOR_BUCKET).toBe('knoria-apne2-search');
    expect(variables.KNORIA_SEARCH_ENDPOINT ?? '').toBe('');
    const functions = Object.keys(vectorApp.findResources('AWS::Lambda::Function'));
    expect(functions.some((id) => id.startsWith('SearchService'))).toBe(false);
    vectorApp.resourceCountIs('AWS::OpenSearchServerless::AccessPolicy', 0);
  });

  test('grants each role what it does there: the worker writes, the API deletes, all query', () => {
    const actions = (id: string) =>
      Object.entries(vectorApp.findResources('AWS::IAM::Policy'))
        .filter(([name]) => name.startsWith(id))
        .flatMap(([, p]) =>
          p.Properties.PolicyDocument.Statement.flatMap((x: { Action: string | string[] }) =>
            [x.Action].flat(),
          ),
        );
    expect(actions('SearchVectorsWrite')).toEqual(
      expect.arrayContaining([
        's3vectors:CreateIndex',
        's3vectors:PutVectors',
        's3vectors:QueryVectors',
      ]),
    );
    expect(actions('SearchVectorsDelete').sort()).toEqual([
      's3vectors:DeleteVectors',
      's3vectors:GetVectors',
      's3vectors:QueryVectors',
    ]);
    expect(actions('SearchVectorsQuery').sort()).toEqual([
      's3vectors:GetVectors',
      's3vectors:QueryVectors',
    ]);
  });
});
