import { ReviewWorkbench } from './ReviewWorkbench';
import { ReviewKnowledgeDialog } from './ReviewKnowledgeDialog';
import type { Focus } from './knowledge-focus';
import { Select } from '../../components/Select';
import { ArrowUpRight, Clock3, Info, Search, Undo2, MessageSquareText } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  proposalAnswer,
  proposalChoices,
  decisionKey,
  proposalsOf,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import {
  DECISIONS,
  decisionFingerprint,
  decisionsOf,
  type DecisionKind,
  type ReviewDecision,
} from '../../lib/review-decisions';
import { useDraft } from './DraftContext';
import { ImpactView } from './ImpactView';
import { MetricEdit } from './KnowledgeEditor';
import type { Go } from './KnowledgeLists';
import { Proposals } from './ProposalList';
import { ReviewDraft } from './ReviewDraft';
import { ReviewConnections } from './ReviewConnections';
import { useSteward } from '../project/StewardDock';
import { EvaluationButton } from '../evaluation/EvaluationDialog';
import './proposal-workspace.css';

type Filter = 'waiting' | 'selected' | 'deferred' | 'all';
const PAGE = 25;

function deferredOn(projectId: string): Record<string, string> {
  try {
    const found: unknown = JSON.parse(localStorage.getItem(`knoria:review:${projectId}`) ?? '{}');
    return found && typeof found === 'object' && !Array.isArray(found)
      ? Object.fromEntries(Object.entries(found).filter(([, v]) => typeof v === 'string'))
      : {};
  } catch {
    return {};
  }
}

