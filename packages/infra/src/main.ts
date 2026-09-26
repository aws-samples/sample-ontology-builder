import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App } from 'aws-cdk-lib';
import { AppStack } from './stacks/app-stack.js';
import { DataStack } from './stacks/data-stack.js';
import { GraphStack } from './stacks/graph-stack.js';
import { OntopStack } from './stacks/ontop-stack.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const webAssetPath = path.join(repoRoot, 'packages/web/dist');
if (!existsSync(path.join(webAssetPath, 'index.html'))) {
  throw new Error(`Web build not found at ${webAssetPath}. Run "mise run build" first.`);
}

const account = process.env.CDK_DEFAULT_ACCOUNT;
const region = process.env.CDK_DEFAULT_REGION;
if (!account || !region) throw new Error('No AWS account/region resolved from AWS_PROFILE.');
const env = { account, region };

const app = new App();
const data = new DataStack(app, 'Knoria-Data', { env });
const graph = new GraphStack(app, 'Knoria-Graph', { env });
// Ontop (SPARQL to SQL, the path after the QuerySpec) serves every project; it is deployed
// when local.env turns it on (KNORIA_ONTOP, or the older KNORIA_ONTOP_PROJECT).
const ontopOn = Boolean(process.env.KNORIA_ONTOP ?? process.env.KNORIA_ONTOP_PROJECT);
const ontop = ontopOn
  ? new OntopStack(app, 'Knoria-Ontop', {
      env,
      repoRoot,
      vpc: graph.vpc,
      clientSecurityGroup: graph.clientSecurityGroup,
      table: data.table,
      artifacts: data.artifacts,
    })
  : undefined;
new AppStack(app, 'Knoria-App', {
  env,
  repoRoot,
  table: data.table,
  artifacts: data.artifacts,
  datalake: data.datalake,
  documents: data.documents,
  dbAccessRoleName: 'text2sql-api-role',
  // Customer roles connected before the External ID check (local.env, comma-separated).
  trustedRoleArns: (process.env.KNORIA_TRUSTED_ROLE_ARNS ?? '')
    .split(',')
    .map((arn) => arn.trim())
    .filter(Boolean),
  llmModelId: 'global.anthropic.claude-sonnet-5',
  specEngine: process.env.KNORIA_SPEC_ENGINE || undefined,
  alarmEmail: process.env.KNORIA_ALARM_EMAIL || undefined,
  graph: {
    vpc: graph.vpc,
    clientSecurityGroup: graph.clientSecurityGroup,
    endpoint: graph.cluster.attrEndpoint,
    clusterResourceId: graph.cluster.attrClusterResourceId,
  },
  ontopTranslator: ontop?.translator,
  webAssetPath,
  localOrigins: ['http://localhost:4400'],
});
