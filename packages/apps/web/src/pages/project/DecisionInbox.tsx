import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import { Dialog } from '../../components/Dialog';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import { ApiError, request } from '../../lib/api';
import {
  knowledgeApi,
  describeMetric,
  shownLabel,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import './decision-inbox.css';

import { decisionDisplay, type Decision } from '../../lib/decision-display';
import { pickKept } from '../../lib/display-text';
import { PreparingMark } from '../../components/PreparingMark';

export function DecisionInbox({
  projectId,
  onClose,
  onOpen,
  target = '',
  canEdit = true,
  snapshot,
}: {
  projectId: string;
  onClose: () => void;
  onOpen: (kind: string, id: string) => void;
  target?: string;
  canEdit?: boolean;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [filterTarget, setFilterTarget] = useState(target);
  const [selected, setSelected] = useState<Decision | null>(null);
  const [managing, setManaging] = useState(false);
  const [reason, setReason] = useState('');
  const [assignee, setAssignee] = useState('');
  const list = useQuery({
    queryKey: ['knowledge-decisions', projectId, 'all', offset, filterTarget],
    queryFn: () =>
      request<{ items: Decision[]; total: number; next: number | null; budget_exceeded: boolean }>(
        `/projects/${projectId}/knowledge/decisions?limit=20&offset=${offset}&include_deferred=true&target=${encodeURIComponent(filterTarget)}`,
      ),
    retry: false,
    placeholderData: (previous) => previous,
  });
  const inaccessible =
    list.error instanceof ApiError && [401, 403, 404].includes(list.error.status);
  const data = inaccessible ? undefined : list.data;
  const refreshed = data?.items.find((item) => item.id === selected?.id);
  const remembered =
    refreshed &&
    selected &&
    (refreshed.basis !== selected.basis || refreshed.state_revision >= selected.state_revision)
      ? refreshed
      : selected;
  const current = inaccessible
    ? null
    : ((managing ? selected : remembered) ?? data?.items[0] ?? null);
  const save = useMutation({
    mutationFn: async (state: 'open' | 'deferred') => {
      const decision = selected!;
      const body = {
        id: decision.id,
        basis: decision.basis,
        revision: decision.state_revision,
        state,
        reason,
        assignee,
      };
      await request(`/projects/${projectId}/knowledge/decisions/state`, {
        method: 'PUT',
        body: JSON.stringify(body),
      });
      return {
        ...decision,
        state,
        state_revision: decision.state_revision + 1,
        assignee: body.assignee,
        defer_reason: body.reason,
      };
    },
    onSuccess: async (saved) => {
      setSelected((item) => (item?.id === saved.id ? saved : item));
      setManaging(false);
      await client.invalidateQueries({ queryKey: ['knowledge-decisions', projectId] });
      await client.invalidateQueries({ queryKey: ['knowledge-decision-states', projectId] });
    },
  });
  const prepare = useMutation({
    mutationFn: (decision: Decision) =>
      knowledgeApi.propose(projectId, {
        title: decision.title,
        changes: decision.changes!,
        apply: false,
      }),
    onSuccess: () => {
      onClose();
      onOpen('pending', '');
    },
  });
  const display = current ? decisionDisplay(current, snapshot) : null;
  return (
    <Dialog open title={t('worklist.title')} onClose={onClose} className="decision-inbox-dialog">
      <div className="decision-inbox">
        <div className="decision-inbox-heading">
          {data && <p>{t('worklist.count', { count: data.total })}</p>}
          {filterTarget && (
            <Button
              variant="secondary"
              onClick={() => {
                setSelected(current);
                setFilterTarget('');
                setOffset(0);
              }}
            >
              {t('worklist.showAll')}
            </Button>
          )}
        </div>
        {list.isPending && <DocumentLoading />}
        {list.isError && <LoadError error={list.error} onRetry={() => void list.refetch()} />}
        {data?.budget_exceeded && <p className="field-hint">{t('worklist.budget')}</p>}
        {data?.items.length === 0 && !current && <p>{t('worklist.empty')}</p>}
        {(current || Boolean(data?.items.length)) && (
          <div className="decision-inbox-workspace">
            <nav className="decision-inbox-list" aria-label={t('worklist.list')}>
              <ul>
                {data?.items.map((decision) => (
                  <li key={decision.id}>
                    <button
                      type="button"
                      disabled={save.isPending || prepare.isPending}
                      aria-current={current?.id === decision.id ? 'true' : undefined}
                      onClick={() => {
                        setSelected(decision);
                        setManaging(false);
                        save.reset();
                      }}
                    >
                      <strong>{decisionDisplay(decision, snapshot).title}</strong>
                      <small>
                        {t(`worklist.${decision.state}`)}
                        {decision.assignee ? ` · ${decision.assignee}` : ''}
                      </small>
                      <ChevronRight size={15} aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
            {current && display && (
              <article className="decision-inbox-detail" aria-label={t('worklist.selected')}>
                <h3>{display.title}</h3>
                <p>{display.reason}</p>
                {current.definitions && (
                  <div className="decision-definition-evidence">
                    {display.metrics.length > 0 && (
                      <section>
                        <h4>{t('decisionText.currentDefinition')}</h4>
                        {display.metrics.map((metric) => (
                          <div key={metric.id}>
                            <strong>{shownLabel(metric, metric.name)}</strong>
                            <p>
                              {describeMetric(
                                metric,
                                snapshot?.tables.find((table) => table.id === metric.table),
                                snapshot?.metrics,
                              )}
                            </p>
                          </div>
                        ))}
                      </section>
                    )}
                    {current.definitions.documents.map((document) => {
                      // The document's meaning in the reader's language as prepared with its
                      // analysis; the words it was written in stay under its original.
                      const said = pickKept(
                        { label: current.definitions?.word, description: document.meaning },
                        document.texts,
                      );
                      return (
                        <section key={document.document_id} className="decision-document">
                          {said.state === 'ready' && <p lang={said.language}>{said.description}</p>}
                          <PreparingMark picked={said} />
                          <details>
                            <summary>
                              {t('decisionText.documentOriginal')} ·{' '}
                              {document.document_name || document.document_id}
                            </summary>
                            <p lang={document.texts?.base}>{document.meaning}</p>
                          </details>
                        </section>
                      );
                    })}
                  </div>
                )}
                {(display.title !== current.title || display.reason !== current.reason) && (
                  <details className="decision-original">
                    <summary>{t('decisionText.originalEvidence')}</summary>
                    <strong>{current.title}</strong>
                    <p>{current.reason}</p>
                  </details>
                )}
                <p>{t(current.impact === 'unknown' ? 'worklist.unknown' : 'worklist.measured')}</p>
                {!!current.members.length && (
                  <details>
                    <summary>{t('worklist.scope', { count: current.members.length })}</summary>
                    <ul>
                      {current.members.map((member) => (
                        <li key={member}>{display.memberLabel(member)}</li>
                      ))}
                    </ul>
                  </details>
                )}
                <p>{t(`worklist.${current.state}`)}</p>
                {current.assignee && (
                  <p>
                    {t('worklist.assignee')}: {current.assignee}
                  </p>
                )}
                {current.defer_reason && !managing && (
                  <p>
                    {t('worklist.reason')}: {current.defer_reason}
                  </p>
                )}
                <div className="decision-inbox-actions">
                  <Button
                    disabled={prepare.isPending || save.isPending}
                    onClick={() => {
                      if (current.changes?.length) prepare.mutate(current);
                      else {
                        onClose();
                        onOpen(current.kind, current.aliases?.[0] ?? current.id);
                      }
                    }}
                  >
                    {t('worklist.review')}
                  </Button>
                  {canEdit && (
                    <Button
                      variant="secondary"
                      disabled={save.isPending}
                      onClick={() => {
                        setSelected(current);
                        setManaging(true);
                        setAssignee(current.assignee);
                        setReason(current.defer_reason ?? '');
                        save.reset();
                      }}
                    >
                      {t('worklist.manage')}
                    </Button>
                  )}
                </div>
                {managing && (
                  <div className="decision-inbox-management">
                    <label>
                      {t('worklist.reason')}
                      <textarea
                        disabled={save.isPending}
                        value={reason}
                        onChange={(event) => setReason(event.target.value)}
                      />
                    </label>
                    <label>
                      {t('worklist.assignee')}
                      <input
                        disabled={save.isPending}
                        value={assignee}
                        onChange={(event) => setAssignee(event.target.value)}
                      />
                    </label>
                    <div className="decision-inbox-actions">
                      <Button
                        disabled={!reason.trim() || save.isPending}
                        onClick={() => save.mutate('deferred')}
                      >
                        {t('worklist.defer')}
                      </Button>
                      <Button
                        disabled={!reason.trim() || save.isPending}
                        onClick={() => save.mutate('open')}
                      >
                        {t('worklist.reopen')}
                      </Button>
                    </div>
                  </div>
                )}
                {(save.isError || prepare.isError) && (
                  <LoadError error={save.error ?? prepare.error} />
                )}
              </article>
            )}
          </div>
        )}
        {data && (offset > 0 || data.next != null) && (
          <div className="decision-inbox-actions">
            <Button
              variant="secondary"
              disabled={!offset || list.isFetching}
              onClick={() => setOffset(0)}
            >
              {t('registry.first')}
            </Button>
            <Button
              disabled={data.next == null || list.isFetching}
              onClick={() => setOffset(data!.next!)}
            >
              {t('registry.next')}
            </Button>
          </div>
        )}
      </div>
    </Dialog>
  );
}
