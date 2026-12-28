import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { FileCheck2, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { LoadError } from '../../components/LoadError';
import { ApiError } from '../../lib/api';
import {
  evidenceApi,
  type DefinitionEvidence,
  type EvidenceReport,
} from '../../lib/knowledge-evidence';
import { keys } from '../../lib/query-keys';
import './evidence-review.css';

export function EvidenceReview({
  projectId,
  canEdit,
  label,
}: {
  projectId: string;
  canEdit: boolean;
  label?: string;
}) {
  const { t } = useTranslation('knowledge');
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const queryKey = [...keys.knowledge.all(projectId), 'evidence', all];
  const query = useInfiniteQuery({
    queryKey,
    initialPageParam: { start: 0, basis: undefined as EvidenceReport | undefined },
    queryFn: ({ pageParam }) => evidenceApi.list(projectId, all, pageParam.start, pageParam.basis),
    getNextPageParam: (last) => (last.next != null ? { start: last.next, basis: last } : undefined),
    // Deletion does not create a knowledge version. Recheck source state separately.
    refetchInterval: open ? 15_000 : 60_000,
    retry: false,
  });
  if (query.error instanceof ApiError && query.error.status === 403) return null;
  const first = query.data?.pages[0];
  const refresh = () => client.resetQueries({ queryKey, exact: true });
  return (
    <>
      <button
        type="button"
        className="knowledge-version-changes"
        aria-label={
          label
            ? `${t('evidence.title')}${first && first.needs_review > 0 ? ` · ${first.needs_review}` : ''}`
            : undefined
        }
        title={t('evidence.title')}
        onClick={() => setOpen(true)}
      >
        <FileCheck2 size={15} aria-hidden="true" />
        {label ?? t('evidence.title')}
        {first && first.needs_review > 0 && ` · ${first.needs_review}`}
      </button>
      <Dialog
        open={open}
        title={t('evidence.title')}
        onClose={() => setOpen(false)}
        className="evidence-review-dialog"
      >
        <div className="evidence-review-header">
          <p>{t('evidence.note')}</p>
          <div className="evidence-review-tools">
            <label>
              <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
              {t('evidence.showAll')}
            </label>
            <Button variant="secondary" disabled={query.isFetching} onClick={() => void refresh()}>
              <RefreshCw size={14} aria-hidden="true" />
              {t('evidence.refresh')}
            </Button>
          </div>
        </div>
        <div className="evidence-review-content">
          {query.isPending && <p role="status">{t('evidence.loading')}</p>}
          {query.error && <LoadError error={query.error} onRetry={() => void refresh()} compact />}
          {first && !first.complete && <p role="status">{t('evidence.incomplete')}</p>}
          {first?.complete && first.total === 0 && (
            <div className="evidence-review-empty" role="status">
              <FileCheck2 size={26} aria-hidden="true" />
              <p>{t('evidence.empty')}</p>
            </div>
          )}
          <ul className="item-list">
            {query.data?.pages.flatMap((page) =>
              page.definitions.map((item) => (
                <EvidenceItem
                  key={`${item.target}:${item.review_id || `${page.version}:${page.source_revision}`}`}
                  projectId={projectId}
                  item={item}
                  basis={page}
                  canEdit={canEdit}
                  onRetained={async () => {
                    await client.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
                    await refresh();
                  }}
                />
              )),
            )}
          </ul>
          {query.hasNextPage && (
            <Button
              variant="secondary"
              disabled={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              {t('evidence.more')}
            </Button>
          )}
        </div>
      </Dialog>
    </>
  );
}

function EvidenceItem({
  projectId,
  item,
  basis,
  canEdit,
  onRetained,
}: {
  projectId: string;
  item: DefinitionEvidence;
  basis: EvidenceReport;
  canEdit: boolean;
  onRetained: () => Promise<void>;
}) {
  const { t } = useTranslation('knowledge');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sources, setSources] = useState(item.sources);
  const [next, setNext] = useState<number | null>(item.total > item.sources.length ? 0 : null);
  const more = async () => {
    setBusy(true);
    setError('');
    try {
      const page = await evidenceApi.sources(projectId, item.target, basis, next ?? 0);
      setSources((old) => (next === 0 ? page.sources : [...old, ...page.sources]));
      setNext(page.next ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const retain = async () => {
    setBusy(true);
    setError('');
    try {
      await evidenceApi.retain(projectId, {
        target: item.target,
        review_id: item.review_id,
        version: basis.version,
        source_revision: basis.source_revision,
        reason,
      });
      await onRetained();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="item">
      <div className="item-body">
        <strong>{item.label}</strong>
        <p>{item.definition}</p>
        <p>{t(`evidence.status.${item.status}`)}</p>
        <small>{t('evidence.counts', { available: item.available, total: item.total })}</small>
        <ul>
          {sources.map((source) => (
            <li key={source.reference}>
              {source.name || source.document_id || t('evidence.unknownSource')} ·{' '}
              {source.state === 'missing' && source.missing_part === 'analysis'
                ? t('evidence.analysisMissing')
                : t(`evidence.source.${source.state}`)}
              {source.analysis_version != null &&
                ` · ${t('evidence.analysis', { version: source.analysis_version })}`}
            </li>
          ))}
        </ul>
        {next !== null && (
          <Button variant="secondary" disabled={busy} onClick={() => void more()}>
            {t('evidence.moreSources')}
          </Button>
        )}
        {item.review_id && (
          <>
            <p>{t('evidence.question')}</p>
            {canEdit && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void retain();
                }}
              >
                <label>
                  {t('evidence.reason')}
                  <textarea
                    value={reason}
                    maxLength={1000}
                    required
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                <Button type="submit" disabled={busy || !reason.trim()}>
                  {t('evidence.retain')}
                </Button>
              </form>
            )}
          </>
        )}
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </li>
  );
}
