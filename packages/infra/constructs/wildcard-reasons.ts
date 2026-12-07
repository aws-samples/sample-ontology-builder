import { Aspects, Lazy, Stack, type IAspect } from 'aws-cdk-lib';
import { CfnManagedPolicy, CfnPolicy, CfnRole } from 'aws-cdk-lib/aws-iam';
import type { IConstruct } from 'constructs';

/** Why some actions are granted on Resource "*", and the AWS page that says so. `condition`:
 * the reason holds only for a statement limited by that condition key. */
export type WildcardReason = {
  actions: string[];
  why: string;
  doc: string;
  condition?: string;
};

const AUTHORIZATION = 'https://docs.aws.amazon.com/service-authorization/latest/reference';

/** Grants CDK writes on "*" wherever it makes them, and actions AWS defines no resource type
 * for (the Service Authorization Reference's actions table lists none). A grant on "*" made for
 * one purpose says so where it is made (explainWildcard), beside its statement. */
const REASONS: WildcardReason[] = [
  {
    actions: [
      'xray:PutTraceSegments',
      'xray:PutTelemetryRecords',
      'xray:GetSamplingRules',
      'xray:GetSamplingTargets',
    ],
    why: 'X-Ray tracing, written by CDK for traced Lambda functions, state machines and AgentCore runtimes; X-Ray defines no resource type for these actions',
    doc: `${AUTHORIZATION}/list_awsx-ray.html`,
  },
  {
    actions: [
      'logs:CreateLogDelivery',
      'logs:GetLogDelivery',
      'logs:UpdateLogDelivery',
      'logs:DeleteLogDelivery',
      'logs:ListLogDeliveries',
      'logs:PutResourcePolicy',
      'logs:DescribeResourcePolicies',
      'logs:DescribeLogGroups',
    ],
    why: "Step Functions execution logging, written by CDK's StateMachine; these log-delivery actions support no resource type, and Step Functions documents them on *",
    doc: 'https://docs.aws.amazon.com/step-functions/latest/dg/cw-logs.html#cloudwatch-iam-policy',
  },
  {
    actions: ['ecr:GetAuthorizationToken'],
    why: 'the registry sign-in before an image pull (AgentCore runtimes, the Ontop ECS task), written by CDK; ECR defines no resource type for it',
    doc: `${AUTHORIZATION}/list_amazonelasticcontainerregistry.html`,
  },
  {
    actions: ['cloudwatch:PutMetricData'],
    why: 'AgentCore runtime metrics, written by CDK and held to its namespace by the cloudwatch:namespace condition, as CloudWatch limits metric writes',
    doc: 'https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/iam-cw-condition-keys-namespace.html',
    condition: 'cloudwatch:namespace',
  },
  {
    actions: ['cloudfront:CreateInvalidation', 'cloudfront:GetInvalidation'],
    why: "the web build's cache invalidation, written by CDK's BucketDeployment, which grants it on * with no option to name the distribution",
    doc: 'https://docs.aws.amazon.com/cdk/api/v2/docs/aws-cdk-lib.aws_s3_deployment.BucketDeployment.html',
  },
  {
    actions: [
      'ec2:DescribeVpcs',
      'ec2:DescribeSubnets',
      'ec2:DescribeRouteTables',
      'ec2:DescribeVpcEndpoints',
      'ec2:DescribeSecurityGroups',
      'ec2:DescribeSecurityGroupRules',
      'ec2:DescribeNetworkInterfaces',
    ],
    why: 'EC2 Describe actions support no resource type',
    doc: `${AUTHORIZATION}/list_amazonec2.html`,
  },
  {
    actions: ['secretsmanager:ListSecrets'],
    why: "secrets' names and descriptions, no value; Secrets Manager defines no resource type for ListSecrets",
    doc: `${AUTHORIZATION}/list_awssecretsmanager.html`,
  },
  {
    actions: ['redshift:DescribeClusterSubnetGroups'],
    why: 'Redshift defines no resource type for DescribeClusterSubnetGroups',
    doc: `${AUTHORIZATION}/list_amazonredshift.html`,
  },
  {
    actions: ['redshift-serverless:ListWorkgroups'],
    why: 'Redshift Serverless defines no resource type for ListWorkgroups',
    doc: `${AUTHORIZATION}/list_amazonredshiftserverless.html`,
  },
];

