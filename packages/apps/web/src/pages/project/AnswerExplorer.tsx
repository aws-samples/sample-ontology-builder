import { Box, Code2, Download, GitBranch, GripVertical, Waypoints, X } from 'lucide-react';
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { TabList, panelId, tabId } from '../../components/Tabs';
import { answerBasis } from '../../lib/answer-basis';
import { answerColumns, cellText } from '../../lib/answer-columns';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import type { DocumentPassage } from '../../lib/agentChat';
import type { AnswerTrace } from '../source/knowledge-search';
import { SaveReference } from '../evaluation/SaveReference';
import { AnswerData, AnswerNextQuestions, downloadAnswerCsv } from './AnswerData';
import type { MapSelection } from './AnswerMap';
import { AnswerBoard } from './AnswerBoard';
import { boardValues, type BoardValue } from './answer-board';
import { CalculationAvailability, recountNote } from './CalculationAvailability';
import { AnswerPopulation } from './AnswerPopulation';
import { answerMap } from './answer-map';
import { AnswerProcess } from './AnswerProcess';
import { AnswerBasisContent } from './AnswerBasisDialog';
import { hasAnswerDetails } from './answer-details';
import { VerifyAnswer } from './AnswerVerification';
import { SqlDialog } from './SqlDialog';
import { ReviewLoading } from './ReviewLoading';
import { AnswerDocumentEvidence } from './AnswerDocumentEvidence';
import './answer-explorer.css';

export const ANSWER_EXPLORER_TABS = ['explore', 'process', 'basis'] as const;
export type AnswerExplorerTab = (typeof ANSWER_EXPLORER_TABS)[number];

type Props = {
  question: Question;
  /** The tab it opens on; each opening (see `opening`) starts there again. */
  initialTab?: AnswerExplorerTab;
  /** Counts the openings, so opening it again while open starts over and takes the focus. */
  opening?: number;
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

/** A nonmodal desk: the conversation and other answers stay usable beside it. */
function Explorer(props: Props) {
  const { t } = useTranslation('project');
  const { t: common } = useTranslation();
  const [width, setWidth] = useState(560);
  const [viewport, setViewport] = useState(() => window.innerWidth);
  const mobile = viewport <= 600;
  const host = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const drag = useRef<{ x: number; width: number } | null>(null);
  const close = useRef(props.onClose);
  useLayoutEffect(() => {
    close.current = props.onClose;
  }, [props.onClose]);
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
    const active = document.activeElement;
    if (active instanceof HTMLElement && !host.current?.contains(active)) opener.current = active;
    heading.current?.focus({ preventScroll: true });
  }, [props.opening]);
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
      if (host.current?.contains(document.activeElement)) {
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
            {t('explorer.title')}
          </span>
          <h2 ref={heading} tabIndex={-1} id={id}>
            {props.question.question}
          </h2>
        </div>
        <button type="button" onClick={props.onClose} aria-label={common('close')}>
          <X size={19} />
        </button>
      </header>
      {props.question.status === 'chat' && props.documentPassages?.length ? (
        <AnswerDocumentEvidence
          key={props.question.id}
          question={props.question}
          passages={props.documentPassages}
          projectId={props.projectId}
        />
      ) : (
        <ExplorerContent
          key={`${props.question.id}:${props.initialTab ?? 'explore'}:${props.opening ?? 0}`}
          {...props}
        />
      )}
    </aside>
  );
}

