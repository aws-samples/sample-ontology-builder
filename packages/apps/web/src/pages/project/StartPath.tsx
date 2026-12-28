import { Database, FileText, MessageSquareText, Sheet, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import { fileUploadsEnabled } from '../../lib/sources';
import './start-path.css';

export type StartWith = 'database' | 'csv' | 'documents' | 'sources';

const STEPS = ['connect', 'grow', 'ask'] as const;

/**
 * A project that knows nothing yet: the way to its first answer, three steps as
 * knowledge grows — data joined to it, the knowledge growing from that data, and asking.
 * The step it is at is lit, and what can be done there is there to do; those after wait.
 */
export function StartPath({
  sources,
  running,
  canEdit,
  onStart,
}: {
  /** How many sources the project has. */
  sources: number;
  /** An analysis under way, if one is. */
  running: AnalysisRun | undefined;
  canEdit: boolean;
  onStart: (how: StartWith) => void;
}) {
  const { t } = useTranslation('project');
  const at = sources === 0 ? 0 : 1;
  // Nobody can ask yet: the lines say what is missing and what comes after, not how asking goes.
  const title = at === 1 ? 'growing' : canEdit ? 'title' : 'viewerTitle';
  const lead = at === 0 ? 'lead' : running ? 'runningLead' : 'growingLead';
  return (
    <section className="start-path" aria-labelledby="start-path-title">
      <h1 id="start-path-title">{t(`start.${title}`)}</h1>
      <p className="start-path-caption">{t(`start.${lead}`)}</p>
      <ol style={{ ['--at' as string]: at }}>
        {STEPS.map((step, i) => {
          const state = i < at ? 'done' : i === at ? 'now' : 'next';
          const Icon =
            step === 'connect' ? Database : step === 'grow' ? Sparkles : MessageSquareText;
          return (
            <li key={step} data-state={state} aria-current={state === 'now' ? 'step' : undefined}>
              <span className="start-node" aria-hidden="true">
                <Icon size={18} />
              </span>
              <strong>{t(`start.${step}.title`)}</strong>
              <small>{t(`start.${step}.caption`)}</small>
              {state === 'now' && step === 'connect' && (
                <span className="start-actions">
                  {canEdit ? (
                    <>
                      <button
                        type="button"
                        className="button-primary"
                        onClick={() => onStart('database')}
                      >
                        <Database size={14} aria-hidden="true" />
                        {t('start.connect.database')}
                      </button>
                      <button type="button" className="glass" onClick={() => onStart('csv')}>
                        <Sheet size={14} aria-hidden="true" />
                        {t(fileUploadsEnabled() ? 'start.connect.files' : 'start.connect.csv')}
                      </button>
                      <button type="button" className="glass" onClick={() => onStart('documents')}>
                        <FileText size={14} aria-hidden="true" />
                        {t('start.connect.documents')}
                      </button>
                    </>
                  ) : (
                    <em>{t('start.connect.viewer')}</em>
                  )}
                </span>
              )}
              {state === 'now' && step === 'grow' && (
                <span className="start-actions">
                  {running ? (
                    <em role="status">
                      <span className="activity-dot" aria-hidden="true" />
                      {t('start.grow.running', { progress: runProgress(running) })}
                    </em>
                  ) : (
                    <button type="button" className="glass" onClick={() => onStart('sources')}>
                      {t('start.grow.open')}
                    </button>
                  )}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
