import { Duration } from 'aws-cdk-lib';
import {
  HeadersFrameOption,
  HeadersReferrerPolicy,
  ResponseHeadersPolicy,
} from 'aws-cdk-lib/aws-cloudfront';
import type { Construct } from 'constructs';

/** Where browsers post violations (csp_reports.py in the API), reached through /api/*. */
export const CSP_REPORT_PATH = '/api/csp-report';

/**
 * Everything the web app reaches outside its own origin (/, /api/*, /steward/*, /answerer/*,
 * /config.json).
 */
export interface WebOrigins {
  region: string;
  /** The Cognito login domain (https://...): the token exchange, and silent renewal's frame. */
  cognitoDomain: string;
  /** The bucket CSV files are PUT to by presigned URL, signed for the global S3 host. */
  csvUploadBucket: string;
  /** The bucket documents are PUT to and page images are shown from, signed for the regional host. */
  documentBucket: string;
  /** The exact authenticated WebSocket endpoint; never all wss origins. */
  realtimeUrl?: string;
}

/**
 * What the built app may load, and nothing more: its scripts, styles and images come from
 * its own origin; it calls its own API and steward, Cognito's OIDC discovery and keys, the
 * Cognito login domain, and the two buckets it uploads to or shows pages from.
 * Silent renewal falls back to a hidden frame of the login domain when a user has no
 * refresh token. The app may be framed by nothing. A violation is reported to the API by
 * report-uri alone: Chrome ignores report-uri once a report-to group is named, and
 * report-to delivery could not be confirmed.
 */
export function contentSecurityPolicy(origins: WebOrigins): string {
  const regionalS3 = (bucket: string) => `https://${bucket}.s3.${origins.region}.amazonaws.com`;
  const directives: Record<string, string[]> = {
    'default-src': ["'self'"],
    'script-src': ["'self'"],
    'style-src': ["'self'"],
    'img-src': ["'self'", regionalS3(origins.documentBucket)],
    // A recording's original, played beside its transcript (the document viewer).
    'media-src': ["'self'", regionalS3(origins.documentBucket)],
    'font-src': ["'self'"],
    'connect-src': [
      "'self'",
      `https://cognito-idp.${origins.region}.amazonaws.com`,
      origins.cognitoDomain,
      `https://${origins.csvUploadBucket}.s3.amazonaws.com`,
      // A bucket answers the global host with a redirect to its region while it is new.
      regionalS3(origins.csvUploadBucket),
      regionalS3(origins.documentBucket),
      ...(origins.realtimeUrl ? [origins.realtimeUrl] : []),
    ],
    'frame-src': [origins.cognitoDomain],
    'frame-ancestors': ["'none'"],
    'object-src': ["'none'"],
    'base-uri': ["'self'"],
    'form-action': ["'self'"],
    'report-uri': [CSP_REPORT_PATH],
  };
  return Object.entries(directives)
    .map(([name, sources]) => `${name} ${sources.join(' ')}`)
    .join('; ');
}

/** The headers every response of the web distribution carries: the app, the API and the steward. */
export function webSecurityHeaders(
  scope: Construct,
  id: string,
  origins: WebOrigins,
): ResponseHeadersPolicy {
  return new ResponseHeadersPolicy(scope, id, {
    comment: 'Knoria: HSTS, no sniffing, no framing, strict referrer, content security policy',
    securityHeadersBehavior: {
      strictTransportSecurity: {
        accessControlMaxAge: Duration.days(365),
        includeSubdomains: true,
        override: true,
      },
      contentTypeOptions: { override: true },
      frameOptions: { frameOption: HeadersFrameOption.DENY, override: true },
      referrerPolicy: {
        referrerPolicy: HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
        override: true,
      },
      contentSecurityPolicy: {
        contentSecurityPolicy: contentSecurityPolicy(origins),
        override: true,
      },
    },
  });
}
