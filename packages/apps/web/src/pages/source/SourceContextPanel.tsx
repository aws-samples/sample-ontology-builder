import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FileText, Plus } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { keys } from '../../lib/query-keys';
import { contextApi, useContextCapabilities } from '../../lib/source-context';
import { combineLive, liveInterval } from '../../lib/realtime';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { SourceContextFields, NO_ATTACHMENT } from './SourceContextFields';
import { CandidateReviewLink, useCandidateStatus } from './CandidateReview';
import { SourceContextReviewDialog } from './SourceContextReview';

export function SourceContextPanel({
  projectId,
  sourceId,
  canEdit,
}: {
  projectId: string;
  sourceId: string;
  canEdit: boolean;
}) {
  const { t } = useTranslation('sourceContext');
  const cache = useQueryClient();
  const options = useContextCapabilities(projectId, canEdit);
  const [adding, setAdding] = useState(false);
  const [reviewing, setReviewing] = useState<string | null>(null);
  const [attachment, setAttachment] = useState(NO_ATTACHMENT);
  const summarized = canEdit && options.data?.can_review === true;
  // The summary is the source's drafts, their analyses and what knowledge is active.
  const key = keys.sourceContext(projectId, sourceId);
  const live = combineLive([
    useRealtimeQuery(projectId, 'source_context', key, '', summarized, true, sourceId),
    useRealtimeQuery(projectId, 'analysis', key, '', summarized, true, sourceId),
    useRealtimeQuery(projectId, 'knowledge', key, '', summarized),
  ]);
  const context = useQuery({
    queryKey: key,
    queryFn: () => contextApi.status(projectId, sourceId),
    enabled: summarized,
    refetchInterval: (query) => {
      const working = Boolean(
        query.state.data?.drafts?.some(
          (draft) =>
            ['waiting_documents', 'preparing', 'waiting_catalog'].includes(draft.phase) ||
            (draft.phase === 'analyzing' &&
              (!draft.analysis_status || draft.analysis_status === 'running')),
        ),
      );
      return liveInterval(live, working, working ? 4000 : false);
    },
  });
  const latest = context.data?.drafts?.[0];
  const applied =
    !!latest?.confirmed_revision && context.data?.active_revision === latest.confirmed_revision;
  const made = latest?.analysis_status === 'succeeded' && latest.candidate && !applied;
  const candidate = useCandidateStatus(projectId, latest?.knowledge_version, Boolean(made));
  if (!canEdit || !options.data?.can_review) return null;
  if (!options.data.enabled && !context.data?.drafts?.length) return null;
  function closeAdd() {
    setAdding(false);
    setAttachment(NO_ATTACHMENT);
    void cache.invalidateQueries({ queryKey: keys.sourceContext(projectId, sourceId) });
  }
  return (
    <section className="source-context-panel">
      <div className="context-section-heading">
        <strong>
          <FileText size={16} aria-hidden="true" />
          {t('attachTitle')}
        </strong>
        {options.data.enabled && (
          <Button variant="ghost" onClick={() => setAdding(true)}>
            <Plus size={14} aria-hidden="true" />
            {t('addMaterials')}
          </Button>
        )}
      </div>
      {latest ? (
        <div className="context-inline-actions">
          <div>
            <p>{t('attached', { count: latest.materials.length })}</p>
            <span className="field-hint">
              {applied
                ? t('active')
                : candidate === 'discarded'
                  ? t('candidateDiscarded', { version: latest.knowledge_version ?? '…' })
                  : made
                    ? t('candidate', { version: latest.knowledge_version ?? '…' })
                    : t(`phase.${latest.phase}`)}
            </span>
            {candidate === 'candidate' && latest.knowledge_version != null && (
              <CandidateReviewLink version={latest.knowledge_version} />
            )}
          </div>
          <Button
            variant={latest.phase === 'review' ? 'primary' : 'secondary'}
            onClick={() => setReviewing(latest.id)}
          >
            {t('openReview')}
          </Button>
        </div>
      ) : (
        <p className="field-hint">{t('attachHint')}</p>
      )}
      {context.isError && (
        <p role="alert" className="form-error">
          {context.error.message}
        </p>
      )}
      <Dialog
        open={adding}
        title={t('addMaterials')}
        onClose={closeAdd}
        wide
        className="context-add-dialog"
      >
        <div className="context-add">
          <SourceContextFields
            projectId={projectId}
            sourceId={sourceId}
            onChange={setAttachment}
            folded={false}
          />
        </div>
        <footer className="context-add-footer">
          <Button variant="ghost" onClick={closeAdd}>
            {t('close')}
          </Button>
          <Button
            disabled={!attachment.ready || !attachment.draftId}
            onClick={() => {
              const id = attachment.draftId;
              closeAdd();
              if (id) setReviewing(id);
            }}
          >
            {t('openReview')}
          </Button>
        </footer>
      </Dialog>
      {reviewing && (
        <SourceContextReviewDialog
          projectId={projectId}
          draftId={reviewing}
          writable={options.data.enabled}
          onReplace={setReviewing}
          onClose={() => {
            setReviewing(null);
            void cache.invalidateQueries({ queryKey: keys.sources(projectId) });
          }}
        />
      )}
    </section>
  );
}
