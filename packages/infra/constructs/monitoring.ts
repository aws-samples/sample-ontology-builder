import { ArnFormat, Duration, RemovalPolicy, Stack } from 'aws-cdk-lib';
import type { HttpApi } from 'aws-cdk-lib/aws-apigatewayv2';
import {
  Alarm,
  ComparisonOperator,
  Dashboard,
  GraphWidget,
  MathExpression,
  Metric,
  TreatMissingData,
  type IMetric,
} from 'aws-cdk-lib/aws-cloudwatch';
import { SnsAction } from 'aws-cdk-lib/aws-cloudwatch-actions';
import { Effect, PolicyStatement, ServicePrincipal } from 'aws-cdk-lib/aws-iam';
import { Key } from 'aws-cdk-lib/aws-kms';
import type { IFunction } from 'aws-cdk-lib/aws-lambda';
import { Topic } from 'aws-cdk-lib/aws-sns';
import { EmailSubscription } from 'aws-cdk-lib/aws-sns-subscriptions';
import type { IQueue } from 'aws-cdk-lib/aws-sqs';
import type { IStateMachine } from 'aws-cdk-lib/aws-stepfunctions';
import { Construct } from 'constructs';

// The Knoria metrics the code says in CloudWatch's embedded metric format (no call, no
// permission): application/questions/answer_metrics.py (how a question's run ended) and
// cost_metrics.py (what the model cost). Their dimensions are a model id and a path, never
// a project, a person or the customer's data.
// Their namespace is the install's (stacks/install-names.ts metricNamespace): Knoria for
// the legacy install, Knoria/<id> for another, so two installs in a region do not alarm on
// each other's questions.
const HOUR = Duration.hours(1);

/** A Knoria metric in all (no dimension), summed (or `statistic`) over an hour. */
function knoria(namespace: string, metricName: string, statistic = 'Sum'): Metric {
  return new Metric({ namespace, metricName, statistic, period: HOUR });
}

/** Each series of a Knoria metric by `dimensions` (a dashboard's search: alarms read none). */
function each(
  namespace: string,
  metricName: string,
  dimensions: string[],
  statistic: string,
  label: string,
) {
  const schema = [namespace, ...dimensions].join(',');
  return new MathExpression({
    expression: `SEARCH('{${schema}} MetricName="${metricName}"', '${statistic}', 3600)`,
    label,
    period: HOUR,
  });
}

/**
 * What goes wrong, said to whoever keeps the deployment: a function that fails or is
 * throttled, or drops an async invocation unrun, an analysis, import or document run that fails, an API answering 5xx; and
 * of the answers, the share that failed, how long they take and what the model costs.
 * Each alarm tells the topic; an email subscribes when the deployment names one.
 */
export class Monitoring extends Construct {
  readonly topic: Topic;
  private readonly action: SnsAction;
  /** Dashboards are one per name in the whole account, not per region. */
  private readonly dashboardName: string;
  private readonly namespace: string;

