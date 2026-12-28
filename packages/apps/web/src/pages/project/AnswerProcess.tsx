import { ChevronDown, Loader2, Route } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { isCondition, type Answer, type Question } from '../../lib/questions';
import { SqlView } from '../../components/SqlView';
import { formatBytes } from '../../lib/analyses';
import { jobError } from '../../lib/jobs';
import { Fallthroughs } from './AnswerFallthroughs';
import './answer-process.css';

function Step({
  n,
  title,
  note,
  children,
  defaultOpen = false,
}: {
  n: number;
  title: string;
  note?: string;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <li className="pipeline-step">
      <details className="process-step" open={defaultOpen || undefined}>
        <summary>
          <span className="pipeline-n" aria-hidden="true">
            {String(n).padStart(2, '0')}
          </span>
          <span className="process-step-label">
            <strong>{title}</strong>
            {note && <small>{note}</small>}
          </span>
          <ChevronDown size={16} className="process-step-chevron" aria-hidden="true" />
        </summary>
        <div className="process-step-body">{children}</div>
      </details>
    </li>
  );
}

function value(v: string | string[]): string {
  return Array.isArray(v) ? v.join(', ') : v;
}

function EvidenceFacts({ answer }: { answer: Answer }) {
  const { t } = useTranslation('project');
  const seconds = (ms: number) => t('answer.seconds', { value: (ms / 1000).toFixed(1) });
  const engine =
    answer.engine === 'direct' ? 'direct' : answer.engine === 'ontop' ? 'ontop' : 'queryspec';
  return (
    <>
      <div className="process-context">
        <span>
          <Route size={13} aria-hidden="true" />
          {engine === 'queryspec' ? 'QuerySpec → SQL' : t(`paths.engine.${engine}`)}
        </span>
        <span>{t('evidence.version', { version: answer.knowledge_version })}</span>
      </div>
      <dl className="evidence-facts">
        {answer.elapsed_ms.intent != null && (
          <div>
            <dt>{t('evidence.interpretTime')}</dt>
            <dd>{seconds(answer.elapsed_ms.intent)}</dd>
          </div>
        )}
        {answer.elapsed_ms.query != null && (
          <div>
            <dt>{t('evidence.queryTime')}</dt>
            <dd>{seconds(answer.elapsed_ms.query)}</dd>
          </div>
        )}
        <div>
          <dt>{t('evidence.returnedRows')}</dt>
          <dd>{t('evidence.rows', { count: answer.rows.length })}</dd>
        </div>
        {answer.scanned_bytes != null && (
          <div>
            <dt>{t('evidence.scanned')}</dt>
            <dd>{formatBytes(answer.scanned_bytes)}</dd>
          </div>
        )}
      </dl>
    </>
  );
}

