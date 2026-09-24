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
  CpuArchitecture,
  FargateService,
  FargateTaskDefinition,
  OperatingSystemFamily,
} from 'aws-cdk-lib/aws-ecs';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import type { IBucket } from 'aws-cdk-lib/aws-s3';
import { PrivateDnsNamespace } from 'aws-cdk-lib/aws-servicediscovery';
import type { Construct } from 'constructs';
import { PythonFunction } from '../constructs/python-function.js';

export interface OntopStackProps extends StackProps {
  repoRoot: string;
  vpc: IVpc;
  clientSecurityGroup: ISecurityGroup;
  table: ITableV2;
  artifacts: IBucket;
  /** The project whose active knowledge Ontop serves. Ontop holds one mapping per process. */
  projectId: string;
}

/**
 * Ontop as a SPARQL-to-SQL translator, beside the main QuerySpec compiler for comparison.
 * It reads the active knowledge version's mapping and never reaches a database: the SQL
 * it writes runs through the same executor as every other answer.
 */
export class OntopStack extends Stack {
  readonly translator: PythonFunction;

  constructor(scope: Construct, id: string, props: OntopStackProps) {
    super(scope, id, props);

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
      name: 'knoria.internal',
      vpc: props.vpc,
    });
    const cluster = new Cluster(this, 'Cluster', { vpc: props.vpc });
    const task = new FargateTaskDefinition(this, 'Task', {
      cpu: 1024,
      memoryLimitMiB: 2048,
      runtimePlatform: {
        cpuArchitecture: CpuArchitecture.ARM64,
        operatingSystemFamily: OperatingSystemFamily.LINUX,
      },
    });
    props.artifacts.grantRead(task.taskRole, 'projects/*/knowledge/*');
    props.table.grantReadData(task.taskRole);
    const logs = new LogGroup(this, 'Logs', {
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    task.addContainer('Ontop', {
      image: ContainerImage.fromAsset(path.join(props.repoRoot, 'packages/ontop'), {
        platform: Platform.LINUX_ARM64,
      }),
      logging: new AwsLogDriver({ logGroup: logs, streamPrefix: 'ontop' }),
      portMappings: [{ containerPort: 8080 }],
      environment: {
        KNORIA_PROJECT_ID: props.projectId,
        KNORIA_TABLE_NAME: props.table.tableName,
        KNORIA_ARTIFACT_BUCKET: props.artifacts.bucketName,
        AWS_DEFAULT_REGION: this.region,
        // Reformulation (SPARQL in, SQL out) is served only in development mode.
        ONTOP_DEV_MODE: 'true',
        JAVA_TOOL_OPTIONS: '-XX:MaxRAMPercentage=75',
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
      uvPackage: 'knoria-api',
      handler: 'knoria_api.workers.ontop_translator.handler',
      logGroup: translatorLogs,
      timeout: Duration.seconds(60),
      vpc: props.vpc,
      vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
      securityGroups: [props.clientSecurityGroup],
      environment: { KNORIA_ONTOP_URL: 'http://ontop.knoria.internal:8080' },
    });
  }
}
