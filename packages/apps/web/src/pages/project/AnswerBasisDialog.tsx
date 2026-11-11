import {
  BookOpenText,
  Box,
  Code2,
  Database,
  Filter,
  GitBranch,
  MessageSquareText,
  Sigma,
  Table2,
  Waypoints,
  type LucideIcon,
} from 'lucide-react';
import { lazy, Suspense, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { answerBasis } from '../../lib/answer-basis';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import './answer-basis.css';
import { SqlDialog } from './SqlDialog';

// three.js comes only with the model, when it is asked for.
const AnswerDiorama = lazy(() => import('./AnswerDiorama'));

const bytes = (n: number) =>
  n >= 1024 ** 3
    ? `${(n / 1024 ** 3).toFixed(1)} GB`
    : n >= 1024 ** 2
      ? `${(n / 1024 ** 2).toFixed(1)} MB`
      : `${Math.max(1, Math.round(n / 1024))} KB`;

function Lane({
  icon: Icon,
  title,
  step,
  children,
}: {
  icon: LucideIcon;
  title: string;
  step: number;
  children: ReactNode;
}) {
  return (
    <section className="basis-lane" style={{ animationDelay: `${step * 110}ms` }}>
      <h4>
        <span className="basis-lane-icon" aria-hidden="true">
          <Icon size={14} />
        </span>
        <span className="basis-lane-title">{title}</span>
      </h4>
      <div className="basis-cards">{children}</div>
    </section>
  );
}

function Card({ title, detail, tone }: { title: string; detail?: string; tone?: string }) {
  return (
    <div className="basis-card" data-tone={tone}>
      <strong>{title}</strong>
      {detail && <small>{detail}</small>}
    </div>
  );
}

/**
 * How one answer was made, as a flow from the question to its result: the words it
 * read, the figures it counted, the tables (and the joins between them) it read, the
 * conditions and the rows the knowledge leaves out, and what came back; with its SQL.
 */
export function AnswerBasisDialog({
  question,
  snapshot,
  onClose,
  onOpenGraph,
}: BasisProps & { onClose: () => void }) {
  const { t } = useTranslation('project');
  const [showSql, setShowSql] = useState(false);
  return (
    <Dialog open title={t('basis.title')} onClose={onClose} className="basis-dialog">
      <AnswerBasisContent
        question={question}
        snapshot={snapshot}
        onOpenGraph={onOpenGraph}
        onShowSql={() => setShowSql(true)}
      />
      <SqlDialog
        sql={question.answer?.sql || question.answer?.sql_pretty || ''}
        open={showSql}
        onClose={() => setShowSql(false)}
      />
    </Dialog>
  );
}

type BasisProps = {
  question: Question;
  snapshot: KnowledgeSnapshot | undefined;
  onOpenGraph: (tables: string[], terms: string[]) => void;
};

export function AnswerBasisContent({
  question,
  snapshot,
  onOpenGraph,
  onShowSql,
  view,
  showActions = true,
}: BasisProps & {
  onShowSql: () => void;
  view?: { model: boolean; onChange: (model: boolean) => void };
  showActions?: boolean;
}) {
  const { t } = useTranslation('project');
  // How it was made as a model to step through, beside the flow (answer-diorama.ts).
  const [localModel, setLocalModel] = useState(false);
  const model = view?.model ?? localModel;
  const setModel = view?.onChange ?? setLocalModel;
  const answer = question.answer!;
  const basis = answerBasis(answer, snapshot);
  const engine = answer.engine ?? 'queryspec';
  const sql = answer.sql || answer.sql_pretty || '';
  // What the engine read, as it recorded it; an answer from before that has none to show.
  const read = basis.read;
  const kept = [...(read?.conditions ?? []), ...(read?.periods ?? [])];
  let step = 0;
  return (
    <div className="basis">
      <p className="basis-question">
        <MessageSquareText size={15} aria-hidden="true" />
        <span>{question.question}</span>
        <em data-engine={engine}>{t(`basis.engine.${engine}`)}</em>
      </p>
      {model && answer.read ? (
        <Suspense fallback={<p className="page-status">{t('diorama.show')}</p>}>
          <AnswerDiorama answer={answer} read={answer.read} snapshot={snapshot} />
        </Suspense>
      ) : (
        <div className="basis-flow">
          {basis.terms.length > 0 && (
            <Lane icon={BookOpenText} title={t('basis.terms')} step={step++}>
              {basis.terms.map((w) => (
                <Card
                  key={w.term}
                  title={w.term}
                  detail={w.meaning}
                  tone={w.assumed ? 'assumed' : undefined}
                />
              ))}
            </Lane>
          )}
          <Lane icon={Sigma} title={t('basis.measures')} step={step++}>
            {basis.measures.length ? (
              basis.measures.map((m) => (
                <Card
                  key={m.label}
                  title={m.label}
                  detail={[
                    m.metric
                      ? [m.metric.aggregation, m.metric.target_column].filter(Boolean).join(' · ')
                      : t('basis.adHoc'),
                    m.denominator,
                  ]
                    .filter(Boolean)
                    .join(' ÷ ')}
                />
              ))
            ) : (
              <Card title={t('basis.bySql')} detail={answer.columns.join(', ')} />
            )}
            {read?.ratios.map((r, i) => (
              <Card
                key={`${r.label ?? ''}:${i}`}
                title={r.label ? t('basis.ratio', { column: r.label }) : t('basis.ratioPlain')}
                detail={`${r.numerator} ÷ ${r.denominator}`}
              />
            ))}
          </Lane>
          <Lane icon={Table2} title={t('basis.tables')} step={step++}>
            {!read ? (
              <Card title={t('basis.notRecorded')} detail={t('basis.notRecordedWhy')} />
            ) : read.tables.length ? (
              read.tables.map((table) => (
                <Card key={table.id} title={table.label} detail={table.id} tone={table.lane} />
              ))
            ) : (
              <Card title={t('basis.noTables')} />
            )}
            {read?.joins.map((j) => (
              <Card key={j.on} title={`${j.from} → ${j.to}`} detail={j.on} tone="join" />
            ))}
            {read && !read.joinsComplete && <Card title={t('basis.joinsIncomplete')} />}
          </Lane>
          {(basis.breakdowns.length > 0 || kept.length > 0 || read) && (
            <Lane icon={Filter} title={t('basis.shape')} step={step++}>
              {basis.breakdowns.map((b) => (
                <Card key={b} title={b} detail={t('basis.breakdown')} />
              ))}
              {kept.map((c) => (
                <Card key={c} title={c} detail={t('basis.condition')} />
              ))}
              {read?.rules?.map((r) => (
                <Card key={r} title={r} detail={t('basis.leftOut')} tone="rule" />
              ))}
              {read && read.rules === null && <Card title={t('basis.rulesNotRecorded')} />}
              {read?.rules?.length === 0 && <Card title={t('basis.noRules')} />}
            </Lane>
          )}
          <Lane icon={Database} title={t('basis.result')} step={step}>
            <Card
              title={t('basis.rows', { count: answer.rows.length })}
              detail={answer.columns.join(' · ')}
              tone="result"
            />
            {answer.scanned_bytes > 0 && (
              <Card
                title={t('basis.scanned', { size: bytes(answer.scanned_bytes) })}
                detail={t('basis.version', {
                  version: read?.version ?? answer.knowledge_version,
                })}
              />
            )}
          </Lane>
        </div>
      )}
      {showActions && (
        <div className="basis-footer">
          {answer.read && (
            <button type="button" aria-pressed={model} onClick={() => setModel(!model)}>
              {model ? (
                <Waypoints size={13} aria-hidden="true" />
              ) : (
                <Box size={13} aria-hidden="true" />
              )}
              {model ? t('diorama.hide') : t('diorama.show')}
            </button>
          )}
          {sql && (
            <button type="button" onClick={onShowSql}>
              <Code2 size={13} aria-hidden="true" />
              {t('basis.showSql')}
            </button>
          )}
          <button
            type="button"
            onClick={() =>
              onOpenGraph(
                read?.tables.map((x) => x.id) ?? [],
                basis.terms.map((w) => w.term),
              )
            }
          >
            <GitBranch size={13} aria-hidden="true" />
            {t('desk.basis.openGraph')}
          </button>
        </div>
      )}
    </div>
  );
}
