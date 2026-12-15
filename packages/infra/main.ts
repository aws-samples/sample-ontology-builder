import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App } from 'aws-cdk-lib';
import { AppStack } from './stacks/app-stack.js';
import { DataStack } from './stacks/data-stack.js';
import { EdgeStack } from './stacks/edge-stack.js';
import { GraphStack } from './stacks/graph-stack.js';
import { installNames } from './stacks/install-names.js';

import { OntopStack } from './stacks/ontop-stack.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const webAssetPath = path.join(repoRoot, 'packages/apps/web/dist');
if (!existsSync(path.join(webAssetPath, 'index.html'))) {
  throw new Error(`Web build not found at ${webAssetPath}. Run "mise run build" first.`);
}

const account = process.env.CDK_DEFAULT_ACCOUNT;
const region = process.env.CDK_DEFAULT_REGION;
if (!account || !region) throw new Error('No AWS account/region resolved from AWS_PROFILE.');
const env = { account, region };

// Every name an install takes (stacks/install-names.ts): from its install ID, which
// CloudShell's deploy.sh sets; unset on the laptop release path, whose names stay the
// deployed production install's.
const names = installNames(process.env.KNORIA_INSTALL_ID || undefined, region);
const tags = names.tags;

const app = new App();
// CloudFront takes its web ACL from us-east-1; the app stack reads the ARN across regions.
const edge = new EdgeStack(app, names.edgeStack, {
  mcpAuthenticationMaintenance: process.env.KNORIA_MCP_AUTH_MAINTENANCE === '1',
  env: { account, region: 'us-east-1' },
  crossRegionReferences: true,
  tags,
});
const signingGenerations: string[] = JSON.parse(
  process.env.KNORIA_MCP_SIGNING_GENERATIONS ?? '["1"]',
);
const signingGeneration = process.env.KNORIA_MCP_ACTIVE_SIGNING_GENERATION ?? '1';
const publishedGenerations: string[] = JSON.parse(
  process.env.KNORIA_MCP_PUBLISHED_SIGNING_GENERATIONS ?? JSON.stringify([signingGeneration]),
);
if (
  !Array.isArray(signingGenerations) ||
  !Array.isArray(publishedGenerations) ||
  publishedGenerations.some((generation) => !signingGenerations.includes(generation))
)
  throw new Error('Published MCP keys must be declared in the Data stack.');
// The search index, chosen at install (KNORIA_SEARCH_BACKEND): an S3 vector bucket (the
// default), LanceDB on an S3 Express One Zone directory bucket, or OpenSearch Serverless.
// KNORIA_SEARCH_RETIRING=opensearch keeps the collection one more Data deploy while App
// moves off it.
const searchBackend = (process.env.KNORIA_SEARCH_BACKEND ?? 's3vectors') as
  's3vectors' | 'lancedb' | 'opensearch';
if (!['s3vectors', 'lancedb', 'opensearch'].includes(searchBackend))
  throw new Error('KNORIA_SEARCH_BACKEND is s3vectors, lancedb or opensearch');
const keepOpenSearch = process.env.KNORIA_SEARCH_RETIRING === 'opensearch';
// The directory bucket's Availability Zone ID (deploy.sh finds one where S3 Express is).
const searchAzId = process.env.KNORIA_SEARCH_AZ_ID;
if (searchBackend === 'lancedb' && !searchAzId)
  throw new Error(
    'LanceDB search names its S3 Express One Zone Availability Zone ID (KNORIA_SEARCH_AZ_ID), or KNORIA_SEARCH_BACKEND=opensearch',
  );
// A directory bucket's name is unique in its zone across every AWS account, so an install's
// carries the account, as its Cognito domain does: one install ID (the region's default,
// apne2) is free in each account. KNORIA_SEARCH_BUCKET_NAME keeps the name an install was
// deployed with before (deploy.sh reads it from the Data stack); the laptop install's
// name stays its own.
const searchBucketBase = names.id ? `${names.searchCollection}-${account}` : names.searchCollection;
const searchBucketName = searchAzId
  ? process.env.KNORIA_SEARCH_BUCKET_NAME || `${searchBucketBase}--${searchAzId}--x-s3`
  : undefined;
if (searchBucketName && !searchBucketName.endsWith(`--${searchAzId}--x-s3`))
  throw new Error(`KNORIA_SEARCH_BUCKET_NAME is a directory bucket of ${searchAzId}`);
