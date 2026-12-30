import { ChevronRight, TriangleAlert } from 'lucide-react';
import { useId, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import type { LiveTurn } from '../../lib/agentProgress';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import type { AnswerTrace } from '../source/knowledge-search';
import type { Exchange } from './agent-thread';
import { DiscussButton } from './AnswerCard';
import { ExplorerContent, ExplorerFrame, type AnswerExplorerTab } from './AnswerExplorer';
import { AnswerFeedback } from './AnswerFeedback';
import { AnswerFix } from './AnswerFix';
import { NoteList } from './AnswerNotes';
import { checksOf } from './note-group';
import type { AnswerProgress } from './ProgressTimeline';
import { severalResults, shownResults, stillToCome } from './report-results';
import { resultTitles } from './result-titles';
import { placeOf } from './StoredReport';
import { useAnswerKnowledge } from './useAnswerKnowledge';
import type { ResultsView } from './useThreadScreen';
import './results-explorer.css';

// More results than this are picked from a menu: their names no longer fit over what is read.
const MOST_CHIPS = 4;

/** One result of an answer, with the number and the title it has in the answer's report. */
export type ResultItem = { question: Question; place: string; title: string };

/** What the desk reads of `exchange`: these results of its answer, as its report heads them. */
export function useResultItems(
  exchange: Exchange | undefined,
  results: Question[] | undefined,
  live: LiveTurn | undefined,
  held: boolean,
  snapshot: KnowledgeSnapshot | undefined,
): { items: ResultItem[]; alone: boolean; settled: boolean } | undefined {
  const language = locale();
  if (!exchange || !results) return undefined;
  const { listed, order, shown } = shownResults(exchange, live, held);
  const titles = resultTitles(listed, exchange.question.question, snapshot, language);
  return {
    alone: !severalResults(exchange, live),
    settled: stillToCome(exchange, live, shown) === null,
    items: results.map((result) => ({
      question: result,
      place: placeOf(order.indexOf(result.id)),
      title: titles.get(result.id)?.text ?? result.question,
    })),
  };
}

/** Where a result was asked to open; absent, it stays as its reader left it. */
type Opening = { tab: AnswerExplorerTab; row: number | null; opening: number };

type Shared = {
  projectId: string;
  /** The project's knowledge now. */
  snapshot?: KnowledgeSnapshot;
  accessEpoch: symbol;
  progress?: AnswerProgress;
  canEdit: boolean;
  onAsk: (text: string) => void;
  onOpenKnowledge: (trace?: AnswerTrace) => void;
  onCompare: (id: string) => void;
  onVerify: (id: string) => void;
  onDiscuss: (question: Question) => void;
};

/**
 * The results of one answer on the desk, one at a time: which of them, over what is read of
 * it. Those already looked at stay as they were left (their tab, the row picked, what is
 * being written) while another is read; one its reader may no longer see goes at once, with
 * all of it, and no other takes its place by itself.
 */
export function ResultsExplorer({
  items,
  alone = false,
  settled,
  current,
  view,
  opened,
  checksFrom,
  opener,
  onShow,
  onShowChecks,
  onClose,
  ...shared
}: Shared & {
  items: ResultItem[];
  /** The answer has this one result, read while its explanation is still written: there is
   * none to pick, and the desk is headed as it is for an answer of one calculation. */
  alone?: boolean;
  /** All of the answer's results are in: only then is it said how many there are. */
  settled: boolean;
  current?: string;
  view: ResultsView;
  /** Where the desk was opened last, and how many times. */
  opened: Opening;
  opener: RefObject<HTMLElement | null>;
  /** The result whose checks were asked for. */
  checksFrom?: string;
  onShow: (id: string) => void;
  onShowChecks: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation('agent');
  const { t: project } = useTranslation('project');
  const checks = items.reduce((n, { question }) => n + checksOf(question.answer).length, 0);
  const here = items.some(({ question }) => question.id === current);
  // Each stays drawn once looked at, with where it was opened.
  const [read, setRead] = useState<ReadonlyMap<string, Opening | null>>(new Map());
  const asked = opened.row !== null || opened.tab !== 'explore' ? opened : null;
  const [seen, setSeen] = useState({ current: '', opening: -1 });
  if (current && here && (seen.current !== current || seen.opening !== opened.opening)) {
    const opening = seen.opening !== opened.opening;
    setSeen({ current, opening: opened.opening });
    // A row or a tab it was opened on is that result's: another is read from its start.
    if (!read.has(current) || (opening && asked))
      setRead(new Map(read).set(current, opening ? asked : null));
  }
  const checking = view === 'checks' && checks > 0;
  const pages = useRef<HTMLDivElement>(null);
  const led = useRef(false);
  useLayoutEffect(() => {
    if (!led.current || checking) return;
    led.current = false;
    pages.current?.querySelector<HTMLElement>('.results-page:not([hidden])')?.focus();
  });
  return (
    <ExplorerFrame
      kicker={project('explorer.title')}
      title={
        alone && here
          ? items[0].question.question
          : settled
            ? t('results.tables', { count: items.length })
            : t('results.open')
      }
      opening={opened.opening}
      opener={opener}
      onClose={onClose}
    >
      {!(alone && here) && (
        <div className="results-bar">
          {items.length <= MOST_CHIPS && (
            <div className="results-chips" role="group" aria-label={t('results.pick')}>
              {items.map(({ question, place, title }) => (
                <button
                  key={question.id}
                  type="button"
                  title={title}
                  aria-pressed={!checking && question.id === current}
                  onClick={() => onShow(question.id)}
                >
                  <span>{place}</span> <span>{title}</span>
                </button>
              ))}
            </div>
          )}
          <select
            className="results-select"
            data-only={items.length > MOST_CHIPS || undefined}
            aria-label={t('results.pick')}
            value={here && !checking ? current : ''}
            onChange={(event) => onShow(event.target.value)}
          >
            {(!here || checking) && (
              <option value="" disabled>
                {t('results.pick')}
              </option>
            )}
            {items.map(({ question, place, title }) => (
              <option key={question.id} value={question.id}>
                {place} · {title}
              </option>
            ))}
          </select>
          {checks > 0 && (
            <button
              type="button"
              className="results-checks"
              aria-pressed={checking}
              onClick={onShowChecks}
            >
              <TriangleAlert size={14} aria-hidden="true" />
              {project('answer.notesToCheck', { count: checks })}
            </button>
          )}
        </div>
      )}
      {!here && !checking && (
        <p className="results-gone" role="status">
          {t('results.gone')}
        </p>
      )}
      <div className="results-pages" ref={pages}>
        {checking && (
          <ResultChecks
            items={items}
            from={checksFrom}
            opening={opened.opening}
            onShow={(id) => {
              // The button goes with the list: the focus goes on to what it led to.
              led.current = true;
              onShow(id);
            }}
          />
        )}
        {items.map((item) => {
          const { question } = item;
          if (!read.has(question.id)) return null;
          return (
            <div
              key={question.id}
              className="answer-explorer-page results-page"
              tabIndex={-1}
              data-result={question.id}
              hidden={checking || question.id !== current}
            >
              <ResultPage item={item} opened={read.get(question.id) ?? undefined} {...shared} />
            </div>
          );
        })}
      </div>
    </ExplorerFrame>
  );
}

/** What each result says is to be checked, under its own title, and the way to it. */
function ResultChecks({
  items,
  from,
  opening,
  onShow,
}: {
  items: ResultItem[];
  from?: string;
  opening: number;
  onShow: (id: string) => void;
}) {
  const { t } = useTranslation('agent');
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const start = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (box.current && start.current)
      box.current.scrollTop = start.current.offsetTop - box.current.offsetTop;
  }, [from, opening]);
  return (
    <div
      ref={box}
      className="answer-explorer-body results-notes"
      role="region"
      aria-label={t('results.checked')}
      tabIndex={0}
    >
      {items.map(({ question, place, title }) => {
        const checks = checksOf(question.answer);
        if (!checks.length) return null;
        return (
          <section
            key={question.id}
            ref={question.id === from ? start : undefined}
            data-result={question.id}
            aria-labelledby={`${id}-${question.id}`}
          >
            <header>
              <h3 id={`${id}-${question.id}`}>
                <span>{place}</span> {title}
              </h3>
              <button type="button" onClick={() => onShow(question.id)}>
                {t('results.show')}
                <ChevronRight size={14} aria-hidden="true" />
              </button>
            </header>
            <NoteList notes={checks} />
          </section>
        );
      })}
    </div>
  );
}

