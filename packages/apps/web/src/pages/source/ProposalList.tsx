import { ChevronRight } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { fullKo, percent } from '../../lib/format';
import {
  exclusionHeldBack,
  proposalAnswer,
  proposalChoices,
  proposalKey,
  proposalFingerprint,
  proposalTable,
  proposedBy,
  shownLabel,
  tableTitle,
  type ColumnKnowledge,
  type MetricKnowledge,
  type Proposal,
} from '../../lib/knowledge';
import { ProposalDiff, ProposalOrigin } from './inspector-parts';
import { useDraft } from './DraftContext';
import { DraftButton } from './KnowledgeEditor';
import type { Go } from './KnowledgeLists';
import { sourceConflict } from '../../lib/no-value-review';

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
  rejectTone = 'reject',
  children,
  beforeActions,
  onDecided,
}: {
  proposal: Proposal;
  kind: string;
  title: ReactNode;
  onOpen: () => void;
  accept: string;
  reject: string;
  /** Two answers alike (either side of a pair): the second is no rejection. */
  rejectTone?: 'accept' | 'reject';
  children?: ReactNode;
  beforeActions?: ReactNode;
  onDecided?: () => void;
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
      {beforeActions}
      <div className="proposal-actions">
        <DraftButton
          change={choices.accept}
          disabled={sourceConflict(proposal)}
          tone="accept"
          fingerprint={proposalFingerprint(proposal)}
          onDecided={onDecided}
        >
          {accept}
        </DraftButton>
        <DraftButton
          change={choices.reject}
          tone={rejectTone}
          fingerprint={proposalFingerprint(proposal)}
          onDecided={onDecided}
        >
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
  beforeActions,
  onDecided,
}: {
  proposal: Proposal;
  metrics: MetricKnowledge[];
  onFocus: Go;
  compact: boolean;
  beforeActions?: ReactNode;
  onDecided?: () => void;
}) {
  const { t } = useTranslation('knowledge');
  switch (proposal.kind) {
    case 'metric': {
      const { metric, table } = proposal;
      return (
        <ProposalCard
          beforeActions={beforeActions}
          onDecided={onDecided}
          proposal={proposal}
          kind={t('lists.metricDefinition', { table: table ? tableTitle(table) : metric.table })}
          title={<strong>{shownLabel(metric, metric.name)}</strong>}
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
          beforeActions={beforeActions}
          onDecided={onDecided}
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
          beforeActions={beforeActions}
          onDecided={onDecided}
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
          {column.source_description && (
            <blockquote className="proposal-source-definition">
              {column.source_description}
            </blockquote>
          )}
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
          beforeActions={beforeActions}
          onDecided={onDecided}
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
    case 'definition_pair':
      return (
        <DefinitionPairCard
          proposal={proposal}
          onFocus={onFocus}
          beforeActions={beforeActions}
          onDecided={onDecided}
        />
      );
  }
}

/** Days shown of a pair's measurement: the newest, those that differ first. */
const DAYS_SHOWN = 5;

/**
 * Two definitions of one figure, measured apart: each side, the days they were measured on
 * (the newest that differ), and the choice of which is the project's. What it says of the
 * sizes is the smaller count, never a subset (containment is not measured).
 */
function DefinitionPairCard({
  proposal,
  onFocus,
  beforeActions,
  onDecided,
}: {
  proposal: Extract<Proposal, { kind: 'definition_pair' }>;
  onFocus: Go;
  beforeActions?: ReactNode;
  onDecided?: () => void;
}) {
  const { t } = useTranslation('knowledge');
  const { pair, metrics, tables } = proposal;
  const where = tables.map((table, i) => (table ? tableTitle(table) : metrics[i].table));
  const apart = pair.days.filter((d) => d.values[0] !== d.values[1]);
  const shown = [...apart, ...pair.days.filter((d) => d.values[0] === d.values[1])]
    .slice(0, DAYS_SHOWN)
    .sort((a, b) => a.day.localeCompare(b.day));
  const smaller = metrics.find((m) => m.id === pair.smaller);
  const value = (v: number | null) => (v === null ? '–' : fullKo(v));
  const [first, second] = metrics;
  return (
    <ProposalCard
      beforeActions={beforeActions}
      onDecided={onDecided}
      proposal={proposal}
      kind={t('lists.definitionPair')}
      title={<strong>{first.label}</strong>}
      onOpen={() => onFocus({ kind: 'table', id: first.table, tab: 'metrics', item: first.id })}
      accept={t('lists.definitionPick', { metric: first.label, table: where[0] })}
      reject={t('lists.definitionPick', { metric: second.label, table: where[1] })}
      rejectTone="accept"
    >
      <p className="inspector-note definition-why">
        {t('lists.definitionWhy', { days: pair.days.length, apart: apart.length })}
      </p>
      <div className="definition-sides">
        {metrics.map((m, i) => (
          <div key={m.id} className="definition-side">
            <strong>{m.label}</strong>
            <small>
              {where[i]}
              {m.description ? ` · ${m.description}` : ''}
            </small>
          </div>
        ))}
      </div>
      <table className="definition-days">
        <thead>
          <tr>
            <th>{t('lists.definitionDay')}</th>
            <th>{first.label}</th>
            <th>{second.label}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((d) => (
            <tr key={d.day}>
              <td>{d.day}</td>
              {d.values.map((v, i) => (
                <td key={i} className={d.values[0] !== d.values[1] ? 'apart' : undefined}>
                  {value(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="inspector-note definition-why">
        {t('lists.definitionSummary', { days: pair.days.length, apart: apart.length })}
        {smaller ? ` · ${t('lists.definitionSmaller', { metric: smaller.label })}` : ''}
      </p>
    </ProposalCard>
  );
}

/** What the latest analysis saw differently from the knowledge in use. */
export function Proposals({
  projectId,
  proposals,
  metrics,
  onFocus,
  compact = false,
  showIntro = true,
  beforeActions,
  onDecided,
}: {
  projectId: string;
  proposals: Proposal[];
  /** Every metric, for the ones a ratio is divided by. */
  metrics: MetricKnowledge[];
  onFocus: Go;
  /** Each card a few lines, its answers beside it: for reviewing many in a row. */
  compact?: boolean;
  showIntro?: boolean;
  beforeActions?: ReactNode;
  onDecided?: () => void;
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
      {showIntro && <p className="inspector-note">{t('lists.proposalsNote')}</p>}
      <ul className="item-list">
        {proposals.map((p) => (
          <Card
            key={proposalKey(p)}
            proposal={p}
            metrics={metrics}
            onFocus={onFocus}
            compact={compact}
            beforeActions={beforeActions}
            onDecided={onDecided}
          />
        ))}
      </ul>
    </>
  );
}
