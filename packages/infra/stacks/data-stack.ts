import { Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import { AttributeType, Billing, StreamViewType, TableV2 } from 'aws-cdk-lib/aws-dynamodb';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  HttpMethods,
  ObjectOwnership,
} from 'aws-cdk-lib/aws-s3';
import {
  CfnCollection,
  CfnCollectionGroup,
  CfnSecurityPolicy,
} from 'aws-cdk-lib/aws-opensearchserverless';
import { CfnIndex, CfnVectorBucket } from 'aws-cdk-lib/aws-s3vectors';
import type { Construct } from 'constructs';
import { Key, KeySpec, KeyUsage } from 'aws-cdk-lib/aws-kms';
import { AnyPrincipal, Effect, PolicyStatement, ServicePrincipal } from 'aws-cdk-lib/aws-iam';

/** Stateful resources. Retained on stack deletion so the app stack can be rebuilt freely. */
export interface DataStackProps extends StackProps {
  mcpSigningGenerations?: string[];
  mcpActiveSigningGeneration?: string;
  mcpAuthorizationRoleName?: string;
  /** The search collection's name (install-names.ts searchCollection). */
  searchCollectionName?: string;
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
   * The search collection (OpenSearch Serverless, NextGen, vector search): the documents'
   * chunks and the knowledge's items, each with its words (BM25) and its Nova embedding
   * (1024 dimensions, cosine) under server-written filter fields
   * (adapters/persistence/search_index.py makes its indexes with their mappings). A copy
   * for searching, rebuilt from what the documents bucket and the knowledge versions hold;
   * the source of no definition.
   */
  readonly searchCollection: CfnCollection;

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
    // The search collection: encrypted with an AWS-owned key (as the buckets are with S3's),
    // its data API reachable over HTTPS with SigV4 only (no dashboards); who may read or
    // write which index is Knoria-App's data access policy (SearchAccess). NextGen: no
    // minimum OCU, it scales to zero when idle; at most 4 OCU each for indexing and search.
    const collectionName = props?.searchCollectionName ?? 'knoria-search';
    const encryption = new CfnSecurityPolicy(this, 'SearchEncryption', {
      name: `${collectionName}-enc`,
      type: 'encryption',
      policy: JSON.stringify({
        Rules: [{ ResourceType: 'collection', Resource: [`collection/${collectionName}`] }],
        AWSOwnedKey: true,
      }),
    });
    const network = new CfnSecurityPolicy(this, 'SearchNetwork', {
      name: `${collectionName}-net`,
      type: 'network',
      policy: JSON.stringify([
        {
          Rules: [{ ResourceType: 'collection', Resource: [`collection/${collectionName}`] }],
          AllowFromPublic: true,
        },
      ]),
    });
    const group = new CfnCollectionGroup(this, 'SearchGroup', {
      name: `${collectionName}-group`,
      generation: 'NEXTGEN',
      // NextGen refuses DISABLED (CreateCollectionGroup, 2026-11-17 in ap-northeast-2).
      standbyReplicas: 'ENABLED',
      capacityLimits: {
        minIndexingCapacityInOcu: 0,
        minSearchCapacityInOcu: 0,
        maxIndexingCapacityInOcu: 4,
        maxSearchCapacityInOcu: 4,
      },
    });
    this.searchCollection = new CfnCollection(this, 'SearchCollection', {
      name: collectionName,
      type: 'VECTORSEARCH',
      // Its group's standby replicas and capacity.
      collectionGroupName: group.name,
      description: 'Knoria document and knowledge search (a copy, rebuilt from sources)',
    });
    this.searchCollection.node.addDependency(encryption, network, group);
    // A copy rebuilt from the sources: deleting the stack drops it, as nothing is lost.
    this.searchCollection.applyRemovalPolicy(RemovalPolicy.DESTROY);
    // TRANSITION (2026-11-17, removed in the next Data deploy): the S3 Vectors index the
    // running App still imports. Kept, with its export, until App no longer reads it; then
    // dropped from the template (retained) and deleted by the operator (user-approved).
    const vectors = new CfnVectorBucket(this, 'DocumentVectorBucket', {
      encryptionConfiguration: { sseType: 'AES256' },
    });
    vectors.applyRemovalPolicy(RemovalPolicy.RETAIN);
    const vectorIndex = new CfnIndex(this, 'DocumentVectorIndex', {
      vectorBucketArn: vectors.attrVectorBucketArn,
      indexName: 'documents-nova2-1024',
      dataType: 'float32',
      dimension: 1024,
      distanceMetric: 'cosine',
      metadataConfiguration: {
        nonFilterableMetadataKeys: ['segment', 'start', 'end', 'source_sha256'],
      },
    });
    vectorIndex.applyRemovalPolicy(RemovalPolicy.RETAIN);
    this.exportValue(vectorIndex.attrIndexArn);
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