  constructor(
    scope: Construct,
    id: string,
    props: { email?: string; dashboardName: string; metricNamespace: string },
  ) {
    super(scope, id);
    // Encrypted at rest with a key of its own (security review PSM SNS SSE, CKV_AWS_26):
    // CloudWatch alarms cannot publish to a topic under the AWS managed key (alias/aws/sns),
    // so this key lets CloudWatch, of this account only, make and read the data keys. The
    // alarms are its only publishers. Deleted with the stack (30 days pending): nothing it
    // encrypts outlives the topic.
    const key = new Key(this, 'AlarmsKey', {
      description: 'Knoria alarms topic encryption',
      enableKeyRotation: true,
      removalPolicy: RemovalPolicy.DESTROY,
    });
    key.addToResourcePolicy(
      new PolicyStatement({
        effect: Effect.ALLOW,
        principals: [new ServicePrincipal('cloudwatch.amazonaws.com')],
        actions: ['kms:Decrypt', 'kms:GenerateDataKey*'],
        resources: ['*'],
        conditions: { StringEquals: { 'aws:SourceAccount': Stack.of(this).account } },
      }),
    );
    // Published to over TLS only (security review PSM SNS3). The topic policy that makes
    // takes the place of SNS's default one, which let any principal acting for this
    // account (AWS:SourceOwner) publish, subscribe and change the topic: its one publisher,
    // CloudWatch, is named instead, for this account's alarms in this region. People and
    // roles of this account reach the topic by their own IAM policies, as before.
    this.topic = new Topic(this, 'Alarms', {
      displayName: 'Knoria alarms',
      masterKey: key,
      enforceSSL: true,
    });
    this.topic.addToResourcePolicy(
      new PolicyStatement({
        sid: 'AlarmsOfThisAccountPublish',
        effect: Effect.ALLOW,
        principals: [new ServicePrincipal('cloudwatch.amazonaws.com')],
        actions: ['sns:Publish'],
        resources: [this.topic.topicArn],
        conditions: {
          ArnLike: {
            'aws:SourceArn': Stack.of(this).formatArn({
              service: 'cloudwatch',
              resource: 'alarm',
              resourceName: '*',
              arnFormat: ArnFormat.COLON_RESOURCE_NAME,
            }),
          },
          StringEquals: { 'aws:SourceAccount': Stack.of(this).account },
        },
      }),
    );
    if (props.email) this.topic.addSubscription(new EmailSubscription(props.email));
    this.action = new SnsAction(this.topic);
    this.dashboardName = props.dashboardName;
    this.namespace = props.metricNamespace;
  }

  private alarm(
    id: string,
    metric: IMetric,
    threshold: number,
    description: string,
    percentile = false,
  ): void {
    new Alarm(this, id, {
      metric,
      threshold,
      evaluationPeriods: 1,
      comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      treatMissingData: TreatMissingData.NOT_BREACHING,
      alarmDescription: description,
      // Few questions an hour: a percentile is read from what there is, not left unread.
      ...(percentile ? { evaluateLowSampleCountPercentile: 'evaluate' } : {}),
    }).addAlarmAction(this.action);
  }

  /**
   * The answers, each hour: the share of questions whose run failed (no path answered,
   * or it raised), from 3 questions up; the 90th percentile of how long a run took; and
   * what the model cost in all (questions, steward, evaluator, analysis, grades). And a
   * dashboard of them, by model and path.
   */
  watchAnswers(): void {
    const questions = knoria(this.namespace, 'Questions');
    const failed = knoria(this.namespace, 'Failed');
    const failedShare = new MathExpression({
      expression: 'IF(questions >= 3, 100 * failed / questions, 0)',
      usingMetrics: { questions, failed },
      label: 'failed %',
      period: HOUR,
    });
    // Over two weeks: 77 runs, none raised; p90 43 s, the slowest 75 s; the
    // dearest day $6.5 (knoria_ops cost). Each threshold is well past what is usual.
    this.alarm(
      'AnswerFailureRate',
      failedShare,
      25,
      'A quarter or more of the questions in an hour failed (3 or more asked)',
    );
    const p90 = knoria(this.namespace, 'AnswerMs', 'p90');
    this.alarm(
      'AnswerLatencyP90',
      p90,
      180_000,
      'The slowest tenth of the answers in an hour took 3 minutes or more',
      true,
    );
    const usd = knoria(this.namespace, 'ModelUsd');
    this.alarm('ModelCostHour', usd, 20, 'The model cost $20 or more in an hour');

    new Dashboard(this, 'Dashboard', {
      dashboardName: this.dashboardName,
      defaultInterval: Duration.days(7),
      widgets: [
        [
          new GraphWidget({
            width: 12,
            title: 'Questions and failures an hour',
            left: [questions, failed, knoria(this.namespace, 'Crashed')],
            right: [failedShare],
          }),
          new GraphWidget({
            width: 12,
            title: 'Answer time p90 by model (ms)',
            left: [
              p90.with({ label: 'all' }),
              each(this.namespace, 'AnswerMs', ['Model'], 'p90', 'p90'),
            ],
            leftAnnotations: [{ value: 180_000, label: 'alarm' }],
          }),
        ],
        [
          new GraphWidget({
            width: 12,
            title: 'Model cost an hour (USD) by path and model',
            left: [
              usd.with({ label: 'all' }),
              each(this.namespace, 'ModelUsd', ['Engine', 'Model'], 'Sum', 'usd'),
            ],
            leftAnnotations: [{ value: 20, label: 'alarm' }],
          }),
          new GraphWidget({
            width: 12,
            title: 'Uses without a price, by path and model',
            left: [each(this.namespace, 'UnpricedUses', ['Engine', 'Model'], 'Sum', 'unpriced')],
          }),
        ],
      ],
    });
  }

