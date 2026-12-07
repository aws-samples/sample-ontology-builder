import { Duration, RemovalPolicy } from 'aws-cdk-lib';
import { CfnStage, WebSocketApi, WebSocketStage } from 'aws-cdk-lib/aws-apigatewayv2';
import { WebSocketLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import { AttributeType, Billing, TableV2, type ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { PolicyStatement, Role, ServicePrincipal, type IGrantable } from 'aws-cdk-lib/aws-iam';
import { EventSourceMapping, StartingPosition } from 'aws-cdk-lib/aws-lambda';
import { LogGroup, RetentionDays } from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';
import { PythonFunction } from './python-function.js';

export class Realtime extends Construct {
  readonly table: TableV2;
  readonly router: PythonFunction;
  readonly fanout: PythonFunction;
  readonly url: string;

  constructor(
    scope: Construct,
    id: string,
    props: { repoRoot: string; table: ITableV2; enabled: boolean },
  ) {
    super(scope, id);
    if (!props.table.tableStreamArn) throw new Error('Realtime requires the data table stream');
    // Only ephemeral credentials/subscriptions. A rollback can discard this table;
    // jobs and all their results remain in the retained data table.
    this.table = new TableV2(this, 'Connections', {
      partitionKey: { name: 'PK', type: AttributeType.STRING },
      sortKey: { name: 'SK', type: AttributeType.STRING },
      billing: Billing.onDemand(),
      timeToLiveAttribute: 'expires_at',
      removalPolicy: RemovalPolicy.DESTROY,
    });
    // One role per function, each granted the actions its own path makes. Both read a
    // project's existence and a member's access (DynamoAuthority) under PROJECT#, only the
    // attributes those reads project: a projection this list lacks is refused at GetItem.
    const worker = (name: string, handler: string, connections: string[]) => {
      const role = new Role(this, `${name}Role`, {
        assumedBy: new ServicePrincipal('lambda.amazonaws.com'),
      });
      role.addToPrincipalPolicy(
        new PolicyStatement({
          actions: ['dynamodb:GetItem'],
          resources: [props.table.tableArn],
          conditions: {
            'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['PROJECT#*'] },
            'ForAllValues:StringEquals': {
              'dynamodb:Attributes': [
                'PK',
                'SK',
                'deleting_at',
                'role',
                'scope_tables',
                'scope_denied_columns',
                'scope_rows',
                'revision',
              ],
            },
            // A GetItem without a projection returns every attribute whatever the list says:
            // only a read naming its attributes (Select SPECIFIC_ATTRIBUTES) is allowed.
            StringEqualsIfExists: { 'dynamodb:Select': 'SPECIFIC_ATTRIBUTES' },
          },
        }),
      );
      // A transaction is authorized by the action of each item in it (Put, Delete).
      role.addToPrincipalPolicy(
        new PolicyStatement({ actions: connections, resources: [this.table.tableArn] }),
      );
      const logs = new LogGroup(this, `${name}Logs`, {
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.DESTROY,
      });
      logs.grantWrite(role);
      return new PythonFunction(this, name, {
        repoRoot: props.repoRoot,
        uvPackage: 'knoria-worker',
        handler: `knoria_worker.realtime_worker.${handler}`,
        role,
        logGroup: logs,
        memorySize: 512,
        timeout: Duration.seconds(25),
        environment: {
          KNORIA_TABLE_NAME: props.table.tableName,
          KNORIA_REALTIME_TABLE_NAME: this.table.tableName,
        },
      });
    };
    // The routes: a ticket consumed and its connection registered ($connect), the
    // subscriptions replaced (subscribe), the connection removed ($disconnect). They list
    // no project's subscribers.
    this.router = worker('Router', 'handler', [
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:DeleteItem',
    ]);
    // Delivery: a project's subscribers listed, a gone or refused one removed. It
    // registers nothing.
    this.fanout = worker('Fanout', 'fanout', [
      'dynamodb:Query',
      'dynamodb:GetItem',
      'dynamodb:DeleteItem',
    ]);
    const api = new WebSocketApi(this, 'Api', {
      routeSelectionExpression: '$request.body.action',
      connectRouteOptions: {
        integration: new WebSocketLambdaIntegration('Connect', this.router),
      },
      disconnectRouteOptions: {
        integration: new WebSocketLambdaIntegration('Disconnect', this.router),
      },
      defaultRouteOptions: {
        integration: new WebSocketLambdaIntegration('Message', this.router),
      },
    });
    const stage = new WebSocketStage(this, 'Stage', {
      webSocketApi: api,
      stageName: 'live',
      autoDeploy: true,
    });
    (stage.node.defaultChild as CfnStage).defaultRouteSettings = {
      throttlingRateLimit: 50,
      throttlingBurstLimit: 100,
      dataTraceEnabled: false,
    };
    this.url = stage.url;
    for (const fn of [this.router, this.fanout]) {
      // Exactly this API and stage, for both POST and DELETE @connections.
      stage.grantManagementApiAccess(fn);
      fn.addEnvironment('KNORIA_REALTIME_MANAGEMENT_URL', stage.callbackUrl);
    }
    // The stream is read for delivery alone (the mapping polls it as the fanout's role).
    props.table.grantStreamRead(this.fanout);
    new EventSourceMapping(this, 'Changes', {
      target: this.fanout,
      eventSourceArn: props.table.tableStreamArn,
      enabled: props.enabled,
      // From when delivery is turned on: a reader reads its snapshot after its subscription
      // is acknowledged, so the day of records kept before (written while it was off) is
      // nobody's change, and its age would set off the lag alarm the moment it is enabled.
      startingPosition: StartingPosition.LATEST,
      batchSize: 100,
      maxBatchingWindow: Duration.seconds(1),
      // A project whose subscribers cannot be read is retried from its first record; one
      // connection's failure is the service's to skip (application/realtime.py). A change
      // minutes old is no one's news: its readers have read again by then (60 s recovery).
      reportBatchItemFailures: true,
      bisectBatchOnError: true,
      retryAttempts: 5,
      maxRecordAge: Duration.minutes(5),
    });
  }

  grantTickets(identity: IGrantable): void {
    identity.grantPrincipal.addToPrincipalPolicy(
      new PolicyStatement({
        actions: ['dynamodb:PutItem'],
        resources: [this.table.tableArn],
        conditions: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['TICKET#*'] } },
      }),
    );
  }
}
