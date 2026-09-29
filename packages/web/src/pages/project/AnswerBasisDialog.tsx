import {
  BookOpenText,
  Check,
  Code2,
  Copy,
  Database,
  Filter,
  GitBranch,
  MessageSquareText,
  Sigma,
  Table2,
  type LucideIcon,
} from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { formatSql, SqlView } from '../../components/SqlView';
import { answerBasis } from '../../lib/answer-basis';
import { tableTitle, type KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import './answer-basis.css';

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
        {title}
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
}: {
  question: Question;
  snapshot: KnowledgeSnapshot | undefined;
  onClose: () => void;
  /** Opens the knowledge graph on what the answer read. */
  onOpenGraph: (tables: string[], terms: string[]) => void;
}) {
  const { t } = useTranslation('project');
  const [copied, setCopied] = useState(false);
  const [showSql, setShowSql] = useState(false);
  const answer = question.answer!;
  const basis = answerBasis(answer, snapshot);
  const engine = answer.engine ?? 'queryspec';
  const sql = answer.sql || answer.sql_pretty || '';
  const tableName = (id: string) => {
    const table = basis.tables.find((x) => x.id === id);
    return table ? tableTitle(table) : id;
  };
  const kept = [...basis.conditions, ...(basis.period ? [basis.period] : [])];
  let step = 0;
  return (
    <Dialog open title={t('basis.title')} onClose={onClose} className="basis-dialog">
      <div className="basis">
        <p className="basis-question">
          <MessageSquareText size={15} aria-hidden="true" />
          <span>{question.question}</span>
          <em data-engine={engine}>{t(`basis.engine.${engine}`)}</em>
        </p>
        <div className="basis-flow">
          <span className="basis-flow-line" aria-hidden="true" />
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
          </Lane>
          <Lane icon={Table2} title={t('basis.tables')} step={step++}>
            {basis.tables.length ? (
              basis.tables.map((table) => (
                <Card
                  key={table.id}
                  title={tableTitle(table)}
                  detail={table.id}
                  tone={table.role}
                />
              ))
            ) : (
              <Card title={t('basis.noTables')} />
            )}
            {basis.joins.map((j) => (
              <Card
                key={j.id}
                title={`${tableName(j.child_table)} → ${tableName(j.parent_table)}`}
                detail={`${j.pairs.map(([c, p]) => `${c} = ${p}`).join(', ')} · ${j.cardinality}`}
                tone="join"
              />
            ))}
          </Lane>
          {(basis.breakdowns.length > 0 || kept.length > 0 || basis.leftOut.length > 0) && (
            <Lane icon={Filter} title={t('basis.shape')} step={step++}>
              {basis.breakdowns.map((b) => (
                <Card key={b} title={b} detail={t('basis.breakdown')} />
              ))}
              {kept.map((c) => (
                <Card key={c} title={c} detail={t('basis.condition')} />
              ))}
              {basis.leftOut.map((r) => (
                <Card key={r} title={r} detail={t('basis.leftOut')} tone="rule" />
              ))}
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
                detail={t('basis.version', { version: answer.knowledge_version })}
              />
            )}
          </Lane>
        </div>
        <div className="basis-footer">
          {sql && (
            <button type="button" onClick={() => setShowSql(true)}>
              <Code2 size={13} aria-hidden="true" />
              {t('basis.showSql')}
            </button>
          )}
          <button
            type="button"
            onClick={() =>
              onOpenGraph(
                basis.tables.map((x) => x.id),
                basis.terms.map((w) => w.term),
              )
            }
          >
            <GitBranch size={13} aria-hidden="true" />
            {t('desk.basis.openGraph')}
          </button>
        </div>
        {showSql && (
          <Dialog open title="SQL" onClose={() => setShowSql(false)} className="basis-sql-dialog">
            <div className="basis-sql">
              <SqlView sql={sql} />
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(formatSql(sql));
                  setCopied(true);
                  setTimeout(() => setCopied(false), 1500);
                }}
              >
                {copied ? (
                  <Check size={13} aria-hidden="true" />
                ) : (
                  <Copy size={13} aria-hidden="true" />
                )}
                {copied ? t('desk.copied') : t('desk.copySql')}
              </button>
            </div>
          </Dialog>
        )}
      </div>
    </Dialog>
  );
}
