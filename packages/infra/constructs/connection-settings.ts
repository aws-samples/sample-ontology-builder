import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { PolicyStatement, type IRole } from 'aws-cdk-lib/aws-iam';
import { Asset } from 'aws-cdk-lib/aws-s3-assets';
import type { Construct } from 'constructs';

/** The deployment uploads this asset before changing readers; its digest pins the grants.
 * Catalog IAM is still derived from the same input JSON in AppStack. No runtime writer. */
export function connectionSettings(
  scope: Construct,
  repoRoot: string,
  json: string,
  readers: IRole[],
): string {
  if (Buffer.byteLength(json, 'utf8') > 1024 * 1024)
    throw new Error('Current-account grants exceed the 1 MiB configuration limit');
  if (Object.keys(JSON.parse(json) as object).length === 0) return '';
  const digest = createHash('sha256').update(json).digest('hex');
  const directory = path.join(repoRoot, 'docs/local/deploy-assets/connections');
  mkdirSync(directory, { recursive: true });
  const file = path.join(directory, `${digest}.json`);
  writeFileSync(file, json, { mode: 0o600 });
  const asset = new Asset(scope, 'CurrentAccountConnections', { path: file });
  for (const reader of readers)
    reader.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['s3:GetObject'],
        resources: [asset.bucket.arnForObjects(asset.s3ObjectKey)],
      }),
    );
  return `s3://${asset.s3BucketName}/${asset.s3ObjectKey}#${digest}`;
}
