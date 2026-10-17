import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Layers3 } from 'lucide-react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { Select } from '../../components/Select';
import { percent } from '../../lib/format';
import {
  proposalAnswer,
  decisionKey,
  proposalChoices,
  proposalFingerprint,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { noValueGroups, sourceConflict } from '../../lib/no-value-review';
import type { ReviewDecision } from '../../lib/review-decisions';
import { useDraft } from './DraftContext';
import './no-value-review.css';

/** Each checkbox binds the evidence seen. New arrivals and changed evidence are never
 * selected automatically. The existing draft's impact/permission gate publishes them. */
export function NoValueBatchReview({
  decisions,
  snapshot,
}: {
  decisions: ReviewDecision[];
  snapshot: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('review');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [groupKey, setGroupKey] = useState('');
  const [picked, setPicked] = useState<Record<string, string>>({});
  const groups = noValueGroups(decisions);
  const groupCount = groups.length;
  const count = groups.reduce((sum, group) => sum + group.items.length, 0);
  const custom = new Map<string, (typeof groups)[number]>();
  for (const group of groups)
    for (const item of group.items) {
      const key = `explicit-scope:${item.proposal.table.source_id}`;
      const scope = custom.get(key) ?? { key, source: t('batch.explicitScope'), items: [] };
      scope.items.push(item);
      custom.set(key, scope);
    }
  groups.push(...[...custom.values()].filter((group) => group.items.length > 1));
  if (!groups.length) return null;
  const group = groups.find((g) => g.key === groupKey) ?? groups[0];
  const queued = (d: ReviewDecision) => {
    const key = decisionKey(proposalChoices(d.proposal).accept);
    return Boolean(
      key &&
      draft?.fingerprints?.[key] === proposalFingerprint(d.proposal) &&
      proposalAnswer(d.proposal, draft?.changes ?? []),
    );
  };
  const chosen = group.items.filter(
    (d) => !queued(d) && picked[d.id] === proposalFingerprint(d.proposal),
  );
  const conflict = chosen.some((d) => sourceConflict(d.proposal));
  const decide = (accept: boolean) => {
    if (!draft || !chosen.length || (accept && conflict)) return;
    draft.begin(snapshot.version);
    const rule = crypto.randomUUID();
    for (const decision of chosen) {
      const { table, column } = decision.proposal;
      const value = column.proposed_no_value_marker;
      if (
        !accept &&
        draft.changes.some(
          (change) =>
            change.kind === 'column.update' &&
            change.table === table.id &&
            change.column === column.name &&
            change.value_decision?.value === value &&
            change.value_decision?.meaning === 'missing',
        )
      ) {
        draft.removeDecision(`meaning:${table.id}.${column.name}:${value}`);
      }
      const choices = proposalChoices(decision.proposal);
      draft.add(accept ? choices.accept : choices.reject, proposalFingerprint(decision.proposal));
      if (accept) {
        const resolution = column.value_resolutions?.find((item) => item.value === value);
        if (value != null && resolution)
          draft.add({
            kind: 'column.update',
            table: table.id,
            column: column.name,
            value_decision: {
              project_id: snapshot.project_id,
              value,
              meaning: 'missing',
              basis: resolution.basis,
              rule_id: resolution.rule_id || `${rule}:${column.type}:${value}`,
              members: chosen
                .filter(
                  (item) =>
                    item.proposal.table.source_id === table.source_id &&
                    item.proposal.column.type === column.type &&
                    item.proposal.column.proposed_no_value_marker === value,
                )
                .map((item) => `${item.proposal.table.id}.${item.proposal.column.name}`),
              evidence: column.source_description || group.source,
            },
          });
      }
    }
    setPicked({});
  };
  return (
    <>
      <Button variant="secondary" className="no-value-batch-open" onClick={() => setOpen(true)}>
        <Layers3 size={14} aria-hidden="true" />
        {t('batch.open', { groups: groupCount, count })}
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={t('batch.title')}
        className="no-value-batch-dialog"
      >
        <div className="no-value-batch-body">
          <div className="no-value-batch-head">
            <p>{t('batch.note')}</p>
            <Select
              aria-label={t('batch.group')}
              value={group.key}
              onChange={(event) => {
                setGroupKey(event.target.value);
                setPicked({});
              }}
            >
              {groups.map((g, i) => (
                <option key={g.key} value={g.key}>
                  {i + 1}. {g.items[0].title} · {t('batch.columns', { count: g.items.length })}
                </option>
              ))}
            </Select>
            <div className="no-value-batch-evidence">
              <strong>{t('batch.source')}</strong>
              <p>{group.source || t('batch.noSource')}</p>
              {group.items.some((d) => sourceConflict(d.proposal)) && (
                <p className="no-value-batch-conflict">{t('batch.conflict')}</p>
              )}
            </div>
            <div className="no-value-batch-tools">
              <Button
                variant="secondary"
                disabled={!draft}
                onClick={() =>
                  setPicked(
                    Object.fromEntries(
                      group.items
                        .filter((d) => !queued(d))
                        .map((d) => [d.id, proposalFingerprint(d.proposal)]),
                    ),
                  )
                }
              >
                {t('batch.selectGroup')}
              </Button>
              <Button variant="secondary" onClick={() => setPicked({})}>
                {t('batch.clear')}
              </Button>
              <span>{t('batch.selected', { count: chosen.length })}</span>
            </div>
          </div>
          <ul className="no-value-batch-items">
            {group.items.map((decision) => {
              const { column } = decision.proposal;
              const done = queued(decision);
              const fingerprint = proposalFingerprint(decision.proposal);
              const labels = snapshot.metrics
                .filter((metric) => decision.affectedMetrics.includes(metric.id))
                .map((metric) => metric.label);
              return (
                <li key={decision.id}>
                  <label>
                    <input
                      type="checkbox"
                      disabled={!draft || done}
                      checked={done || picked[decision.id] === fingerprint}
                      onChange={(event) =>
                        setPicked((current) => {
                          const next = { ...current };
                          if (event.target.checked) next[decision.id] = fingerprint;
                          else delete next[decision.id];
                          return next;
                        })
                      }
                    />
                    <span>
                      <strong>{decision.tableLabel}</strong>
                      <small>
                        {decision.title} · <code>{column.name}</code>
                      </small>
                    </span>
                    <code>{JSON.stringify(column.proposed_no_value_marker)}</code>
                    <span>
                      {typeof column.proposed_no_value_share === 'number'
                        ? percent(column.proposed_no_value_share)
                        : '—'}
                    </span>
                  </label>
                  {column.description && (
                    <details className="no-value-batch-interpretation">
                      <summary>{t('batch.interpretation')}</summary>
                      <p>{column.description}</p>
                    </details>
                  )}
                  <p className="no-value-batch-impact">
                    {done ? t('batch.queued') : t('batch.metrics', { count: labels.length })}
                    {labels.length > 0 && ` · ${labels.join(', ')}`}
                  </p>
                </li>
              );
            })}
          </ul>
          <footer className="no-value-batch-footer">
            <p>{t('batch.sampleNote')}</p>
            <p>{t('batch.impactNote')}</p>
            <div className="no-value-batch-tools">
              <Button
                variant="secondary"
                className="no-value-confirm"
                disabled={!chosen.length || conflict}
                onClick={() => decide(true)}
              >
                {t('batch.accept', { count: chosen.length })}
              </Button>
              <Button variant="secondary" disabled={!chosen.length} onClick={() => decide(false)}>
                {t('batch.reject', { count: chosen.length })}
              </Button>
            </div>
            <small>{t('batch.draftNote')}</small>
          </footer>
        </div>
      </Dialog>
    </>
  );
}
