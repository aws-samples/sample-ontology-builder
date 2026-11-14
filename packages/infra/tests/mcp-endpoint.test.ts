import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App, Stack } from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { HttpApi } from 'aws-cdk-lib/aws-apigatewayv2';
import { Distribution, ResponseHeadersPolicy } from 'aws-cdk-lib/aws-cloudfront';
import { HttpOrigin } from 'aws-cdk-lib/aws-cloudfront-origins';
import { UserPool } from 'aws-cdk-lib/aws-cognito';
import { TableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { Function as Lambda } from 'aws-cdk-lib/aws-lambda';
import { Bucket } from 'aws-cdk-lib/aws-s3';
import { expect, test } from 'vitest';
import { McpEndpoint, type McpEndpointProps } from '../constructs/mcp-endpoint.js';
import { PythonFunction } from '../constructs/python-function.js';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');

test.each([
  { callbackUrls: undefined, allowedOrigins: ['https://browser.example'] },
  { callbackUrls: [], allowedOrigins: [] },
  { callbackUrls: ['https://agent.example/callback'], allowedOrigins: undefined },
  { callbackUrls: ['https://*.example/callback'], allowedOrigins: [] },
  { callbackUrls: ['https://agent.example/callback'], allowedOrigins: ['*'] },
  {
    callbackUrls: ['https://agent.example/callback'],
    allowedOrigins: ['https://browser.example/path'],
  },
])('MCP rejects missing or non-specific callback/CORS settings: %j', (lists) => {
  const app = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const stack = new Stack(app, 'Invalid', {
    env: { account: '123456789012', region: 'ap-northeast-2' },
  });
  const userPool = new UserPool(stack, 'Users');
  // Validation runs before any endpoint/function/role needs to be constructed.
  const props = {
    userPool,
    appUrl: 'https://knoria.example',
    ...lists,
  } as unknown as McpEndpointProps;
  expect(() => new McpEndpoint(stack, 'Mcp', props)).toThrow(/MCP/);
});

test('MCP has a dedicated HTTP function, a resource-bound public OAuth client and discovery route', () => {
  const app = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
  const stack = new Stack(app, 'McpTest', {
    env: { account: '123456789012', region: 'ap-northeast-2' },
  });
  const api = new HttpApi(stack, 'Api');
  const pool = new UserPool(stack, 'Users');
  const table = TableV2.fromTableName(stack, 'Table', 'test-table');
  const artifacts = Bucket.fromBucketName(stack, 'Artifacts', 'test-artifacts');
  const documents = Bucket.fromBucketName(stack, 'Documents', 'test-documents');
  const questionWorker = Lambda.fromFunctionName(stack, 'Questions', 'test-worker');
  const distribution = new Distribution(stack, 'Site', {
    defaultBehavior: { origin: new HttpOrigin('example.invalid') },
  });
  const mcp = new McpEndpoint(stack, 'Mcp', {
    repoRoot,
    httpApi: api,
    apiOrigin: new HttpOrigin('example.execute-api.ap-northeast-2.amazonaws.com', {
      customHeaders: { 'x-knoria-origin': 'synthetic-origin' },
    }),
    distribution,
    userPool: pool,
    table,
    artifacts,
    documents,
    questionWorker,
    callbackUrls: ['https://agent.example/oauth/callback'],
    allowedOrigins: ['https://browser.example'],
    environment: {
      KNORIA_AUTH_MODE: 'cognito',
      KNORIA_TABLE_NAME: 'test-table',
      KNORIA_ARTIFACT_BUCKET: 'test-artifacts',
      KNORIA_DOCUMENT_BUCKET: 'test-documents',
      KNORIA_QUESTION_FUNCTION_NAME: 'test-worker',
    },
    appUrl: 'https://knoria.example',
    originSecret: 'synthetic-origin',
    originCheck: 'enforce',
    responseHeadersPolicy: ResponseHeadersPolicy.SECURITY_HEADERS,
  });
  const template = Template.fromStack(stack);
  const [resourceId] = Object.keys(template.findResources('AWS::Cognito::UserPoolResourceServer'));
  expect(mcp.resourceUrl).toBe('https://knoria.example/api/mcp');
  template.hasResourceProperties('AWS::Lambda::Function', {
    Handler: 'knoria_mcp.lambda_handler.handler',
    ReservedConcurrentExecutions: 5,
    Timeout: 28,
    Role: stack.resolve(mcp.role.roleArn),
    Environment: {
      Variables: Match.objectLike({
        KNORIA_MCP_RESOURCE_URL: mcp.resourceUrl,
        KNORIA_MCP_SCOPE: `${mcp.resourceUrl}/access`,
        KNORIA_MCP_CLIENT_ID: stack.resolve(mcp.client.userPoolClientId),
        KNORIA_QUESTION_FUNCTION_NAME: stack.resolve(questionWorker.functionName),
        KNORIA_ORIGIN_CHECK: 'enforce',
        KNORIA_MCP_ALLOWED_ORIGINS: 'https://browser.example',
      }),
    },
  });
  template.hasResourceProperties('AWS::Lambda::EventInvokeConfig', {
    MaximumRetryAttempts: 0,
  });
  template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
    GenerateSecret: false,
    AllowedOAuthFlows: ['code'],
    AllowedOAuthScopes: ['openid', { 'Fn::Join': ['', [{ Ref: resourceId }, '/access']] }],
    CallbackURLs: ['https://agent.example/oauth/callback', 'https://knoria.example/mcp/callback'],
    AccessTokenValidity: 15,
    EnableTokenRevocation: true,
  });
  template.hasResourceProperties('AWS::Cognito::UserPoolResourceServer', {
    Identifier: mcp.resourceUrl,
    Scopes: [{ ScopeName: 'access', ScopeDescription: Match.anyValue() }],
  });
  template.hasResourceProperties('AWS::Cognito::ManagedLoginBranding', {
    ClientId: stack.resolve(mcp.client.userPoolClientId),
    UseCognitoProvidedValues: true,
  });
  template.hasResourceProperties('AWS::ApiGatewayV2::Route', { RouteKey: 'ANY /api/mcp' });
  template.hasResourceProperties('AWS::ApiGatewayV2::Route', {
    RouteKey: 'GET /.well-known/oauth-protected-resource/api/mcp',
  });
  const [site] = Object.values(template.findResources('AWS::CloudFront::Distribution'));
  const metadata = site.Properties.DistributionConfig.CacheBehaviors.find(
    (route: { PathPattern: string }) =>
      route.PathPattern === '/.well-known/oauth-protected-resource/*',
  );
  expect(metadata.CachePolicyId).toBe('4135ea2d-6df8-44a3-9df3-4b5a84be39ad');
  expect(metadata.ViewerProtocolPolicy).toBe('https-only');
  const policies = Object.values(template.findResources('AWS::IAM::Policy')).flatMap(
    (policy) => policy.Properties.PolicyDocument.Statement,
  );
  const actions = policies.flatMap((statement: { Action: string | string[] }) =>
    [statement.Action].flat(),
  );
  expect(actions.some((action: string) => /^(glue|states|sts|bedrock):/.test(action))).toBe(false);
  expect(actions).not.toContain('s3:DeleteObjects');
  const writes = policies.filter((s: { Action: string | string[] }) =>
    [s.Action].flat().some((action) => action === 's3:PutObject' || action === 's3:DeleteObject'),
  );
  expect(writes).toHaveLength(2);
  const mutable = writes.filter((s: { Action: string | string[] }) =>
    [s.Action].flat().includes('s3:DeleteObject'),
  );
  expect(mutable).toHaveLength(1);
  expect(mutable[0].Resource).toEqual(
    stack.resolve(artifacts.arnForObjects('projects/*/questions/*')),
  );
  const graphPins = writes.filter(
    (s: { Action: string | string[] }) => ![s.Action].flat().includes('s3:DeleteObject'),
  );
  expect(graphPins).toHaveLength(1);
  expect([graphPins[0].Action].flat()).toEqual(['s3:PutObject']);
  expect(graphPins[0].Resource).toEqual(
    stack.resolve([
      artifacts.arnForObjects('projects/*/project-graph/manifests/*'),
      artifacts.arnForObjects('projects/*/project-graph/snapshots/*'),
    ]),
  );
  const invoke = policies.filter((s: { Action: string | string[] }) =>
    [s.Action].flat().includes('lambda:InvokeFunction'),
  );
  expect(invoke).toHaveLength(1);
  expect(invoke[0].Resource).toEqual(stack.resolve(questionWorker.functionArn));
  // A stack synthesized whole: seconds alone, past vitest's 5 s default on CI's shared
  // runner (failed there on 66775a6c and e1ac7190), as stacks.test.ts's synthesis is.
}, 60_000);

