import { ArrowUpRight, Clock3, Search, Undo2, MessageSquareText } from 'lucide-react';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  proposalAnswer,
  proposalChoices,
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
    const found: unknown = JSON.parse(localStorage.getItem(`knoria.review.${projectId}`) ?? '{}');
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
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  onFocus: Go;
  sourceId?: string;
}) {
  const { t } = useTranslation('review');
  const draft = useDraft();
  const discuss = useSteward();
  const decisions = useMemo(
    () =>
      decisionsOf(
        proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs),
        snapshot,
      ).filter((d) => !sourceId || d.source === sourceId),
    [snapshot, sourceId],
  );
  const [words, setWords] = useState('');
  const [kind, setKind] = useState<DecisionKind | ''>('');
  const [table, setTable] = useState('');
  const [filter, setFilter] = useState<Filter>('waiting');
  const [chosen, setChosen] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [reading, setReading] = useState(false);
  const listRef = useRef<HTMLUListElement>(null);
  const detailRef = useRef<HTMLElement>(null);
  const [deferred, setDeferred] = useState(() => deferredOn(projectId));
  useEffect(() => {
    try {
      localStorage.setItem(`knoria.review.${projectId}`, JSON.stringify(deferred));
    } catch {
      // A reader who disallows storage can still review this session.
    }
  }, [deferred, projectId]);
  const answered = (d: ReviewDecision) => proposalAnswer(d.proposal, draft?.changes ?? []);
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
  // A choice remains in the detail even when it leaves the waiting list.
  const selected = decisions.find((d) => d.id === chosen) ?? page[0];
  useLayoutEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [start, words, kind, table, filter]);
  useLayoutEffect(() => {
    if (detailRef.current) detailRef.current.scrollTop = 0;
  }, [selected?.id, reading]);
  const reset = () => {
    setChosen(null);
    setOffset(0);
    setReading(false);
  };
  const undo = (decision: ReviewDecision) => {
    const choices = proposalChoices(decision.proposal);
    const at = draft?.changes.findIndex(
      (c) =>
        JSON.stringify(c) === JSON.stringify(choices.accept) ||
        JSON.stringify(c) === JSON.stringify(choices.reject),
    );
    if (at !== undefined && at >= 0) draft?.remove(at);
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
        <select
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
        </select>
        <select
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
        </select>
      </div>
      <div className="decision-states" aria-label={t('list')}>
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
      <div className="decision-workbench">
        <section className="decision-list" aria-label={t('list')}>
          <p className="decision-count">{t('decisions', { count: visible.length })}</p>
          {page.length === 0 && <p className="field-hint">{t('empty')}</p>}
          <ul ref={listRef}>
            {page.map((d, index) => (
              <li key={d.id}>
                {(index === 0 || page[index - 1].group !== d.group) && (
                  <p className="decision-group">
                    {t(`kinds.${d.kinds[0]}`)} · {d.tableLabel}
                  </p>
                )}
                <button
                  type="button"
                  aria-label={t('select', { title: d.title })}
                  aria-current={selected?.id === d.id ? 'true' : undefined}
                  onClick={() => {
                    setChosen(d.id);
                    setReading(true);
                  }}
                >
                  <strong>{d.title}</strong>
                  <span>{d.kinds.map((k) => t(`kinds.${k}`)).join(' · ')}</span>
                  <small data-state={stateOf(d)}>{t(`status.${stateOf(d)}`)}</small>
                </button>
              </li>
            ))}
          </ul>
          {visible.length > PAGE && (
            <nav className="decision-pages" aria-label={t('list')}>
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
        </section>
        <section className="decision-detail" aria-label={t('detail')} ref={detailRef}>
          <button
            type="button"
            className="decision-mobile-back"
            onClick={() => {
              setReading(false);
              requestAnimationFrame(() =>
                listRef.current?.querySelector<HTMLButtonElement>('[aria-current="true"]')?.focus(),
              );
            }}
          >
            {t('backToList')}
          </button>
          {selected ? (
            <div key={selected.id}>
              <header className="decision-detail-head">
                <div>
                  <small>{selected.tableLabel}</small>
                  <h3>{selected.title}</h3>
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
                <strong>{t('decision')}</strong>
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
                onFocus={onFocus}
                showIntro={false}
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
              <DecisionImpact
                key={decisionFingerprint(selected)}
                projectId={projectId}
                decision={selected}
                snapshot={snapshot}
              />
              <ReviewConnections
                snapshot={snapshot}
                tables={
                  selected.proposal.kind === 'definition_pair'
                    ? selected.proposal.metrics.map((m) => m.table)
                    : [selected.table]
                }
                onFocus={onFocus}
              />
            </div>
          ) : (
            <p className="field-hint">{t('pick')}</p>
          )}
        </section>
      </div>
      <ReviewDraft projectId={projectId} snapshot={snapshot} />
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
