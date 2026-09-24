import { AlertTriangle, BookPlus, Info, ListTree, Loader2, Sparkles } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { Dialog } from '../../components/Dialog';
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

function Step({
  n,
  title,
  note,
  children,
}: {
  n: number;
  title: string;
  note?: string;
  children: ReactNode;
}) {
  return (
    <li className="pipeline-step">
      <span className="pipeline-n" aria-hidden="true">
        {n}
      </span>
      <div>
        <h5>
          {title}
          {note && <small>{note}</small>}
        </h5>
        {children}
      </div>
    </li>
  );
}

function value(v: string | string[]): string {
  return Array.isArray(v) ? v.join(', ') : v;
}

/** How the answer was made, step by step: what was understood, the spec, the SQL, the run. */
function Evidence({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const answer = question.answer!;
  const [open, setOpen] = useState(false);
  const seconds = (ms: number | undefined) => (ms ? `${(ms / 1000).toFixed(1)}초` : '');
  const spec = answer.spec;
  return (
    <div className="answer-evidence">
      <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <ListTree size={14} aria-hidden="true" />
        근거
        <span>
          QuerySpec → SQL(AST) · 지식 v{answer.knowledge_version} · 해석{' '}
          {seconds(answer.elapsed_ms.intent)}
          {answer.elapsed_ms.query ? ` · 실행 ${seconds(answer.elapsed_ms.query)}` : ''}
          {answer.scanned_bytes ? ` · ${formatBytes(answer.scanned_bytes)} 읽음` : ''}
        </span>
      </button>
      <Dialog
        open={open && Boolean(spec)}
        title="이 답을 만든 과정"
        onClose={() => setOpen(false)}
        className="evidence-dialog"
      >
        {spec && (
          <div className="evidence-body">
            <p className="evidence-question">{question.question}</p>
            <ol className="pipeline">
              <Step n={1} title="해석 (Intent)" note="모델이 질문을 지식의 말로 옮긴 것">
                <dl className="intent">
                  <dt>계산</dt>
                  <dd>
                    {spec.measures.map((m) => (
                      <span key={m.label} className="intent-chip">
                        {m.label}
                        {m.metric && <code>{m.metric.split('.').slice(-1)[0]}</code>}
                        {m.divide_by && <code>÷ {m.divide_by.split('.').slice(-1)[0]}</code>}
                      </span>
                    ))}
                  </dd>
                  {spec.dimensions.length > 0 && (
                    <>
                      <dt>기준</dt>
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
                  {(spec.filters ?? []).length > 0 && (
                    <>
                      <dt>조건</dt>
                      <dd>
                        {spec.filters!.map((f) => (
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
                      <dt>기간</dt>
                      <dd>
                        {spec.period.start} ~ {spec.period.end}
                      </dd>
                    </>
                  )}
                  {(spec.used_terms ?? []).length > 0 && (
                    <>
                      <dt>쓴 지식</dt>
                      <dd>
                        {spec.used_terms!.map((t) => (
                          <span key={t} className="intent-term">
                            #{t}
                          </span>
                        ))}
                      </dd>
                    </>
                  )}
                  {spec.reason && (
                    <>
                      <dt>가정</dt>
                      <dd>{spec.reason}</dd>
                    </>
                  )}
                </dl>
              </Step>
              <Step n={2} title="QuerySpec" note="모델이 쓴 것은 여기까지: 닫힌 형식의 질의 명세">
                <details className="pipeline-json">
                  <summary>JSON 보기</summary>
                  <pre>{JSON.stringify(spec, null, 2)}</pre>
                </details>
              </Step>
              <Step
                n={3}
                title="SQL 컴파일 (AST)"
                note="모델 없이 결정적으로: 측정된 조인, 파티션, 제외 규칙, 타입"
              >
                <pre>{answer.sql_pretty || answer.sql}</pre>
              </Step>
              <Step n={4} title="실행" note="Athena, 고객 계정">
                <p className="pipeline-run">
                  {answer.rows.length}행 · {seconds(answer.elapsed_ms.query)}
                  {answer.scanned_bytes ? ` · ${formatBytes(answer.scanned_bytes)} 읽음` : ''}
                </p>
              </Step>
              <OntopStep question={question} onCompare={onCompare} />
            </ol>
          </div>
        )}
      </Dialog>
    </div>
  );
}

/** The other engine on the same question: SPARQL over the mapping, SQL by Ontop. */
function OntopStep({ question, onCompare }: { question: Question; onCompare?: () => void }) {
  const run = question.ontop;
  return (
    <li className="pipeline-step pipeline-ontop">
      <span className="pipeline-n" aria-hidden="true">
        ⇄
      </span>
      <div>
        <h5>
          Ontop으로 비교
          <small>같은 지식(R2RML)을 SPARQL로 묻고 Ontop이 SQL로 옮김</small>
        </h5>
        {!run ? (
          <button type="button" className="button button-secondary" onClick={onCompare}>
            Ontop으로도 풀어보기
          </button>
        ) : run.status === 'running' ? (
          <p className="answer-waiting">
            <Loader2 size={14} className="spin" aria-hidden="true" />
            SPARQL을 쓰고 Ontop이 SQL로 옮기는 중
          </p>
        ) : (
          <div className="ontop-result">
            <p className="ontop-verdict" data-same={String(run.same_as_answer)}>
              {run.status !== 'answered'
                ? `Ontop 경로는 답하지 못했습니다. ${run.message}`
                : run.same_as_answer
                  ? `두 엔진의 결과가 같습니다 · ${run.rows.length}행 · ${(run.elapsed_ms / 1000).toFixed(1)}초`
                  : `결과가 다릅니다 · Ontop ${run.rows.length}행`}
            </p>
            {run.sparql && (
              <details className="pipeline-json">
                <summary>SPARQL</summary>
                <pre>{run.sparql}</pre>
              </details>
            )}
            {run.sql && (
              <details className="pipeline-json">
                <summary>Ontop이 만든 SQL</summary>
                <pre>{run.sql}</pre>
              </details>
            )}
            {run.status === 'answered' && !run.same_as_answer && run.rows.length > 0 && (
              <details className="pipeline-json" open>
                <summary>Ontop 결과</summary>
                <pre>
                  {[run.columns.join('\t'), ...run.rows.slice(0, 10).map((r) => r.join('\t'))].join(
                    '\n',
                  )}
                </pre>
              </details>
            )}
          </div>
        )}
      </div>
    </li>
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

function DiscussButton({ onDiscuss }: { onDiscuss: (seed?: string) => void }) {
  return (
    <button type="button" className="answer-discuss" onClick={() => onDiscuss()}>
      <Sparkles size={13} aria-hidden="true" />
      지식 담당과 이야기하기
    </button>
  );
}

export function AnswerCard({
  question,
  canReply = false,
  replying = false,
  onReply,
  onRemember,
  onCompare,
  onOpenKnowledge,
  onDiscuss,
}: {
  question: Question;
  canReply?: boolean;
  replying?: boolean;
  onReply?: (reply: { option?: number; text?: string }) => void;
  onRemember?: (assumption: number) => void;
  onCompare?: () => void;
  onOpenKnowledge?: () => void;
  /** Opens the knowledge steward on this answer, with words to start from. */
  onDiscuss?: (seed?: string) => void;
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
            {question.knowledge_added.change_id ? '배운 용어' : '지식에 추가됨'} ·{' '}
            <strong>{question.knowledge_added.term}</strong> {question.knowledge_added.meaning}
          </span>
          <small>
            {question.knowledge_added.change_id
              ? '검토 대기 · 이 대화에서는 바로 쓰고, 반영되면 모두의 질문에 쓰입니다'
              : `지식 v${question.knowledge_added.version} · 지도에서 보기`}
          </small>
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
                        <span className="answer-assumed-actions">
                          {canReply && (
                            <button type="button" onClick={() => onRemember?.(index)}>
                              맞아요, 기억하기
                            </button>
                          )}
                          {onDiscuss && (
                            <button
                              type="button"
                              className="answer-assumed-other"
                              onClick={() => onDiscuss(`'${item.term}'은(는) 이렇게 봐야 해요: `)}
                            >
                              다르게 봐야 해요
                            </button>
                          )}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            <Evidence question={question} onCompare={onCompare} />
            {onDiscuss && <DiscussButton onDiscuss={onDiscuss} />}
          </>
        ) : (
          <p className="answer-problem">
            <AlertTriangle size={15} aria-hidden="true" />
            {question.status === 'not_answerable'
              ? question.error || '지금 지식으로는 답할 수 없습니다.'
              : `답을 만들지 못했습니다. ${question.error}`}
          </p>
        )}
        {onDiscuss &&
          question.status !== 'answered' &&
          !asking &&
          question.status !== 'running' && <DiscussButton onDiscuss={onDiscuss} />}
      </div>
    </article>
  );
}