  watchOrigin(mode: 'off' | 'report' | 'enforce', fn: IFunction): void {
    this.alarm(
      'OriginVerificationDisabled',
      new MathExpression({
        // FILL supplies a series even without requests. The configured mode, not a
        // mismatching request, must trigger the warning throughout a rotation window.
        expression: `FILL(requests, 0) * 0 + ${mode === 'enforce' ? 0 : 1}`,
        usingMetrics: { requests: fn.metricInvocations({ period: Duration.minutes(1) }) },
        period: Duration.minutes(1),
        label: 'Origin verification disabled',
      }),
      1,
      'Origin verification is in report/off mode. Complete rotation and redeploy with enforce.',
    );
  }

  watchFunction(name: string, fn: IFunction): void {
    const period = Duration.minutes(5);
    this.alarm(`${name}Errors`, fn.metricErrors({ period }), 1, `${name} raised an error`);
    this.alarm(`${name}Throttles`, fn.metricThrottles({ period }), 1, `${name} was throttled`);
  }

  /**
   * A project's erasure that failed (application/projects/project_deletion.py
   * erase_failed): its owner deleted it, its data is not all gone yet. The sweep erases it
   * again; one failure is said at once.
   */
  watchErasures(): void {
    this.alarm(
      'ProjectEraseFailed',
      knoria(this.namespace, 'ProjectEraseFailed'),
      1,
      "A deleted project's erasure failed: its data is not all gone (the worker's log says why)",
    );
  }

  watchStream(name: string, fn: IFunction): void {
    this.alarm(
      `${name}Lag`,
      fn.metric('IteratorAge', { statistic: 'Maximum', period: Duration.minutes(1) }),
      60_000,
      'Progress delivery is a minute behind its committed records',
    );
  }

  /**
   * An async invocation Lambda dropped: not begun within the function's maxEventAge (it
   * stayed throttled) and with no destination, so its question never ran.
   */
  watchAsyncDrops(name: string, fn: IFunction): void {
    const dropped = fn.metric('AsyncEventsDropped', {
      period: Duration.minutes(5),
      statistic: 'Sum',
    });
    this.alarm(`${name}Dropped`, dropped, 1, `${name} dropped an async invocation unrun`);
  }

  watchMachine(name: string, machine: IStateMachine): void {
    const failed = machine.metricFailed({ period: Duration.minutes(5) });
    this.alarm(`${name}Failed`, failed, 1, `A ${name} run failed`);
  }

  /** A queue's dead letters: a job its consumer took five times without ending it. */
  watchDeadLetters(name: string, queue: IQueue): void {
    const waiting = queue.metricApproximateNumberOfMessagesVisible({
      period: Duration.minutes(5),
      statistic: 'Maximum',
    });
    this.alarm(`${name}DeadLetters`, waiting, 1, `${name} has a job it could not end`);
  }

  watchApi(api: HttpApi): void {
    const errors = api.metricServerError({ period: Duration.minutes(5) });
    this.alarm('Api5xx', errors, 5, 'The API answered 5xx five times in five minutes');
  }
}
