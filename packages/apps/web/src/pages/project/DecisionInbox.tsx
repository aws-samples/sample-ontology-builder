import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import { request } from '../../lib/api';
import { knowledgeApi, type Change } from '../../lib/knowledge';
import './knowledge-review-tools.css';

type Decision = {
  id: string;
  title: string;
  reason: string;
  members: string[];
  kind: string;
  impact: 'measured' | 'unknown';
  basis: string;
  state: 'open' | 'deferred';
  state_revision: number;
  assignee: string;
  aliases?: string[];
  changes?: Change[];
};

export function DecisionInbox({
  projectId,
  onClose,
  onOpen,
  target = '',
  canEdit = true,
}: {
  projectId: string;
  onClose: () => void;
  onOpen: (kind: string, id: string) => void;
  target?: string;
  canEdit?: boolean;
}) {
  const { t } = useTranslation('review');
  const client = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Decision | null>(null);
  const [reason, setReason] = useState('');
  const [assignee, setAssignee] = useState('');
  const list = useQuery({
    queryKey: ['knowledge-decisions', projectId, 'all', offset, target],
    queryFn: () =>
      request<{ items: Decision[]; total: number; next: number | null; budget_exceeded: boolean }>(
        `/projects/${projectId}/knowledge/decisions?limit=20&offset=${offset}&include_deferred=true&target=${encodeURIComponent(target)}`,
      ),
    retry: false,
  });
  const save = useMutation({
    mutationFn: (state: 'open' | 'deferred') =>
      request(`/projects/${projectId}/knowledge/decisions/state`, {
        method: 'PUT',
        body: JSON.stringify({
          id: selected!.id,
          basis: selected!.basis,
          revision: selected!.state_revision,
          state,
          reason,
          assignee,
        }),
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['knowledge-decisions', projectId] });
      await client.invalidateQueries({ queryKey: ['knowledge-decision-states', projectId] });
      setSelected(null);
      setReason('');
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
  return (
    <Dialog
      open
      title={t('worklist.title')}
      onClose={onClose}
      className="knowledge-review-tools-dialog"
    >
      <div className="knowledge-review-tools-body">
        {list.isPending && <DocumentLoading />}
        {list.isError && <LoadError error={list.error} onRetry={() => void list.refetch()} />}
        {list.data && <p>{t('worklist.count', { count: list.data.total })}</p>}
        {list.data?.budget_exceeded && <p>{t('worklist.budget')}</p>}
        {list.data?.items.map((decision) => (
          <article className="knowledge-review-alternative" key={decision.id}>
            <h3>{decision.title}</h3>
            <p>{decision.reason}</p>
            <p>{t(decision.impact === 'unknown' ? 'worklist.unknown' : 'worklist.measured')}</p>
            {!!decision.members.length && (
              <details>
                <summary>{t('worklist.scope', { count: decision.members.length })}</summary>
                <ul>
                  {decision.members.map((member) => (
                    <li key={member}>{member}</li>
                  ))}
                </ul>
              </details>
            )}
            {decision.assignee && (
              <p>
                {t('worklist.assignee')}: {decision.assignee}
              </p>
            )}
            <p>{t(`worklist.${decision.state}`)}</p>
            <div className="knowledge-review-decisions">
              <Button
                onClick={() => {
                  if (decision.changes?.length) prepare.mutate(decision);
                  else {
                    onClose();
                    onOpen(decision.kind, decision.aliases?.[0] ?? decision.id);
                  }
                }}
                disabled={prepare.isPending}
              >
                {t('worklist.review')}
              </Button>
              {canEdit && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    setSelected(decision);
                    setAssignee(decision.assignee);
                    setReason('');
                  }}
                >
                  {t('worklist.manage')}
                </Button>
              )}
            </div>
            {selected?.id === decision.id && (
              <>
                <label>
                  {t('worklist.reason')}
                  <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
                </label>
                <label>
                  {t('worklist.assignee')}
                  <input value={assignee} onChange={(event) => setAssignee(event.target.value)} />
                </label>
                <div className="knowledge-review-decisions">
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
              </>
            )}
          </article>
        ))}
        {(save.isError || prepare.isError) && <LoadError error={save.error ?? prepare.error} />}
        <div className="knowledge-review-decisions">
          <Button variant="secondary" disabled={!offset} onClick={() => setOffset(0)}>
            {t('registry.first')}
          </Button>
          <Button disabled={list.data?.next == null} onClick={() => setOffset(list.data!.next!)}>
            {t('registry.next')}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