function ResultPage({
  item: { question, title },
  opened,
  projectId,
  snapshot,
  accessEpoch,
  progress,
  canEdit,
  onAsk,
  onOpenKnowledge,
  onCompare,
  onVerify,
  onDiscuss,
}: Shared & { item: ResultItem; opened?: Opening }) {
  const { t } = useTranslation('agent');
  const [row, setRow] = useState<HTMLDivElement | null>(null);
  const knowledge = useAnswerKnowledge({
    projectId,
    question,
    current: snapshot,
    open: true,
    accessEpoch,
  });
  return (
    <>
      <ExplorerContent
        question={question}
        projectId={projectId}
        {...knowledge}
        initialTab={opened?.tab}
        initialRow={opened?.row}
        opening={opened?.opening}
        progress={progress}
        onAsk={onAsk}
        onOpenKnowledge={onOpenKnowledge}
        onCompare={() => onCompare(question.id)}
        onVerify={canEdit ? () => onVerify(question.id) : undefined}
        inline
        intro={
          title !== question.question && (
            <details className="results-question">
              <summary>
                {t('report.question', { title })}
                <ChevronRight size={13} aria-hidden="true" />
              </summary>
              <p>{question.question}</p>
            </details>
          )
        }
        tools={
          <span className="results-actions">
            <AnswerFeedback question={question} row={row} />
            {canEdit && snapshot && question.answer?.sql && (
              <AnswerFix question={question} snapshot={snapshot} />
            )}
            <DiscussButton onDiscuss={() => onDiscuss(question)} />
          </span>
        }
      />
      <div className="answer-feedback-row results-feedback" ref={setRow} />
    </>
  );
}
