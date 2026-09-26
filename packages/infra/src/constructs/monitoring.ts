import { Duration } from 'aws-cdk-lib';
import type { HttpApi } from 'aws-cdk-lib/aws-apigatewayv2';
import {
  Alarm,
  ComparisonOperator,
  TreatMissingData,
  type IMetric,
} from 'aws-cdk-lib/aws-cloudwatch';
import { SnsAction } from 'aws-cdk-lib/aws-cloudwatch-actions';
import type { IFunction } from 'aws-cdk-lib/aws-lambda';
import { Topic } from 'aws-cdk-lib/aws-sns';
import { EmailSubscription } from 'aws-cdk-lib/aws-sns-subscriptions';
import type { IStateMachine } from 'aws-cdk-lib/aws-stepfunctions';
import { Construct } from 'constructs';

/**
 * What goes wrong, said to whoever keeps the deployment: a function that fails or is
 * throttled, an analysis, import or document run that fails, an API answering 5xx. Each
 * alarm tells the topic; an email subscribes when the deployment names one.
 */
export class Monitoring extends Construct {
  readonly topic: Topic;
  private readonly action: SnsAction;

  constructor(scope: Construct, id: string, props: { email?: string }) {
    super(scope, id);
    this.topic = new Topic(this, 'Alarms', { displayName: 'Knoria alarms' });
    if (props.email) this.topic.addSubscription(new EmailSubscription(props.email));
    this.action = new SnsAction(this.topic);
  }

  private alarm(id: string, metric: IMetric, threshold: number, description: string): void {
    new Alarm(this, id, {
      metric,
      threshold,
      evaluationPeriods: 1,
      comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
      treatMissingData: TreatMissingData.NOT_BREACHING,
      alarmDescription: description,
    }).addAlarmAction(this.action);
  }

  watchFunction(name: string, fn: IFunction): void {
    const period = Duration.minutes(5);
    this.alarm(`${name}Errors`, fn.metricErrors({ period }), 1, `${name} raised an error`);
    this.alarm(`${name}Throttles`, fn.metricThrottles({ period }), 1, `${name} was throttled`);
  }

  watchMachine(name: string, machine: IStateMachine): void {
    const failed = machine.metricFailed({ period: Duration.minutes(5) });
    this.alarm(`${name}Failed`, failed, 1, `A ${name} run failed`);
  }

  watchApi(api: HttpApi): void {
    const errors = api.metricServerError({ period: Duration.minutes(5) });
    this.alarm('Api5xx', errors, 5, 'The API answered 5xx five times in five minutes');
  }
}
