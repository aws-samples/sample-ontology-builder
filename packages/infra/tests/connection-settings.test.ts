import { App, Stack } from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import { Role, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import path from 'node:path';
import { expect, test } from 'vitest';
import { connectionSettings } from '../constructs/connection-settings.js';

test('large grants become one immutable asset with exact read permissions only', () => {
  const stack = new Stack(new App(), 'Connections');
  const api = new Role(stack, 'Api', { assumedBy: new ServicePrincipal('lambda.amazonaws.com') });
  const worker = new Role(stack, 'Worker', {
    assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
  });
  const config = JSON.stringify(
    Object.fromEntries(
      Array.from({ length: 100 }, (_, i) => [
        `project-${i}`,
        [
          {
            account_mode: 'current',
            region: 'ap-northeast-2',
            databases: [`database-${i}`],
            workgroup: 'wg',
            output_location: 's3://results/path/',
          },
        ],
      ]),
    ),
  );
  expect(config.length).toBeGreaterThan(4096);
  const ref = connectionSettings(stack, path.resolve('../..'), config, [api, worker]);
  expect(ref).toMatch(/^s3:\/\/.*#[0-9a-f]{64}$/);
  expect(ref).not.toContain('database-');
  const policies = Template.fromStack(stack).findResources('AWS::IAM::Policy');
  expect(Object.keys(policies)).toHaveLength(2);
  for (const policy of Object.values(policies)) {
    const statements = policy.Properties.PolicyDocument.Statement;
    expect(statements).toHaveLength(1);
    expect(statements[0].Action).toBe('s3:GetObject');
    expect(JSON.stringify(statements[0].Resource)).not.toContain('*');
  }
}, 60_000);

test('an unconfigured installation needs no object or read permission', () => {
  const stack = new Stack(new App(), 'Empty');
  expect(connectionSettings(stack, path.resolve('../..'), '{}', [])).toBe('');
  expect(Template.fromStack(stack).toJSON().Resources ?? {}).toEqual({});
});
