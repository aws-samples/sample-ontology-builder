import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App } from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { beforeAll, describe, expect, test } from 'vitest';
import { AppStack } from '../src/stacks/app-stack.js';
import { DataStack } from '../src/stacks/data-stack.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');
const env = { account: '123456789012', region: 'ap-northeast-2' };

let data: Template;
let app: Template;

beforeAll(() => {
  const web = mkdtempSync(path.join(tmpdir(), 'knoria-web-'));
  writeFileSync(path.join(web, 'index.html'), '<!doctype html>');
  // Skip Lambda bundling: these tests check the template, not the bundle.
  const cdk = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const dataStack = new DataStack(cdk, 'Data', { env });
  const appStack = new AppStack(cdk, 'App', {
    env,
    repoRoot,
    table: dataStack.table,
    artifacts: dataStack.artifacts,
    dbAccessRoleName: 'text2sql-api-role',
    webAssetPath: web,
    localOrigins: ['http://localhost:4400'],
  });
  data = Template.fromStack(dataStack);
  app = Template.fromStack(appStack);
});

describe('data', () => {
  test('captured catalogs go to a versioned, retained bucket', () => {
    data.hasResource('AWS::S3::Bucket', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({ VersioningConfiguration: { Status: 'Enabled' } }),
    });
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

describe('app', () => {
  test('users are created by administrators and sign in with a username or email', () => {
    app.hasResourceProperties('AWS::Cognito::UserPool', {
      AdminCreateUserConfig: { AllowAdminCreateUserOnly: true },
      AliasAttributes: ['email'],
      UsernameAttributes: Match.absent(),
      UsernameConfiguration: { CaseSensitive: false },
    });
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

  test('CloudFront sends /api/* to the API uncached and never rewrites API errors', () => {
    const [distribution] = Object.values(app.findResources('AWS::CloudFront::Distribution'));
    const config = distribution.Properties.DistributionConfig;
    expect(config.CustomErrorResponses).toBeUndefined();
    expect(config.CacheBehaviors).toEqual([
      expect.objectContaining({
        PathPattern: '/api/*',
        AllowedMethods: expect.arrayContaining(['POST', 'DELETE']),
        CachePolicyId: '4135ea2d-6df8-44a3-9df3-4b5a84be39ad', // Managed-CachingDisabled
      }),
    ]);
  });

  test('the API runs as the existing DB access role and CDK never creates an IAM role for it', () => {
    const [fn] = Object.values(
      app.findResources('AWS::Lambda::Function', {
        Properties: { Handler: 'knoria_api.lambda_handler.handler' },
      }),
    );
    expect(JSON.stringify(fn.Properties.Role)).toContain('role/text2sql-api-role');
    const roles = Object.values(app.findResources('AWS::IAM::Role'));
    expect(roles.some((r) => r.Properties.RoleName === 'text2sql-api-role')).toBe(false);
  });

  test('the DB access role may assume customer roles only as text2sql-* sessions', () => {
    app.hasResourceProperties('AWS::IAM::Policy', {
      Roles: ['text2sql-api-role'],
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: 'sts:AssumeRole',
            Condition: { StringLike: { 'sts:RoleSessionName': 'text2sql-*' } },
          }),
        ]),
      },
    });
  });

  test('the local dev server is an allowed OAuth callback', () => {
    app.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      CallbackURLs: Match.arrayWith(['http://localhost:4400/']),
      AllowedOAuthFlows: ['code'],
    });
  });
});