const data = new DataStack(app, names.dataStack, {
  env,
  tags,
  mcpSigningGenerations: signingGenerations,
  mcpActiveSigningGeneration: signingGeneration,
  mcpAuthorizationRoleName: `${names.appStack}-McpAuth-${region}`,
  searchCollectionName: names.searchCollection,
  searchBackend,
  keepOpenSearch,
  searchBucketName,
  searchAzId,
  searchVectorBucketName: names.searchCollection,
});
const graph = new GraphStack(app, names.graphStack, { env, tags });
// Ontop (SPARQL to SQL, the path after the QuerySpec) serves every project; it is deployed
// when local.env turns it on (KNORIA_ONTOP, or the older KNORIA_ONTOP_PROJECT).
const ontopOn = Boolean(process.env.KNORIA_ONTOP ?? process.env.KNORIA_ONTOP_PROJECT);
const ontop = ontopOn
  ? new OntopStack(app, names.ontopStack, {
      env,
      tags,
      repoRoot,
      domain: names.ontopDomain,
      vpc: graph.vpc,
      clientSecurityGroup: graph.clientSecurityGroup,
      table: data.table,
      artifacts: data.artifacts,
    })
  : undefined;
new AppStack(app, names.appStack, {
  env,
  tags,
  crossRegionReferences: true,
  repoRoot,
  table: data.table,
  mcpAuthorization: data.mcpAuthorization,
  mcpCimdHosts: JSON.parse(process.env.KNORIA_MCP_CIMD_HOSTS ?? '[]'),
  mcpCimdDocuments: JSON.parse(process.env.KNORIA_MCP_CIMD_DOCUMENTS ?? '[]'),
  mcpSigningKey: data.mcpSigningKey,
  mcpPublishedSigningKeys: publishedGenerations.map(
    (generation) => data.mcpSigningKeys[generation],
  ),
  mcpLoginKey: data.mcpLoginKey,
  artifacts: data.artifacts,
  datalake: data.datalake,
  documents: data.documents,
  accessLogs: data.accessLogs,
  copies: data.copies,
  searchBackend,
  searchCollectionArn: searchBackend === 'opensearch' ? data.searchCollection?.attrArn : undefined,
  searchCollectionName: names.searchCollection,
  searchEndpoint:
    searchBackend === 'opensearch' ? data.searchCollection?.attrCollectionEndpoint : undefined,
  searchBucketName,
  searchLock: data.searchLock,
  searchVectorBucketName: searchBackend === 's3vectors' ? names.searchCollection : undefined,
  // An operator's ARN(s), comma separated, for knoria_ops search-backfill / search-smoke.
  searchOperators: (process.env.KNORIA_SEARCH_OPERATORS ?? '').split(',').filter(Boolean),
  names,
  // Customer roles connected before the External ID check, each for its one project
  // (local.env: role-arn=project-id, comma-separated).
  trustedRoles: trustedRoles(process.env.KNORIA_TRUSTED_ROLES ?? ''),
  currentAccountConnections: process.env.KNORIA_CURRENT_ACCOUNT_CONNECTIONS,
  currentAccountScopedReaderRoleArn: process.env.KNORIA_CURRENT_ACCOUNT_SCOPED_READER_ROLE_ARN,
  llmModelId: 'global.anthropic.claude-sonnet-5-5',
  // The models a person may pick for a data question beside it: Claude alone (customer data
  // goes to no other family); each granted to the worker and the answerer. As
  // application.settings.QUESTION_MODELS (the local default; test_question_models holds them one).
  questionModels: [
    'global.anthropic.claude-sonnet-5-5',
    'global.anthropic.claude-opus-5-5',
    'global.anthropic.claude-haiku-5-5',
  ],
  specEngine: process.env.KNORIA_SPEC_ENGINE || undefined,
  commit: process.env.KNORIA_COMMIT || undefined,
  eraseRedrive: eraseRedrive(process.env.KNORIA_ERASE_REDRIVE),
  splitQuestions: splitQuestions(process.env.KNORIA_SPLIT_QUESTIONS),
  documentLanes: documentLanes(process.env.KNORIA_DOCUMENT_LANES),
  answerStream: answerStream(process.env.KNORIA_ANSWER_STREAM),
  agentChat: agentChat(process.env.KNORIA_AGENT_CHAT),
  answerTranslation: process.env.KNORIA_ANSWER_TRANSLATION === '1',
  fileUploads: fileUploads(process.env.KNORIA_FILE_UPLOADS),
  sourceContext: sourceContext(process.env.KNORIA_SOURCE_CONTEXT),
  realtime: realtime(process.env.KNORIA_REALTIME),
  stopQuestions: stopQuestions(process.env.KNORIA_STOP_QUESTIONS),
  alarmEmail: process.env.KNORIA_ALARM_EMAIL || undefined,
  originCheck: originCheck(process.env.KNORIA_ORIGIN_CHECK),
  originSecretVersion: process.env.KNORIA_ORIGIN_SECRET_VERSION || undefined,
  // The new DB user password's field-level encryption keys (docs/operations/security.md, replacing it).
  passwordKeyGenerations: JSON.parse(process.env.KNORIA_PASSWORD_KEY_GENERATIONS ?? '["1"]'),
  activePasswordKeyGeneration: process.env.KNORIA_ACTIVE_PASSWORD_KEY_GENERATION ?? '1',
  graph: {
    vpc: graph.vpc,
    clientSecurityGroup: graph.clientSecurityGroup,
    endpoint: graph.cluster.attrEndpoint,
    clusterResourceId: graph.cluster.attrClusterResourceId,
  },
  ontopTranslator: ontop?.translator,
  webAclArn: edge.webAclArn,
  webAssetPath,
  // The local dev server signs in through the production install's web client; an install
  // with an ID (CloudShell's) admits its own URL alone.
  localOrigins: names.id ? [] : ['http://localhost:4400'],
  // On by default; an install turns it off with KNORIA_REMOTE_MCP=0.
  remoteMcp: process.env.KNORIA_REMOTE_MCP !== '0',
  mcpAllowedOrigins: explicitList('KNORIA_MCP_ALLOWED_ORIGINS'),
});

