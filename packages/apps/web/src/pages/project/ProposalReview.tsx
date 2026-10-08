import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import {
  proposalAnswer,
  proposalKey,
  proposalsOf,
  proposalTable,
  tableTitle,
  type KnowledgeSnapshot,
  type Proposal,
} from '../../lib/knowledge';
import type { View } from '../source/knowledge-focus';
import { DraftBar } from '../source/DraftBar';
import { DraftProvider, useDraft } from '../source/DraftContext';
import { proposalAnchor, Proposals } from '../source/ProposalList';
import { GraphGlance } from './GraphGlance';
import './review.css';

export const PROPOSAL_KINDS: Proposal['kind'][] = [
  'metric',
  'exclusion',
  'no_value',
  'exclusion_scope',
  'definition_pair',
];

/**
 * What the analysis proposes, to review in one place. Above the cards, a map of them: a
 * row for each table, a mark for each proposal in its kind's hue, filled when taken,
 * a ring when kept as it is, so the map fills in as they are answered. A row goes to its
 * table's first card. The answers gather in a draft, applied together below.
 */
export function ProposalReview({
  projectId,
  snapshot,
  canApply,
  open,
  onClose,
  onOpenKnowledge,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  canApply: boolean;
  open: boolean;
  onClose: () => void;
  /** Opens the knowledge graph where a proposal is. */
  onOpenKnowledge: (at: View) => void;
}) {
  const { t } = useTranslation('project');
  return (
    <Dialog
      open={open}
      title={t('panel.changedMetrics')}
      onClose={onClose}
      className="review-dialog"
    >
      {open && snapshot && (
        <DraftProvider projectId={projectId} canApply={canApply}>
          <ProposalBody
            projectId={projectId}
            snapshot={snapshot}
            onOpenKnowledge={(at) => {
              onClose();
              onOpenKnowledge(at);
            }}
          />
        </DraftProvider>
      )}
    </Dialog>
  );
}

function ProposalBody({
  projectId,
  snapshot,
  onOpenKnowledge,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  onOpenKnowledge: (at: View) => void;
}) {
  const { t } = useTranslation('project');
  const draft = useDraft();
  const [pointed, setPointed] = useState<string | null>(null);
  const proposals = proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs);
  const answers = new Map(
    proposals.map((p) => [proposalKey(p), proposalAnswer(p, draft?.changes ?? [])]),
  );
  const answered = [...answers.values()].filter(Boolean).length;
  const byTable = new Map<string, Proposal[]>();
  for (const p of proposals) {
    const id = proposalTable(p);
    byTable.set(id, [...(byTable.get(id) ?? []), p]);
  }
  const tables = new Map(snapshot.tables.map((table) => [table.id, table]));
  const counts = PROPOSAL_KINDS.map((kind) => ({
    kind,
    count: proposals.filter((p) => p.kind === kind).length,
  })).filter((k) => k.count > 0);
  const goTo = (proposal: Proposal) => {
    const card = document.getElementById(proposalAnchor(proposal));
    card?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    card?.focus({ preventScroll: true });
  };

  // What the graph lights: the table of the proposal pointed at, or every table with one
  // still waiting; answered, a table recedes, so the knowledge settles as it is reviewed.
  const waiting = new Set(proposals.filter((p) => !answers.get(proposalKey(p))).map(proposalTable));
  const lit = pointed ? new Set([pointed]) : waiting;
  const point = (target: EventTarget) => {
    const table = (target as HTMLElement).closest<HTMLElement>('[data-table]')?.dataset.table;
    setPointed(table ?? null);
  };

  if (!proposals.length) return <p className="field-hint">{t('review.nothing')}</p>;
  return (
    <div className="review-body">
      <div
        className="review-main proposal-cards"
        onPointerOver={(event) => point(event.target)}
        onPointerLeave={() => setPointed(null)}
        onFocus={(event) => point(event.target)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setPointed(null);
        }}
      >
        <Proposals
          projectId={projectId}
          proposals={proposals}
          metrics={snapshot.metrics}
          onFocus={(focus) => onOpenKnowledge({ focus, drill: null })}
          compact
        />
      </div>
      <aside className="review-side proposal-map" aria-labelledby="proposal-map-title">
        <h3 id="proposal-map-title">{t('review.map')}</h3>
        <div className="review-glance">
          <GraphGlance snapshot={snapshot} tracing={lit.size ? lit : null} />
        </div>
        <span className="proposal-progress">
          {t('review.answered', { done: answered, count: proposals.length })}
          <span aria-hidden="true">
            <span style={{ width: `${(answered / proposals.length) * 100}%` }} />
          </span>
        </span>
        <ul className="proposal-map-rows">
          {[...byTable].map(([id, list], row) => {
            const title = tables.get(id) ? tableTitle(tables.get(id)!) : id;
            return (
              <li key={id} data-pointed={pointed === id || undefined}>
                <button
                  type="button"
                  aria-label={t('review.row', { table: title, count: list.length })}
                  onClick={() => goTo(list[0])}
                  onPointerEnter={() => setPointed(id)}
                  onPointerLeave={() => setPointed(null)}
                >
                  <span className="proposal-map-table">{title}</span>
                  <span className="proposal-map-units" aria-hidden="true">
                    {list.map((p, i) => (
                      <i
                        key={proposalKey(p)}
                        style={{ ['--i' as string]: row * 2 + i }}
                        data-kind={p.kind}
                        data-answer={answers.get(proposalKey(p)) ?? undefined}
                      />
                    ))}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
        <ul className="proposal-legend" aria-label={t('review.legend')}>
          {counts.map(({ kind, count }) => (
            <li key={kind} data-kind={kind}>
              <i aria-hidden="true" />
              {t(`review.kind.${kind}`)} <strong>{count}</strong>
            </li>
          ))}
          <li data-answer="accept">
            <i aria-hidden="true" />
            {t('review.state.accept')}
          </li>
          <li data-answer="reject">
            <i aria-hidden="true" />
            {t('review.state.reject')}
          </li>
        </ul>
        <DraftBar projectId={projectId} snapshot={snapshot} />
      </aside>
    </div>
  );
}
