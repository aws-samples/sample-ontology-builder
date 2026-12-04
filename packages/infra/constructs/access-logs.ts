import { Annotations, Duration, RemovalPolicy, type Stack } from 'aws-cdk-lib';
import { Effect, PolicyStatement, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  type CfnBucket,
  type IBucket,
  ObjectOwnership,
} from 'aws-cdk-lib/aws-s3';
import type { Construct } from 'constructs';

/**
 * The access logs' bucket (security review PSM S1): S3 server access logs of Data's buckets
 * and App's site bucket, a prefix each, and CloudFront's standard logs (cloudfront/), kept
 * 90 days. S3-managed keys: S3 server access logging delivers to no SSE-KMS bucket. ACLs
 * stay possible (BucketOwnerPreferred) because CloudFront's standard logging writes with
 * one (awslogsdelivery); S3 server access logs come by the bucket policy, from this
 * account's buckets only. It logs no access of its own: it would log to itself.
 */
export function accessLogsBucket(scope: Stack): Bucket {
  const logs = new Bucket(scope, 'AccessLogs', {
    blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
    encryption: BucketEncryption.S3_MANAGED,
    enforceSSL: true,
    objectOwnership: ObjectOwnership.BUCKET_OWNER_PREFERRED,
    lifecycleRules: [{ expiration: Duration.days(90) }],
    removalPolicy: RemovalPolicy.RETAIN,
  });
  logs.addToResourcePolicy(
    new PolicyStatement({
      effect: Effect.ALLOW,
      principals: [new ServicePrincipal('logging.s3.amazonaws.com')],
      actions: ['s3:PutObject'],
      resources: [logs.arnForObjects('*')],
      conditions: { StringEquals: { 'aws:SourceAccount': scope.account } },
    }),
  );
  (logs.node.defaultChild as CfnBucket).addMetadata('checkov', {
    skip: [
      {
        id: 'CKV_AWS_18',
        comment: 'The access logs bucket itself: logging its access would log to itself',
      },
    ],
  });
  return logs;
}

/**
 * The access logs' bucket as a logging target in `scope`'s stack: a reference, not the
 * bucket, so CDK grants no log delivery of its own (the bucket's LogDeliveryWrite ACL)
 * beside the bucket policy, and says so no more for the buckets of that stack.
 */
export function logTarget(scope: Construct, logs: IBucket): IBucket {
  Annotations.of(scope).acknowledgeWarning(
    '@aws-cdk/aws-s3:accessLogsPolicyNotAdded',
    "AccessLogs' bucket policy grants log delivery from this account's buckets",
  );
  return Bucket.fromBucketAttributes(scope, 'AccessLogsTarget', {
    bucketArn: logs.bucketArn,
    bucketName: logs.bucketName,
  });
}
