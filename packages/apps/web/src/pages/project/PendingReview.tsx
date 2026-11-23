import { ReviewWorkbench } from '../source/ReviewWorkbench';
import { Check, Search } from 'lucide-react';
import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { changeSetTitle } from '../../lib/server-messages';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { Select } from '../../components/Select';
import { ProposalEvidence } from '../source/ProposalEvidence';
import { DefinitionTree } from '../source/DefinitionTree';
import {
  changeFamily,
  definitionParent,
  describeChange,
  describeMetric,
  overlapping,
  initialKnowledge,
  type Change,
  type ChangeFamily,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { EvaluationButton } from '../evaluation/EvaluationDialog';
import { ImpactView } from '../source/ImpactView';
import { cameFrom, waitedSince } from '../source/pending-changes';
import { usePendingReview } from '../source/usePendingReview';
import { WithdrawChange } from '../source/WithdrawChange';
import '../source/proposal-workspace.css';
import './review.css';

export const FAMILIES: ChangeFamily[] = ['word', 'metric', 'rule', 'shape'];

export function FamilyUnits({ families }: { families: ChangeFamily[] }) {
  return (
    <span className="review-units" aria-hidden="true">
      {families.map((family, i) => (
        <i key={i} data-family={family} />
      ))}
    </span>
  );
}

export function PendingReview({
  projectId,
  snapshot,
  canApply,
  open,
  onClose,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  canApply: boolean;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  return (
    <Dialog
      open={open}
      title={t('panel.pendingChanges')}
      onClose={onClose}
      className="knowledge-review-dialog pending-review-dialog"
    >
      {open && (
        <PendingReviewContent
          projectId={projectId}
          snapshot={snapshot ?? initialKnowledge(projectId)}
          canApply={canApply}
        />
      )}
    </Dialog>
  );
}

function currentMeaning(change: Change, snapshot: KnowledgeSnapshot): string {
  if (
    change.kind === 'term.add' ||
    change.kind === 'term.update' ||
    change.kind === 'term.remove'
  ) {
    const term = change.kind === 'term.add' ? change.term.term : change.term;
    return (
      (snapshot.terms ?? []).find((t) => t.term.toLowerCase() === term.toLowerCase())?.meaning ?? ''
    );
  }
  if ('metric' in change) {
    const metric = snapshot.metrics.find((m) => m.id === change.metric);
    return metric
      ? describeMetric(
          metric,
          snapshot.tables.find((t) => t.id === metric.table),
          snapshot.metrics,
        )
      : '';
  }
  if ('column' in change && 'table' in change) {
    const column = snapshot.tables
      .find((t) => t.id === change.table)
      ?.columns.find((c) => c.name === change.column);
    return column
      ? [column.label, column.description, column.excludes_rows_when].filter(Boolean).join(' · ')
      : '';
  }
  if ('table' in change) {
    const table = snapshot.tables.find((t) => t.id === change.table);
    return table ? [table.label, table.description].filter(Boolean).join(' · ') : '';
  }
  return '';
}

export function PendingReviewContent({
  projectId,
  snapshot,
  canApply,
  initialChange,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  canApply: boolean;
  initialChange?: string;
}) {
  const { t } = useTranslation('project');
  const { t: tk } = useTranslation('knowledge');
  const { t: tr } = useTranslation('review');
  const review = usePendingReview(projectId);
  const [words, setWords] = useState('');
  const [family, setFamily] = useState<ChangeFamily | ''>('');
  const [pointed, setPointed] = useState<string | null>(initialChange ?? null);
  const [page, setPage] = useState(0);
  const [reading, setReading] = useState(Boolean(initialChange));
  const listRef = useRef<HTMLUListElement>(null);
  const detailRef = useRef<HTMLElement>(null);
  const { pending, chosen } = review;
  const overlaps = new Set(overlapping(pending).map((s) => s.id));
  const filtered = pending.filter(
    (s) =>
      (!family || s.changes.some((c) => changeFamily(c) === family)) &&
      [s.title, s.origin, ...s.changes.map((c) => describeChange(c, snapshot))]
        .join(' ')
        .toLowerCase()
        .includes(words.toLowerCase()),
  );
  const start = Math.min(page * 25, Math.max(0, Math.ceil(filtered.length / 25) - 1) * 25);
  const shown = filtered.slice(start, start + 25);
  const focused = pending.find((s) => s.id === pointed) ?? (initialChange ? undefined : shown[0]);
  useLayoutEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [start, words, family]);
  useLayoutEffect(() => {
    if (detailRef.current) detailRef.current.scrollTop = 0;
    if (reading && window.matchMedia?.('(max-width: 800px)').matches)
      detailRef.current?.querySelector<HTMLElement>('h3')?.focus();
  }, [focused?.id, reading]);
  if (review.loading) return <p className="field-hint">{t('loading', { ns: 'common' })}</p>;
  if (!pending.length) return <p className="field-hint">{t('review.nothing')}</p>;
  if (initialChange && !focused)
    return <p className="field-hint">{tr('workspace.decisionUnavailable')}</p>;
  return (
    <div
      className="proposal-workspace pending-review-workspace"
      data-single-decision={Boolean(initialChange) || undefined}
      data-reading={reading || undefined}
    >
      {!initialChange && (
        <div className="pending-review-toolbar">
          <div className="pending-review-controls">
            <p className="review-intro">{tr('pendingNote')}</p>
            {review.changed > 0 && (
              <p className="form-error" role="status">
                {tr('selectionChanged', { count: review.changed })}
              </p>
            )}
            <div className="decision-filters">
              <label className="decision-search">
                <Search size={15} />
                <input
                  type="search"
                  aria-label={tr('search')}
                  placeholder={tr('search')}
                  value={words}
                  onChange={(e) => {
                    setWords(e.target.value);
                    setPage(0);
                    setPointed(null);
                  }}
                />
              </label>
              <Select
                value={family}
                aria-label={tr('allKinds')}
                onChange={(e) => {
                  setFamily(e.target.value as ChangeFamily | '');
                  setPage(0);
                  setPointed(null);
                }}
              >
                <option value="">{tr('allKinds')}</option>
                {FAMILIES.map((f) => (
                  <option key={f} value={f}>
                    {t(`review.family.${f}`)}
                  </option>
                ))}
              </Select>
            </div>
            {canApply && (
              <div className="decision-tools">
                <button type="button" onClick={() => review.chooseAll(filtered.map((s) => s.id))}>
                  {tr('chooseAll')}
                </button>
                <button type="button" onClick={review.chooseNone}>
                  {tr('chooseNone')}
                </button>
                <span>{tr('selected', { count: chosen.length })}</span>
              </div>
            )}
          </div>
        </div>
      )}
      <ReviewWorkbench
        detailOnly={Boolean(initialChange)}
        listRef={listRef}
        detailRef={detailRef}
        onBack={() => setReading(false)}
        list={
          <>
            <ul ref={listRef}>
              {shown.map((set) => (
                <li key={set.id} className="pending-decision-row">
                  {canApply && (
                    <input
                      type="checkbox"
                      aria-label={tk('pending.include', { title: set.title })}
                      checked={review.isChosen(set.id)}
                      onChange={() => review.toggle(set.id)}
                    />
                  )}
                  <button
                    type="button"
                    aria-current={focused?.id === set.id ? 'true' : undefined}
                    onClick={() => {
                      setPointed(set.id);
                      setReading(true);
                    }}
                  >
                    <strong>{changeSetTitle(set.title)}</strong>
                    <span>
                      {tk(cameFrom(set.origin))} · {set.author}
                    </span>
                    <small>
                      {[...new Set(set.changes.map(changeFamily))]
                        .map((f) => t(`review.family.${f}`))
                        .join(' · ')}
                    </small>
                    {overlaps.has(set.id) && <small>{t('review.overlaps')}</small>}
                  </button>
                </li>
              ))}
            </ul>
            {!shown.length && <p>{tr('empty')}</p>}
            {filtered.length > 25 && (
              <nav className="decision-pages" aria-label={tr('pagination')}>
                <button
                  type="button"
                  disabled={start === 0}
                  onClick={() => setPage(start / 25 - 1)}
                >
                  {tr('previous')}
                </button>
                <span>
                  {tr('page', {
                    from: start + 1,
                    to: start + shown.length,
                    count: filtered.length,
                  })}
                </span>
                <button
                  type="button"
                  disabled={start + 25 >= filtered.length}
                  onClick={() => setPage(start / 25 + 1)}
                >
                  {tr('next')}
                </button>
              </nav>
            )}
          </>
        }
        detail={
          <>
            {focused && (
              <>
                <h3 tabIndex={-1}>{changeSetTitle(focused.title)}</h3>
                <p className="field-hint">
                  {tk(cameFrom(focused.origin))} · {focused.author} ·{' '}
                  {waitedSince().format(new Date(focused.created_at))}
                </p>
                <ul className="pending-definition-list">
                  {focused.changes.map((c, i) => (
                    <li key={i}>
                      <small>{t(`review.family.${changeFamily(c)}`)}</small>
                      {currentMeaning(c, snapshot) && (
                        <div className="decision-current">
                          <strong>{tr('current')}</strong>
                          <p>{currentMeaning(c, snapshot)}</p>
                        </div>
                      )}
                      <strong>{tr('incoming')}</strong>
                      <p>{describeChange(c, snapshot)}</p>
                      {c.kind === 'term.add' && c.term.structure && snapshot && (
                        <DefinitionTree
                          name={c.term.term}
                          structure={c.term.structure}
                          parent={definitionParent(snapshot, c.term.structure.table)}
                          snapshot={snapshot}
                        />
                      )}
                      {!!focused.evidence_by_change?.[i]?.length && (
                        <ProposalEvidence
                          projectId={projectId}
                          references={focused.evidence_by_change[i]}
                        />
                      )}
                    </li>
                  ))}
                </ul>
                {!!focused.evidence?.length &&
                  !Object.keys(focused.evidence_by_change ?? {}).length && (
                    <ProposalEvidence projectId={projectId} references={focused.evidence} />
                  )}
                {canApply && (
                  <div className="decision-tools pending-review-actions">
                    <button
                      type="button"
                      className="pending-review-include"
                      onClick={() => review.toggle(focused.id)}
                    >
                      {review.isChosen(focused.id)
                        ? tr('undo')
                        : tk('pending.include', { title: focused.title })}
                    </button>
                    <WithdrawChange
                      title={focused.title}
                      busy={review.busy}
                      onConfirm={(options) => review.withdraw(focused.id, options)}
                      canRemember={Boolean(canApply && focused.review_key)}
                      changes={focused.changes.map((c) => describeChange(c, snapshot))}
                    />
                  </div>
                )}
              </>
            )}
          </>
        }
      />
      {canApply && chosen.length > 0 && (
        <section className="review-draft-details" aria-label={t('review.lands')}>
          <h3>{t('review.version', { from: snapshot.version, to: snapshot.version + 1 })}</h3>
          <ImpactView
            key={review.signature}
            projectId={projectId}
            changes={[]}
            applies={chosen}
            onAllowed={review.setAllowed}
            onRead={review.setRead}
          />
          <div className="decision-tools">
            <EvaluationButton projectId={projectId} snapshot={snapshot} canEdit applies={chosen} />
            <Button disabled={review.busy || !review.allowed} onClick={review.apply}>
              <Check size={15} />
              {tk('pending.applyChosen', { count: chosen.length, version: snapshot.version + 1 })}
            </Button>
          </div>
        </section>
      )}
      {review.error && (
        <p className="form-error" role="alert">
          {review.error}
        </p>
      )}
    </div>
  );
}
