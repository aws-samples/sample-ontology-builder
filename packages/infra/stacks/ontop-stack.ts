import path from 'node:path';
import { Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import type { ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import {
  InterfaceVpcEndpoint,
  InterfaceVpcEndpointAwsService,
  Peer,
  Port,
  SecurityGroup,
  SubnetType,
  type ISecurityGroup,
  type IVpc,
} from 'aws-cdk-lib/aws-ec2';
import { Platform } from 'aws-cdk-lib/aws-ecr-assets';
import {
  AwsLogDriver,
  Cluster,
  ContainerImage,
  ContainerInsights,
  CpuArchitecture,
  FargateService,
  FargateTaskDefinition,
  OperatingSystemFamily,
} from 'aws-cdk-lib/aws-ecs';
import { PolicyStatement } from 'aws-cdk-lib/aws-iam';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import type { IBucket } from 'aws-cdk-lib/aws-s3';
import { PrivateDnsNamespace } from 'aws-cdk-lib/aws-servicediscovery';
import type { Construct } from 'constructs';
import { PythonFunction } from '../constructs/python-function.js';
import { explainWildcardGrants } from '../constructs/wildcard-reasons.js';

export interface OntopStackProps extends StackProps {
  repoRoot: string;
  vpc: IVpc;
  clientSecurityGroup: ISecurityGroup;
  table: ITableV2;
  artifacts: IBucket;
  /** The private DNS namespace Ontop is found at (InstallNames.ontopDomain). */
  domain: string;
}

/**
 * Ontop as a SPARQL-to-SQL translator, the path after the QuerySpec. For every project it
 * reads the active knowledge version's mapping (one Ontop process per project, started on
 * demand) and never reaches a database: the SQL it writes runs through the same executor
 * as every other answer.
 */
export class OntopStack extends Stack {
  readonly translator: PythonFunction;

  constructor(scope: Construct, id: string, props: OntopStackProps) {
    super(scope, id, props);
    explainWildcardGrants(this);

    // One AZ: the service is a single task, and interface endpoints are billed per AZ.
    const subnets = { subnets: [props.vpc.isolatedSubnets[0]] };
    const endpoints = new SecurityGroup(this, 'Endpoints', {
      vpc: props.vpc,
      description: 'Interface endpoints for the Ontop task',
    });
    endpoints.addIngressRule(Peer.ipv4(props.vpc.vpcCidrBlock), Port.tcp(443));
    for (const [name, service] of [
      ['EcrApiEndpoint', InterfaceVpcEndpointAwsService.ECR],
      ['EcrDockerEndpoint', InterfaceVpcEndpointAwsService.ECR_DOCKER],
      ['LogsEndpoint', InterfaceVpcEndpointAwsService.CLOUDWATCH_LOGS],
    ] as const) {
      // In this stack, not through vpc.addInterfaceEndpoint: that would change the graph stack.
      new InterfaceVpcEndpoint(this, name, {
        vpc: props.vpc,
        service,
        subnets,
        securityGroups: [endpoints],
      });
    }

    const namespace = new PrivateDnsNamespace(this, 'Namespace', {
      name: props.domain,
      vpc: props.vpc,
    });
    // Container Insights: the cluster's and the engine's CPU, memory and restarts in
    // CloudWatch, to see a busy engine (12-03: twelve to fifteen projects at once kept every
    // engine busy for half an hour) instead of guessing it (security review ECS3).
    const cluster = new Cluster(this, 'Cluster', {
      vpc: props.vpc,
      containerInsightsV2: ContainerInsights.ENABLED,
    });
    const task = new FargateTaskDefinition(this, 'Task', {
      // Eight projects' Ontop processes at once, 640 MB of heap each. At one vCPU and four
      // engines, twelve to fifteen projects asking at once (2026-12-03) kept every engine
      // starting or busy for half an hour: starts and first initializations need the CPU.
      cpu: 2048,
      memoryLimitMiB: 8192,
      runtimePlatform: {
        cpuArchitecture: CpuArchitecture.ARM64,
        operatingSystemFamily: OperatingSystemFamily.LINUX,
      },
    });
    props.artifacts.grantRead(task.taskRole, 'projects/*/knowledge/*');
    // The router reads a project's item by its key, one at a time (router.py _item: the
    // active knowledge version, or the version asked for): no query, scan or batch, and
    // no other record than a project's (security review PSM ECS5, ECS9). The table is
    // encrypted with an AWS owned key, so there is no key to grant.
    task.taskRole.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:GetItem'],
        resources: [props.table.tableArn],
        conditions: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['PROJECT#*'] } },
      }),
    );
    const logs = new LogGroup(this, 'Logs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    task.addContainer('Ontop', {
      image: ContainerImage.fromAsset(path.join(props.repoRoot, 'packages/apps/ontop'), {
        platform: Platform.LINUX_ARM64,
        // The router's tests are not in the image: a change to them builds no new one.
        exclude: ['tests'],
      }),
      logging: new AwsLogDriver({ logGroup: logs, streamPrefix: 'ontop' }),
      portMappings: [{ containerPort: 8080 }],
      environment: {
        KNORIA_TABLE_NAME: props.table.tableName,
        KNORIA_ARTIFACT_BUCKET: props.artifacts.bucketName,
        AWS_DEFAULT_REGION: this.region,
        // Reformulation (SPARQL in, SQL out) is served only in development mode.
        ONTOP_DEV_MODE: 'true',
        KNORIA_ONTOP_PROCESSES: '8',
        KNORIA_ONTOP_HEAP: '640m',
        // The engine's log level: the CLI's `ontop` script hands ONTOP_LOG_LEVEL to the
        // root logger of its log/logback.xml (INFO when unset). At INFO an engine loading
        // a mapping writes each source query, the customer's SQL; warnings and errors only
        // (security review PSM ECS7). The router's own lines (ontop.start, ontop.request,
        // ontop.busy) are its prints, not the engine's log, and stay.
        ONTOP_LOG_LEVEL: 'WARN',
      },
    });
    const ontopSecurityGroup = new SecurityGroup(this, 'Ontop', {
      vpc: props.vpc,
      description: 'Ontop: reachable from graph clients only',
    });
    ontopSecurityGroup.addIngressRule(
      Peer.securityGroupId(props.clientSecurityGroup.securityGroupId),
      Port.tcp(8080),
      'Graph clients',
    );
    new FargateService(this, 'Service', {
      cluster,
      taskDefinition: task,
      desiredCount: 1,
      vpcSubnets: subnets,
      securityGroups: [ontopSecurityGroup],
      assignPublicIp: false,
      cloudMapOptions: { name: 'ontop', cloudMapNamespace: namespace },
      minHealthyPercent: 0,
    });
    // The worker is outside the VPC; this function carries a SPARQL query to Ontop.
    const translatorLogs = new LogGroup(this, 'TranslatorLogs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    this.translator = new PythonFunction(this, 'Translator', {
      repoRoot: props.repoRoot,
      uvPackage: 'knoria-worker',
      handler: 'knoria_worker.ontop_translator.handler',
      logGroup: translatorLogs,
      timeout: Duration.seconds(110),
      vpc: props.vpc,
      vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
      securityGroups: [props.clientSecurityGroup],
      environment: {
        KNORIA_ONTOP_URL: `http://ontop.${props.domain}:8080`,
        KNORIA_ONTOP_PROTOCOL: '1',
      },
    });
  }
}
