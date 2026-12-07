import { CfnOutput, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import {
  GatewayVpcEndpointAwsService,
  Peer,
  Port,
  SecurityGroup,
  SubnetType,
  Vpc,
} from 'aws-cdk-lib/aws-ec2';
import { CfnDBCluster, CfnDBInstance, CfnDBSubnetGroup } from 'aws-cdk-lib/aws-neptune';
import type { Construct } from 'constructs';
import { explainWildcardGrants } from '../constructs/wildcard-reasons.js';

/**
 * The knowledge graph: Neptune Serverless in a private VPC with no internet path.
 * Clients reach it from inside the VPC and read their inputs from S3 or DynamoDB
 * through gateway endpoints, which cost nothing.
 */
export class GraphStack extends Stack {
  readonly vpc: Vpc;
  /** Attach to a Lambda that talks to Neptune. */
  readonly clientSecurityGroup: SecurityGroup;
  readonly cluster: CfnDBCluster;

  constructor(scope: Construct, id: string, props?: StackProps) {
    super(scope, id, props);
    explainWildcardGrants(this);

    this.vpc = new Vpc(this, 'Vpc', {
      maxAzs: 2,
      natGateways: 0,
      subnetConfiguration: [{ name: 'isolated', subnetType: SubnetType.PRIVATE_ISOLATED }],
      gatewayEndpoints: {
        S3: { service: GatewayVpcEndpointAwsService.S3 },
        DynamoDB: { service: GatewayVpcEndpointAwsService.DYNAMODB },
      },
    });

    this.clientSecurityGroup = new SecurityGroup(this, 'GraphClients', {
      vpc: this.vpc,
      description: 'Lambdas that query the knowledge graph',
    });
    const graphSecurityGroup = new SecurityGroup(this, 'Graph', {
      vpc: this.vpc,
      description: 'Neptune: reachable from graph clients only',
      allowAllOutbound: false,
    });
    graphSecurityGroup.addIngressRule(
      Peer.securityGroupId(this.clientSecurityGroup.securityGroupId),
      Port.tcp(8182),
      'Graph clients',
    );

    const subnets = new CfnDBSubnetGroup(this, 'Subnets', {
      dbSubnetGroupDescription: 'Knoria graph',
      subnetIds: this.vpc.isolatedSubnets.map((s) => s.subnetId),
    });

    this.cluster = new CfnDBCluster(this, 'Cluster', {
      engineVersion: '1.4.8.0',
      dbSubnetGroupName: subnets.ref,
      vpcSecurityGroupIds: [graphSecurityGroup.securityGroupId],
      iamAuthEnabled: true,
      storageEncrypted: true,
      deletionProtection: true,
      // A week of daily backups: the graph can be rebuilt from the published Turtle, but
      // a week back is a restore, not a republish of every project.
      backupRetentionPeriod: 7,
      // 1 NCU is the floor: Neptune Serverless does not scale to zero.
      serverlessScalingConfiguration: { minCapacity: 1, maxCapacity: 2.5 },
    });
    this.cluster.applyRemovalPolicy(RemovalPolicy.RETAIN);

    const instance = new CfnDBInstance(this, 'Instance', {
      dbClusterIdentifier: this.cluster.ref,
      dbInstanceClass: 'db.serverless',
    });
    instance.applyRemovalPolicy(RemovalPolicy.RETAIN);

    new CfnOutput(this, 'GraphEndpoint', { value: this.cluster.attrEndpoint });
  }
}
