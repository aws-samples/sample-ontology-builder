import { Stack, type StackProps } from 'aws-cdk-lib';
import { CfnWebACL } from 'aws-cdk-lib/aws-wafv2';
import type { Construct } from 'constructs';
import { CSP_REPORT_PATH } from '../constructs/web-security.js';

/**
 * Requests one address may make in five minutes. A screen polls while something runs: a
 * running question every 2 s, each analysing source every 3 s (20 s when idle). A tab with
 * eight sources analysing and a question running makes about 1,100 requests in five
 * minutes; the whole app peaked at 95 (CloudFront, September 2026). This admits a few busy
 * tabs behind one address and stays below the API's own ceiling (50 a second), so one
 * address cannot take all of it.
 */
export const REQUESTS_PER_IP_PER_5_MIN = 3000;

/**
 * The web ACL in front of the app's CloudFront distribution. CloudFront web ACLs live in
 * us-east-1, so this stack does; the app stack reads its ARN across regions.
 */
export class EdgeStack extends Stack {
  readonly webAclArn: string;

  constructor(scope: Construct, id: string, props: StackProps) {
    super(scope, id, props);

    const visibility = (metricName: string): CfnWebACL.VisibilityConfigProperty => ({
      cloudWatchMetricsEnabled: true,
      metricName,
      sampledRequestsEnabled: true,
    });
    const managed = (
      priority: number,
      name: string,
      options: Partial<CfnWebACL.ManagedRuleGroupStatementProperty> = {},
    ): CfnWebACL.RuleProperty => ({
      name,
      priority,
      overrideAction: { none: {} },
      statement: { managedRuleGroupStatement: { vendorName: 'AWS', name, ...options } },
      visibilityConfig: visibility(name),
    });

    const acl = new CfnWebACL(this, 'WebAcl', {
      scope: 'CLOUDFRONT',
      defaultAction: { allow: {} },
      visibilityConfig: visibility('KnoriaWebAcl'),
      rules: [
        managed(0, 'AWSManagedRulesAmazonIpReputationList'),
        {
          name: 'RequestsPerIp',
          priority: 1,
          action: { block: { customResponse: { responseCode: 429 } } },
          statement: {
            rateBasedStatement: {
              limit: REQUESTS_PER_IP_PER_5_MIN,
              evaluationWindowSec: 300,
              aggregateKeyType: 'IP',
            },
          },
          visibilityConfig: visibility('RequestsPerIp'),
        },
        managed(2, 'AWSManagedRulesKnownBadInputsRuleSet'),
        // Counted, not blocked: bodies over 8 KB are ordinary here. Only /api/*, /answerer/*
        // and /steward/* take a body (the site takes GET and HEAD), and a CSV source's table
        // specs (up to 20 tables, their columns) or a knowledge change set (up to 100
        // changes) run past 8 KB. Files never pass through: they go to S3 by presigned URL.
        // CSP reports are left out of it: a report names what a page was refused, which may
        // be a URL on an IP address, a path with ../ or markup, what its body rules block.
        // The route keeps its own 8 KB and per-address limits, and the rules above hold.
        managed(3, 'AWSManagedRulesCommonRuleSet', {
          ruleActionOverrides: [{ name: 'SizeRestrictions_BODY', actionToUse: { count: {} } }],
          scopeDownStatement: {
            notStatement: {
              statement: {
                byteMatchStatement: {
                  fieldToMatch: { uriPath: {} },
                  positionalConstraint: 'EXACTLY',
                  searchString: CSP_REPORT_PATH,
                  textTransformations: [{ priority: 0, type: 'NONE' }],
                },
              },
            },
          },
        }),
      ],
    });
    this.webAclArn = acl.attrArn;
  }
}
