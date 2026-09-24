import { AlertTriangle, BookPlus, ChevronDown, Info, Loader2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { formatBytes } from '../../lib/analyses';
import { compactKo, fullKo, toNumber } from '../../lib/format';
import type { Answer, Question } from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';

type ColumnKind = 'time' | 'label' | 'measure';

/** The answer's columns: dimensions (with name columns beside codes), then measures. */
function kinds(answer: Answer): ColumnKind[] {
  const measures = answer.spec?.measures.length ?? 0;
  const timeLabels = new Set(
    (answer.spec?.dimensions ?? []).filter((d) => d.time_grain).map((d) => d.label),
  );
  return answer.columns.map((label, index) =>
    index >= answer.columns.length - measures
      ? 'measure'
      : timeLabels.has(label)
        ? 'time'
        : 'label',
  );
}

function timeText(value: string | null, grain: string | null | undefined): string {
  if (!value) return '';
  const [y, m, d] = value.slice(0, 10).split('-');
  if (grain === 'month') return `${y}년 ${Number(m)}월`;
  if (grain === 'year') return `${y}년`;
  return `${Number(m)}월 ${Number(d)}일`;
}

function LineChart({ points, label }: { points: { x: string; y: number }[]; label: string }) {
  const width = 640;
  const height = 180;
  const pad = { left: 8, right: 8, top: 16, bottom: 26 };
  const max = Math.max(...points.map((p) => p.y), 0);
  const min = Math.min(...points.map((p) => p.y), 0);
  const span = max - min || 1;
  const x = (i: number) =>
    pad.left +
    (points.length === 1 ? 0.5 : i / (points.length - 1)) * (width - pad.left - pad.right);
  const y = (v: number) => pad.top + (1 - (v - min) / span) * (height - pad.top - pad.bottom);
  const line = points.map((p, i) => `${i ? 'L' : 'M'} ${x(i)} ${y(p.y)}`).join(' ');
  const area = `${line} L ${x(points.length - 1)} ${y(min)} L ${x(0)} ${y(min)} Z`;
  const peak = points.reduce((best, p, i) => (p.y > points[best].y ? i : best), 0);
  const ticks = [0, Math.floor((points.length - 1) / 2), points.length - 1].filter(
    (v, i, all) => all.indexOf(v) === i,
  );
  return (
    <svg
      className="answer-chart"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`${label} 추이`}
    >
      <path d={area} className="answer-chart-area" />
      <path d={line} className="answer-chart-line" />
      <circle cx={x(peak)} cy={y(points[peak].y)} r={4} className="answer-chart-peak" />
      <text
        x={x(peak)}
        y={y(points[peak].y) - 8}
        textAnchor="middle"
        className="answer-chart-value"
      >
        최고 {compactKo(points[peak].y)}
      </text>
      {ticks.map((i) => (
        <text
          key={i}
          x={x(i)}
          y={height - 6}
          textAnchor={i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle'}
          className="answer-chart-tick"
        >
          {points[i].x}
        </text>
      ))}
    </svg>
  );
}

function Result({ answer }: { answer: Answer }) {
  // A chart says it already; the table is there for exact values.
  const [table, setTable] = useState(false);
  const columnKinds = kinds(answer);
  const grain = answer.spec?.dimensions.find((d) => d.time_grain)?.time_grain;
  const measureAt = columnKinds.indexOf('measure');
  if (!answer.rows.length) return <p className="answer-empty">조건에 맞는 데이터가 없습니다.</p>;

  // One number: say it plainly.
  if (answer.rows.length === 1 && answer.columns.length === 1) {
    const value = toNumber(answer.rows[0][0]);
    return (
      <div className="answer-figure">
        <span className="answer-figure-label">{answer.columns[0]}</span>
        <strong>{value === null ? answer.rows[0][0] : compactKo(value)}</strong>
        {value !== null && <small>{fullKo(value)}</small>}
      </div>
    );
  }

  const timeAt = columnKinds.indexOf('time');
  const maxOf = columnKinds.map((kind, index) =>
    kind === 'measure' ? Math.max(0, ...answer.rows.map((row) => toNumber(row[index]) ?? 0)) : 0,
  );
  const points =
    timeAt >= 0 && measureAt >= 0 && answer.rows.length > 1
      ? [...answer.rows]
          .sort((a, b) => String(a[timeAt]).localeCompare(String(b[timeAt])))
          .map((row) => ({ x: timeText(row[timeAt], grain), y: toNumber(row[measureAt]) ?? 0 }))
      : null;
  return (
    <>
      {points && <LineChart points={points} label={answer.columns[measureAt]} />}
      {points && (
        <button type="button" className="answer-toggle" onClick={() => setTable((v) => !v)}>
          {table ? '표 접기' : `표로 보기 (${answer.rows.length}행)`}
        </button>
      )}
      {(!points || table) && (
        <div className="answer-table-wrap">
          <table className="answer-table">
            <thead>
              <tr>
                {answer.columns.map((column, index) => (
                  <th key={column} data-kind={columnKinds[index]}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {answer.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, index) => {
                    const kind = columnKinds[index];
                    const number = kind === 'measure' ? toNumber(cell) : null;
                    return (
                      <td key={index} data-kind={kind}>
                        {kind === 'measure' && number !== null ? (
                          <span className="measure-cell" title={fullKo(number)}>
                            {!points && maxOf[index] > 0 && (
                              <span
                                className="measure-bar"
                                style={{ width: `${Math.max(2, (number / maxOf[index]) * 100)}%` }}
                              />
                            )}
                            <span className="measure-value">{compactKo(number)}</span>
                          </span>
                        ) : kind === 'time' ? (
                          timeText(cell, grain)
                        ) : (
                          (cell ?? '—')
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Evidence({ answer }: { answer: Answer }) {
  const [open, setOpen] = useState(false);
  const seconds = (ms: number | undefined) => (ms ? `${(ms / 1000).toFixed(1)}초` : '');
  return (
    <div className="answer-evidence">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <ChevronDown size={14} aria-hidden="true" />
        근거
        <span>
          지식 v{answer.knowledge_version} · 해석 {seconds(answer.elapsed_ms.intent)}
          {answer.elapsed_ms.query ? ` · 실행 ${seconds(answer.elapsed_ms.query)}` : ''}
          {answer.scanned_bytes ? ` · ${formatBytes(answer.scanned_bytes)} 읽음` : ''}
        </span>
      </button>
      {open && (
        <div className="answer-evidence-body">
          {answer.spec && (
            <dl>
              <dt>계산</dt>
              <dd>{answer.spec.measures.map((m) => m.label).join(', ')}</dd>
              {answer.spec.dimensions.length > 0 && (
                <>
                  <dt>기준</dt>
                  <dd>{answer.spec.dimensions.map((d) => d.label).join(', ')}</dd>
                </>
              )}
              {answer.spec.period && (
                <>
                  <dt>기간</dt>
                  <dd>
                    {answer.spec.period.start} ~ {answer.spec.period.end}
                  </dd>
                </>
              )}
            </dl>
          )}
          {answer.sql && <pre>{answer.sql}</pre>}
        </div>
      )}
    </div>
  );
}

function Waiting({ since, label }: { since: string; label?: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const elapsed = Math.max(0, Math.round((now - new Date(since).getTime()) / 1000));
  return (
    <p className="answer-waiting">
      <Loader2 size={15} className="spin" aria-hidden="true" />
      {label ?? (elapsed < 6 ? '질문을 해석하는 중' : '데이터를 조회하는 중')} · {elapsed}초
    </p>
  );
}

export function AnswerCard({
  question,
  canReply = false,
  replying = false,
  onReply,
  onRemember,
  onOpenKnowledge,
}: {
  question: Question;
  canReply?: boolean;
  replying?: boolean;
  onReply?: (reply: { option?: number; text?: string }) => void;
  onRemember?: (assumption: number) => void;
  onOpenKnowledge?: () => void;
}) {
  const assumed = question.answer?.spec?.assumed_terms ?? [];
  const answer = question.answer;
  const assumptions = answer?.notes ?? [];
  const asking = question.status === 'needs_clarification' || question.status === 'clarified';
  // A question asked again after a reply shows once: the reply above already holds it.
  const repeated = Boolean(question.term_answer);
  return (
    <article className="qa" aria-label={question.question}>
      {!repeated && <p className="qa-question">{question.question}</p>}
      {question.knowledge_added && (
        <button type="button" className="knowledge-added" onClick={onOpenKnowledge}>
          <BookPlus size={15} aria-hidden="true" />
          <span>
            지식에 추가됨 · <strong>{question.knowledge_added.term}</strong>{' '}
            {question.knowledge_added.meaning}
          </span>
          <small>지식 v{question.knowledge_added.version} · 지도에서 보기</small>
        </button>
      )}
      <div className="qa-answer" data-status={question.status}>
        {question.status === 'running' ? (
          <Waiting
            since={question.asked_at}
            label={repeated ? '지식에 더하고 다시 답하는 중' : undefined}
          />
        ) : asking ? (
          <ClarifyCard
            question={question}
            canReply={canReply}
            busy={replying}
            onReply={(reply) => onReply?.(reply)}
          />
        ) : question.status === 'answered' && answer ? (
          <>
            <Result answer={answer} />
            {assumptions.length > 0 && (
              <ul className="answer-notes">
                {assumptions.map((note) => (
                  <li key={note}>
                    <Info size={13} aria-hidden="true" />
                    {note}
                  </li>
                ))}
              </ul>
            )}
            {assumed.length > 0 && (
              <ul className="answer-assumed">
                {assumed.map((item, index) => {
                  const done = question.remembered?.includes(index);
                  return (
                    <li key={item.term}>
                      <span>
                        <strong>{item.term}</strong>을(를) {item.meaning}(으)로 읽었습니다.
                      </span>
                      {done ? (
                        <small>지식에 저장됨</small>
                      ) : (
                        canReply && (
                          <button type="button" onClick={() => onRemember?.(index)}>
                            맞아요, 기억하기
                          </button>
                        )
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            <Evidence answer={answer} />
          </>
        ) : (
          <p className="answer-problem">
            <AlertTriangle size={15} aria-hidden="true" />
            {question.status === 'not_answerable'
              ? question.error || '지금 지식으로는 답할 수 없습니다.'
              : `답을 만들지 못했습니다. ${question.error}`}
          </p>
        )}
      </div>
    </article>
  );
}
