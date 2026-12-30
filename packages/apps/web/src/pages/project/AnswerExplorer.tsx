import { Box, Code2, Download, GitBranch, GripVertical, Waypoints, X } from 'lucide-react';
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from 'react';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { TabList, panelId, tabId } from '../../components/Tabs';
import { answerBasis } from '../../lib/answer-basis';
import { answerColumns, cellText } from '../../lib/answer-columns';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import { locale } from '../../i18n';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { measuresOf, type Question } from '../../lib/questions';
import type { DocumentPassage } from '../../lib/agentChat';
import type { AnswerTrace } from '../source/knowledge-search';
import { SaveReference } from '../evaluation/SaveReference';
import { AnswerData, AnswerNextQuestions, downloadAnswerCsv } from './AnswerData';
import type { MapSelection } from './AnswerMap';
import { AnswerBoard } from './AnswerBoard';
import { AnswerSourceDiagram } from './AnswerSourceDiagram';
import { AnswerReason } from './AnswerReason';
import { AnswerDrilldown, type ExploreView } from './AnswerDrilldown';
import { boardValues, type BoardValue } from './answer-board';
import { CalculationAvailability, recountNote } from './CalculationAvailability';
import { AnswerPopulation } from './AnswerPopulation';
import { answerMap } from './answer-map';
import { AnswerProcess } from './AnswerProcess';
import { AnswerBasisContent } from './AnswerBasisDialog';
import { hasAnswerDetails } from './answer-details';
import { VerifyAnswer } from './AnswerVerification';
import { SqlDialog, SqlText } from './SqlDialog';
import { ReviewLoading } from './ReviewLoading';
import { AnswerDocumentEvidence } from './AnswerDocumentEvidence';
import { ProgressSection, type AnswerProgress } from './ProgressTimeline';
import './answer-explorer.css';
import { AnswerAssumptions } from './AnswerAssumptions';

export const ANSWER_EXPLORER_TABS = ['explore', 'process', 'basis'] as const;
export type AnswerExplorerTab = (typeof ANSWER_EXPLORER_TABS)[number];

type Props = {
  question: Question;
  /** The tab it opens on; each opening (see `opening`) starts there again. */
  initialTab?: AnswerExplorerTab;
  /** Counts the openings, so opening it again while open starts over and takes the focus. */
  opening?: number;
  /** The original returned row selected in the conversation. */
  initialRow?: number | null;
  projectId?: string;
  documentPassages?: DocumentPassage[];
  snapshot?: KnowledgeSnapshot;
  knowledgeLoading?: boolean;
  knowledgeFailed?: boolean;
  onRetryKnowledge?: () => void;
  open: boolean;
  onClose: () => void;
  onAsk?: (text: string) => void;
  onCompare?: () => void;
  onVerify?: () => void;
  onOpenKnowledge?: (trace?: AnswerTrace) => void;
  /** The turn that made this answer: how it went heads the process tab (a document
   * answer's evidence), folded unless the desk opened on the process tab. */
  progress?: AnswerProgress;
  /** What was pressed to open it, which has the focus back once it is put away. */
  opener?: RefObject<HTMLElement | null>;
};

export function AnswerExplorer(props: Props) {
  const documentAnswer =
    props.question.status === 'chat' &&
    Boolean(props.documentPassages?.length) &&
    Boolean(props.question.answer?.message) &&
    !props.question.withheld &&
    !props.question.cancel_requested;
  if (!props.open || (!hasAnswerDetails(props.question) && !documentAnswer)) return null;
  return <Explorer {...props} />;
}

