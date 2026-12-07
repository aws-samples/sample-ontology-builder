import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App } from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { expect, test } from 'vitest';
import { DataStack } from '../stacks/data-stack.js';
import { GraphStack } from '../stacks/graph-stack.js';
import { OntopStack } from '../stacks/ontop-stack.js';
import { unexplainedWildcards } from './wildcard-grants.js';

test('the translator advertises bounded preparation on the existing service', () => {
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
  const template = Template.fromStack(stack);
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
}, 60_000);
