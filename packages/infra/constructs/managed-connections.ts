import { Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import { CfnWorkGroup } from 'aws-cdk-lib/aws-athena';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { type IRole, ManagedPolicy, PolicyDocument, PolicyStatement } from 'aws-cdk-lib/aws-iam';
import { Tracing, type Function as LambdaFunction } from 'aws-cdk-lib/aws-lambda';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  type IBucket,
  ObjectOwnership,
} from 'aws-cdk-lib/aws-s3';
import { Construct } from 'constructs';

import type { PasswordFieldEncryption } from './password-field-encryption.js';
import { PythonFunction } from './python-function.js';
import { explainWildcard } from './wildcard-reasons.js';

/** The prefix of every name a connection of the install takes (`knoria-<id>-conn`). */
export function connectionPrefix(installId: string): string {
  return `knoria-${installId}-conn`;
}

export interface ManagedConnectionsProps {
  readonly installId: string;
  readonly repoRoot: string;
  readonly table: ITableV2;
  readonly workerRole: IRole;
  readonly api: LambdaFunction;
  /** Where the bucket's server access logs go (the AccessLogs bucket, as logTarget gives it). */
  readonly accessLogs: IBucket;
  /** The keys a new DB user's password comes encrypted with: the provisioner alone decrypts. */
  readonly passwordEncryption: PasswordFieldEncryption;
}

/**
 * JDBC connections Knoria makes in its own account (way B, docs/local design; code in
 * adapters.warehouse.connection_provisioner and connection_discovery).
 *
 * Discovery reads the account's DBs and their networks with read-only calls. The
 * provisioner makes a connection's resources, each under the install's prefix
 * (`knoria-<id>-conn-*`; the Athena catalog `knoria_<id>_*`, whose stack and Lambda Athena
 * names `athenafederatedcatalog[-_]knoria[-_]<id>[-_]*`), and the roles it makes carry the
 * install's permission boundary: nothing they are granted reaches past it. A customer's
 * group is changed only by a rule the person agreed to, added and removed by its id.
 * Neither function is the worker or the API: their roles hold none of this.
 */
export class ManagedConnections extends Construct {
  readonly bucket: Bucket;
  readonly workgroupName: string;
  readonly boundary: ManagedPolicy;
  readonly discovery: PythonFunction;
  readonly provisioner: PythonFunction;

