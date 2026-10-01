import { ChevronRight } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { fullKo, percent } from '../../lib/format';
import {
  exclusionHeldBack,
  proposalAnswer,
  proposalChoices,
  proposalKey,
  proposalTable,
  proposedBy,
  tableTitle,
  type ColumnKnowledge,
  type MetricKnowledge,
  type Proposal,
} from '../../lib/knowledge';
import { ProposalDiff, ProposalOrigin } from './inspector-parts';
import { DraftButton, useDraft } from './KnowledgeEditor';
import type { Go } from './KnowledgeLists';

/** The id a proposal's card carries, for a map of them to point at. */
export const proposalAnchor = (proposal: Proposal) => `proposal-${proposalKey(proposal)}`;

/** A share of the rows, drawn: what the words beside it say, for the eye (aria-hidden). */
function ShareBar({ share }: { share: number }) {
  return (
    <span className="proposal-share" aria-hidden="true">
      <span style={{ width: `${Math.max(1.5, Math.min(100, share * 100))}%` }} />
    </span>
  );
}

/** Whom the analysis said an exclusion is about, and why. */
function ScopeSaid({ column }: { column: ColumnKnowledge }) {
  const { t } = useTranslation('knowledge');
  if (!column.proposed_exclusion_scope) return null;
  return (
    <p className="inspector-note proposal-why">
      {t('lists.scopeSaid', { scope: t(`scope.${column.proposed_exclusion_scope}`) })}
      {column.proposed_exclusion_scope_reason
        ? ` ${t('lists.scopeReason', { reason: column.proposed_exclusion_scope_reason })}`
        : ''}
    </p>
  );
}

/**
 * One proposal's card: what it says (its head opens where it is in the knowledge), why,
 * and the two answers. The card says how it has been answered in the draft.
 */
function ProposalCard({
  proposal,
  kind,
  title,
  onOpen,
  accept,
  reject,
  children,
}: {
  proposal: Proposal;
  kind: string;
  title: ReactNode;
  onOpen: () => void;
  accept: string;
  reject: string;
  children?: ReactNode;
}) {
  const draft = useDraft();
  const choices = proposalChoices(proposal);
  return (
    <li
      id={proposalAnchor(proposal)}
      className="item proposal"
      data-kind={proposal.kind}
      data-table={proposalTable(proposal)}
      data-answer={proposalAnswer(proposal, draft?.changes ?? []) ?? undefined}
      tabIndex={-1}
    >
      <button type="button" className="item-head" onClick={onOpen}>
        <span>
          <small className="proposal-kind">{kind}</small>
          {title}
        </span>
        <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
      </button>
      {children}
      <div className="proposal-actions">
        <DraftButton change={choices.accept} tone="accept">
          {accept}
        </DraftButton>
        <DraftButton change={choices.reject} tone="reject">
          {reject}
        </DraftButton>
      </div>
    </li>
  );
}

