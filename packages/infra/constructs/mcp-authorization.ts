import { isIP } from 'node:net';
import { Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import { HttpApi, HttpMethod } from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import {
  AllowedMethods,
  CachePolicy,
  Distribution,
  OriginRequestPolicy,
  OriginRequestHeaderBehavior,
  OriginRequestCookieBehavior,
  OriginRequestQueryStringBehavior,
  ViewerProtocolPolicy,
  type IOrigin,
  type IResponseHeadersPolicy,
  ResponseHeadersPolicy,
  HeadersFrameOption,
  HeadersReferrerPolicy,
} from 'aws-cdk-lib/aws-cloudfront';
import {
  CfnManagedLoginBranding,
  OAuthScope,
  UserPoolClient,
  type IUserPool,
} from 'aws-cdk-lib/aws-cognito';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { PolicyStatement, Role, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import type { IKey } from 'aws-cdk-lib/aws-kms';
import { FilterCriteria, StartingPosition } from 'aws-cdk-lib/aws-lambda';
import { DynamoEventSource, SqsDlq } from 'aws-cdk-lib/aws-lambda-event-sources';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import { Secret } from 'aws-cdk-lib/aws-secretsmanager';
import { Queue, QueueEncryption } from 'aws-cdk-lib/aws-sqs';
import { Rule, Schedule } from 'aws-cdk-lib/aws-events';
import { LambdaFunction } from 'aws-cdk-lib/aws-events-targets';
import { Alarm, TreatMissingData } from 'aws-cdk-lib/aws-cloudwatch';
import { Construct } from 'constructs';
import { PythonFunction } from './python-function.js';

export interface McpAuthorizationProps {
  repoRoot: string;
  httpApi: HttpApi;
  apiOrigin: IOrigin;
  distribution: Distribution;
  userPool: IUserPool;
  loginDomain: string;
  projects: ITableV2;
  state: ITableV2;
  signingKey: IKey;
  publishedSigningKeys?: IKey[];
  roleName: string;
  cimdHosts?: string[];
  cimdDocuments?: string[];
  loginKey: IKey;
  appUrl: string;
  originDigest: string;
  originCheck: 'off' | 'report' | 'enforce';
  responseHeadersPolicy: IResponseHeadersPolicy;
  quickCallbacks: string[];
  environment: Record<string, string>;
  loginBrandingSettings?: unknown;
}

/** One upstream identity client; every external app/user grant is a database record. */
export class McpAuthorization extends Construct {
  readonly function: PythonFunction;
  readonly managementFunction: PythonFunction;
  readonly role: Role;
  readonly auditFunction: PythonFunction;
  readonly identitySyncFunction: PythonFunction;
  readonly auditAlarm: Alarm;
  readonly loginClient: UserPoolClient;
  readonly callbackUrls: string[];
  readonly clientId = 'knoria-quick';
  readonly scope = 'mcp:access';
  readonly issuer: string;
  readonly signingKids: string[];

  constructor(scope: Construct, id: string, props: McpAuthorizationProps) {
    super(scope, id);
    const hosts = props.cimdHosts ?? [];
    if (
      !Array.isArray(hosts) ||
      hosts.length > 32 ||
      hosts.some(
        (host) =>
          typeof host !== 'string' ||
          host !== host.toLowerCase() ||
          isIP(host) !== 0 ||
          !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(
            host,
          ),
      )
    )
      throw new Error(
        'CIMD hosts must be an explicit list of at most 32 exact reviewed DNS names.',
      );
    const documents = props.cimdDocuments ?? [];
    if (!Array.isArray(documents)) throw new Error('CIMD documents must be an explicit URL list.');
    const counts = new Map<string, number>();
    for (const value of new Set(documents)) {
      const url = new URL(value);
      if (
        typeof value !== 'string' ||
        value.length > 2048 ||
        /[\x00-\x20\x7f]/.test(value) ||
        url.protocol !== 'https:' ||
        !hosts.includes(url.hostname) ||
        url.username ||
        url.password ||
        url.port ||
        value.includes('?') ||
        value.includes('#') ||
        url.pathname === '/'
      )
        throw new Error('CIMD documents must be exact HTTPS URLs on reviewed hosts.');
      counts.set(url.hostname, (counts.get(url.hostname) ?? 0) + 1);
    }
    if ([...counts.values()].some((count) => count > 16))
      throw new Error('At most 16 CIMD documents per host.');
    const stack = Stack.of(this);
    this.issuer = props.appUrl;
    const publicKeys = props.publishedSigningKeys ?? [props.signingKey];
    if (!publicKeys.some((key) => key.keyArn === props.signingKey.keyArn))
      throw new Error('Publish the active MCP key before signing with it.');
    this.signingKids = publicKeys.map((key) => key.keyId);
    this.callbackUrls = [...new Set([`${props.appUrl}/mcp/callback`, ...props.quickCallbacks])];
    this.loginClient = new UserPoolClient(this, 'LoginClient', {
      userPool: props.userPool,
      generateSecret: true,
      authFlows: {},
      preventUserExistenceErrors: true,
      enableTokenRevocation: true,
      accessTokenValidity: Duration.minutes(10),
      idTokenValidity: Duration.minutes(10),
      refreshTokenValidity: Duration.days(1),
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID],
        callbackUrls: [`${props.appUrl}/oauth/mcp/callback`],
      },
    });
    new CfnManagedLoginBranding(this, 'LoginBranding', {
      userPoolId: props.userPool.userPoolId,
      clientId: this.loginClient.userPoolClientId,
      useCognitoProvidedValues: !props.loginBrandingSettings,
      ...(props.loginBrandingSettings ? { settings: props.loginBrandingSettings } : {}),
    });
    const secret = new Secret(this, 'IdentitySecret', {
      encryptionKey: props.loginKey,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({
          client_id: this.loginClient.userPoolClientId,
          client_secret: this.loginClient.userPoolClientSecret.unsafeUnwrap(),
        }),
        generateStringKey: 'ip_hmac_key',
        passwordLength: 64,
        excludePunctuation: true,
      },
    });
    const logs = new LogGroup(this, 'Logs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.role = new Role(this, 'ExecutionRole', {
      roleName: props.roleName,
      assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      description: 'Knoria MCP authorization: identity, consent, state and token signing only',
    });
    logs.grantWrite(this.role);
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['cognito-idp:AdminGetUser'],
        resources: [props.userPool.userPoolArn],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: [
          'dynamodb:GetItem',
          'dynamodb:PutItem',
          'dynamodb:DeleteItem',
          'dynamodb:UpdateItem',
          'dynamodb:ConditionCheckItem',
        ],
        resources: [props.state.tableArn],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:GetItem', 'dynamodb:BatchGetItem'],
        resources: [props.projects.tableArn],
        conditions: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['PROJECT#*'] } },
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:Query'],
        resources: [`${props.projects.tableArn}/index/GSI1`],
        conditions: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['USER#*'] } },
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:Sign'],
        resources: [props.signingKey.keyArn],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:GetPublicKey'],
        resources: publicKeys.map((key) => key.keyArn),
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:Encrypt', 'kms:Decrypt'],
        resources: [props.loginKey.keyArn],
        conditions: { StringEquals: { 'kms:EncryptionContext:purpose': 'mcp-login-state' } },
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['secretsmanager:GetSecretValue'],
        resources: [secret.secretArn],
      }),
    );
    this.role.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['kms:Decrypt'],
        resources: [props.loginKey.keyArn],
        conditions: {
          StringEquals: { 'kms:ViaService': `secretsmanager.${stack.region}.${stack.urlSuffix}` },
        },
      }),
    );
    const managementLogs = new LogGroup(this, 'ManagementLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const managementRole = new Role(this, 'ManagementRole', {
      assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      description: 'MCP connection listing and revocation only; no public HTTP entry point',
    });
    managementLogs.grantWrite(managementRole);
    managementRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:GetItem', 'dynamodb:PutItem'],
        resources: [props.state.tableArn],
        conditions: {
          'ForAllValues:StringLike': {
            'dynamodb:LeadingKeys': ['OWNER#*', 'CONNECTION#*', 'AUDIT#*'],
          },
        },
      }),
    );
    this.managementFunction = new PythonFunction(this, 'Management', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_mcp.oauth_management.handler',
      role: managementRole,
      logGroup: managementLogs,
      timeout: Duration.seconds(15),
      memorySize: 512,
      reservedConcurrentExecutions: 2,
      retryAttempts: 0,
      // get_settings() validates the Cognito settings in every process that reads them.
      environment: { ...props.environment, KNORIA_MCP_AUTH_TABLE_NAME: props.state.tableName },
    });
    const apiHost = `${props.httpApi.apiId}.execute-api.${stack.region}.${stack.urlSuffix}`;
    this.function = new PythonFunction(this, 'Function', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_mcp.oauth_lambda.handler',
      role: this.role,
      logGroup: logs,
      timeout: Duration.seconds(28),
      memorySize: 1024,
      reservedConcurrentExecutions: 10,
      retryAttempts: 0,
      environment: {
        ...props.environment,
        KNORIA_TABLE_NAME: props.projects.tableName,
        KNORIA_MCP_AUTH_TABLE_NAME: props.state.tableName,
        KNORIA_ORIGIN_DIGEST: props.originDigest,
        KNORIA_ORIGIN_CHECK: props.originCheck,
        KNORIA_MCP_ISSUER: props.appUrl,
        KNORIA_MCP_RESOURCE_URL: `${props.appUrl}/api/mcp`,
        KNORIA_MCP_SCOPE: this.scope,
        KNORIA_MCP_CIMD_HOSTS: JSON.stringify(hosts),
        KNORIA_MCP_CIMD_DOCUMENTS: JSON.stringify(documents),
        KNORIA_MCP_SIGNING_KIDS: this.signingKids.join(','),
        KNORIA_MCP_SIGNING_KID: props.signingKey.keyId,
        KNORIA_MCP_PUBLIC_KEYS: JSON.stringify(
          Object.fromEntries(publicKeys.map((key) => [key.keyId, key.keyArn])),
        ),
        KNORIA_MCP_LOGIN_ENCRYPTION_KEY: props.loginKey.keyArn,
        KNORIA_MCP_LOGIN_CLIENT_ID: this.loginClient.userPoolClientId,
        KNORIA_MCP_LOGIN_DOMAIN: props.loginDomain,
        KNORIA_MCP_AUTH_SECRET_ARN: secret.secretArn,
        KNORIA_MCP_ALLOWED_HOSTS: apiHost,
        KNORIA_MCP_QUICK_CALLBACKS: JSON.stringify(this.callbackUrls),
      },
    });
    const integration = new HttpLambdaIntegration('Authorization', this.function);
    props.httpApi.addRoutes({
      path: '/oauth/mcp/{proxy+}',
      methods: [HttpMethod.ANY],
      integration,
    });
    props.httpApi.addRoutes({
      path: '/.well-known/oauth-authorization-server',
      methods: [HttpMethod.GET, HttpMethod.OPTIONS],
      integration,
    });
    const requestPolicy = new OriginRequestPolicy(this, 'OriginRequest', {
      // Token clients are public PKCE clients. Their request has no Basic/client secret.
      headerBehavior: OriginRequestHeaderBehavior.allowList(
        'Accept',
        'Accept-Language',
        'Content-Type',
        'Origin',
        'User-Agent',
        'CloudFront-Viewer-Address',
        'MCP-Protocol-Version',
      ),
      cookieBehavior: OriginRequestCookieBehavior.all(),
      queryStringBehavior: OriginRequestQueryStringBehavior.all(),
    });
    const authHeaders = new ResponseHeadersPolicy(this, 'Headers', {
      securityHeadersBehavior: {
        contentTypeOptions: { override: true },
        frameOptions: { frameOption: HeadersFrameOption.DENY, override: true },
        referrerPolicy: { referrerPolicy: HeadersReferrerPolicy.SAME_ORIGIN, override: true },
        strictTransportSecurity: {
          accessControlMaxAge: Duration.days(365),
          includeSubdomains: true,
          override: true,
        },
        // The authorization response supplies a per-page nonce and validated form
        // destinations. The SPA's self-only policy would break both login and consent.
        contentSecurityPolicy: {
          contentSecurityPolicy: "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
          override: false,
        },
      },
    });
    for (const pattern of ['/oauth/mcp/*', '/.well-known/oauth-authorization-server']) {
      props.distribution.addBehavior(pattern, props.apiOrigin, {
        viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
        allowedMethods: AllowedMethods.ALLOW_ALL,
        cachePolicy: CachePolicy.CACHING_DISABLED,
        originRequestPolicy: requestPolicy,
        responseHeadersPolicy: authHeaders,
      });
    }
    const auditLogs = new LogGroup(this, 'AuditLogs', {
      logGroupName: `/knoria/${stack.stackName}/mcp-audit`,
      retention: RetentionDays.THREE_MONTHS,
      removalPolicy: RemovalPolicy.RETAIN,
      encryptionKey: props.loginKey,
    });
    const auditRole = new Role(this, 'AuditRole', {
      assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      description: 'Deliver validated MCP audit outbox records; cannot sign tokens',
    });
    auditLogs.grantWrite(auditRole);
    this.auditFunction = new PythonFunction(this, 'Audit', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_mcp.oauth_audit.handler',
      role: auditRole,
      logGroup: auditLogs,
      timeout: Duration.seconds(30),
      memorySize: 512,
      retryAttempts: 0,
      environment: { KNORIA_COMMIT: props.environment.KNORIA_COMMIT ?? '' },
    });
    const failed = new Queue(this, 'AuditFailures', {
      encryption: QueueEncryption.SQS_MANAGED,
      retentionPeriod: Duration.days(14),
      // Over TLS only, as the document queues (security review PSM SQS4).
      enforceSSL: true,
    });
    this.auditFunction.addEventSource(
      new DynamoEventSource(props.state, {
        startingPosition: StartingPosition.TRIM_HORIZON,
        batchSize: 100,
        retryAttempts: 10,
        bisectBatchOnError: true,
        reportBatchItemFailures: true,
        onFailure: new SqsDlq(failed),
        filters: [
          FilterCriteria.filter({
            eventName: ['INSERT'],
            dynamodb: { NewImage: { PK: { S: [{ prefix: 'AUDIT#' }] } } },
          }),
        ],
      }),
    );
    this.auditAlarm = new Alarm(this, 'AuditDeliveryAlarm', {
      metric: failed.metricApproximateNumberOfMessagesVisible(),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: TreatMissingData.NOT_BREACHING,
    });
    const syncLogs = new LogGroup(this, 'IdentitySyncLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const syncRole = new Role(this, 'IdentitySyncRole', {
      assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      description: 'Mirror Cognito disable/delete status into MCP owner epochs; no token signing',
    });
    syncLogs.grantWrite(syncRole);
    syncRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: [
          'dynamodb:GetItem',
          'dynamodb:PutItem',
          'dynamodb:UpdateItem',
          'dynamodb:DeleteItem',
          'dynamodb:ConditionCheckItem',
        ],
        resources: [props.state.tableArn],
        conditions: {
          'ForAllValues:StringLike': {
            'dynamodb:LeadingKeys': ['OWNER#*', 'AUDIT#*', 'SYNC#*', 'SYNC_EVENT#*'],
          },
        },
      }),
    );
    syncRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:Query'],
        resources: [
          `${props.state.tableArn}/index/Owners`,
          `${props.state.tableArn}/index/Usernames`,
        ],
      }),
    );
    syncRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['cognito-idp:AdminGetUser'],
        resources: [props.userPool.userPoolArn],
      }),
    );
    this.identitySyncFunction = new PythonFunction(this, 'IdentitySync', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-mcp',
      workspacePackages: ['knoria-api', 'knoria-mcp-contract'],
      handler: 'knoria_mcp.oauth_identity_sync.handler',
      role: syncRole,
      logGroup: syncLogs,
      timeout: Duration.seconds(60),
      memorySize: 512,
      reservedConcurrentExecutions: 1,
      environment: {
        ...props.environment,
        KNORIA_MCP_AUTH_TABLE_NAME: props.state.tableName,
        KNORIA_COGNITO_USER_POOL_ID: props.userPool.userPoolId,
        KNORIA_COGNITO_REGION: stack.region,
      },
    });
    new Rule(this, 'IdentityStatusEvents', {
      eventPattern: {
        source: ['aws.cognito-idp'],
        detailType: ['AWS API Call via CloudTrail'],
        detail: {
          eventSource: ['cognito-idp.amazonaws.com'],
          eventName: ['AdminDisableUser', 'AdminEnableUser', 'AdminDeleteUser'],
          requestParameters: { userPoolId: [props.userPool.userPoolId] },
        },
      },
      targets: [new LambdaFunction(this.identitySyncFunction)],
    });
    new Rule(this, 'IdentityReconciliation', {
      schedule: Schedule.rate(Duration.minutes(1)),
      targets: [new LambdaFunction(this.identitySyncFunction)],
    });
  }
}