export function AnswerProcess({
  question,
  onCompare,
}: {
  question: Question;
  onCompare?: () => void;
}) {
  const { t } = useTranslation('project');
  const answer = question.answer!;
  const seconds = (ms: number | undefined) =>
    ms != null ? t('answer.seconds', { value: (ms / 1000).toFixed(1) }) : '';
  const spec = answer.spec;
  const byOther = Boolean(answer.engine && answer.engine !== 'queryspec');
  return (
    <>
      {byOther ? (
        <div className="evidence-body">
          <div className="evidence-overview">
            <p className="evidence-question" title={question.question}>
              {question.question}
            </p>
            <EvidenceFacts answer={answer} />
          </div>
          <ol className="pipeline" tabIndex={0} aria-label={t('evidence.stages')}>
            <Step n={1} title={t('paths.before')} note={t('paths.beforeNote')} defaultOpen>
              <Fallthroughs
                passed={answer.fallthrough ?? []}
                answer={answer}
                error={question.error}
              />
            </Step>
            {answer.source && (
              <Step n={2} title="SPARQL" note={t('ontop.note')}>
                <pre>{answer.source}</pre>
              </Step>
            )}
            <Step
              n={answer.source ? 3 : 2}
              title={answer.engine === 'direct' ? t('paths.directSql') : t('ontop.sql')}
              note={answer.engine === 'direct' ? t('paths.directNote') : undefined}
            >
              <SqlView sql={answer.sql} />
            </Step>
            <Step
              n={answer.source ? 4 : 3}
              title={t('evidence.readableRun')}
              note={t('evidence.runNote')}
              defaultOpen
            >
              <p className="pipeline-run">
                <strong>{t('evidence.rows', { count: answer.rows.length })}</strong>
                {answer.scanned_bytes != null
                  ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
                  : ''}
              </p>
            </Step>
          </ol>
        </div>
      ) : (
        spec && (
          <div className="evidence-body">
            <div className="evidence-overview">
              <p className="evidence-question" title={question.question}>
                {question.question}
              </p>
              <EvidenceFacts answer={answer} />
            </div>
            <ol className="pipeline" tabIndex={0} aria-label={t('evidence.stages')}>
              <Step
                n={1}
                title={t('evidence.readableIntent')}
                note={t('evidence.readableIntentNote')}
                defaultOpen
              >
                <dl className="intent">
                  <dt>{t('evidence.measures')}</dt>
                  <dd>
                    {spec.measures.map((m) => (
                      <span key={m.label} className="intent-chip" title={m.metric ?? undefined}>
                        {m.label}
                      </span>
                    ))}
                  </dd>
                  {spec.dimensions.length > 0 && (
                    <>
                      <dt>{t('evidence.dimensions')}</dt>
                      <dd>
                        {spec.dimensions.map((d) => (
                          <span key={d.label} className="intent-chip">
                            {d.label}
                            <code>
                              {d.column}
                              {d.time_grain ? ` · ${d.time_grain}` : ''}
                            </code>
                          </span>
                        ))}
                      </dd>
                    </>
                  )}
                  {(spec.filters ?? []).some(isCondition) && (
                    <>
                      <dt>{t('evidence.filters')}</dt>
                      <dd>
                        {spec.filters!.filter(isCondition).map((f) => (
                          <span key={`${f.column}${f.op}`} className="intent-chip">
                            <code>
                              {f.column} {f.op} {value(f.value)}
                            </code>
                          </span>
                        ))}
                      </dd>
                    </>
                  )}
                  {spec.period && (
                    <>
                      <dt>{t('evidence.interpretedPeriod')}</dt>
                      <dd>
                        {spec.period.start} ~ {spec.period.end}
                      </dd>
                    </>
                  )}
                  {(spec.used_terms ?? []).length > 0 && (
                    <>
                      <dt>{t('evidence.usedTerms')}</dt>
                      <dd>
                        {spec.used_terms!.map((term) => (
                          <span key={term} className="intent-term">
                            #{term}
                          </span>
                        ))}
                      </dd>
                    </>
                  )}
                  {spec.reason && (
                    <>
                      <dt>{t('evidence.assumption')}</dt>
                      <dd>{spec.reason}</dd>
                    </>
                  )}
                </dl>
              </Step>
              <Step n={2} title={t('evidence.readableSpec')} note={t('evidence.readableSpecNote')}>
                <pre aria-label="QuerySpec JSON">{JSON.stringify(spec, null, 2)}</pre>
              </Step>
              <Step n={3} title={t('evidence.readableSql')} note={t('evidence.readableSqlNote')}>
                <SqlView sql={answer.sql} />
              </Step>
              <Step
                n={4}
                title={t('evidence.readableRun')}
                note={t('evidence.runNote')}
                defaultOpen
              >
                <p className="pipeline-run">
                  <strong>{t('evidence.rows', { count: answer.rows.length })}</strong>
                  {answer.elapsed_ms.query != null && ` · ${seconds(answer.elapsed_ms.query)}`}
                  {answer.scanned_bytes != null
                    ? t('evidence.read', { bytes: formatBytes(answer.scanned_bytes) })
                    : ''}
                </p>
              </Step>
              <OntopStep question={question} onCompare={onCompare} />
            </ol>
          </div>
        )
      )}
    </>
  );
}

/** The other engine on the same question: SPARQL over the mapping, SQL by Ontop. */
export function OntopStep({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const { t } = useTranslation('project');
  const run = question.ontop;
  return (
    <Step n={5} title={t('ontop.title')} note={t('ontop.note')} defaultOpen={Boolean(run)}>
      {!run ? (
        <button type="button" className="button button-secondary" onClick={onCompare}>
          {t('ontop.try')}
        </button>
      ) : run.status === 'running' ? (
        <p className="answer-waiting">
          <Loader2 size={14} className="spin" aria-hidden="true" />
          {t('ontop.running')}
        </p>
      ) : (
        <div className="ontop-result">
          <p className="ontop-verdict" data-same={String(run.same_as_answer)}>
            {run.status !== 'answered'
              ? t('ontop.failed', { message: jobError(run.message) })
              : run.same_as_answer
                ? t('ontop.same', {
                    count: run.rows.length,
                    seconds: (run.elapsed_ms / 1000).toFixed(1),
                  })
                : run.same_as_answer === null
                  ? t('ontop.notCompared', { count: run.rows.length })
                  : t('ontop.different', { count: run.rows.length })}
          </p>
          {run.sparql && (
            <details className="pipeline-json">
              <summary>SPARQL</summary>
              <pre>{run.sparql}</pre>
            </details>
          )}
          {run.sql && (
            <details className="pipeline-json">
              <summary>{t('ontop.sql')}</summary>
              <pre>{run.sql}</pre>
            </details>
          )}
          {run.status === 'answered' && !run.same_as_answer && run.rows.length > 0 && (
            <details className="pipeline-json" open>
              <summary>{t('ontop.result')}</summary>
              <pre>
                {[run.columns.join('\t'), ...run.rows.slice(0, 10).map((r) => r.join('\t'))].join(
                  '\n',
                )}
              </pre>
            </details>
          )}
        </div>
      )}
    </Step>
  );
}
