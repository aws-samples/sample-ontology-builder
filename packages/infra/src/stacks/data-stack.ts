import { Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import { AttributeType, Billing, TableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { BlockPublicAccess, Bucket, BucketEncryption, HttpMethods } from 'aws-cdk-lib/aws-s3';
import type { Construct } from 'constructs';

/** Stateful resources. Retained on stack deletion so the app stack can be rebuilt freely. */
export class DataStack extends Stack {
  readonly table: TableV2;
  /** Captured catalogs and, later, knowledge snapshots. Objects are never overwritten. */
  readonly artifacts: Bucket;
  /** Uploaded CSV files and the Parquet tables made from them. */
  readonly datalake: Bucket;
  /** Uploaded documents and everything analysis made of them, deleted with them. */
  readonly documents: Bucket;

  constructor(scope: Construct, id: string, props?: StackProps) {
    super(scope, id, props);
    this.table = new TableV2(this, 'Table', {
      partitionKey: { name: 'PK', type: AttributeType.STRING },
      sortKey: { name: 'SK', type: AttributeType.STRING },
      billing: Billing.onDemand(),
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: true,
      removalPolicy: RemovalPolicy.RETAIN,
      globalSecondaryIndexes: [
        {
          indexName: 'GSI1',
          partitionKey: { name: 'GSI1PK', type: AttributeType.STRING },
          sortKey: { name: 'GSI1SK', type: AttributeType.STRING },
        },
      ],
    });
    this.artifacts = new Bucket(this, 'Artifacts', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    this.datalake = new Bucket(this, 'Datalake', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: RemovalPolicy.RETAIN,
      cors: [
        {
          // Browsers PUT uploads directly with presigned URLs. The signature is the
          // authorization; CORS only lets the page read the response.
          allowedMethods: [HttpMethods.PUT],
          allowedOrigins: ['*'],
          allowedHeaders: ['*'],
          maxAge: 3600,
        },
      ],
      // Uploads are staging: once imported, the Parquet table is what remains. The bucket
      // is versioned, so an expired upload only moves behind a delete marker; its old
      // version goes 30 days later. The expiration in days also removes the delete
      // markers left with nothing behind them (S3 refuses ExpiredObjectDeleteMarker
      // beside it). Only uploads/: nothing else in the bucket loses old versions.
      lifecycleRules: [
        {
          prefix: 'uploads/',
          expiration: Duration.days(7),
          noncurrentVersionExpiration: Duration.days(30),
        },
      ],
    });
    this.documents = new Bucket(this, 'Documents', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      // Versioned: a document overwritten or deleted by mistake can be had back for 30
      // days. One a person deletes loses every version at once (the API deletes its
      // versions and delete markers, as the project eraser does): a deleted document is
      // gone, not kept as an old version.
      versioned: true,
      lifecycleRules: [
        { noncurrentVersionExpiration: Duration.days(30), expiredObjectDeleteMarker: true },
      ],
      removalPolicy: RemovalPolicy.RETAIN,
      cors: [
        {
          // Browsers PUT uploads and GET originals and page images with presigned URLs.
          allowedMethods: [HttpMethods.PUT, HttpMethods.GET],
          allowedOrigins: ['*'],
          allowedHeaders: ['*'],
          maxAge: 3600,
        },
      ],
    });
  }
}
