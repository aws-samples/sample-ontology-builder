import {
  ChartNoAxesCombined,
  ChartSpline,
  Check,
  ChevronDown,
  LoaderCircle,
  Table2,
  TriangleAlert,
} from 'lucide-react';
import { useId, useMemo, useState, type ReactNode, type UIEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { answerColumns, cellText } from '../../lib/answer-columns';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import { answerTrend, pairedTrends } from '../../lib/answer-trend';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { askedColumns } from './asked-columns';
import { CalculationResult, ReportHeading, ReportResult } from './CalculationResult';
import { exactColumns, type DrawnTable } from './drawn-tables';
import { checksOf } from './note-group';
import { REPORT_ROWS, tableFormats, withColumns } from './report-format';
import { drawnResult, HEEDED_NOTES, type PlaceState } from './report-results';
import { resultForm } from './result-form';
import type { ResultTitle } from './result-titles';
import './stored-report.css';

/** A result's number among those of its answer, the same wherever the answer names it. */
export const placeOf = (index: number) => String(index + 1).padStart(2, '0');

/** What the report draws as tables, each cell as it is written there. Two trends stand in place
 * of their tables until a reader asks for those, and so does a long one. */
export function reportTables(
  results: Question[],
  snapshot?: KnowledgeSnapshot,
  { order = results.map((q) => q.id), said = '' } = {},
): DrawnTable[] {
  const language = locale();
  const known = answerKnowledgeLanguage(snapshot, language);
  if (pairedTrends(results.map((q) => q.answer))) return [];
  return results.flatMap((question) => {
    if (!drawnResult(question)) return [];
    const answer = answerLanguage(question.answer!, snapshot, language);
    const formats = answerColumns(answer, known);
    const measureAt = formats.findIndex((f) => f.kind === 'measure');
    if (
      resultForm(answer, formats) !== 'rows' ||
      (answer.rows.length > REPORT_ROWS && answerTrend(answer, formats, measureAt))
    )
      return [];
    const all = tableFormats(answer, formats);
    const asked = askedColumns(answer, formats, [said, question.question], known);
    const shown = asked ? withColumns(answer, asked) : answer;
    const drawn = asked ? asked.map((i) => all[i]) : all;
    const exact = exactColumns(drawn, true, true);
    const rows = shown.rows.map((row) => row.map((v, i) => cellText(v, drawn[i], exact[i])));
    return [{ columns: shown.columns, rows, place: placeOf(order.indexOf(question.id)) }];
  });
}

// A programmatic scroll arrives on the next frame, when the initiating table
// may already be farther along. Never feed the old offset back into it.
const mirrored = new WeakMap<HTMLElement, number>();

/** Keep the same dates in view without coupling the horizontal scroll of
 * different measures. Leave unequal frames alone, including during resize. */
function followDates({ currentTarget, target }: UIEvent<HTMLDivElement>) {
  if (!(target instanceof HTMLElement) || !target.matches('.answer-table-wrap')) return;
  const applied = mirrored.get(target);
  mirrored.delete(target);
  if (applied === target.scrollTop) return;
  const frames = currentTarget.querySelectorAll<HTMLElement>('.answer-table-wrap');
  if (frames.length !== 2) return;
  const other = target === frames[0] ? frames[1] : frames[0];
  if (
    other.scrollTop !== target.scrollTop &&
    other.scrollHeight === target.scrollHeight &&
    other.clientHeight === target.clientHeight
  ) {
    other.scrollTop = target.scrollTop;
    mirrored.set(other, other.scrollTop);
  }
}

type Cell = { id: string; narrow: boolean };
type Laid = { key: string; column: Map<string, number>; starts: Set<string> };

/** Which of two columns each narrow result stands in. One already read keeps its own when
 * another comes in before it: it starts a row then, rather than move beside the newcomer. */
function laidOut(cells: Cell[], before?: Laid): Laid {
  const starts = new Set(before?.starts);
  const column = new Map<string, number>();
  let next = 1;
  for (const { id, narrow } of cells) {
    if (next === 2 && before?.column.get(id) === 1) starts.add(id);
    if (!narrow || starts.has(id)) next = 1;
    column.set(id, next);
    next = narrow && next === 1 ? 2 : 1;
  }
  return { key: keyOf(cells), column, starts };
}
const keyOf = (cells: Cell[]) => cells.map(({ id, narrow }) => `${id}:${narrow}`).join('|');

/** One result's number and title, with the question it was calculated for a press away, what of
 * it is to be checked where that changes how its number is read, and how far it is. */
function ResultHeading({
  id,
  place,
  text,
  asked,
  state,
  checks,
  onChecks,
}: {
  id: string;
  place: string;
  text: string;
  asked?: string;
  /** Said only while some result of the answer is still to come. */
  state?: PlaceState | 'done';
  checks: number;
  onChecks?: () => void;
}) {
  const { t } = useTranslation('agent');
  const { t: project } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const question = useId();
  return (
    <header className="report-result-head">
      <h3 id={id}>
        <span aria-hidden="true">{place}</span>
        {state && state !== 'done' ? <b>{text}</b> : text}
      </h3>
      {asked && (
        <button
          type="button"
          className="report-result-asked"
          aria-expanded={open}
          aria-controls={question}
          aria-label={t('report.question', { title: text })}
          title={t('report.question', { title: text })}
          onClick={() => setOpen(!open)}
        >
          <ChevronDown size={15} aria-hidden="true" />
        </button>
      )}
      {checks > 0 && onChecks && (
        <button
          type="button"
          className="report-result-checks"
          aria-haspopup="dialog"
          onClick={onChecks}
        >
          <TriangleAlert size={13} aria-hidden="true" />
          {project('answer.notesToCheck', { count: checks })}
        </button>
      )}
      {state && (
        <span className="report-result-state" data-state={state}>
          {state === 'done' ? (
            <Check size={13} aria-hidden="true" />
          ) : (
            <LoaderCircle size={13} className="spin" aria-hidden="true" />
          )}
          <span>{t(`report.places.${state}`)}</span>
        </span>
      )}
      {asked && (
        <p id={question} hidden={!open}>
          {asked}
        </p>
      )}
    </header>
  );
}

/**
 * The results of one answer, from when its question is taken apart to the last: one heading for
 * all, each under its own number and title. One still being worked out has its place there, a
 * line that says what it asks and how far it is, and comes in under it. Each keeps its place and
 * its nodes while others arrive and when the answer is complete; only what says what is still to
 * come goes. A single result has no report around it, and becomes the first of one where it
 * stands.
 *
 * A report is a presentation of the results. Never infer a relationship from matching
 * headings, merge equal rows or rewrite the numbers in the prose.
 */
export function StoredReport({
  results,
  snapshot,
  several = true,
  order,
  said = '',
  titles,
  waiting,
  busy = false,
  status,
  certified,
  before,
  after,
  draw,
  instead,
  onChecks,
}: {
  results: Question[];
  snapshot?: KnowledgeSnapshot;
  several?: boolean;
  /** Every result of the answer in the question's order, those not shown yet as well. */
  order?: string[];
  /** The person's question. */
  said?: string;
  /** What each is headed by (result-titles). */
  titles?: ReadonlyMap<string, ResultTitle>;
  /** Those of them that have only their place yet, and how far each is. */
  waiting?: ReadonlyMap<string, PlaceState>;
  /** Results or their explanation are still to come. */
  busy?: boolean;
  /** One line: what is still to come, then how many there are. */
  status?: string;
  certified?: ReadonlySet<string>;
  before?: ReactNode;
  after?: ReactNode;
  /** One result with all that belongs beside it; without it, its figures or rows alone. */
  draw?: (question: Question) => ReactNode;
  /** What stands in a result's place without a number or a title of its own: a choice it
   * waits for, one overview of several that came back empty, or that it may not be shown. */
  instead?: (question: Question) => ReactNode;
  onChecks?: (question: Question) => void;
}) {
  const { t } = useTranslation('agent');
  const id = useId();
  const language = locale();
  const known = useMemo(() => answerKnowledgeLanguage(snapshot, language), [snapshot, language]);
  const items = useMemo(
    () =>
      results.map((question) => {
        // Of one still to be settled nothing is told, whatever its record has already.
        const drawn = !waiting?.has(question.id) && drawnResult(question);
        const answer = drawn ? answerLanguage(question.answer!, snapshot, language) : undefined;
        const formats = answer && answerColumns(answer, known);
        const measureAt = formats?.findIndex((f) => f.kind === 'measure') ?? -1;
        const form = answer && resultForm(answer, formats!);
        const trend = form === 'rows' && Boolean(answerTrend(answer!, formats!, measureAt));
        return {
          question,
          answer,
          metric: answer?.columns[measureAt],
          figures: form === 'figure' || form === 'figures',
          narrow: Boolean(
            answer && !trend && answer.columns.length <= 2 && answer.rows.length <= 10,
          ),
          checks:
            drawn && question.answer!.notes.some(({ code }) => HEEDED_NOTES.has(code))
              ? checksOf(question.answer).length
              : 0,
          said: [said, question.question],
        };
      }),
    [results, waiting, said, snapshot, known, language],
  );
  const paired =
    several && pairedTrends(results.map((q) => (waiting?.has(q.id) ? null : q.answer)));
  const [table, setTable] = useState(false);
  // Rows already in use when a second trend joins them stay: both are shown as tables then.
  const [used, setUsed] = useState(false);
  const [wasPaired, setWasPaired] = useState(paired);
  if (paired !== wasPaired) {
    setWasPaired(paired);
    setTable(paired && used);
  }
  const cursor = useState<number | null>(null);
  const [at, setAt] = cursor;
  const charts = paired && !table;
  const cells = items.map(({ question, narrow }) => ({
    id: question.id,
    narrow: narrow || paired,
  }));
  const [laid, setLaid] = useState(() => laidOut(cells));
  if (laid.key !== keyOf(cells)) setLaid(laidOut(cells, laid));
  // A reader writing in a card (what it was missing, a fix) goes on there when a second
  // calculation turns it into the first of a report.
  const [writing, setWriting] = useState<string | null>(null);
  const [kept, setKept] = useState<string | null>(null);
  const [wasSeveral, setWasSeveral] = useState(several);
  if (several !== wasSeveral) {
    setWasSeveral(several);
    setKept(several ? writing : null);
  }
  const headed = (question: Question) => titles?.get(question.id)?.text ?? question.question;
  const place = (question: Question, fallback: number) => {
    const known = order?.indexOf(question.id) ?? -1;
    return placeOf(known < 0 ? fallback : known);
  };
  const views = useMemo(
    () =>
      items.map(({ said }, index) => ({
        paired: paired ? (charts ? ('trends' as const) : ('tables' as const)) : undefined,
        cursor,
        labelledBy: `${id}-${index}`,
        said,
      })),
    // The cursor is a state's own pair: it is a new one whenever the date changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, paired, charts, id, at],
  );
  return (
    <div
      className={several ? 'answer-report stored-report' : 'calculation-results-inline'}
      role={several ? 'region' : undefined}
      aria-label={several ? t('report.title') : undefined}
      data-paired={paired || undefined}
    >
      {several && (
        <div className="report-toolbar">
          <span>
            <ChartNoAxesCombined aria-hidden size={18} />
            {t('report.title')}
          </span>
          {status && (
            <span className="report-status" role="status" data-busy={busy || undefined}>
              {/* Each place still to be filled turns its own. */}
              {busy && !waiting?.size && (
                <LoaderCircle size={13} className="spin" aria-hidden="true" />
              )}
              {status}
            </span>
          )}
          {paired && (
            <div role="group" aria-label={t('report.title')} className="report-switch">
              <button
                type="button"
                aria-pressed={!table}
                aria-controls={id}
                onClick={() => setTable(false)}
              >
                <ChartSpline size={14} aria-hidden />
                {t('report.trends')}
              </button>
              <button
                type="button"
                aria-pressed={table}
                aria-controls={id}
                onClick={() => {
                  setAt(null);
                  setTable(true);
                }}
              >
                <Table2 size={14} aria-hidden />
                {t('report.table')}
              </button>
            </div>
          )}
        </div>
      )}
      <div
        className={several ? 'stored-report-grid agent-results' : 'agent-results'}
        id={id}
        onScrollCapture={(event) => {
          if (!paired && !used && (event.target as HTMLElement).matches?.('.answer-table-wrap'))
            setUsed(true);
          if (paired && table) followDates(event);
        }}
        onPointerDownCapture={(event) => {
          if (!used && (event.target as HTMLElement).closest('.answer-table-wrap')) setUsed(true);
        }}
        onFocus={(event) => {
          if (several || !event.target.matches('input, textarea, select, dialog *')) return;
          setWriting(
            event.target.closest<HTMLElement>('[data-result-id]')?.dataset.resultId ?? null,
          );
        }}
        onBlur={(event) => {
          if (writing) setWriting(null);
          // A tap selects a point before the other plot blurs. Clear the shared
          // date only when focus leaves this pair, including for another report.
          if (charts && !event.currentTarget.contains(event.relatedTarget)) setAt(null);
        }}
      >
        {before}
        {items.map(({ question, answer, metric, figures, narrow, checks }, index) => {
          const waits = several ? waiting?.get(question.id) : undefined;
          const other = several && !waits && instead?.(question);
          if (other)
            return (
              <div
                key={question.id}
                className="stored-report-result agent-result"
                data-result-id={question.id}
                data-wide
              >
                {other}
              </div>
            );
          const text = headed(question);
          const ambiguous =
            paired && results.some((q) => q.id !== question.id && headed(q).trim() === text.trim());
          const named =
            paired && metric && (!text.includes(metric) || (ambiguous && text.trim() !== metric))
              ? [text, metric].filter(Boolean).join(' · ')
              : text;
          return (
            <section
              key={question.id}
              className={[
                several && 'stored-report-result',
                'agent-result',
                several && figures && 'report-figures',
              ]
                .filter(Boolean)
                .join(' ')}
              // Only what can be read is what a reader is kept at (Conversation).
              data-result-id={waits ? undefined : question.id}
              data-place={waits && question.id}
              data-certified-result={certified?.has(question.id) || undefined}
              data-wide={(several && !paired && !narrow) || undefined}
              data-start={laid.starts.has(question.id) || undefined}
              data-long={(answer && answer.rows.length > REPORT_ROWS) || undefined}
              aria-labelledby={several ? `${id}-${index}` : undefined}
            >
              {several && (
                <ResultHeading
                  id={`${id}-${index}`}
                  place={place(question, index)}
                  text={named}
                  asked={titles?.get(question.id)?.asked}
                  state={waits ?? (waiting?.size ? 'done' : undefined)}
                  checks={checks}
                  onChecks={onChecks && (() => onChecks(question))}
                />
              )}
              {!waits && (
                <ReportHeading.Provider value={several}>
                  <ReportResult.Provider
                    value={several && answer && kept !== question.id ? views[index] : null}
                  >
                    {draw
                      ? draw(question)
                      : answer && <CalculationResult answer={answer} snapshot={known} />}
                  </ReportResult.Provider>
                </ReportHeading.Provider>
              )}
            </section>
          );
        })}
      </div>
      {charts && (
        <span className="visually-hidden" aria-live="polite" aria-atomic="true">
          {at !== null &&
            items
              .map(({ answer }) => {
                if (!answer || !answer.rows[at]) return '';
                const formats = tableFormats(answer, answerColumns(answer, known));
                return answer.rows[at]
                  .map(
                    (value, i) =>
                      answer.columns[i] +
                      ' ' +
                      cellText(value, formats[i], formats[i].decimals == null),
                  )
                  .join(' ');
              })
              .join(', ')}
        </span>
      )}
      {after}
    </div>
  );
}
