import { Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import { AttributeType, Billing, StreamViewType, TableV2 } from 'aws-cdk-lib/aws-dynamodb';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  HttpMethods,
  ObjectOwnership,
} from 'aws-cdk-lib/aws-s3';
import { CfnDirectoryBucket } from 'aws-cdk-lib/aws-s3express';
import { CfnVectorBucket } from 'aws-cdk-lib/aws-s3vectors';
import {
  CfnCollection,
  CfnCollectionGroup,
  CfnSecurityPolicy,
} from 'aws-cdk-lib/aws-opensearchserverless';
import type { Construct } from 'constructs';
import { accessLogsBucket, logTarget } from '../constructs/access-logs.js';
import { Key, KeySpec, KeyUsage } from 'aws-cdk-lib/aws-kms';
import { AnyPrincipal, Effect, PolicyStatement, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import { explainWildcardGrants } from '../constructs/wildcard-reasons.js';

/** Stateful resources. Retained on stack deletion so the app stack can be rebuilt freely. */
export interface DataStackProps extends StackProps {
  mcpSigningGenerations?: string[];
  mcpActiveSigningGeneration?: string;
  mcpAuthorizationRoleName?: string;
  /** The search collection's name (install-names.ts searchCollection). */
  searchCollectionName?: string;
  /**
   * The install's search index: an S3 vector bucket (the default), LanceDB on an S3
   * Express One Zone directory bucket, or an OpenSearch Serverless collection.
   * `keepOpenSearch`: the collection is kept beside LanceDB while App moves off it (one
   * release), then dropped.
   */
  searchBackend?: 's3vectors' | 'lancedb' | 'opensearch';
  keepOpenSearch?: boolean;
  /** The directory bucket's name: `<base>--<az id>--x-s3` (install-names.ts). */
  searchBucketName?: string;
  /** The Availability Zone ID the directory bucket is in (one where S3 Express is). */
  searchAzId?: string;
  /** The S3 vector bucket's name (install-names.ts searchCollection). */
  searchVectorBucketName?: string;
}

export class DataStack extends Stack {
  readonly table: TableV2;
  readonly mcpAuthorization: TableV2;
  readonly mcpSigningKey: Key;
  readonly mcpSigningKeys: Record<string, Key> = {};
  readonly mcpLoginKey: Key;
  /**
   * S3 server access logs of every bucket here and App's site bucket, a prefix each, and
   * CloudFront's standard logs (cloudfront/), kept 90 days (security review PSM S1).
   */
  readonly accessLogs: Bucket;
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
  readonly searchCollection?: CfnCollection;
  /**
   * LanceDB's: the directory bucket its tables are in (one per index and project) and the
   * commit lock its writers take (DynamoDB: base_uri, version), used by the search service
   * (packages/search_service). As the collection, a copy rebuilt from the sources.
   */
  readonly searchBucket?: CfnDirectoryBucket;
  readonly searchLock?: TableV2;
  /**
   * S3 Vectors': the vector bucket its indexes are in (one per kind and project). As the
   * others, a copy rebuilt from the documents bucket and the knowledge versions.
   */
  readonly searchVectors?: CfnVectorBucket;

  constructor(scope: Construct, id: string, props?: DataStackProps) {
    super(scope, id, props);
    explainWildcardGrants(this);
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
    this.accessLogs = accessLogsBucket(this);
    const logsTo = logTarget(this, this.accessLogs);
    this.artifacts = new Bucket(this, 'Artifacts', {
      serverAccessLogsBucket: logsTo,
      serverAccessLogsPrefix: 'artifacts/',
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    this.datalake = new Bucket(this, 'Datalake', {
      serverAccessLogsBucket: logsTo,
      serverAccessLogsPrefix: 'datalake/',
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
      serverAccessLogsBucket: logsTo,
      serverAccessLogsPrefix: 'copies/',
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      // A one-time copy with a delete path (knoria_ops): no versions to keep or erase.
      versioned: false,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    // The search index, of the backend the install chose (main.ts KNORIA_SEARCH_BACKEND):
    // LanceDB's directory bucket and commit lock, or the OpenSearch collection (both for
    // the one release App moves from the collection to LanceDB).
    const backend = props?.searchBackend ?? 'opensearch';
    if (backend === 's3vectors') {
      // One index of each kind per project, made by the worker on its first write
      // (s3vectors_search.py). Encrypted with S3-managed keys (the service's default).
      // A vector bucket is deleted only without indexes: kept with the stack's deletion,
      // and the destroy script deletes its indexes and it (scripts/cloudshell/build-destroy.sh).
      this.searchVectors = new CfnVectorBucket(this, 'SearchVectors', {
        vectorBucketName:
          props?.searchVectorBucketName ?? props?.searchCollectionName ?? 'knoria-search',
      });
      this.searchVectors.applyRemovalPolicy(RemovalPolicy.RETAIN);
    }
    if (backend === 'lancedb') {
      const bucketName = props?.searchBucketName;
      const azId = props?.searchAzId;
      if (!bucketName || !azId)
        throw new Error('LanceDB search names its directory bucket and Availability Zone ID');
      this.searchBucket = new CfnDirectoryBucket(this, 'SearchBucket', {
        bucketName,
        dataRedundancy: 'SingleAvailabilityZone',
        locationName: azId,
      });
      // A directory bucket is deleted only empty: kept with the stack's deletion, and the
      // destroy script empties and deletes it (scripts/cloudshell/build-destroy.sh).
      this.searchBucket.applyRemovalPolicy(RemovalPolicy.RETAIN);
      this.searchLock = new TableV2(this, 'SearchLock', {
        partitionKey: { name: 'base_uri', type: AttributeType.STRING },
        sortKey: { name: 'version', type: AttributeType.NUMBER },
        billing: Billing.onDemand(),
        removalPolicy: RemovalPolicy.DESTROY,
      });
    }
    if (backend === 'opensearch' || props?.keepOpenSearch) {
      this.searchCollection = this.openSearch(props?.searchCollectionName ?? 'knoria-search');
      if (backend === 'lancedb') {
        // Moving off it: the running App still imports the collection's ARN and endpoint
        // until it is deployed on LanceDB, so the exports stay this one release.
        this.exportValue(this.searchCollection.attrArn);
        this.exportValue(this.searchCollection.attrCollectionEndpoint);
      }
    }
    this.documents = new Bucket(this, 'Documents', {
      serverAccessLogsBucket: logsTo,
      serverAccessLogsPrefix: 'documents/',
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

  /**
   * The OpenSearch Serverless collection: encrypted with an AWS-owned key, its data API
   * reachable over HTTPS with SigV4 only (no dashboards); who may do what is App's data
   * access policy. NextGen: it scales to zero when idle, at most 4 OCU each way.
   */
  private openSearch(collectionName: string): CfnCollection {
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
      // NextGen refuses DISABLED (CreateCollectionGroup in ap-northeast-2).
      standbyReplicas: 'ENABLED',
      capacityLimits: {
        minIndexingCapacityInOcu: 0,
        minSearchCapacityInOcu: 0,
        maxIndexingCapacityInOcu: 4,
        maxSearchCapacityInOcu: 4,
      },
    });
    const collection = new CfnCollection(this, 'SearchCollection', {
      name: collectionName,
      type: 'VECTORSEARCH',
      // Its group's standby replicas and capacity.
      collectionGroupName: group.name,
      description: 'Knoria document and knowledge search (a copy, rebuilt from sources)',
    });
    collection.node.addDependency(encryption, network, group);
    // A copy rebuilt from the sources: deleting the stack drops it, as nothing is lost.
    collection.applyRemovalPolicy(RemovalPolicy.DESTROY);
    return collection;
  }
}
