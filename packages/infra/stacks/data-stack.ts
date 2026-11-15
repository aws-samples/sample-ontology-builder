import { Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import { AttributeType, Billing, StreamViewType, TableV2 } from 'aws-cdk-lib/aws-dynamodb';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  HttpMethods,
  ObjectOwnership,
} from 'aws-cdk-lib/aws-s3';
import { CfnIndex, CfnVectorBucket } from 'aws-cdk-lib/aws-s3vectors';
import type { Construct } from 'constructs';
import { Key, KeySpec, KeyUsage } from 'aws-cdk-lib/aws-kms';
import { AnyPrincipal, Effect, PolicyStatement, ServicePrincipal } from 'aws-cdk-lib/aws-iam';

/** Stateful resources. Retained on stack deletion so the app stack can be rebuilt freely. */
export interface DataStackProps extends StackProps {
  mcpSigningGenerations?: string[];
  mcpActiveSigningGeneration?: string;
  mcpAuthorizationRoleName?: string;
}

export class DataStack extends Stack {
  readonly table: TableV2;
  readonly mcpAuthorization: TableV2;
  readonly mcpSigningKey: Key;
  readonly mcpSigningKeys: Record<string, Key> = {};
  readonly mcpLoginKey: Key;
  /** Captured catalogs and, later, knowledge snapshots. Objects are never overwritten. */
  readonly artifacts: Bucket;
  /** Uploaded CSV files and the Parquet tables made from them. */
  readonly datalake: Bucket;
  /** Uploaded documents and everything analysis made of them, deleted with them. */
  readonly documents: Bucket;
  /**
   * Warehouses copied once into our account, an import id's prefix each (the worker
   * writes them, reading the customer's with its session): read by the worker and a
   * copy reader only. Encrypted as every bucket here is (S3-managed): a key of our own
   * would have every role that runs an Athena query granted its decrypt.
   */
  readonly copies: Bucket;
  /**
   * The documents' search vectors (application/documents/document_search.py): one index,
   * of Nova embeddings at 1024 dimensions, by cosine distance. Each vector is a chunk of a
   * document's analysis version; its project, document and version are filterable, its
   * place in the source is not (NON_FILTERABLE in application/documents/document_vectors.py).
   * The text stays in the documents bucket. Another model or dimension is another index.
   */
  readonly documentVectors: CfnIndex;