  constructor(scope: Construct, id: string, props: ManagedConnectionsProps) {
    super(scope, id);
    const { region, account } = Stack.of(this);
    const install = props.installId;
    const prefix = connectionPrefix(install);
    const catalogs = `knoria_${install}_*`;
    const functions = `athenafederatedcatalog_knoria_${install}_*`;
    const stacks = `athenafederatedcatalog-knoria-${install}-*`;
    this.workgroupName = prefix;

    // Query results (results/<project>/) and what the connectors spill (spill/<connection>/):
    // neither is kept past a day. Its access is logged under connections/, as every bucket's.
    this.bucket = new Bucket(this, 'Bucket', {
      serverAccessLogsBucket: props.accessLogs,
      serverAccessLogsPrefix: 'connections/',
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      versioned: false,
      removalPolicy: RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
      lifecycleRules: [
        { prefix: 'results/', expiration: Duration.days(1) },
        { prefix: 'spill/', expiration: Duration.days(1) },
      ],
    });
    const bucketArn = this.bucket.bucketArn;
    new CfnWorkGroup(this, 'Workgroup', {
      name: this.workgroupName,
      recursiveDeleteOption: true,
      workGroupConfiguration: {
        // Not enforced: each source names its project's own results prefix, the only one
        // its reader role may write.
        enforceWorkGroupConfiguration: false,
        resultConfiguration: { outputLocation: `s3://${this.bucket.bucketName}/results/` },
        bytesScannedCutoffPerQuery: 100 * 1024 ** 3,
        engineVersion: { selectedEngineVersion: 'Athena engine version 3' },
      },
    });

    // What a role the provisioner makes may ever do: the connector's and the readers'
    // grants (core.sources.managed_connection), over the install's names only. A secret
    // a person picked is not under the prefix: the role's own policy names its ARN, the
    // boundary only lets it be read (and its key decrypted through Secrets Manager).
    this.boundary = new ManagedPolicy(this, 'Boundary', {
      managedPolicyName: `${prefix}-boundary`,
      description: 'Knoria managed JDBC connections: the most any connection role may do',
      document: new PolicyDocument({
        statements: [
          new PolicyStatement({ actions: ['secretsmanager:GetSecretValue'], resources: ['*'] }),
          new PolicyStatement({
            actions: ['kms:Decrypt'],
            resources: ['*'],
            conditions: {
              StringEquals: { 'kms:ViaService': `secretsmanager.${region}.amazonaws.com` },
            },
          }),
          new PolicyStatement({
            actions: ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents'],
            resources: [
              `arn:aws:logs:${region}:${account}:log-group:/aws/lambda/${functions}`,
              `arn:aws:logs:${region}:${account}:log-group:/aws/lambda/${functions}:*`,
            ],
          }),
          new PolicyStatement({
            actions: [
              'ec2:CreateNetworkInterface',
              'ec2:DeleteNetworkInterface',
              'ec2:DescribeNetworkInterfaces',
              'ec2:DetachNetworkInterface',
            ],
            resources: ['*'],
          }),
          new PolicyStatement({
            actions: ['s3:GetObject', 's3:PutObject', 's3:DeleteObject', 's3:AbortMultipartUpload'],
            resources: [`${bucketArn}/results/*`, `${bucketArn}/spill/*`],
          }),
          new PolicyStatement({
            actions: ['s3:ListBucket', 's3:GetBucketLocation'],
            resources: [bucketArn],
          }),
          new PolicyStatement({
            actions: ['glue:GetConnection'],
            resources: [
              `arn:aws:glue:${region}:${account}:catalog`,
              `arn:aws:glue:${region}:${account}:connection/${prefix}-*`,
            ],
          }),
          new PolicyStatement({
            actions: [
              'athena:GetDataCatalog',
              'athena:ListDatabases',
              'athena:GetDatabase',
              'athena:ListTableMetadata',
              'athena:GetTableMetadata',
            ],
            resources: [`arn:aws:athena:${region}:${account}:datacatalog/${catalogs}`],
          }),
          // GetQueryExecution of the workgroup alone: a connector's own policy reads a query's
          // status on any (as Athena's connector stack writes it), held here to the one its
          // readers may start queries in. Denied another's, the connector logs it and the query
          // runs on (the SDK's QueryStatusChecker only stops early on a query ended).
          new PolicyStatement({
            actions: [
              'athena:StartQueryExecution',
              'athena:GetQueryExecution',
              'athena:GetQueryResults',
              'athena:StopQueryExecution',
              'athena:GetWorkGroup',
            ],
            resources: [`arn:aws:athena:${region}:${account}:workgroup/${this.workgroupName}`],
          }),
          new PolicyStatement({
            actions: ['lambda:InvokeFunction'],
            resources: [`arn:aws:lambda:${region}:${account}:function:${functions}`],
          }),
        ],
      }),
    });
    // A boundary is a ceiling, not a grant: what each role is given names its own resources.
    const boundaries =
      'https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html';
    explainWildcard(this.boundary, {
      actions: [
        'secretsmanager:GetSecretValue',
        'ec2:CreateNetworkInterface',
        'ec2:DeleteNetworkInterface',
        'ec2:DetachNetworkInterface',
      ],
      why: "a permissions boundary, the most a role the provisioner makes may do, not a grant: each connection role's own policy names its secret's ARN, and Lambda makes its connector's network interfaces in the subnets a person picks for the connection, not known when this stack is deployed",
      doc: boundaries,
    });
    explainWildcard(this.boundary, {
      actions: ['kms:Decrypt'],
      condition: 'kms:ViaService',
      why: "a permissions boundary, not a grant: through Secrets Manager only (kms:ViaService); each connection role's own policy names its secret's key, a person's pick",
      doc: boundaries,
    });

    // Discovery: read-only, the account's DBs, networks and secrets' names (no value).
    // Named by the install: the API finds them by its id, read from the metric namespace it
    // already has (Knoria/<id>): its environment is at Lambda's 4 KB.
    this.discovery = new PythonFunction(this, 'Discovery', {
      functionName: `${prefix}-discovery`,
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.connection_discovery.handler',
      logGroup: new LogGroup(this, 'DiscoveryLogs', {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
      timeout: Duration.seconds(60),
      memorySize: 512,
    });
    this.discovery.role!.addToPrincipalPolicy(
      new PolicyStatement({
        actions: [
          'rds:DescribeDBClusters',
          'rds:DescribeDBInstances',
          'rds:DescribeDBSubnetGroups',
          'redshift:DescribeClusters',
          'redshift:DescribeClusterSubnetGroups',
          'redshift-serverless:ListWorkgroups',
          'redshift-serverless:GetNamespace',
          'ec2:DescribeVpcs',
          'ec2:DescribeSubnets',
          'ec2:DescribeRouteTables',
          'ec2:DescribeVpcEndpoints',
          'ec2:DescribeSecurityGroupRules',
          'secretsmanager:ListSecrets',
        ],
        // Describe and list calls take no resource narrower than the account's.
        resources: ['*'],
      }),
    );
    explainWildcard(this.discovery.role!, {
      actions: [
        'rds:DescribeDBClusters',
        'rds:DescribeDBInstances',
        'rds:DescribeDBSubnetGroups',
        'redshift:DescribeClusters',
        'redshift-serverless:GetNamespace',
      ],
      why: "connection discovery, read-only: it lists the account's databases to offer them as connections; these calls accept a resource ARN, but the resources are what the listing finds, not known before it",
      doc: 'https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonrds.html',
    });

    // The provisioner: makes and removes a connection's resources, from its record.
    this.provisioner = new PythonFunction(this, 'Provisioner', {
      functionName: `${prefix}-provisioner`,
      tracing: Tracing.ACTIVE,
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.connection_provisioner.handler',
      logGroup: new LogGroup(this, 'ProvisionerLogs', {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      }),
      // Athena's stack takes 2-4 minutes; removal waits for the connector's ENIs to go.
      timeout: Duration.minutes(15),
      memorySize: 512,
      // One at a time per invocation: a connection's steps are its own record's.
      retryAttempts: 0,
    });
    const role = this.provisioner.role!;
    props.table.grant(
      role,
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:DeleteItem',
      'dynamodb:Query',
    );
    const tag = { 'aws:RequestTag/knoria:install': install };
    const owned = { 'aws:ResourceTag/knoria:install': install };
    const statements = [
      // Network: its own group, the rules and endpoints a person agreed to.
      new PolicyStatement({
        actions: [
          'ec2:DescribeSecurityGroups',
          'ec2:DescribeSecurityGroupRules',
          'ec2:DescribeVpcEndpoints',
        ],
        resources: ['*'],
      }),
      new PolicyStatement({
        actions: ['ec2:CreateSecurityGroup'],
        resources: [`arn:aws:ec2:${region}:${account}:vpc/*`],
      }),
      new PolicyStatement({
        actions: ['ec2:CreateSecurityGroup'],
        resources: [`arn:aws:ec2:${region}:${account}:security-group/*`],
        conditions: { StringEquals: tag },
      }),
      new PolicyStatement({
        actions: ['ec2:CreateTags'],
        resources: [
          `arn:aws:ec2:${region}:${account}:security-group/*`,
          `arn:aws:ec2:${region}:${account}:security-group-rule/*`,
          `arn:aws:ec2:${region}:${account}:vpc-endpoint/*`,
        ],
        conditions: {
          StringEquals: {
            ...tag,
            'ec2:CreateAction': [
              'CreateSecurityGroup',
              'AuthorizeSecurityGroupIngress',
              'CreateVpcEndpoint',
            ],
          },
        },
      }),
      // Its own group's egress (narrowed when made) and deletion.
      new PolicyStatement({
        actions: [
          'ec2:RevokeSecurityGroupEgress',
          'ec2:AuthorizeSecurityGroupEgress',
          'ec2:DeleteSecurityGroup',
        ],
        resources: [`arn:aws:ec2:${region}:${account}:security-group/*`],
        conditions: { StringEquals: owned },
      }),
      // An inbound rule on a group of the customer's (their DB's, an endpoint's), only
      // with the person's consent (the code adds one rule, from its own group, recorded by
      // id; removal revokes that id): the group is the customer's, not tagged as Knoria's.
      new PolicyStatement({
        actions: ['ec2:AuthorizeSecurityGroupIngress', 'ec2:RevokeSecurityGroupIngress'],
        resources: [
          `arn:aws:ec2:${region}:${account}:security-group/*`,
          `arn:aws:ec2:${region}:${account}:security-group-rule/*`,
        ],
      }),
      new PolicyStatement({
        actions: ['ec2:CreateVpcEndpoint'],
        resources: [
          `arn:aws:ec2:${region}:${account}:vpc/*`,
          `arn:aws:ec2:${region}:${account}:subnet/*`,
          `arn:aws:ec2:${region}:${account}:security-group/*`,
          `arn:aws:ec2:${region}:${account}:route-table/*`,
        ],
      }),
      new PolicyStatement({
        actions: ['ec2:CreateVpcEndpoint'],
        resources: [`arn:aws:ec2:${region}:${account}:vpc-endpoint/*`],
        conditions: { StringEquals: tag },
      }),
      new PolicyStatement({
        actions: ['ec2:DeleteVpcEndpoints'],
        resources: [`arn:aws:ec2:${region}:${account}:vpc-endpoint/*`],
        conditions: { StringEquals: owned },
      }),
      // Its roles: made only with the boundary, named under the prefix.
      new PolicyStatement({
        actions: ['iam:CreateRole', 'iam:PutRolePolicy'],
        resources: [`arn:aws:iam::${account}:role/${prefix}-*`],
        conditions: { StringEquals: { 'iam:PermissionsBoundary': this.boundary.managedPolicyArn } },
      }),
      new PolicyStatement({
        actions: [
          'iam:GetRole',
          'iam:TagRole',
          'iam:UpdateAssumeRolePolicy',
          'iam:ListRolePolicies',
          'iam:DeleteRolePolicy',
          'iam:DeleteRole',
        ],
        resources: [`arn:aws:iam::${account}:role/${prefix}-*`],
      }),
      new PolicyStatement({
        actions: ['iam:PassRole'],
        resources: [`arn:aws:iam::${account}:role/${prefix}-*-connector`],
        conditions: { StringEquals: { 'iam:PassedToService': 'lambda.amazonaws.com' } },
      }),
      // A new DB user's secret.
      new PolicyStatement({
        actions: [
          'secretsmanager:CreateSecret',
          'secretsmanager:PutSecretValue',
          'secretsmanager:DeleteSecret',
          'secretsmanager:TagResource',
        ],
        resources: [`arn:aws:secretsmanager:${region}:${account}:secret:${prefix}-*`],
      }),
      // The Glue connection and the FEDERATED catalog, and what Athena makes for it as the
      // caller: its stack, the connector Lambda (Athena's published image).
      new PolicyStatement({
        // UpdateConnection: Athena writes its connector into the connection as the caller
        // when it makes the catalog (found 2026-12-01: no stack without it).
        actions: [
          'glue:CreateConnection',
          'glue:DeleteConnection',
          'glue:GetConnection',
          'glue:UpdateConnection',
          'glue:TagResource',
        ],
        resources: [
          `arn:aws:glue:${region}:${account}:catalog`,
          `arn:aws:glue:${region}:${account}:connection/${prefix}-*`,
        ],
      }),
      // Glue checks the connection's spill bucket as the caller when it is made.
      new PolicyStatement({
        actions: ['s3:GetBucketLocation', 's3:ListBucket'],
        resources: [bucketArn],
      }),
      new PolicyStatement({
        actions: [
          'athena:CreateDataCatalog',
          'athena:DeleteDataCatalog',
          'athena:GetDataCatalog',
          'athena:ListDatabases',
          'athena:TagResource',
        ],
        resources: [`arn:aws:athena:${region}:${account}:datacatalog/${catalogs}`],
      }),
      new PolicyStatement({
        actions: [
          'cloudformation:CreateStack',
          'cloudformation:DeleteStack',
          'cloudformation:DescribeStacks',
          'cloudformation:DescribeStackEvents',
          'cloudformation:GetTemplate',
          'cloudformation:TagResource',
        ],
        resources: [`arn:aws:cloudformation:${region}:${account}:stack/${stacks}/*`],
      }),
      // Athena's template is a SAM one: its stack is made through the Serverless transform's
      // change set, which IAM authorizes on the transform itself (found 2026-12-01).
      new PolicyStatement({
        actions: ['cloudformation:CreateChangeSet'],
        resources: [`arn:aws:cloudformation:${region}:aws:transform/Serverless-2016-10-31`],
      }),
      // Only through Athena and its stack: the provisioner may not make or change a function of
      // its own code under the prefix (one that would read any secret the boundary lets a
      // connector role read).
      new PolicyStatement({
        actions: [
          'lambda:CreateFunction',
          'lambda:DeleteFunction',
          'lambda:GetFunction',
          'lambda:GetFunctionConfiguration',
          'lambda:TagResource',
        ],
        resources: [`arn:aws:lambda:${region}:${account}:function:${functions}`],
        conditions: {
          // Athena looks at the function as the caller first, then its stack makes it.
          'ForAnyValue:StringEquals': {
            'aws:CalledVia': ['athena.amazonaws.com', 'cloudformation.amazonaws.com'],
          },
        },
      }),
      // Its check of a connection made (ListDatabases): Athena invokes the connector as the
      // caller, not through a forwarded session (no aws:CalledVia), so the invoke is the
      // provisioner's own, on the install's connectors alone (found 2026-12-01).
      new PolicyStatement({
        actions: ['lambda:InvokeFunction'],
        resources: [`arn:aws:lambda:${region}:${account}:function:${functions}`],
      }),
      new PolicyStatement({
        actions: ['ecr:BatchGetImage', 'ecr:GetDownloadUrlForLayer'],
        resources: [`arn:aws:ecr:${region}:*:repository/athena-federation-repository`],
      }),
      // A VPC Lambda's subnets and groups are checked as the caller's when it is made.
      new PolicyStatement({
        actions: ['ec2:DescribeSubnets', 'ec2:DescribeVpcs'],
        resources: ['*'],
      }),
    ];
    for (const statement of statements) role.addToPrincipalPolicy(statement);
    this.provisioner.addEnvironment('KNORIA_INSTALL_ID', install);
    this.provisioner.addEnvironment('KNORIA_ACCOUNT_ID', account);
    this.provisioner.addEnvironment('KNORIA_TABLE_NAME', props.table.tableName);
    this.provisioner.addEnvironment('KNORIA_WORKER_ROLE_ARN', props.workerRole.roleArn);
    this.provisioner.addEnvironment(
      'KNORIA_CONNECTION_BOUNDARY_ARN',
      this.boundary.managedPolicyArn,
    );
    this.provisioner.addEnvironment('KNORIA_CONNECTION_BUCKET', this.bucket.bucketName);
    this.provisioner.addEnvironment('KNORIA_CONNECTION_WORKGROUP', this.workgroupName);
    // A new DB user's password, as CloudFront encrypted it: decrypted here, by no one else.
    props.passwordEncryption.decryptsFor(this.provisioner);

    // The API calls them; nothing else does.
    this.discovery.grantInvoke(props.api);
    this.provisioner.grantInvoke(props.api);
  }
}