function explicitList(name: string): string[] {
  const value = process.env[name];
  if (value === undefined)
    throw new Error(`${name} must be set explicitly for MCP (no default CORS origin)`);
  return value.trim() ? value.split(',').map((entry) => entry.trim()) : [];
}

function trustedRoles(value: string): Record<string, string> {
  if (process.env.KNORIA_TRUSTED_ROLE_ARNS) {
    // The old name admitted a role for every project; deploying without the new one
    // would refuse the projects it serves.
    throw new Error(
      'KNORIA_TRUSTED_ROLE_ARNS is replaced by KNORIA_TRUSTED_ROLES=role-arn=project-id',
    );
  }
  const roles: Record<string, string> = {};
  for (const pair of value
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean)) {
    const at = pair.lastIndexOf('=');
    const [role, project] = [pair.slice(0, at).trim(), pair.slice(at + 1).trim()];
    if (at < 0 || !role || !project) {
      throw new Error(`KNORIA_TRUSTED_ROLES: write role-arn=project-id, not ${pair}`);
    }
    roles[role] = project;
  }
  return roles;
}

function originCheck(value: string | undefined): 'off' | 'report' | 'enforce' | undefined {
  if (!value) return undefined;
  if (value === 'off' || value === 'report' || value === 'enforce') return value;
  throw new Error(`KNORIA_ORIGIN_CHECK is off, report or enforce, not ${value}`);
}

function documentLanes(value: string | undefined): number | undefined {
  if (value === undefined || value === '') return undefined;
  const lanes = Number(value);
  if (!Number.isInteger(lanes) || lanes < 1 || lanes > 30)
    throw new Error('KNORIA_DOCUMENT_LANES is a whole number from 1 to 30');
  return lanes;
}

function splitQuestions(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  // A misspelt value would deploy split questions off, not as it was meant.
  throw new Error(`KNORIA_SPLIT_QUESTIONS is 0 or 1, not ${value}`);
}

function stopQuestions(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  // A misspelt value would deploy stopping off, not as it was meant.
  throw new Error(`KNORIA_STOP_QUESTIONS is 0 or 1, not ${value}`);
}

function answerStream(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  // A misspelt value would deploy the web on the path it was meant to leave.
  throw new Error(`KNORIA_ANSWER_STREAM is 0 or 1, not ${value}`);
}

function agentChat(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  throw new Error(`KNORIA_AGENT_CHAT is 0 or 1, not ${value}`);
}

function fileUploads(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  throw new Error(`KNORIA_FILE_UPLOADS is 0 or 1, not ${value}`);
}

function sourceContext(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  throw new Error(`KNORIA_SOURCE_CONTEXT is 0 or 1, not ${value}`);
}

function realtime(value: string | undefined): boolean {
  if (!value || value === '0') return false;
  if (value === '1') return true;
  throw new Error(`KNORIA_REALTIME is 0 or 1, not ${value}`);
}

function eraseRedrive(value: string | undefined): 'off' | 'dry_run' | 'on' | undefined {
  if (!value) return undefined;
  if (value === 'off' || value === 'dry_run' || value === 'on') return value;
  // A misspelt value would deploy the sweep as the default, not as it was meant.
  throw new Error(`KNORIA_ERASE_REDRIVE is off, dry_run or on, not ${value}`);
}