/** One answer on the desk. */
function Explorer(props: Props) {
  const { t } = useTranslation('project');
  return (
    <ExplorerFrame
      kicker={t('explorer.title')}
      title={props.question.question}
      opening={props.opening}
      opener={props.opener}
      onClose={props.onClose}
    >
      {props.question.status === 'chat' && props.documentPassages?.length ? (
        <AnswerDocumentEvidence
          key={props.question.id}
          question={props.question}
          passages={props.documentPassages}
          projectId={props.projectId}
          progress={
            props.progress && {
              ...props.progress,
              defaultOpen: props.initialTab === 'process',
              opening: props.opening,
            }
          }
        />
      ) : (
        <div className="answer-explorer-page">
          <ExplorerContent key={props.question.id} {...props} />
        </div>
      )}
    </ExplorerFrame>
  );
}

/** In a window this narrow the desk covers the conversation (answer-explorer.css). */
export const DESK_COVERS_PX = 600;

/**
 * A nonmodal desk: the conversation and other answers stay usable beside it (over it on a
 * phone). Its heading and the button that puts it away stay in sight whatever is read in it,
 * so one press, or Escape, always goes back to where the reader was.
 */
export function ExplorerFrame({
  kicker,
  title,
  opening,
  opener: pressed,
  onClose,
  children,
}: {
  kicker: ReactNode;
  title: ReactNode;
  opening?: number;
  opener?: RefObject<HTMLElement | null>;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation('project');
  const { t: common } = useTranslation();
  const [width, setWidth] = useState(560);
  const [viewport, setViewport] = useState(() => window.innerWidth);
  const mobile = viewport <= DESK_COVERS_PX;
  const host = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const drag = useRef<{ x: number; width: number } | null>(null);
  const close = useRef(onClose);
  useLayoutEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useEffect(() => {
    const resized = () => setViewport(window.innerWidth);
    window.addEventListener('resize', resized);
    return () => window.removeEventListener('resize', resized);
  }, []);
  const bounds = () => {
    const viewport = window.innerWidth;
    const sidebar =
      document.querySelector('.conversation-sidebar')?.getBoundingClientRect().width ?? 0;
    return {
      min: Math.min(420, viewport - 24),
      max: Math.max(420, viewport >= 1280 ? viewport - sidebar - 412 : viewport - 24),
    };
  };
  const resize = (value: number) => {
    const { min, max } = bounds();
    setWidth(Math.round(Math.min(max, Math.max(min, value))));
  };
  // Each opening takes the focus and remembers what to give it back to when put away.
  const opener = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    // A press gives a button the focus in some browsers only: what was pressed comes first. A
    // row of a table takes none itself, but the table it is in does.
    const from = (pressed?.current ?? document.activeElement)?.closest<HTMLElement>(
      'button, summary, a, input, select, textarea, [tabindex]',
    );
    if (from && !host.current?.contains(from)) opener.current = from;
    heading.current?.focus({ preventScroll: true });
  }, [opening, pressed]);
  useLayoutEffect(
    () => () => {
      if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
    },
    [],
  );
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (
        event.key !== 'Escape' ||
        event.defaultPrevented ||
        document.querySelector('dialog[open]')
      )
        return;
      const active = document.activeElement;
      if (!active || active === document.body || host.current?.contains(active)) {
        event.preventDefault();
        close.current();
      }
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);
  const id = useId();
  return (
    <aside
      ref={host}
      className="answer-explorer"
      // Words pressed in it keep the focus here, so that Escape still puts it away.
      tabIndex={-1}
      role={mobile ? 'dialog' : undefined}
      aria-modal={mobile || undefined}
      aria-labelledby={id}
      style={{ '--answer-explorer-width': `${width}px` } as CSSProperties}
      onKeyDown={(event) => {
        if (!mobile || event.key !== 'Tab' || document.querySelector('dialog[open]')) return;
        const controls = [
          ...event.currentTarget.querySelectorAll<HTMLElement>(
            'button:not(:disabled), a[href], input, select, textarea, summary, [tabindex="0"]',
          ),
        ].filter((element) => element.getClientRects().length > 0);
        const first = controls[0],
          last = controls.at(-1);
        if (
          event.shiftKey &&
          (document.activeElement === first || document.activeElement === heading.current)
        ) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }}
    >
      <div
        className="answer-explorer-resize"
        role="separator"
        tabIndex={0}
        aria-label={t('explorer.resize')}
        aria-orientation="vertical"
        aria-valuemin={bounds().min}
        aria-valuemax={bounds().max}
        aria-valuenow={Math.min(width, bounds().max)}
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          event.preventDefault();
          event.currentTarget.focus();
          event.currentTarget.setPointerCapture(event.pointerId);
          drag.current = { x: event.clientX, width: host.current!.getBoundingClientRect().width };
        }}
        onPointerMove={(event) => {
          if (drag.current) resize(drag.current.width + drag.current.x - event.clientX);
        }}
        onPointerUp={(event) => {
          drag.current = null;
          event.currentTarget.releasePointerCapture(event.pointerId);
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
        onKeyDown={(event) => {
          if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
          event.preventDefault();
          const current = host.current?.getBoundingClientRect().width ?? width;
          resize(
            event.key === 'Home'
              ? bounds().min
              : event.key === 'End'
                ? bounds().max
                : current + (event.key === 'ArrowLeft' ? 32 : -32),
          );
        }}
      >
        <GripVertical size={15} aria-hidden="true" />
      </div>
      <header className="answer-explorer-header">
        <div>
          <span>
            <GitBranch size={16} />
            {kicker}
          </span>
          <h2 ref={heading} tabIndex={-1} id={id}>
            {title}
          </h2>
        </div>
        <button type="button" className="answer-explorer-close" onClick={onClose}>
          {common('close')}
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      {children}
    </aside>
  );
}