const sites = new WeakMap<IConstruct, WildcardReason[]>();

/** Says why `scope`'s policies grant `reason.actions` on "*": read for every policy under it. */
export function explainWildcard(scope: IConstruct, reason: WildcardReason): void {
  sites.set(scope, [...(sites.get(scope) ?? []), reason]);
}

type Statement = {
  Effect?: string;
  Action?: string | string[];
  NotAction?: unknown;
  Resource?: unknown;
  Condition?: Record<string, Record<string, unknown>>;
};

function documents(node: CfnPolicy | CfnManagedPolicy | CfnRole): { Statement?: Statement[] }[] {
  const stack = Stack.of(node);
  if (node instanceof CfnRole) {
    const policies = (stack.resolve(node.policies) ?? []) as { PolicyDocument?: object }[];
    return policies.map((p) => p.PolicyDocument ?? {});
  }
  return [stack.resolve(node.policyDocument) ?? {}];
}

function onEverything(statement: Statement): boolean {
  return statement.Effect === 'Allow' && [statement.Resource].flat().includes('*');
}

function holds(reason: WildcardReason, statement: Statement): boolean {
  return (
    !reason.condition ||
    Object.values(statement.Condition ?? {}).some((keys) => reason.condition! in keys)
  );
}

type Nag = { rules_to_suppress?: object[] };

/** `before` with the IAM5 reason of `node`'s grants on "*", each action named with why and
 * AWS's page; `before` alone when it has none, or when one of them has no reason (cdk-nag
 * then reports it, and tests/wildcard-grants.ts names it). */
function explained(
  node: CfnPolicy | CfnManagedPolicy | CfnRole,
  known: WildcardReason[],
  before: Nag | undefined,
): Nag | undefined {
  const statements = documents(node)
    .flatMap((d) => d.Statement ?? [])
    .filter(onEverything);
  const said = new Map<WildcardReason, string[]>();
  for (const statement of statements) {
    if (statement.NotAction !== undefined) return before;
    for (const action of [statement.Action ?? []].flat()) {
      const reason = known.find((r) => r.actions.includes(action) && holds(r, statement));
      if (!reason) return before;
      if (!said.get(reason)?.includes(action))
        said.set(reason, [...(said.get(reason) ?? []), action]);
    }
  }
  if (said.size === 0) return before;
  const reasons = [...said]
    .map(([r, actions]) => `${actions.join(', ')}: ${r.why} (${r.doc})`)
    .join('; ');
  return {
    ...before,
    rules_to_suppress: [
      ...(before?.rules_to_suppress ?? []),
      {
        id: 'AwsSolutions-IAM5',
        reason: `Resource * where AWS names no narrower resource, or the one it would is not known before the call. ${reasons}.`,
        applies_to: ['Resource::*'],
      },
    ],
  };
}

/** Writes, on each IAM policy, managed policy and role that grants an action on Resource "*",
 * why each such action is (the cdk-nag AwsSolutions-IAM5 reason, applies to Resource::*): from
 * the reasons registered under it and REASONS. Read when the template is written, not when
 * the aspect runs: a grant can come after it (CDK grants an AgentCore runtime its image pull
 * when the runtime's artifact is first resolved, in synthesis). */
export class WildcardReasons implements IAspect {
  visit(node: IConstruct): void {
    if (!(node instanceof CfnPolicy || node instanceof CfnManagedPolicy || node instanceof CfnRole))
      return;
    const known = [...node.node.scopes.flatMap((scope) => sites.get(scope) ?? []), ...REASONS];
    const before = node.getMetadata('cdk_nag') as Nag | undefined;
    node.addMetadata(
      'cdk_nag',
      Lazy.uncachedAny({ produce: () => explained(node, known, before) }),
    );
  }
}

/** Each stack writes the reasons of its own grants on "*" (WildcardReasons). */
export function explainWildcardGrants(stack: Stack): void {
  Aspects.of(stack).add(new WildcardReasons());
}