/** The graph and project open the same review: a searchable list and one decision in full. */
export function ProposalWorkspace({
  projectId,
  snapshot,
  onFocus,
  sourceId,
  tableIds,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  onFocus: Go;
  sourceId?: string;
  tableIds?: string[];
}) {
  const { t } = useTranslation('review');
  const draft = useDraft();
  const discuss = useSteward();
  const decisions = useMemo(
    () =>
      decisionsOf(
        proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs),
        snapshot,
      ).filter(
        (d) => (!sourceId || d.source === sourceId) && (!tableIds || tableIds.includes(d.table)),
      ),
    [snapshot, sourceId, tableIds],
  );
  const [words, setWords] = useState('');
  const [kind, setKind] = useState<DecisionKind | ''>('');
  const [table, setTable] = useState('');
  const [filter, setFilter] = useState<Filter>('waiting');
  const [chosen, setChosen] = useState<string | null>(null);
  const [inspecting, setInspecting] = useState<Focus | null>(null);
  const [offset, setOffset] = useState(0);
  const [reading, setReading] = useState(false);
  const listRef = useRef<HTMLUListElement>(null);
  const listId = useId();
  const detailRef = useRef<HTMLElement>(null);
  const [deferred, setDeferred] = useState(() => deferredOn(projectId));
  useEffect(() => {
    try {
      const active = new Set(
        decisionsOf(
          proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs),
          snapshot,
        ).map((d) => d.id),
      );
      localStorage.setItem(
        `knoria:review:${projectId}`,
        JSON.stringify(
          Object.fromEntries(Object.entries(deferred).filter(([id]) => active.has(id))),
        ),
      );
    } catch {
      // A reader who disallows storage can still review this session.
    }
  }, [deferred, projectId, snapshot]);
  const answered = (d: ReviewDecision) => {
    const key = decisionKey(proposalChoices(d.proposal).accept);
    const fingerprint = key && draft?.fingerprints?.[key];
    if (fingerprint && fingerprint !== decisionFingerprint(d)) return null;
    return proposalAnswer(d.proposal, draft?.changes ?? []);
  };
  const isDeferred = (d: ReviewDecision) => deferred[d.id] === decisionFingerprint(d);
  const stateOf = (d: ReviewDecision): Exclude<Filter, 'all'> =>
    answered(d) ? 'selected' : isDeferred(d) ? 'deferred' : 'waiting';
  const visible = decisions.filter(
    (d) =>
      (!kind || d.kinds.includes(kind)) &&
      (!table || table === d.table) &&
      (filter === 'all' || stateOf(d) === filter) &&
      d.searchable.includes(words.trim().toLowerCase()),
  );
  const start = Math.min(offset, Math.max(0, Math.ceil(visible.length / PAGE) - 1) * PAGE);
  const page = visible.slice(start, start + PAGE);
  const groups = DECISIONS.flatMap((kind) => {
    const items = page.filter((decision) => decision.kinds[0] === kind);
    return items.length ? [{ kind, items }] : [];
  });
  // A choice remains in the detail even when it leaves the waiting list.
  const selected = decisions.find((d) => d.id === chosen) ?? page[0];
  useLayoutEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [start, words, kind, table, filter]);
  useLayoutEffect(() => {
    if (detailRef.current) detailRef.current.scrollTop = 0;
    if (reading && window.matchMedia?.('(max-width: 800px)').matches)
      detailRef.current?.querySelector<HTMLElement>('h3')?.focus();
  }, [selected?.id, reading]);
  const reset = () => {
    setChosen(null);
    setOffset(0);
    setReading(false);
  };
  const undo = (decision: ReviewDecision) => {
    const key = decisionKey(proposalChoices(decision.proposal).accept);
    if (key) draft?.removeDecision(key);
  };
  const defer = (decision: ReviewDecision) => {
    undo(decision);
    setDeferred((kept) => ({ ...kept, [decision.id]: decisionFingerprint(decision) }));
    setChosen(null);
    setReading(false);
  };
  return (
    <div className="proposal-workspace" data-reading={reading || undefined}>
      <p className="review-intro">{t('note')}</p>
      <div className="decision-filters">
        <label className="decision-search">
          <Search size={16} aria-hidden="true" />
          <input
            type="search"
            aria-label={t('search')}
            placeholder={t('search')}
            value={words}
            onChange={(e) => {
              setWords(e.target.value);
              reset();
            }}
          />
        </label>
        <Select
          aria-label={t('allKinds')}
          value={kind}
          onChange={(e) => {
            setKind(e.target.value as DecisionKind | '');
            reset();
          }}
        >
          <option value="">{t('allKinds')}</option>
          {DECISIONS.filter((k) => decisions.some((d) => d.kinds.includes(k))).map((k) => (
            <option key={k} value={k}>
              {t(`kinds.${k}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('allTables')}
          value={table}
          onChange={(e) => {
            setTable(e.target.value);
            reset();
          }}
        >
          <option value="">{t('allTables')}</option>
          {[...new Map(decisions.map((d) => [d.table, d.tableLabel]))].map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <div className="decision-states" role="group" aria-label={t('filters')}>
        {(['waiting', 'selected', 'deferred', 'all'] as const).map((state) => (
          <button
            key={state}
            type="button"
            aria-pressed={filter === state}
            onClick={() => {
              setFilter(state);
              reset();
            }}
          >
            {t(`status.${state}`)}
            <strong>
              {decisions.filter((d) => state === 'all' || stateOf(d) === state).length}
            </strong>
          </button>
        ))}
      </div>
      <ReviewWorkbench
        listRef={listRef}
        detailRef={detailRef}
        onBack={() => setReading(false)}
        list={
          <>
            <p className="decision-count">{t('decisions', { count: visible.length })}</p>
            {page.length === 0 && <p className="field-hint">{t('empty')}</p>}
            <ul ref={listRef} className="decision-grouped-list">
              {groups.map(({ kind, items }) => (
                <li key={kind} className="decision-kind-group">
                  <h3 id={`${listId}-${kind}`} className="decision-kind-heading">
                    {t(`kinds.${kind}`)}
                    <span title={t('groupOnPage', { count: items.length })}>{items.length}</span>
                  </h3>
                  <ul className="decision-kind-items" aria-labelledby={`${listId}-${kind}`}>
                    {items.map((d, index) => {
                      const answer = answered(d);
                      const tableId = `${listId}-${kind}-${index}-table`;
                      return (
                        <li key={d.id}>
                          <button
                            type="button"
                            aria-label={t('select', { title: d.title })}
                            aria-describedby={tableId}
                            aria-current={selected?.id === d.id ? 'true' : undefined}
                            onClick={() => {
                              setChosen(d.id);
                              setReading(true);
                            }}
                          >
                            <span className="decision-item-copy">
                              <small id={tableId} title={d.table}>
                                {d.tableLabel}
                              </small>
                              <strong>{d.title}</strong>
                            </span>
                            {(filter === 'all' || answer) && (
                              <small
                                className="decision-item-state"
                                data-state={answer || stateOf(d)}
                              >
                                {answer ? t(`choice.${answer}`) : t(`status.${stateOf(d)}`)}
                              </small>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </li>
              ))}
            </ul>
            {visible.length > PAGE && (
              <nav className="decision-pages" aria-label={t('pagination')}>
                <button
                  type="button"
                  disabled={start === 0}
                  onClick={() => {
                    setOffset(start - PAGE);
                    setChosen(null);
                  }}
                >
                  {t('previous')}
                </button>
                <span>
                  {t('page', { from: start + 1, to: start + page.length, count: visible.length })}
                </span>
                <button
                  type="button"
                  disabled={start + PAGE >= visible.length}
                  onClick={() => {
                    setOffset(start + PAGE);
                    setChosen(null);
                  }}
                >
                  {t('next')}
                </button>
              </nav>
            )}
          </>
        }
        detail={
          <>
            {selected ? (
              <div key={selected.id}>
                <header className="decision-detail-head">
                  <div>
                    <small>{selected.tableLabel}</small>
                    <h3 tabIndex={-1}>{selected.title}</h3>
                  </div>
                  <div className="decision-tools">
                    {answered(selected) && (
                      <button type="button" onClick={() => undo(selected)}>
                        <Undo2 size={14} />
                        {t('undo')}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        if (isDeferred(selected))
                          setDeferred((kept) => {
                            const next = { ...kept };
                            delete next[selected.id];
                            return next;
                          });
                        else defer(selected);
                      }}
                    >
                      <Clock3 size={14} />
                      {t(isDeferred(selected) ? 'resume' : 'defer')}
                    </button>
                  </div>
                </header>
                <div className="decision-meaning">
                  <div className="decision-meaning-head">
                    <strong>{t('decision')}</strong>
                    <button
                      type="button"
                      className="decision-info"
                      title={t('modelEvidence')}
                      aria-label={t('modelEvidence')}
                    >
                      <Info size={14} aria-hidden="true" />
                    </button>
                  </div>
                  {selected.kinds.map((k) => (
                    <p key={k}>{t(`why.${k}`)}</p>
                  ))}
                </div>
                {deferred[selected.id] && !isDeferred(selected) && (
                  <p className="field-hint">{t('renewed')}</p>
                )}
                <Proposals
                  projectId={projectId}
                  proposals={[selected.proposal]}
                  metrics={snapshot.metrics}
                  onFocus={setInspecting}
                  showIntro={false}
                  beforeActions={
                    <DecisionImpact
                      key={decisionFingerprint(selected)}
                      projectId={projectId}
                      decision={selected}
                      snapshot={snapshot}
                    />
                  }
                />
                <div className="decision-links">
                  <button
                    type="button"
                    onClick={() =>
                      discuss({
                        seed: t('explainSeed', {
                          title: selected.title,
                          table: selected.tableLabel,
                          meaning:
                            selected.proposal.kind === 'metric'
                              ? selected.proposal.metric.description
                              : selected.title,
                        }),
                      })
                    }
                  >
                    <MessageSquareText size={14} />
                    {t('explain')}
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      onFocus({
                        kind: 'table',
                        id: selected.table,
                        tab: 'metrics',
                        ...(selected.proposal.kind === 'metric'
                          ? { item: selected.proposal.metric.id }
                          : {}),
                      })
                    }
                  >
                    <ArrowUpRight size={14} />
                    {t('graph')}
                  </button>
                  {selected.proposal.kind === 'metric' && selected.proposal.table && (
                    <MetricEdit metric={selected.proposal.metric} table={selected.proposal.table} />
                  )}
                </div>
                <ReviewConnections
                  snapshot={snapshot}
                  tables={
                    selected.proposal.kind === 'definition_pair'
                      ? selected.proposal.metrics.map((m) => m.table)
                      : [selected.table]
                  }
                  onFocus={setInspecting}
                />
              </div>
            ) : (
              <p className="field-hint">{t('pick')}</p>
            )}
          </>
        }
      />
      <ReviewDraft projectId={projectId} snapshot={snapshot} />
      {inspecting && (
        <ReviewKnowledgeDialog
          snapshot={snapshot}
          initial={inspecting}
          onClose={() => setInspecting(null)}
        />
      )}
    </div>
  );
}

function DecisionImpact({
  projectId,
  decision,
  snapshot,
}: {
  projectId: string;
  decision: ReviewDecision;
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('review');
  const draft = useDraft();
  const [examining, setExamining] = useState(false);
  return (
    <section className="decision-impact" aria-label={t('impact')}>
      <h4>{t('impact')}</h4>
      <p className="field-hint">{t('singleScope')}</p>
      <p>{t('affected', { count: decision.affectedMetrics.length })}</p>
      <p className="field-hint">{t('indirect')}</p>
      <div className="decision-tools">
        <button type="button" onClick={() => setExamining(true)} disabled={examining}>
          {t('examine')}
        </button>
        <EvaluationButton
          projectId={projectId}
          snapshot={snapshot}
          canEdit={draft?.canApply ?? false}
          changes={[proposalChoices(decision.proposal).accept]}
        />
      </div>
      {examining && (
        <ImpactView projectId={projectId} changes={[proposalChoices(decision.proposal).accept]} />
      )}
    </section>
  );
}
