import { Stack, type StackProps } from 'aws-cdk-lib';
import { CfnWebACL } from 'aws-cdk-lib/aws-wafv2';
import type { Construct } from 'constructs';
import { CSP_REPORT_PATH } from '../constructs/web-security.js';
import { explainWildcardGrants } from '../constructs/wildcard-reasons.js';

// Core rule set rules that read a loopback URL as SSRF/RFI, and the labels they set.
const LOOPBACK_CALLBACK_RULES = [
  'EC2MetaDataSSRF_BODY',
  'EC2MetaDataSSRF_QUERYARGUMENTS',
  'GenericRFI_BODY',
  'GenericRFI_QUERYARGUMENTS',
];
const LOOPBACK_CALLBACK_LABELS = [
  'EC2MetaDataSSRF_Body',
  'EC2MetaDataSSRF_QueryArguments',
  'GenericRFI_Body',
  'GenericRFI_QueryArguments',
].map((name) => `awswaf:managed:aws:core-rule-set:${name}`);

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
export interface EdgeStackProps extends StackProps {
  mcpAuthenticationMaintenance?: boolean;
}

export class EdgeStack extends Stack {
  readonly webAclArn: string;

  constructor(scope: Construct, id: string, props: EdgeStackProps) {
    super(scope, id, props);
    explainWildcardGrants(this);

    const visibility = (metricName: string): CfnWebACL.VisibilityConfigProperty => ({
      cloudWatchMetricsEnabled: true,
      metricName,
      // OAuth callbacks and token bodies must not appear in sampled-request storage.
      sampledRequestsEnabled: false,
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
        ...(props.mcpAuthenticationMaintenance
          ? [
              {
                name: 'McpAuthenticationTransition',
                priority: 10,
                action: {
                  block: {
                    customResponse: {
                      responseCode: 503,
                      responseHeaders: [{ name: 'x-knoria-mcp-maintenance', value: '1' }],
                    },
                  },
                },
                statement: {
                  orStatement: {
                    statements: [
                      ['/api/mcp', 'EXACTLY'],
                      ['/.well-known/oauth-protected-resource/api/mcp', 'EXACTLY'],
                      ['/.well-known/oauth-authorization-server', 'EXACTLY'],
                      ['/oauth/mcp/', 'STARTS_WITH'],
                    ].map(([searchString, positionalConstraint]) => ({
                      byteMatchStatement: {
                        fieldToMatch: { uriPath: {} },
                        searchString,
                        positionalConstraint,
                        textTransformations: [{ priority: 0, type: 'NONE' }],
                      },
                    })),
                  },
                },
                visibilityConfig: visibility('McpAuthenticationTransition'),
              },
            ]
          : []),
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
        {
          name: 'McpAuthorizationPerIp',
          priority: 4,
          action: { block: { customResponse: { responseCode: 429 } } },
          statement: {
            rateBasedStatement: {
              limit: 1000,
              evaluationWindowSec: 300,
              aggregateKeyType: 'IP',
              scopeDownStatement: {
                byteMatchStatement: {
                  fieldToMatch: { uriPath: {} },
                  positionalConstraint: 'STARTS_WITH',
                  searchString: '/oauth/mcp/',
                  textTransformations: [{ priority: 0, type: 'NONE' }],
                },
              },
            },
          },
          visibilityConfig: visibility('McpAuthorizationPerIp'),
        },
        // Counted, not blocked: bodies over 8 KB are ordinary here. Only /api/*, /answerer/*
        // and /steward/* take a body (the site takes GET and HEAD), and a CSV source's table
        // specs (up to 20 tables, their columns) or a knowledge change set (up to 100
        // changes) run past 8 KB. Files never pass through: they go to S3 by presigned URL.
        // CSP reports are left out of it: a report names what a page was refused, which may
        // be a URL on an IP address, a path with ../ or markup, what its body rules block.
        // The route keeps its own 8 KB and per-address limits, and the rules above hold.
        managed(3, 'AWSManagedRulesCommonRuleSet', {
          ruleActionOverrides: [
            { name: 'SizeRestrictions_BODY', actionToUse: { count: {} } },
            // Counted here and blocked again below everywhere but the MCP authorization
            // server, whose OAuth parameters carry native apps' loopback callbacks
            // (http://localhost:<port>/..., http://127.0.0.1:<port>/..., RFC 8252).
            ...LOOPBACK_CALLBACK_RULES.map((name) => ({ name, actionToUse: { count: {} } })),
          ],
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
        {
          // The server never requests a redirect URI; it compares them exactly against the
          // registration and allows http only to loopback (oauth_clients.valid_redirect).
          name: 'LoopbackUrlsOutsideMcpAuthorization',
          priority: 5,
          action: { block: {} },
          statement: {
            andStatement: {
              statements: [
                {
                  orStatement: {
                    statements: LOOPBACK_CALLBACK_LABELS.map((key) => ({
                      labelMatchStatement: { scope: 'LABEL', key },
                    })),
                  },
                },
                {
                  notStatement: {
                    statement: {
                      byteMatchStatement: {
                        fieldToMatch: { uriPath: {} },
                        positionalConstraint: 'STARTS_WITH',
                        searchString: '/oauth/mcp/',
                        textTransformations: [{ priority: 0, type: 'NONE' }],
                      },
                    },
                  },
                },
              ],
            },
          },
          visibilityConfig: visibility('LoopbackUrlsOutsideMcpAuthorization'),
        },
      ],
    });
    this.webAclArn = acl.attrArn;
  }
}
