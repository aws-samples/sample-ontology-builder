import path from 'node:path';
import { CfnOutput, Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import { HttpApi } from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import {
  AllowedMethods,
  CachePolicy,
  Distribution,
  Function as CloudFrontFunction,
  FunctionCode,
  FunctionEventType,
  OriginRequestPolicy,
  ViewerProtocolPolicy,
} from 'aws-cdk-lib/aws-cloudfront';
import { HttpOrigin, S3BucketOrigin } from 'aws-cdk-lib/aws-cloudfront-origins';
import { AccountRecovery, OAuthScope, UserPool } from 'aws-cdk-lib/aws-cognito';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { Effect, PolicyStatement, Role } from 'aws-cdk-lib/aws-iam';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import { BlockPublicAccess, Bucket, BucketEncryption, type IBucket } from 'aws-cdk-lib/aws-s3';
import { BucketDeployment, Source } from 'aws-cdk-lib/aws-s3-deployment';
import type { Construct } from 'constructs';
import { PythonFunction } from '../constructs/python-function.js';

export interface AppStackProps extends StackProps {
  repoRoot: string;
  table: ITableV2;
  artifacts: IBucket;
  /**
   * Existing IAM role the API runs as. Customer roles trust it by name, so it lives
   * outside every stack; CDK only attaches policies to it.
   */
  dbAccessRoleName: string;
  /** Built web app (packages/web/dist). */
  webAssetPath: string;
  /** Extra OAuth callback origins, e.g. the local dev server. */
  localOrigins: string[];
}

/** Web routes without a file extension are served by the SPA; /api/* never reaches this. */
const SPA_REWRITE = `function handler(event) {
  var request = event.request;
  if (!request.uri.includes('.')) request.uri = '/index.html';
  return request;
}`;

export class AppStack extends Stack {
  constructor(scope: Construct, id: string, props: AppStackProps) {
    super(scope, id, props);

    // Identity: administrators create users; there is no self sign-up. Users sign in
    // with a username; email is an alias. Sign-in aliases are fixed at pool creation.
    const userPool = new UserPool(this, 'UserPool', {
      selfSignUpEnabled: false,
      signInAliases: { username: true, email: true },
      signInCaseSensitive: false,
      accountRecovery: AccountRecovery.EMAIL_ONLY,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    const domain = userPool.addDomain('LoginDomain', {
      cognitoDomain: { domainPrefix: `knoria-login-${this.account}` },
    });

    // Web: a private bucket served only through CloudFront.
    const site = new Bucket(this, 'Site', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });
    const spaRewrite = new CloudFrontFunction(this, 'SpaRewrite', {
      code: FunctionCode.fromInline(SPA_REWRITE),
    });

    // API: FastAPI on Lambda behind an HTTP API, reached through CloudFront at /api/*.
    const apiRole = Role.fromRoleName(this, 'DbAccessRole', props.dbAccessRoleName, {
      mutable: true,
    });
    const apiLogs = new LogGroup(this, 'ApiLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    const apiFunction = new PythonFunction(this, 'ApiFunction', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-api',
      handler: 'knoria_api.lambda_handler.handler',
      role: apiRole,
      logGroup: apiLogs,
    });
    // An imported role cannot take AWS managed policies, so grant logging directly.
    apiLogs.grantWrite(apiRole);
    props.table.grantReadWriteData(apiRole);
    props.artifacts.grantReadWrite(apiRole);
    apiRole.addToPrincipalPolicy(
      new PolicyStatement({
        effect: Effect.ALLOW,
        actions: ['sts:AssumeRole'],
        resources: ['*'],
        // Customer roles admit only sessions named text2sql-*.
        conditions: { StringLike: { 'sts:RoleSessionName': 'text2sql-*' } },
      }),
    );
    const httpApi = new HttpApi(this, 'HttpApi', {
      defaultIntegration: new HttpLambdaIntegration('Api', apiFunction),
    });

    const distribution = new Distribution(this, 'Distribution', {
      defaultRootObject: 'index.html',
      defaultBehavior: {
        origin: S3BucketOrigin.withOriginAccessControl(site),
        viewerProtocolPolicy: ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        functionAssociations: [
          { function: spaRewrite, eventType: FunctionEventType.VIEWER_REQUEST },
        ],
      },
      additionalBehaviors: {
        '/api/*': {
          origin: new HttpOrigin(`${httpApi.apiId}.execute-api.${this.region}.amazonaws.com`),
          viewerProtocolPolicy: ViewerProtocolPolicy.HTTPS_ONLY,
          allowedMethods: AllowedMethods.ALLOW_ALL,
          cachePolicy: CachePolicy.CACHING_DISABLED,
          originRequestPolicy: OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
        },
      },
    });
    const appUrl = `https://${distribution.distributionDomainName}`;

    // The client comes after the distribution so its domain can be a callback URL.

    const client = userPool.addClient('WebClient', {
      generateSecret: false,
      authFlows: {},
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.EMAIL, OAuthScope.PROFILE],
        callbackUrls: [`${appUrl}/`, ...props.localOrigins.map((o) => `${o}/`)],
        logoutUrls: [`${appUrl}/`, ...props.localOrigins.map((o) => `${o}/`)],
      },
      accessTokenValidity: Duration.hours(1),
      idTokenValidity: Duration.hours(1),
      refreshTokenValidity: Duration.days(30),
      preventUserExistenceErrors: true,
    });

    apiFunction.addEnvironment('KNORIA_AUTH_MODE', 'cognito');
    apiFunction.addEnvironment('KNORIA_COGNITO_REGION', this.region);
    apiFunction.addEnvironment('KNORIA_COGNITO_USER_POOL_ID', userPool.userPoolId);
    apiFunction.addEnvironment('KNORIA_COGNITO_CLIENT_ID', client.userPoolClientId);
    apiFunction.addEnvironment('KNORIA_TABLE_NAME', props.table.tableName);
    apiFunction.addEnvironment('KNORIA_ARTIFACT_BUCKET', props.artifacts.bucketName);

    const runtimeConfig = {
      auth: 'cognito',
      region: this.region,
      userPoolId: userPool.userPoolId,
      clientId: client.userPoolClientId,
      cognitoDomain: domain.baseUrl(),
    };
    new BucketDeployment(this, 'DeploySite', {
      destinationBucket: site,
      sources: [
        // The local dev config.json is replaced by the deployed one below.
        Source.asset(path.resolve(props.webAssetPath), { exclude: ['config.json'] }),
        Source.jsonData('config.json', runtimeConfig),
      ],
      distribution,
      distributionPaths: ['/*'],
    });

    new CfnOutput(this, 'AppUrl', { value: appUrl });
    new CfnOutput(this, 'UserPoolId', { value: userPool.userPoolId });
    new CfnOutput(this, 'ClientId', { value: client.userPoolClientId });
    new CfnOutput(this, 'CognitoDomain', { value: domain.baseUrl() });
  }
}
