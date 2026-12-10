import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App } from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { beforeAll, expect, test } from 'vitest';
import { DataStack } from '../stacks/data-stack.js';
import { GraphStack } from '../stacks/graph-stack.js';
import { OntopStack } from '../stacks/ontop-stack.js';
import { unexplainedWildcards } from './wildcard-grants.js';

let template: Template;

beforeAll(() => {
  const cdk = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const env = { account: '123456789012', region: 'ap-northeast-2' };
  const data = new DataStack(cdk, 'Data', { env });
  const graph = new GraphStack(cdk, 'Graph', { env });
  const stack = new OntopStack(cdk, 'Ontop', {
    env,
    repoRoot: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..'),
    vpc: graph.vpc,
    clientSecurityGroup: graph.clientSecurityGroup,
    table: data.table,
    artifacts: data.artifacts,
    domain: 'knoria.internal',
  });
  template = Template.fromStack(stack);
}, 60_000);

test('the translator advertises bounded preparation on the existing service', () => {
  template.resourceCountIs('AWS::Lambda::Function', 1);
  template.hasResourceProperties('AWS::Lambda::Function', {
    Handler: 'knoria_worker.ontop_translator.handler',
    Timeout: 110,
    Environment: {
      Variables: Match.objectLike({
        KNORIA_ONTOP_URL: 'http://ontop.knoria.internal:8080',
        KNORIA_ONTOP_PROTOCOL: '1',
      }),
    },
  });
  // Preparation uses the existing task and function. It adds no public endpoint,
  // scheduled warm-up, permanently provisioned concurrency or invocation permission.
  template.resourceCountIs('AWS::ECS::Service', 1);
  template.resourceCountIs('AWS::Lambda::Permission', 0);
  template.resourceCountIs('AWS::Events::Rule', 0);
  template.resourceCountIs('AWS::Lambda::Alias', 0);
  template.resourceCountIs('AWS::Lambda::Version', 0);
  // The engine's CPU, memory and restarts are kept in CloudWatch (Container Insights).
  template.hasResourceProperties('AWS::ECS::Cluster', {
    ClusterSettings: [{ Name: 'containerInsights', Value: 'enabled' }],
  });
  // Every grant on Resource "*" says why (constructs/wildcard-reasons.ts).
  expect(unexplainedWildcards(template)).toEqual([]);
});

test("the task reads a project's items one by one, and the engine logs warnings and errors only", () => {
  const [task] = Object.values(template.findResources('AWS::ECS::TaskDefinition'));
  const statements = (role: string) =>
    Object.values(template.findResources('AWS::IAM::Policy'))
      .filter((policy) => policy.Properties.Roles.some((r: { Ref?: string }) => r.Ref === role))
      .flatMap((policy) => policy.Properties.PolicyDocument.Statement);
  const dynamodb = (role: string) =>
    statements(role).filter((statement) => JSON.stringify(statement.Action).includes('dynamodb:'));
  // The router's one DynamoDB call (router.py _item) is a GetItem of PK PROJECT#<id>:
  // the table's own ARN (no index), a project's records only.
  expect(dynamodb(task.Properties.TaskRoleArn['Fn::GetAtt'][0])).toEqual([
    {
      Effect: 'Allow',
      Action: 'dynamodb:GetItem',
      Resource: { 'Fn::ImportValue': expect.stringMatching(/Table.*Arn/) },
      Condition: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['PROJECT#*'] } },
    },
  ]);
  expect(dynamodb(task.Properties.ExecutionRoleArn['Fn::GetAtt'][0])).toEqual([]);
  // At INFO the engine writes each mapping's source query as it loads a version.
  const [container] = task.Properties.ContainerDefinitions;
  expect(container.Environment).toContainEqual({ Name: 'ONTOP_LOG_LEVEL', Value: 'WARN' });
});
