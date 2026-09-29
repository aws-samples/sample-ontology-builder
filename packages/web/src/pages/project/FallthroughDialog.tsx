import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { fallthroughsApi, type PassedOnGroup } from '../../lib/fallthroughs';
import { keys } from '../../lib/query-keys';

/**
 * The questions the QuerySpec passed on to Ontop or to SQL the model wrote, gathered by
 * the shape it could not say (names that mean one shape gathered as one): the ones met
 * most are what the QuerySpec should learn next.
 */
export function FallthroughDialog({
  projectId,
  open,
  onClose,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  const found = useQuery({
    queryKey: keys.fallthroughs(projectId, 'merged'),
    queryFn: () => fallthroughsApi.report(projectId, true),
    enabled: open,
  });
  const report = found.data;
  return (
    <Dialog open={open} title={t('passedOn.title')} onClose={onClose} className="passed-on-dialog">
      <div className="passed-on">
        {found.isPending ? (
          <p className="answer-waiting">
            <Loader2 size={15} className="spin" aria-hidden="true" />
            {t('passedOn.loading')}
          </p>
        ) : found.isError ? (
          <p className="form-error" role="alert">
            {found.error.message}
          </p>
        ) : report && report.groups.length > 0 ? (
          <>
            <p className="field-hint">
              {t('passedOn.summary', { asked: report.asked, passed: report.passed_on })}
            </p>
            <ol className="passed-on-groups">
              {report.groups.map((group) => (
                <GroupRow key={`${group.kind}:${group.name}`} group={group} />
              ))}
            </ol>
          </>
        ) : (
          <p className="field-hint">{t('passedOn.empty')}</p>
        )}
      </div>
    </Dialog>
  );
}

function GroupRow({ group }: { group: PassedOnGroup }) {
  const { t } = useTranslation('project');
  const answered = Object.entries(group.answered_by).sort((a, b) => b[1] - a[1]);
  return (
    <li className="passed-on-group">
      <div className="passed-on-head">
        <strong>{group.name || t(`paths.kind.${group.kind}`, { defaultValue: group.kind })}</strong>
        <span className="passed-on-count">{t('passedOn.count', { count: group.count })}</span>
      </div>
      <div className="passed-on-by">
        {answered.map(([engine, count]) => (
          <span key={engine || 'none'} data-engine={engine || 'none'}>
            {engine
              ? t(`paths.engine.${engine}`, { defaultValue: engine })
              : t('passedOn.unanswered')}{' '}
            {count}
          </span>
        ))}
      </div>
      <ul className="passed-on-examples">
        {group.examples.map((example) => (
          <li key={example.question_id}>
            <span>{example.question}</span>
            {example.reason && <small>{example.reason}</small>}
          </li>
        ))}
      </ul>
    </li>
  );
}
