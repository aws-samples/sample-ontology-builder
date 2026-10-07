import { Check, FileText, GitPullRequest, MessageSquare } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import {
  changeFamily,
  changeTables,
  describeChange,
  overlapping,
  type ChangeFamily,
  type ChangeSet,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { ImpactView } from '../source/ImpactView';
import { waitedSince } from '../source/pending-changes';
import { usePendingReview } from '../source/usePendingReview';
import { GraphGlance } from './GraphGlance';
import './review.css';

export const FAMILIES: ChangeFamily[] = ['word', 'metric', 'rule', 'shape'];

const ORIGIN = {
  conversation: MessageSquare,
  document: FileText,
  proposal: GitPullRequest,
};

const originOf = (set: ChangeSet) =>
  set.origin?.startsWith('conversation:')
    ? 'conversation'
    : set.origin?.startsWith('document:')
      ? 'document'
      : 'proposal';

/** One mark for each change, in its family's hue, in the order they were written. */
export function FamilyUnits({ families }: { families: ChangeFamily[] }) {
  return (
    <span className="review-units" aria-hidden="true">
      {families.map((family, i) => (
        <i key={i} data-family={family} />
      ))}
    </span>
  );
}

/**
 * The change sets waiting for an editor, to review in one place: each set says where it
 * came from, who sent it and when, and what it changes, each change marked by its family
 * (words, metrics, rules, the shape of the knowledge). Beside them the knowledge graph
 * shows where they land: the tables and concepts of the set pointed at, or of all that
 * are chosen. The chosen sets go in together, as one version.
 */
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
      className="review-dialog"
    >
      {open && snapshot && (
        <PendingBody projectId={projectId} snapshot={snapshot} canApply={canApply} />
      )}
    </Dialog>
  );
}

function PendingBody({
  projectId,
  snapshot,
  canApply,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot;
  canApply: boolean;
}) {
  const { t } = useTranslation('project');
  const { t: tk } = useTranslation('knowledge');
  const review = usePendingReview(projectId);
  const [pointed, setPointed] = useState<string | null>(null);
  const { pending, chosen } = review;
  const overlaps = new Set(overlapping(pending).map((s) => s.id));
  const shown = pending.filter((s) => (pointed ? s.id === pointed : chosen.includes(s.id)));
  const lit = new Set(shown.flatMap((s) => s.changes.flatMap((c) => changeTables(c, snapshot))));
  const going = pending.filter((s) => chosen.includes(s.id)).flatMap((s) => s.changes);
  const tally = FAMILIES.map((family) => ({
    family,
    count: going.filter((c) => changeFamily(c) === family).length,
  }));

  if (review.loading) return <p className="field-hint">{t('loading', { ns: 'common' })}</p>;
  if (!pending.length) return <p className="field-hint">{t('review.nothing')}</p>;
  return (
    <div className="review-body">
      <div className="review-main">
        <p className="field-hint">{tk('pending.note')}</p>
        <ol className="review-sets">
          {pending.map((set, index) => {
            const origin = originOf(set);
            const Icon = ORIGIN[origin];
            const families = set.changes.map(changeFamily);
            return (
              <li
                key={set.id}
                className="review-set"
                style={{ ['--i' as string]: index }}
                data-chosen={(canApply && review.isChosen(set.id)) || undefined}
                data-pointed={pointed === set.id || undefined}
                onPointerEnter={() => setPointed(set.id)}
                onPointerLeave={() => setPointed(null)}
                onFocus={() => setPointed(set.id)}
                onBlur={(event) => {
                  if (!event.currentTarget.contains(event.relatedTarget)) setPointed(null);
                }}
              >
                <div className="review-set-head">
                  {canApply && (
                    <input
                      type="checkbox"
                      aria-label={tk('pending.include', { title: set.title })}
                      checked={review.isChosen(set.id)}
                      onChange={() => review.toggle(set.id)}
                    />
                  )}
                  <span className="review-origin" data-origin={origin} aria-hidden="true">
                    <Icon size={15} />
                  </span>
                  <span className="review-set-title">
                    <strong>{set.title}</strong>
                    <small>
                      {t(`review.origin.${origin}`)} · {set.author} ·{' '}
                      {waitedSince().format(new Date(set.created_at))}
                    </small>
                  </span>
                  {overlaps.has(set.id) && (
                    <span className="review-overlap">{t('review.overlaps')}</span>
                  )}
                  <button
                    type="button"
                    className="draft-button reject"
                    disabled={review.busy}
                    onClick={() => review.withdraw(set.id)}
                  >
                    {tk('pending.withdraw')}
                  </button>
                </div>
                <FamilyUnits families={families} />
                <ul className="review-changes">
                  {set.changes.map((change, i) => (
                    <li key={i} data-family={families[i]}>
                      <span className="visually-hidden">{t(`review.family.${families[i]}`)}: </span>
                      {describeChange(change, snapshot)}
                    </li>
                  ))}
                </ul>
              </li>
            );
          })}
        </ol>
      </div>
      <aside className="review-side" aria-label={t('review.lands')}>
        <h3>{t('review.lands')}</h3>
        <div className="review-glance">
          <GraphGlance snapshot={snapshot} tracing={lit.size ? lit : null} />
        </div>
        <p className="field-hint">{t('review.landsNote', { count: lit.size })}</p>
        {canApply && (
          <>
            <h3>{t('review.version', { from: snapshot.version, to: snapshot.version + 1 })}</h3>
            <ul className="review-tally">
              {tally.map(({ family, count }) => (
                <li key={family} data-family={family} data-none={count === 0 || undefined}>
                  <i aria-hidden="true" />
                  {t(`review.family.${family}`)}
                  <strong>{count}</strong>
                </li>
              ))}
            </ul>
            {chosen.length > 0 && (
              <ImpactView
                key={chosen.join(',')}
                projectId={projectId}
                changes={[]}
                applies={chosen}
                onAllowed={review.setAllowed}
              />
            )}
            <Button
              disabled={review.busy || chosen.length === 0 || !review.allowed}
              onClick={review.apply}
            >
              <Check size={15} aria-hidden="true" />
              {tk('pending.applyChosen', { count: chosen.length, version: snapshot.version + 1 })}
            </Button>
          </>
        )}
        {review.error && (
          <p className="form-error" role="alert">
            {review.error}
          </p>
        )}
      </aside>
    </div>
  );
}