/** What scrolls what a tab shows: its own box, or in a low window the page around it. */
const scrollers = (body: HTMLElement | null) => [body, body?.parentElement];

/** An answer's details, read by its tabs: what it says, how it was reached, what it stands on.
 * `inline`: its SQL is read here too, not in a window over it. */
export function ExplorerContent({
  question: recordedQuestion,
  initialTab = 'explore',
  initialRow,
  opening = 0,
  snapshot: recordedSnapshot,
  onAsk,
  onCompare,
  onVerify,
  onOpenKnowledge,
  knowledgeLoading,
  knowledgeFailed,
  onRetryKnowledge,
  progress,
  inline = false,
  intro,
  tools,
}: Omit<Props, 'open' | 'onClose' | 'opener'> & {
  inline?: boolean;
  /** Said before what each tab shows. */
  intro?: ReactNode;
  /** What else can be done with this answer, after its own tools. */
  tools?: ReactNode;
}) {
  const { t } = useTranslation('project');
  const language = locale();
  const snapshot = useMemo(
    () => answerKnowledgeLanguage(recordedSnapshot, language),
    [recordedSnapshot, language],
  );
  const question = useMemo(
    () => ({
      ...recordedQuestion,
      answer: answerLanguage(recordedQuestion.answer!, recordedSnapshot, language),
    }),
    [recordedQuestion, recordedSnapshot, language],
  );
  const [tab, setTab] = useState<AnswerExplorerTab>(initialTab);
  const [selected, setSelected] = useState<MapSelection>(null);
  const [row, setRow] = useState<number | null>(() =>
    initialRow != null &&
    Number.isInteger(initialRow) &&
    initialRow >= 0 &&
    initialRow < question.answer!.rows.length
      ? initialRow
      : null,
  );
  const [pickedValue, setPickedValue] = useState<BoardValue | null>(null);
  const validInitialRow =
    initialRow != null &&
    Number.isInteger(initialRow) &&
    initialRow >= 0 &&
    initialRow < question.answer!.rows.length;
  const [trail, setTrail] = useState<ExploreView[]>(() =>
    validInitialRow ? ['overview', 'result'] : ['overview'],
  );
  const [direction, setDirection] = useState(1);
  const openers = useRef<(HTMLElement | null)[]>([]);
  // The query is read from its start, and the tab goes on where it was left for it.
  const body = useRef<HTMLDivElement>(null);
  const left = useRef<number[]>([]);
  useLayoutEffect(() => {
    openers.current = [];
    if (initialRow != null) left.current = [0, 0];
  }, [initialTab, initialRow, opening]);
  const view = trail.at(-1)!;
  const openView = (next: ExploreView) => {
    if (next === view) return;
    openers.current.push(
      document.activeElement instanceof HTMLElement ? document.activeElement : null,
    );
    setDirection(1);
    setTrail((current) => [...current, next]);
  };
  const back = () => {
    const opener = openers.current.pop();
    setDirection(-1);
    setTrail((current) => (current.length > 1 ? current.slice(0, -1) : ['overview']));
    requestAnimationFrame(() => opener?.isConnected && opener.focus({ preventScroll: true }));
  };
  const [sqlOpen, setSqlOpen] = useState(false);
  const [basisModel, setBasisModel] = useState(false);
  const [lastOpening, setLastOpening] = useState(`${initialTab}:${opening}`);
  if (lastOpening !== `${initialTab}:${opening}`) {
    setLastOpening(`${initialTab}:${opening}`);
    setTab(initialTab);
    setRow(
      initialRow != null &&
        Number.isInteger(initialRow) &&
        initialRow >= 0 &&
        initialRow < question.answer!.rows.length
        ? initialRow
        : null,
    );
    setPickedValue(null);
    setSelected(null);
    setTrail(validInitialRow ? ['overview', 'result'] : ['overview']);
    // Asked for one of its rows, that is what it shows, not the query read before.
    if (initialRow != null) setSqlOpen(false);
    else setBasisModel(false);
  }
  const showingModel = tab === 'basis' && basisModel;
  const ids = useId();
  const answer = question.answer!;
  const map = useMemo(() => answerMap(answer, snapshot), [answer, snapshot]);
  const recordedAnswer = useMemo(() => ({ ...answer, spec: map.spec }), [answer, map.spec]);
  const singleResult = boardValues(recordedAnswer, map.snapshot).values.length === 1;
  const basis = answerBasis(recordedAnswer, map.snapshot);
  const formats = answerColumns(recordedAnswer, map.snapshot);
  const rowTargets = map.nodes.filter((item) => item.field && item.dimensionIndex === 0);
  const node =
    selected?.kind === 'node'
      ? map.nodes.find((n) => n.id === selected.id)
      : row !== null && rowTargets.length === 1
        ? rowTargets[0]
        : undefined;
  const edge = selected?.kind === 'edge' ? map.edges.find((e) => e.id === selected.id) : undefined;
  const selectedCells = row !== null ? answer.rows[row] : undefined;
  const isMeasureSelection = pickedValue?.id.startsWith('measure:');
  const rowText = selectedCells
    ?.flatMap((value, index) =>
      isMeasureSelection && index !== pickedValue?.column
        ? []
        : [`${answer.columns[index]}: ${cellText(value, formats[index], true)}`],
    )
    .join(' · ');
  const periods = [
    ...new Set(
      answer.read?.periods.map((p) => [p.start, p.end].filter(Boolean).join(' ~ ')).filter(Boolean),
    ),
  ];
  const sql = answer.sql_pretty || answer.sql || '';
  const sqlShown = inline && sqlOpen && sql !== '';
  const toggleSql = () => {
    if (!sqlShown) left.current = scrollers(body.current).map((box) => box?.scrollTop ?? 0);
    setSqlOpen(!sqlShown);
  };
  useLayoutEffect(() => {
    if (!inline || !left.current.length) return;
    scrollers(body.current).forEach((box, i) => {
      if (box) box.scrollTop = sqlShown ? 0 : left.current[i];
    });
  }, [inline, sqlShown]);
  const openGraph = () =>
    onOpenKnowledge?.({
      title: question.question,
      tables: node ? [node.table] : (basis.read?.tables.map((table) => table.id) ?? []),
      terms: basis.terms.map((term) => term.term),
    });
  const inspector =
    node || edge ? (
      <section className="answer-map-inspector" aria-label={t('explorer.selection')}>
        <div className="board-selection-detail">
          <AnswerSourceDiagram
            node={node}
            edge={edge}
            nodes={map.nodes}
            edges={map.edges}
            answer={recordedAnswer}
            snapshot={map.snapshot}
            onSelect={(id) => setSelected({ kind: 'node', id })}
          />
          <details>
            <summary>{t('explorer.record')}</summary>
            <code>{node ? [node.table, node.field].filter(Boolean).join('.') : edge?.record}</code>
          </details>
          {onOpenKnowledge && (
            <button type="button" className="answer-explorer-link" onClick={openGraph}>
              {t('desk.basis.openGraph')}
            </button>
          )}
        </div>
      </section>
    ) : null;
  const selectedFigure =
    pickedValue ??
    boardValues(recordedAnswer, map.snapshot).values.find((value) => value.row === row);
  const viewTitles: Record<ExploreView, string> = {
    overview: t('explorer.explore'),
    result: t('explorer.selectedResult'),
    knowledge: t('explorer.definition'),
    data: t('basis.result'),
    context: t('explorer.board.resultBasis'),
    evidence: t('explorer.evidence'),
    derived: t('explorer.derived'),
    next: t('details.next'),
  };
  return (
    <>
      <div className="answer-explorer-meta">
        <span>{t('evidence.version', { version: answer.knowledge_version })}</span>
        {periods.map((period) => (
          <span key={period}>{period}</span>
        ))}
      </div>
      <TabList
        className={`answer-explorer-tabs${sqlShown ? ' answer-explorer-tabs-aside' : ''}`}
        label={t('explorer.title')}
        idBase={ids}
        tabs={ANSWER_EXPLORER_TABS}
        value={tab}
        onChange={(next) => {
          if (next !== tab) left.current = [0, 0];
          setSqlOpen(false);
          setTab(next);
          if (next === 'explore') {
            setTrail(['overview']);
            openers.current = [];
          }
        }}
        render={(key) => t(key === 'explore' ? 'explorer.explore' : `details.tabs.${key}`)}
      />
      <div
        ref={body}
        className="answer-explorer-body"
        data-drilldown={(tab === 'explore' && !sqlShown) || undefined}
        role="tabpanel"
        id={panelId(ids, tab)}
        aria-labelledby={tabId(ids, tab)}
      >
        {intro}
        {sqlShown && (
          <section className="answer-explorer-sql" aria-label="SQL">
            <h3>SQL</h3>
            <SqlText sql={sql} />
          </section>
        )}
        {tab === 'explore' && !sqlShown && (
          <>
            {knowledgeLoading && <ReviewLoading compact label={t('explorer.loadingDefinitions')} />}
            {knowledgeFailed && (
              <p className="answer-map-note" role="status">
                {t('explorer.versionUnavailable')}{' '}
                <button type="button" className="answer-explorer-link" onClick={onRetryKnowledge}>
                  {t('page.refreshRetry')}
                </button>
              </p>
            )}
            <AnswerDrilldown
              view={view}
              direction={direction}
              backLabel={viewTitles[trail.at(-2) ?? 'overview']}
              onBack={back}
              actions={
                <>
                  <button
                    type="button"
                    aria-current={view === 'context' ? 'page' : undefined}
                    onClick={() => openView('context')}
                  >
                    {t('explorer.board.resultBasis')}
                  </button>
                  {answer.evidence?.length ? (
                    <button
                      type="button"
                      aria-current={view === 'evidence' ? 'page' : undefined}
                      onClick={() => openView('evidence')}
                    >
                      {t('explorer.evidence')}
                    </button>
                  ) : null}
                  {map.spec?.measures.some((measure) => measure.derive) && (
                    <button
                      type="button"
                      aria-current={view === 'derived' ? 'page' : undefined}
                      onClick={() => openView('derived')}
                    >
                      {t('explorer.derived')}
                    </button>
                  )}
                  {onAsk && (
                    <button
                      type="button"
                      aria-current={view === 'next' ? 'page' : undefined}
                      onClick={() => openView('next')}
                    >
                      {t('details.next')}
                    </button>
                  )}
                </>
              }
              pages={[
                {
                  id: 'overview',
                  title: viewTitles.overview,
                  content: (
                    <div className="answer-drill-overview">
                      {(!singleResult || !recountNote(answer)) && (
                        <CalculationAvailability answer={answer} />
                      )}
                      <AnswerAssumptions answer={answer} />
                      <AnswerPopulation answer={answer} snapshot={map.snapshot} />
                      <AnswerBoard
                        answer={recordedAnswer}
                        snapshot={map.snapshot}
                        nodes={map.nodes}
                        edges={map.edges}
                        selected={selected}
                        selectedRow={row}
                        selectedValue={pickedValue?.id ?? null}
                        onSelect={(next) => {
                          setRow(null);
                          setPickedValue(null);
                          setSelected(next);
                          if (next) openView('knowledge');
                        }}
                        onSelectValue={(value) => {
                          setRow(value.row);
                          setPickedValue(value);
                          const index = map.spec?.dimensions.findIndex((dimension) =>
                            answer.columns.includes(dimension.label),
                          );
                          const targets = map.nodes.filter(
                            (n) => n.field && n.dimensionIndex === index,
                          );
                          const sources = map.nodes.filter((n) =>
                            n.measures.includes(answer.columns[value.column]),
                          );
                          const target =
                            targets.length === 1
                              ? targets[0]
                              : sources.length === 1
                                ? sources[0]
                                : undefined;
                          setSelected(target ? { kind: 'node', id: target.id } : null);
                          openView('result');
                        }}
                        onOpenData={() => openView('data')}
                        onClearValue={() => {
                          setRow(null);
                          setPickedValue(null);
                          setSelected(null);
                        }}
                      />
                      {!map.snapshot && snapshot && !knowledgeLoading && !knowledgeFailed && (
                        <p className="answer-map-note">{t('explorer.versionUnavailable')}</p>
                      )}
                      <VerifyAnswer
                        projectId={question.project_id}
                        answer={answer}
                        verifiedId={question.verified_id}
                        onVerify={onVerify}
                      />
                    </div>
                  ),
                },
                {
                  id: 'result',
                  title: viewTitles.result,
                  content: selectedCells && (
                    <section
                      className="answer-drill-result"
                      aria-label={t('explorer.selectedResult')}
                    >
                      {selectedFigure && (
                        <div className="answer-drill-figure">
                          <span>{answer.columns[selectedFigure.column]}</span>
                          <strong>{selectedFigure.exact}</strong>
                        </div>
                      )}
                      <p className="visually-hidden">{rowText}</p>
                      <dl className="answer-drill-fields">
                        {selectedCells.map((value, index) =>
                          isMeasureSelection && index !== pickedValue?.column ? null : (
                            <div key={index}>
                              <dt>{answer.columns[index]}</dt>
                              <dd>{cellText(value, formats[index], true)}</dd>
                            </div>
                          ),
                        )}
                      </dl>
                      {inspector && (
                        <button
                          type="button"
                          className="answer-drill-link"
                          onClick={() => openView('knowledge')}
                        >
                          {t('explorer.definition')}
                        </button>
                      )}
                      {onAsk && (
                        <button
                          type="button"
                          className="answer-drill-link"
                          onClick={() =>
                            onAsk(
                              t('explorer.askRow', {
                                question: question.question,
                                row: rowText ?? '',
                              }),
                            )
                          }
                        >
                          {t('explorer.askSelected')}
                        </button>
                      )}
                    </section>
                  ),
                },
                { id: 'knowledge', title: viewTitles.knowledge, content: inspector },
                {
                  id: 'data',
                  title: viewTitles.data,
                  content:
                    answer.columns.length > 0 ? (
                      <section aria-label={t('basis.result')}>
                        <p className="answer-map-note">
                          {t('desk.rowsAll', { count: answer.rows.length })}
                        </p>
                        <AnswerData
                          answer={recordedAnswer}
                          snapshot={map.snapshot}
                          selectedRow={row}
                          onSelectRow={(at) => {
                            setRow(at);
                            setPickedValue(null);
                            const index = map.spec?.dimensions.findIndex((d) =>
                              answer.columns.includes(d.label),
                            );
                            const targets = map.nodes.filter(
                              (n) => n.field && n.dimensionIndex === index,
                            );
                            setSelected(
                              targets.length === 1 ? { kind: 'node', id: targets[0].id } : null,
                            );
                            openView('result');
                          }}
                        />
                      </section>
                    ) : answer.message ? (
                      <ModelMarkdown text={answer.message} />
                    ) : (
                      <p className="details-empty">{t('answer.empty')}</p>
                    ),
                },
                {
                  id: 'context',
                  title: viewTitles.context,
                  content: (
                    <div>
                      {!answer.reason_shown && !answer.read && (
                        <p className="details-empty">{t('basis.notRecorded')}</p>
                      )}
                      {answer.reason_shown && (
                        <section className="answer-explorer-reading">
                          <h3>{t('explorer.board.resultBasis')}</h3>
                          <AnswerReason text={answer.reason_shown} />
                        </section>
                      )}
                      <CalculationAvailability answer={answer} />
                      <AnswerAssumptions answer={answer} />
                      {periods.length > 0 && (
                        <>
                          <h3>{t('explorer.board.appliedPeriod')}</h3>
                          <ul className="answer-drill-context-list">
                            {periods.map((period) => (
                              <li key={period}>{period}</li>
                            ))}
                          </ul>
                        </>
                      )}
                      {basis.read?.conditions.length || basis.read?.rules?.length ? (
                        <>
                          <h3>{t('explorer.conditions')}</h3>
                          <ul className="answer-drill-context-list">
                            {basis.read.conditions.map((text, i) => (
                              <li key={`filter:${i}`}>{text}</li>
                            ))}
                            {basis.read.rules?.map((text, i) => (
                              <li key={`rule:${i}`}>
                                {t('basis.leftOut')}: {text}
                              </li>
                            ))}
                          </ul>
                        </>
                      ) : null}
                      {map.nodes
                        .filter((item) => !item.field)
                        .map((item) => (
                          <button
                            type="button"
                            className="answer-drill-link"
                            key={item.id}
                            onClick={() => {
                              setSelected({ kind: 'node', id: item.id });
                              openView('knowledge');
                            }}
                          >
                            {item.label}
                          </button>
                        ))}
                    </div>
                  ),
                },
                {
                  id: 'evidence',
                  title: viewTitles.evidence,
                  content: (
                    <>
                      {Boolean(answer.evidence?.length) && (
                        <section className="answer-explorer-evidence">
                          <h3>{t('explorer.evidence')}</h3>
                          {answer.evidence!.map((evidence, index) => (
                            <details key={`${evidence.document_id}:${index}`}>
                              <summary>
                                <span>{evidence.about || evidence.document}</span>
                                <small>{evidence.document}</small>
                              </summary>
                              {evidence.text && <p>{evidence.text}</p>}
                              {evidence.quote && <blockquote>{evidence.quote}</blockquote>}
                              <small>
                                {t('answer.documentAt', {
                                  document: evidence.document,
                                  segment: evidence.segment + 1,
                                })}
                              </small>
                            </details>
                          ))}
                        </section>
                      )}
                    </>
                  ),
                },
                {
                  id: 'derived',
                  title: viewTitles.derived,
                  content: (
                    <>
                      {map.spec?.measures.some((measure) => measure.derive) && (
                        <section
                          className="answer-explorer-derived"
                          aria-label={t('explorer.derived')}
                        >
                          <h3>{t('explorer.derived')}</h3>
                          {map.spec.measures.map(
                            (measure, index) =>
                              measure.derive && (
                                <div key={index}>
                                  <span>
                                    {measuresOf(measure.derive)
                                      .map((place) => map.spec?.measures[place]?.label)
                                      .filter(Boolean)
                                      .join(' · ')}
                                  </span>
                                  <small>→ {t(`explorer.operations.${measure.derive.op}`)} →</small>
                                  <strong>{measure.label}</strong>
                                </div>
                              ),
                          )}
                        </section>
                      )}
                    </>
                  ),
                },
                {
                  id: 'next',
                  title: viewTitles.next,
                  content: onAsk && (
                    <AnswerNextQuestions
                      answer={recordedAnswer}
                      snapshot={map.snapshot}
                      onAsk={onAsk}
                    />
                  ),
                },
              ]}
            />
          </>
        )}
        {tab === 'process' && !sqlShown && (
          <>
            {progress && (
              <ProgressSection key={opening} {...progress} defaultOpen={initialTab === 'process'} />
            )}
            {answer.spec || answer.engine === 'direct' || answer.engine === 'ontop' ? (
              <AnswerProcess question={question} onCompare={onCompare} />
            ) : (
              !progress && <p className="details-empty">{t('details.noProcess')}</p>
            )}
          </>
        )}
        {tab === 'basis' && !sqlShown && (
          <AnswerBasisContent
            question={{ ...question, answer: recordedAnswer }}
            snapshot={map.snapshot}
            view={{ model: basisModel, onChange: setBasisModel }}
            showActions={false}
            onShowSql={toggleSql}
            onOpenGraph={(tables, terms) =>
              onOpenKnowledge?.({ title: question.question, tables, terms })
            }
          />
        )}
      </div>
      <footer className="answer-explorer-tools">
        {answer.read && (
          <button
            type="button"
            aria-pressed={showingModel}
            aria-label={t(showingModel ? 'diorama.hide' : 'diorama.show')}
            title={t(showingModel ? 'diorama.hide' : 'diorama.show')}
            onClick={() => {
              setSqlOpen(false);
              setTab('basis');
              setBasisModel(!showingModel);
            }}
          >
            {showingModel ? <Waypoints size={14} /> : <Box size={14} />}
            {t(showingModel ? 'explorer.tools.flow' : 'explorer.tools.model')}
          </button>
        )}
        {onOpenKnowledge && (
          <button
            type="button"
            aria-label={t('desk.basis.openGraph')}
            title={t('desk.basis.openGraph')}
            onClick={() =>
              onOpenKnowledge({
                title: question.question,
                tables: basis.read?.tables.map((table) => table.id) ?? [],
                terms: basis.terms.map((term) => term.term),
              })
            }
          >
            <GitBranch size={14} />
            {t('explorer.tools.graph')}
          </button>
        )}
        {answer.columns.length > 0 && (
          <button
            type="button"
            aria-label={t('desk.csv')}
            title={t('desk.csv')}
            onClick={() => downloadAnswerCsv(recordedAnswer, map.snapshot)}
          >
            <Download size={14} />
            CSV
          </button>
        )}
        {sql && (
          <button
            type="button"
            aria-label={t('basis.showSql')}
            title={t('basis.showSql')}
            aria-pressed={inline ? sqlShown : undefined}
            onClick={toggleSql}
          >
            <Code2 size={14} />
            SQL
          </button>
        )}
        {onVerify && snapshot && (
          <SaveReference
            projectId={snapshot.project_id}
            question={question}
            label={t('explorer.tools.save')}
          />
        )}
        {tools}
      </footer>
      {!inline && <SqlDialog sql={sql} open={sqlOpen} onClose={() => setSqlOpen(false)} />}
    </>
  );
}