test('changing the bundled API changes the MCP asset even when the MCP sources did not change', () => {
  const fixture = mkdtempSync(path.join(tmpdir(), 'knoria-mcp-bundle-'));
  writeFileSync(path.join(fixture, 'uv.lock'), 'version = 1\n');
  for (const name of ['core', 'application', 'adapters', 'apps/api', 'apps/mcp']) {
    const folder = path.join(fixture, 'packages', name);
    mkdirSync(folder, { recursive: true });
    writeFileSync(path.join(folder, 'pyproject.toml'), '# synthetic package\n');
    const sources = name.startsWith('apps/') ? path.join(folder, 'src') : folder;
    mkdirSync(sources, { recursive: true });
    writeFileSync(path.join(sources, '__init__.py'), '# initial source\n');
  }
  const code = () => {
    const app = new App({ context: { 'aws:cdk:bundling-stacks': [] } });
    const stack = new Stack(app, 'Asset', {
      env: { account: '123456789012', region: 'ap-northeast-2' },
    });
    new PythonFunction(stack, 'Mcp', {
      repoRoot: fixture,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api'],
      handler: 'knoria_mcp.lambda_handler.handler',
    });
    const [fn] = Object.values(Template.fromStack(stack).findResources('AWS::Lambda::Function'));
    return fn.Properties.Code;
  };
  const before = code();
  writeFileSync(path.join(fixture, 'packages/apps/api/src/__init__.py'), '# changed API source\n');
  expect(code()).not.toEqual(before);
  // A stack synthesized whole: seconds alone, past vitest's 5 s default on CI's shared
  // runner (failed there on 66775a6c and e1ac7190), as stacks.test.ts's synthesis is.
}, 60_000);
