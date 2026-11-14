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
import {
  CfnManagedLoginBranding,
  OAuthScope,
  UserPoolClient,
  UserPoolResourceServer,
  ResourceServerScope,
  type IUserPool,
} from 'aws-cdk-lib/aws-cognito';
import { PolicyStatement, Role, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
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
  userPool: IUserPool;
  table: ITableV2;
  artifacts: IBucket;
  documents: IBucket;
  /** An entry point that accepts only stored question IDs, not the general worker. */
  questionWorker: IFunction;
  environment: Record<string, string>;
  appUrl: string;
  originSecret: string;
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

function callbacks(urls: string[]): string[] {
  if (!urls?.length || urls.length > 20)
    throw new Error('MCP needs an explicit list of 1–20 OAuth callbacks');
  for (const value of urls) {
    const url = configuredUrl(value);
    if (
      url.username ||
      url.password ||
      url.hash ||
      value.includes('*') ||
      (url.protocol !== 'https:' && !(url.protocol === 'http:' && url.hostname === 'localhost'))
    )
      throw new Error('MCP OAuth callbacks must use HTTPS, or localhost HTTP for development');
  }
  return [...new Set(urls)];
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
  readonly client: UserPoolClient;
  readonly resourceUrl: string;
  readonly issuerUrl: string;
  readonly scope: string;
  readonly callbackUrls: string[];
  readonly role: Role;

  constructor(scope: Construct, id: string, props: McpEndpointProps) {
    super(scope, id);
    const stack = Stack.of(this);
    this.resourceUrl = `${props.appUrl}/api/mcp`;
    this.issuerUrl = `https://cognito-idp.${stack.region}.${stack.urlSuffix}/${props.userPool.userPoolId}`;
    const access = new ResourceServerScope({
      scopeName: 'access',
      scopeDescription: 'Use Knoria MCP with the signed-in user’s project permissions',
    });
    const resource = new UserPoolResourceServer(this, 'Resource', {
      userPool: props.userPool,
      identifier: this.resourceUrl,
      userPoolResourceServerName: 'Knoria MCP',
      scopes: [access],
    });
    this.scope = `${this.resourceUrl}/access`;
    const redirects = callbacks(props.callbackUrls);
    this.callbackUrls = [...new Set([...redirects, `${props.appUrl}/mcp/callback`])];
    const allowedOrigins = origins(props.allowedOrigins);
    this.client = new UserPoolClient(this, 'Client', {
      userPool: props.userPool,
      generateSecret: false,
      authFlows: {},
      preventUserExistenceErrors: true,
      enableTokenRevocation: true,
      accessTokenValidity: Duration.minutes(15),
      refreshTokenValidity: Duration.days(7),
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.resourceServer(resource, access)],
        callbackUrls: this.callbackUrls,
      },
    });
    new CfnManagedLoginBranding(this, 'LoginBranding', {
      userPoolId: props.userPool.userPoolId,
      clientId: this.client.userPoolClientId,
      useCognitoProvidedValues: !props.loginBrandingSettings,
      ...(props.loginBrandingSettings ? { settings: props.loginBrandingSettings } : {}),
    });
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
      memorySize: 1024,
      reservedConcurrentExecutions: 5,
      retryAttempts: 0,
      environment: {
        ...props.environment,
        KNORIA_QUESTION_FUNCTION_NAME: props.questionWorker.functionName,
        KNORIA_ORIGIN_SECRET: props.originSecret,
        KNORIA_ORIGIN_CHECK: props.originCheck,
        KNORIA_MCP_ISSUER: this.issuerUrl,
        KNORIA_MCP_RESOURCE_URL: this.resourceUrl,
        KNORIA_MCP_CLIENT_ID: this.client.userPoolClientId,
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
