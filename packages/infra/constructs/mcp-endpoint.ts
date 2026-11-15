import { Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import { HttpApi, HttpMethod } from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import {
  AllowedMethods,
  CachePolicy,
  Distribution,
  OriginRequestPolicy,
  ViewerProtocolPolicy,
  type IOrigin,
  type IResponseHeadersPolicy,
} from 'aws-cdk-lib/aws-cloudfront';
import { PolicyStatement, Role, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import type { IKey } from 'aws-cdk-lib/aws-kms';
import type { IBucket } from 'aws-cdk-lib/aws-s3';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import { Tracing, type IFunction } from 'aws-cdk-lib/aws-lambda';
import { Construct } from 'constructs';
import { PythonFunction } from './python-function.js';

export interface McpEndpointProps {
  repoRoot: string;
  httpApi: HttpApi;
  apiOrigin: IOrigin;
  distribution: Distribution;
  authorizationTable: ITableV2;
  publishedSigningKeys: IKey[];
  table: ITableV2;
  artifacts: IBucket;
  documents: IBucket;
  /** An entry point that accepts only stored question IDs, not the general worker. */
  questionWorker: IFunction;
  environment: Record<string, string>;
  appUrl: string;
  originDigest: string;
  originCheck: 'off' | 'report' | 'enforce';
  responseHeadersPolicy: IResponseHeadersPolicy;
  callbackUrls: string[];
  allowedOrigins: string[];
  loginBrandingSettings?: unknown;
}

function configuredUrl(value: string): URL {
  try {
    return new URL(value);
  } catch {
    throw new Error('MCP callback and CORS entries must be valid absolute URLs');
  }
}

function origins(values: string[]): string[] {
  if (!Array.isArray(values))
    throw new Error('MCP needs an explicit CORS origin list (empty denies browser origins)');
  for (const value of values) {
    const url = configuredUrl(value);
    if (
      url.origin !== value ||
      value.includes('*') ||
      (url.protocol !== 'https:' && !(url.protocol === 'http:' && url.hostname === 'localhost'))
    )
      throw new Error('MCP CORS entries must be exact HTTPS origins, or explicit localhost HTTP');
  }
  return [...new Set(values)];
}

/** Stateless JSON Streamable HTTP: data questions are durable jobs polled by get_question. */
export class McpEndpoint extends Construct {
  readonly function: PythonFunction;
  readonly resourceUrl: string;
  readonly issuerUrl: string;
  readonly scope: string;
  readonly callbackUrls: string[];
  readonly role: Role;

  constructor(scope: Construct, id: string, props: McpEndpointProps) {
    super(scope, id);
    const stack = Stack.of(this);
    this.resourceUrl = `${props.appUrl}/api/mcp`;
    this.issuerUrl = props.appUrl;
    this.scope = 'mcp:access';
    this.callbackUrls = [...new Set([...props.callbackUrls, `${props.appUrl}/mcp/callback`])];
    const allowedOrigins = origins(props.allowedOrigins);
    const logs = new LogGroup(this, 'Logs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.role = new Role(this, 'ExecutionRole', {
      assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      description: 'Knoria MCP: scoped knowledge reads and question intake only',
    });
    logs.grantWrite(this.role);
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:GetPublicKey'],
        resources: props.publishedSigningKeys.map((key) => key.keyArn),
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:GetItem'],
        resources: [props.authorizationTable.tableArn],
        conditions: {
          'ForAllValues:StringLike': {
            'dynamodb:LeadingKeys': ['CONNECTION#*', 'OWNER#*', 'KEY_POLICY'],
          },
        },
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:GetItem', 'dynamodb:BatchGetItem', 'dynamodb:Query'],
        resources: [props.table.tableArn, `${props.table.tableArn}/index/GSI1`],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:PutItem', 'dynamodb:UpdateItem'],
        resources: [props.table.tableArn],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [
          props.artifacts.arnForObjects('projects/*/knowledge/*'),
          props.artifacts.arnForObjects('projects/*/project-graph/*'),
          props.artifacts.arnForObjects('projects/*/sources/*/context/*/revision.json'),
          props.artifacts.arnForObjects('projects/*/questions/*'),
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
    // Missing optional objects need a 404, not S3's permission-dependent 403.
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:ListBucket'],
        resources: [props.artifacts.bucketArn, props.documents.bucketArn],
      }),
    );
    // Cancellation, expiry and clarification update question bodies; only replaced
    // question bodies may be removed. Documents and knowledge are read-only in S3.
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:PutObject', 's3:DeleteObject'],
        resources: [props.artifacts.arnForObjects('projects/*/questions/*')],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:PutObject'],
        resources: [
          props.artifacts.arnForObjects('projects/*/project-graph/manifests/*'),
          props.artifacts.arnForObjects('projects/*/project-graph/snapshots/*'),
        ],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['lambda:InvokeFunction'],
        resources: [props.questionWorker.functionArn],
      }),
    );
    const apiHost = `${props.httpApi.apiId}.execute-api.${stack.region}.${stack.urlSuffix}`;
    this.function = new PythonFunction(this, 'Function', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_mcp.lambda_handler.handler',
      role: this.role,
      logGroup: logs,
      tracing: Tracing.ACTIVE,
      timeout: Duration.seconds(28),
      // CPU scales with memory: a cold start's init (6.3 s at 1024 MB) outlasted a client's
      // tool-listing timeout (about 5 s) on a new instance (2026-11-15).
      memorySize: 2048,
      reservedConcurrentExecutions: 5,
      retryAttempts: 0,
      environment: {
        ...props.environment,
        KNORIA_QUESTION_FUNCTION_NAME: props.questionWorker.functionName,
        KNORIA_ORIGIN_DIGEST: props.originDigest,
        KNORIA_ORIGIN_CHECK: props.originCheck,
        KNORIA_MCP_ISSUER: this.issuerUrl,
        KNORIA_MCP_RESOURCE_URL: this.resourceUrl,
        KNORIA_MCP_AUTH_TABLE_NAME: props.authorizationTable.tableName,
        KNORIA_MCP_SIGNING_KIDS: props.publishedSigningKeys.map((key) => key.keyId).join(','),
        KNORIA_MCP_PUBLIC_KEYS: JSON.stringify(
          Object.fromEntries(props.publishedSigningKeys.map((key) => [key.keyId, key.keyArn])),
        ),
        KNORIA_MCP_SCOPE: this.scope,
        KNORIA_MCP_ALLOWED_HOSTS: apiHost,
        KNORIA_MCP_ALLOWED_ORIGINS: allowedOrigins.join(','),
      },
    });
    const integration = new HttpLambdaIntegration('Mcp', this.function);
    props.httpApi.addRoutes({ path: '/api/mcp', methods: [HttpMethod.ANY], integration });
    props.httpApi.addRoutes({
      path: '/.well-known/oauth-protected-resource/api/mcp',
      methods: [HttpMethod.GET, HttpMethod.OPTIONS],
      integration,
    });
    // OAuth discovery is public, but the origin still comes through the same WAF/secret.
    props.distribution.addBehavior('/.well-known/oauth-protected-resource/*', props.apiOrigin, {
      viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
      allowedMethods: AllowedMethods.ALLOW_GET_HEAD_OPTIONS,
      cachePolicy: CachePolicy.CACHING_DISABLED,
      originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
      responseHeadersPolicy: props.responseHeadersPolicy,
    });
  }
}