  constructor(scope: Construct, id: string, props?: DataStackProps) {
    super(scope, id, props);
    this.mcpAuthorization = new TableV2(this, 'McpAuthorization', {
      partitionKey: { name: 'PK', type: AttributeType.STRING },
      sortKey: { name: 'SK', type: AttributeType.STRING },
      billing: Billing.onDemand(),
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: true,
      removalPolicy: RemovalPolicy.RETAIN,
      timeToLiveAttribute: 'expires_at',
      dynamoStream: StreamViewType.NEW_IMAGE,
      globalSecondaryIndexes: [
        {
          indexName: 'Owners',
          partitionKey: { name: 'GSI1PK', type: AttributeType.STRING },
          sortKey: { name: 'GSI1SK', type: AttributeType.STRING },
        },
        {
          indexName: 'Usernames',
          partitionKey: { name: 'GSI2PK', type: AttributeType.STRING },
          sortKey: { name: 'GSI2SK', type: AttributeType.STRING },
        },
      ],
    });
    const generations = props?.mcpSigningGenerations ?? ['1'];
    const active = props?.mcpActiveSigningGeneration ?? '1';
    if (
      !generations.includes(active) ||
      generations.some((generation) => !/^[A-Za-z0-9-]{1,24}$/.test(generation))
    )
      throw new Error('MCP signing generations must include the active generation.');
    for (const generation of new Set(generations)) {
      this.mcpSigningKeys[generation] = new Key(
        this,
        generation === '1' ? 'McpSigningKey' : `McpSigningKey${generation}`,
        {
          description: 'Knoria MCP access-token signing; retained during explicit key rotation',
          keySpec: KeySpec.RSA_3072,
          keyUsage: KeyUsage.SIGN_VERIFY,
          enableKeyRotation: false,
          removalPolicy: RemovalPolicy.RETAIN,
        },
      );
    }
    const authorityRole = props?.mcpAuthorizationRoleName ?? `Knoria-App-McpAuth-${this.region}`;
    for (const key of Object.values(this.mcpSigningKeys)) {
      key.addToResourcePolicy(
        new PolicyStatement({
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: ['kms:Sign'],
          resources: ['*'],
          conditions: {
            ArnNotEquals: {
              'aws:PrincipalArn': `arn:${this.partition}:iam::${this.account}:role/${authorityRole}`,
            },
          },
        }),
      );
    }
    this.mcpSigningKey = this.mcpSigningKeys[active];
    this.mcpLoginKey = new Key(this, 'McpLoginKey', {
      description: 'Knoria MCP transient login state, upstream secret and audit encryption',
      enableKeyRotation: true,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    this.mcpLoginKey.addToResourcePolicy(
      new PolicyStatement({
        principals: [new ServicePrincipal(`logs.${this.region}.amazonaws.com`)],
        actions: [
          'kms:Encrypt',
          'kms:Decrypt',
          'kms:ReEncrypt*',
          'kms:GenerateDataKey*',
          'kms:DescribeKey',
        ],
        resources: ['*'],
        conditions: {
          ArnLike: {
            'kms:EncryptionContext:aws:logs:arn': `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/knoria/*/mcp-audit`,
          },
        },
      }),
    );
    this.table = new TableV2(this, 'Table', {
      partitionKey: { name: 'PK', type: AttributeType.STRING },
      sortKey: { name: 'SK', type: AttributeType.STRING },
      billing: Billing.onDemand(),
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: true,
      removalPolicy: RemovalPolicy.RETAIN,
      // Change notifications are a projection; existing records and readers stay intact.
      // The new image alone: what the fanout routes by (a run's source, a question's
      // asker) is in it, and no record's earlier body is kept a day beside it. Keys only
      // would have it read those bodies back with a wider grant.
      dynamoStream: StreamViewType.NEW_IMAGE,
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
      // beside it). JSON prepared from an upload is staging as well: an import reads it
      // within 6 days of its preparation, never after (csv_import.PREPARED_USABLE), and
      // its old versions are nothing to have back. Only these two prefixes: nothing else
      // in the bucket loses old versions.
      lifecycleRules: [
        {
          prefix: 'uploads/',
          expiration: Duration.days(7),
          noncurrentVersionExpiration: Duration.days(30),
        },
        {
          prefix: 'json-prepared/',
          expiration: Duration.days(7),
          noncurrentVersionExpiration: Duration.days(1),
        },
      ],
    });
    this.copies = new Bucket(this, 'Copies', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      // A one-time copy with a delete path (knoria_ops): no versions to keep or erase.
      versioned: false,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    // Encrypted as every bucket here is (S3-managed), retained as they are. Its vectors are
    // deleted with their document (the API) and project (the worker's eraser).
    const vectors = new CfnVectorBucket(this, 'DocumentVectorBucket', {
      encryptionConfiguration: { sseType: 'AES256' },
    });
    vectors.applyRemovalPolicy(RemovalPolicy.RETAIN);
    this.documentVectors = new CfnIndex(this, 'DocumentVectorIndex', {
      vectorBucketArn: vectors.attrVectorBucketArn,
      // Named, so a change that replaces it fails rather than drop the vectors it holds.
      indexName: 'documents-nova2-1024',
      dataType: 'float32',
      dimension: 1024,
      distanceMetric: 'cosine',
      metadataConfiguration: {
        nonFilterableMetadataKeys: ['segment', 'start', 'end', 'source_sha256'],
      },
    });
    this.documentVectors.applyRemovalPolicy(RemovalPolicy.RETAIN);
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
