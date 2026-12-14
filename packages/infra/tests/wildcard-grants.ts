import type { Template } from 'aws-cdk-lib/assertions';

type Grant = { Effect?: string; Action?: string | string[]; Resource?: unknown };
type IamResource = {
  Type: string;
  Metadata?: {
    cdk_nag?: { rules_to_suppress?: { id: string; reason: string; applies_to?: string[] }[] };
  };
  Properties: {
    PolicyDocument?: { Statement: Grant[] };
    Policies?: { PolicyDocument: { Statement: Grant[] } }[];
  };
};

/** Each action an IAM policy, managed policy or role of `template` allows on Resource "*" that
 * its cdk-nag IAM5 reason (applies to Resource::*) does not name, with an AWS page: as
 * "<logical id> <action>". The reasons are written by constructs/wildcard-reasons.ts. */
export function unexplainedWildcards(template: Template): string[] {
  const missing: string[] = [];
  for (const [at, r] of Object.entries(
    template.toJSON().Resources as Record<string, IamResource>,
  )) {
    const documents =
      r.Type === 'AWS::IAM::Role'
        ? (r.Properties.Policies ?? []).map((p) => p.PolicyDocument)
        : ['AWS::IAM::Policy', 'AWS::IAM::ManagedPolicy'].includes(r.Type)
          ? [r.Properties.PolicyDocument!]
          : [];
    const actions = documents
      .flatMap((d) => d.Statement)
      .filter((s) => s.Effect === 'Allow' && [s.Resource].flat().includes('*'))
      .flatMap((s) => [s.Action ?? []].flat());
    const reason =
      r.Metadata?.cdk_nag?.rules_to_suppress?.find(
        (rule) => rule.id === 'AwsSolutions-IAM5' && rule.applies_to?.includes('Resource::*'),
      )?.reason ?? '';
    const hasAwsDoc = Array.from(reason.matchAll(/ \((\S+)\)(?=; |\.$)/g), (match) =>
      URL.parse(match[1]),
    ).some(
      (url) =>
        url?.protocol === 'https:' && url.host === 'docs.aws.amazon.com' && url.pathname !== '/',
    );
    for (const action of new Set(actions))
      if (!reason.includes(action) || !hasAwsDoc) missing.push(`${at} ${action}`);
  }
  return missing;
}