function ExplorerContent({
  question,
  initialTab = 'explore',
  snapshot,
  onAsk,
  onCompare,
  onVerify,
  onOpenKnowledge,
  knowledgeLoading,
  knowledgeFailed,
  onRetryKnowledge,
}: Props) {
  const { t } = useTranslation('project');
  const [tab, setTab] = useState<AnswerExplorerTab>(initialTab);
  const [selected, setSelected] = useState<MapSelection>(null);
  const [row, setRow] = useState<number | null>(null);
  const [pickedValue, setPickedValue] = useState<BoardValue | null>(null);
  const [dataOpen, setDataOpen] = useState(false);
  const [sqlOpen, setSqlOpen] = useState(false);
  const [basisModel, setBasisModel] = useState(false);
  const showingModel = tab === 'basis' && basisModel;
  const ids = useId();
  const answer = question.answer!;
  const map = useMemo(() => answerMap(answer, snapshot), [answer, snapshot]);
  const recordedAnswer = useMemo(() => ({ ...answer, spec: map.spec }), [answer, map.spec]);
  const singleResult = boardValues(recordedAnswer, map.snapshot).values.length === 1;
  const basis = answerBasis(recordedAnswer, map.snapshot);
  const formats = answerColumns(recordedAnswer, map.snapshot);
  const node = selected?.kind === 'node' ? map.nodes.find((n) => n.id === selected.id) : undefined;
  const edge = selected?.kind === 'edge' ? map.edges.find((e) => e.id === selected.id) : undefined;
  const selectedCells = row !== null ? answer.rows[row] : undefined;
  const rowText = selectedCells
    ?.map((value, index) => `${answer.columns[index]}: ${cellText(value, formats[index], true)}`)
    .join(' · ');
  const periods = [
    ...new Set(
      answer.read?.periods.map((p) => [p.start, p.end].filter(Boolean).join(' ~ ')).filter(Boolean),
    ),
  ];
  const sql = answer.sql_pretty || answer.sql || '';
  const openGraph = () =>
    onOpenKnowledge?.({
      title: question.question,
      tables: node ? [node.table] : (basis.read?.tables.map((table) => table.id) ?? []),
      terms: basis.terms.map((term) => term.term),
    });
  return (
    <>
      <div className="answer-explorer-meta">
        <span>{t('evidence.version', { version: answer.knowledge_version })}</span>
        {periods.map((period) => (
          <span key={period}>{period}</span>
        ))}
      </div>
      <TabList
        className="answer-explorer-tabs"
        label={t('explorer.title')}
        idBase={ids}
        tabs={ANSWER_EXPLORER_TABS}
        value={tab}
        onChange={setTab}
        render={(key) => t(key === 'explore' ? 'explorer.explore' : `details.tabs.${key}`)}
      />
      <div
        className="answer-explorer-body"
        role="tabpanel"
        id={panelId(ids, tab)}
        aria-labelledby={tabId(ids, tab)}
      >
        {tab === 'explore' && (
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
            {map.spec?.measures.some((measure) => measure.derive) && (
              <details className="answer-explorer-derived" aria-label={t('explorer.derived')}>
                <summary>{t('explorer.derived')}</summary>
                {map.spec.measures.map(
                  (measure, index) =>
                    measure.derive && (
                      <div key={index}>
                        <span>
                          {[
                            map.spec?.measures[measure.derive.of]?.label,
                            measure.derive.other != null
                              ? map.spec?.measures[measure.derive.other]?.label
                              : undefined,
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                        <small>→ {t(`explorer.operations.${measure.derive.op}`)} →</small>
                        <strong>{measure.label}</strong>
                      </div>
                    ),
                )}
              </details>
            )}
            <div className="answer-explorer-work">
              <div className="answer-explorer-knowledge">
                {(!singleResult || !recountNote(answer)) && (
                  <CalculationAvailability answer={answer} />
                )}
                <AnswerPopulation answer={answer} snapshot={map.snapshot} />
                <AnswerBoard
                  answer={recordedAnswer}
                  snapshot={map.snapshot}
                  nodes={map.nodes}
                  edges={map.edges}
                  selected={selected}
                  selectedRow={row}
                  selectedValue={pickedValue?.id ?? null}
                  onSelect={(next) =>
                    setSelected((current) =>
                      current?.id === next?.id && current?.kind === next?.kind ? null : next,
                    )
                  }
                  onSelectValue={(value) => {
                    setRow(value.row);
                    setPickedValue(value);
                    const index = map.spec?.dimensions.findIndex((dimension) =>
                      answer.columns.includes(dimension.label),
                    );
                    const targets = map.nodes.filter((n) => n.field && n.dimensionIndex === index);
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
                  }}
                  onOpenData={() => {
                    setDataOpen((open) => !open);
                  }}
                  onClearValue={() => {
                    setRow(null);
                    setPickedValue(null);
                    setSelected(null);
                  }}
                />
                {node || edge ? (
                  <section className="answer-map-inspector" aria-label={t('explorer.selection')}>
                    <span className="answer-explorer-eyebrow">
                      {t(node ? 'explorer.definition' : 'explorer.connection')}
                    </span>
                    <h3>
                      {node?.label ||
                        edge?.label ||
                        t(
                          edge?.kind === 'dimension' ? 'explorer.dimension' : 'explorer.connection',
                        )}
                    </h3>
                    <details className="board-selection-detail">
                      <summary>{t('explorer.definition')}</summary>
                      {node && <p>{node.description || t('explorer.noDefinition')}</p>}
                      {node?.measures.map((label) => (
                        <p key={label}>
                          {t('explorer.measure')}: {label}
                        </p>
                      ))}
                      {node?.dimensions.map((label) => (
                        <p key={label}>
                          {t('explorer.dimension')}: {label}
                        </p>
                      ))}
                      {edge && (
                        <>
                          <p>
                            {map.nodes.find((n) => n.id === edge.from)?.label} →{' '}
                            {map.nodes.find((n) => n.id === edge.to)?.label}
                          </p>
                          <p>{edge.columns}</p>
                          <small>
                            {t(
                              edge.kind === 'dimension'
                                ? 'explorer.savedDimension'
                                : 'explorer.savedConnection',
                            )}
                          </small>
                        </>
                      )}
                      <details>
                        <summary>{t('explorer.record')}</summary>
                        <code>
                          {node ? [node.table, node.field].filter(Boolean).join('.') : edge?.record}
                        </code>
                      </details>
                      {onOpenKnowledge && (
                        <button type="button" className="answer-explorer-link" onClick={openGraph}>
                          {t('desk.basis.openGraph')}
                        </button>
                      )}
                    </details>
                  </section>
                ) : null}
                {!map.snapshot && snapshot && !knowledgeLoading && !knowledgeFailed && (
                  <p className="answer-map-note">{t('explorer.versionUnavailable')}</p>
                )}
                {!singleResult && (basis.read?.conditions.length || basis.read?.rules?.length) ? (
                  <details className="answer-explorer-conditions">
                    <summary>{t('explorer.conditions')}</summary>
                    <ul>
                      {basis.read.conditions.map((text, i) => (
                        <li key={`filter:${i}`}>{text}</li>
                      ))}
                      {basis.read.rules?.map((text, i) => (
                        <li key={`rule:${i}`}>
                          {t('basis.leftOut')}: {text}
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </div>
              <section className="answer-explorer-result" aria-label={t('basis.result')}>
                {dataOpen && (
                  <header>
                    <h3>{t('basis.result')}</h3>
                    <span>{t('desk.rowsAll', { count: answer.rows.length })}</span>
                  </header>
                )}
                {dataOpen &&
                  (answer.columns.length > 0 ? (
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
                        if (targets.length === 1) setSelected({ kind: 'node', id: targets[0].id });
                      }}
                    />
                  ) : answer.message ? (
                    <ModelMarkdown text={answer.message} />
                  ) : (
                    <p className="details-empty">{t('answer.empty')}</p>
                  ))}
                {selectedCells && (
                  <div className="answer-explorer-row" aria-label={t('explorer.selectedResult')}>
                    <div>
                      <strong>{t('explorer.selectedResult')}</strong>
                      <button
                        type="button"
                        onClick={() => {
                          setRow(null);
                          setPickedValue(null);
                        }}
                        aria-label={t('explorer.clearSelection')}
                      >
                        <X size={14} />
                      </button>
                    </div>
                    <p>{pickedValue ? `${pickedValue.label} · ${pickedValue.exact}` : rowText}</p>
                    {onAsk && (
                      <button
                        type="button"
                        className="answer-explorer-link"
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
                  </div>
                )}
                <VerifyAnswer
                  answer={answer}
                  verified={Boolean(question.verified_id)}
                  onVerify={onVerify}
                />
              </section>
            </div>
            {Boolean(answer.evidence?.length) && (
              <details className="answer-explorer-evidence">
                <summary>{t('explorer.evidence')}</summary>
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
              </details>
            )}
            {onAsk && (
              <details className="answer-explorer-next">
                <summary>{t('details.next')}</summary>
                <AnswerNextQuestions
                  answer={recordedAnswer}
                  snapshot={map.snapshot}
                  onAsk={onAsk}
                />
              </details>
            )}
          </>
        )}
        {tab === 'process' &&
          (answer.spec || answer.engine === 'direct' || answer.engine === 'ontop' ? (
            <AnswerProcess question={question} onCompare={onCompare} />
          ) : (
            <p className="details-empty">{t('details.noProcess')}</p>
          ))}
        {tab === 'basis' && (
          <AnswerBasisContent
            question={{ ...question, answer: recordedAnswer }}
            snapshot={map.snapshot}
            view={{ model: basisModel, onChange: setBasisModel }}
            showActions={false}
            onShowSql={() => setSqlOpen(true)}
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
            onClick={() => setSqlOpen(true)}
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
      </footer>
      <SqlDialog sql={sql} open={sqlOpen} onClose={() => setSqlOpen(false)} />
    </>
  );
}