function Card({
  proposal,
  metrics,
  onFocus,
  compact,
}: {
  proposal: Proposal;
  metrics: MetricKnowledge[];
  onFocus: Go;
  compact: boolean;
}) {
  const { t } = useTranslation('knowledge');
  switch (proposal.kind) {
    case 'metric': {
      const { metric, table } = proposal;
      return (
        <ProposalCard
          proposal={proposal}
          kind={t('lists.metricDefinition', { table: table ? tableTitle(table) : metric.table })}
          title={<strong>{metric.label}</strong>}
          onOpen={() =>
            onFocus({ kind: 'table', id: metric.table, tab: 'metrics', item: metric.id })
          }
          accept={t('lists.acceptProposal')}
          reject={t('lists.keepDefinition')}
        >
          <ProposalDiff metric={metric} table={table} metrics={metrics} compact={compact} />
        </ProposalCard>
      );
    }
    case 'exclusion': {
      const { table, column } = proposal;
      const share =
        typeof column.excluded_rows === 'number' && table.rows
          ? column.excluded_rows / table.rows
          : null;
      return (
        <ProposalCard
          proposal={proposal}
          kind={t('lists.exclusion', { table: tableTitle(table) })}
          title={
            <>
              <strong>
                {t('lists.excludeRows', {
                  column: column.label || column.name,
                  value: column.proposed_exclusion ?? '',
                })}
              </strong>
              {share !== null && (
                <small>
                  {t('lists.latestRows', {
                    rows: fullKo(column.excluded_rows!),
                    share: percent(share),
                  })}
                </small>
              )}
            </>
          }
          onOpen={() => onFocus({ kind: 'table', id: table.id, tab: 'columns', item: column.name })}
          accept={t('lists.apply')}
          reject={t('lists.reject')}
        >
          {share !== null && <ShareBar share={share} />}
          <p className="inspector-note proposal-why">
            {t('lists.whyHeldBack', { reason: exclusionHeldBack(table) })}
          </p>
          <ScopeSaid column={column} />
        </ProposalCard>
      );
    }
    case 'no_value': {
      const { table, column } = proposal;
      const share = column.proposed_no_value_share;
      return (
        <ProposalCard
          proposal={proposal}
          kind={t('lists.noValue', { table: tableTitle(table) })}
          title={
            <>
              <strong>
                {t('lists.noValueMeans', {
                  column: column.label || column.name,
                  value: column.proposed_no_value_marker ?? '',
                })}
              </strong>
              {typeof share === 'number' && (
                <small>{t('lists.noValueShare', { share: percent(share) })}</small>
              )}
            </>
          }
          onOpen={() => onFocus({ kind: 'table', id: table.id, tab: 'columns', item: column.name })}
          accept={t('lists.confirm')}
          reject={t('lists.reject')}
        >
          {typeof share === 'number' && <ShareBar share={share} />}
          <p className="inspector-note proposal-why">
            {typeof share === 'number' ? t('lists.noValueWhy') : t('lists.noValueKept')}
          </p>
        </ProposalCard>
      );
    }
    case 'exclusion_scope': {
      const { table, column } = proposal;
      const proposed = column.proposed_exclusion_scope ?? 'row';
      const other = proposed === 'entity' ? 'row' : 'entity';
      return (
        <ProposalCard
          proposal={proposal}
          kind={t('lists.exclusionScope', { table: tableTitle(table) })}
          title={
            <strong>
              {t('lists.scopeOf', {
                column: column.label || column.name,
                value: column.excludes_rows_when ?? '',
                scope: t(`scope.${proposed}`),
              })}
            </strong>
          }
          onOpen={() => onFocus({ kind: 'table', id: table.id, tab: 'columns', item: column.name })}
          accept={t('lists.confirm')}
          reject={t('lists.scopeInstead', { scope: t(`scope.${other}`) })}
        >
          <ScopeSaid column={column} />
        </ProposalCard>
      );
    }
  }
}

/** What the latest analysis saw differently from the knowledge in use. */
export function Proposals({
  projectId,
  proposals,
  metrics,
  onFocus,
  compact = false,
}: {
  projectId: string;
  proposals: Proposal[];
  /** Every metric, for the ones a ratio is divided by. */
  metrics: MetricKnowledge[];
  onFocus: Go;
  /** Each card a few lines, its answers beside it: for reviewing many in a row. */
  compact?: boolean;
}) {
  const { t } = useTranslation('knowledge');
  if (!proposals.length) {
    return <p className="inspector-note">{t('lists.noProposals')}</p>;
  }
  // One line per analysis the proposals came from.
  const origins = new Map<string, { sourceId: string; runId: string | null }>();
  for (const p of proposals) {
    if (!p.table) continue;
    const runId = proposedBy(p);
    origins.set(`${p.table.source_id}:${runId}`, { sourceId: p.table.source_id, runId });
  }
  return (
    <>
      {[...origins].map(([key, origin]) => (
        <ProposalOrigin key={key} projectId={projectId} {...origin} />
      ))}
      <p className="inspector-note">{t('lists.proposalsNote')}</p>
      <ul className="item-list">
        {proposals.map((p) => (
          <Card
            key={proposalKey(p)}
            proposal={p}
            metrics={metrics}
            onFocus={onFocus}
            compact={compact}
          />
        ))}
      </ul>
    </>
  );
}
