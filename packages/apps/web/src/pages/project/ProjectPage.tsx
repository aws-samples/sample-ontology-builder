import { useProjectName } from '../../app/AppShell';
import { keys } from '../../lib/query-keys';
import { answerTranslationEnabled } from '../../lib/config';
import { AnswerWordingProject } from './AnswerWording';
import { HeaderPortal } from '../../app/HeaderSlot';
import { setAnswerTrace } from '../../lib/answer-trace';
import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from '../../lib/api';
import { Dialog } from '../../components/Dialog';
import { KnowledgeReviewWorkspace } from './KnowledgeReviewWorkspace';
import { useTranslation } from 'react-i18next';
import { useParams } from 'react-router';
import { NotFound } from '../../app/RouteError';
import { LoadError, isAbsent } from '../../components/LoadError';
import { useProjectActivity } from '../../lib/activity';
import { ApiError } from '../../lib/api';
import { documentLibrary } from '../../lib/document-library';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { Conversation } from './Conversation';
import { CsvUploadDialog } from './CsvUploadDialog';
import { FileUploadDialog } from './FileUploadDialog';
import { fileUploadsEnabled } from '../../lib/sources';
import { FallthroughDialog } from './FallthroughDialog';
import { KnowledgePanel, summaries } from './KnowledgePanel';
import { useSourceKnowledge } from '../../lib/source-knowledge';
import { OverlapReview } from './OverlapReview';
import { PendingReview } from './PendingReview';
import { ProposalReview } from './ProposalReview';
import { SourcesModal } from './SourcesModal';
import { StewardDock } from './StewardDock';
import { useProjectReads } from './useProjectReads';
import { useProjectWindows } from './useProjectWindows';
import { ProjectSettingsControl } from './ProjectSettingsControl';
import { McpConnect } from './McpConnect';
import './project.css';
import { isAccessError } from '../../lib/query-access';

function retainedData<T>({ data, error }: { data: T | undefined; error: Error | null }) {
  // Keep settled content during a transient background failure, but never retain
  // data after the server says it is absent or the reader may no longer see it.
  return isAccessError(error) ? undefined : data;
}

/**
 * The project page: the knowledge panel beside the conversation, the sources window and
 * the dialogs over them, and the steward dock around it all. What it reads, and when it
 * comes in, is useProjectReads; what is open over it is useProjectWindows; the
 * conversation is Conversation.
 */
export function ProjectPage() {
  const UploadDialog = fileUploadsEnabled() ? FileUploadDialog : CsvUploadDialog;
  const { t } = useTranslation('project');
  const { t: reviewText } = useTranslation('review');
  const { projectId = '' } = useParams();
  const projectName = useProjectName(projectId).name;
  const [registryOpen, setRegistryOpen] = useState(false);

  const {
    modal,
    setModal,
    openKnowledge,
    openSource,
    openSources,
    start,
    connecting,
    setConnecting,
    uploading,
    setUploading,
    passedOnOpen,
    setPassedOnOpen,
    reviewing,
    setReviewing,
  } = useProjectWindows();
  const {
    project,
    sources,
    knowledge,
    documents,
    collections,
    webSources,
    changes,
    recent,
    role,
    canImprove,
    arriving,
    panelLoading,
    knowledgeRealtime,
    failed,
  } = useProjectReads(projectId);
  const registrySettings = useQuery({
    queryKey: keys.review.settings(projectId),
    queryFn: ({ signal }) =>
      request<{ enabled: boolean; mode: string; manual_review?: boolean }>(
        `/projects/${projectId}/knowledge/review/settings`,
        { signal },
      ),
    enabled: knowledgeRealtime !== 'connecting',
    retry: false,
  });
  const sourceKnowledge = useSourceKnowledge(
    projectId,
    project.isSuccess && !knowledge.isPending && !knowledge.data?.snapshot.tables.length,
  );
  // The conversation's way to ask, for what asks from the sources window.
  const askHere = useRef<((question: string) => void) | null>(null);
  const activity = useProjectActivity(
    projectId,
    (sources.data?.sources ?? []).map((s) => s.id),
  );
  if (project.isError) {
    // A project not there, or not this person's, has no page; any other failure is said.
    const status = project.error instanceof ApiError ? project.error.status : 0;
    if (status === 404 || status === 403) return <NotFound />;
    return (
      <div className="page-status">
        <LoadError error={project.error} onRetry={() => void project.refetch()} />
      </div>
    );
  }

  const documentData = retainedData(documents);
  const collectionData = retainedData(collections);
  const webData = retainedData(webSources);
  const sourcePage = retainedData(sourceKnowledge);
  const reviewSettings = retainedData(registrySettings);
  const activeKnowledge = retainedData(knowledge);
  const collectionRows = collectionData?.collections ?? [];
  const documentsReady =
    Boolean(documentData?.some((doc) => doc.analysis_version != null)) ||
    collectionRows.some((c) => c.documents > 0);
  const hasDocuments =
    Boolean(sourcePage?.indexed?.documents) ||
    Boolean(documentData?.length) ||
    collectionRows.some((c) => c.documents > 0 || c.import.phase !== 'cancelled') ||
    Boolean(webData?.sources?.length);
  const libraryReady =
    documentData !== undefined &&
    (collectionData !== undefined || isAbsent(collections.error)) &&
    (webData !== undefined || isAbsent(webSources.error));
  // The conversation and deck enter together after the same essential reads.
  // Decisions, history and document counts fill in independently: a slow secondary
  // endpoint must not leave the entire knowledge column empty.
  const workspaceLoading =
    arriving || knowledgeRealtime === 'connecting' || knowledge.isPending || sources.isPending;
  const headerReady =
    !workspaceLoading &&
    ![registrySettings, documents, collections, webSources].some((query) => query.isPending);
  const items = summaries(
    sources.data?.sources.length,
    libraryReady
      ? documentLibrary(documentData, collectionRows, webData?.sources ?? []).length
      : undefined,
    t,
    // None applied yet is none defined, not one still being read.
    knowledge.data === null
      ? 0
      : knowledge.data
        ? (knowledge.data.snapshot.terms ?? []).length
        : undefined,
  );
  return (
    <AnswerWordingProject.Provider value={answerTranslationEnabled() ? projectId : null}>
      <StewardDock projectId={projectId} canEdit={role !== 'viewer'}>
        <HeaderPortal name="review" ready={headerReady}>
          {project.data && canImprove && (
            <ProjectSettingsControl key={projectId} project={project.data} />
          )}
          {project.data && <McpConnect key={`mcp-${projectId}`} projectId={projectId} />}
        </HeaderPortal>
        <div className="project-canvas">
          {failed.length > 0 && (
            <div className="project-load-error">
              <LoadError
                error={failed[0].error}
                compact
                onRetry={() => failed.forEach((q) => void q.refetch())}
              />
            </div>
          )}
          <div className="glass-workspace" data-arriving={workspaceLoading || undefined}>
            <Conversation
              knowledgePanel={
                <div className="arrival-part" inert={workspaceLoading}>
                  <KnowledgePanel
                    key={projectId}
                    projectName={projectName}
                    onOpenReview={() => setRegistryOpen(true)}
                    sourceKnowledge={sourcePage}
                    loading={
                      workspaceLoading ||
                      panelLoading ||
                      (sourceKnowledge.isPending && sourceKnowledge.fetchStatus === 'fetching')
                    }
                    snapshot={retainedData(knowledge)?.snapshot}
                    sources={items}
                    running={activity.running}
                    recent={recent.data?.reached}
                    onOpenKnowledge={openKnowledge}
                    onOpenSources={openSources}
                  />
                </div>
              }
              arriving={workspaceLoading}
              onTrace={setAnswerTrace}
              projectId={projectId}
              enabled={(sources.data?.sources.length ?? 0) > 0 || hasDocuments}
              documentReady={documentsReady || Boolean(sourcePage?.has_usable_knowledge)}
              hasDocuments={hasDocuments}
              sourceCount={sources.data?.sources.length ?? 0}
              sourcesKnown={sources.isSuccess}
              running={activity.running[0]}
              canConnect={role !== 'viewer'}
              onAskReady={(send) => {
                askHere.current = send;
              }}
              onStart={start}
              canEdit={canImprove}
              onOpenKnowledge={(trace) => openKnowledge(undefined, undefined, trace)}
            />
          </div>

          <SourcesModal
            projectId={projectId}
            open={modal !== null}
            selected={modal?.selected}
            knowledgeAt={modal?.knowledgeAt}
            knowledgeVersion={modal?.knowledgeVersion}
            knowledgeTrace={modal?.knowledgeTrace}
            running={activity.running[0]}
            sourceId={modal?.sourceId}
            origin={modal?.origin ?? {}}
            items={items}
            sources={sources.data?.sources}
            // None applied yet (null) is told apart from still reading it and from failing to.
            snapshot={activeKnowledge === null ? null : activeKnowledge?.snapshot}
            snapshotError={knowledge.isError ? knowledge.error : undefined}
            onRetrySnapshot={() => void knowledge.refetch()}
            canEdit={role !== 'viewer'}
            canManage={role === 'owner'}
            onSelect={(selected) => setModal((current) => current && { ...current, selected })}
            onOpenSource={(sourceId) => setModal((current) => current && { ...current, sourceId })}
            onClose={() => setModal(null)}
            onConnect={() => {
              setModal(null);
              setConnecting(true);
            }}
            onAsk={(question) => {
              setModal(null);
              askHere.current?.(question);
            }}
          />
          {activity.finished && (
            <div className="toast" role="status">
              <span
                className="toast-dot"
                data-status={activity.finished.status}
                aria-hidden="true"
              />
              {activity.finished.status === 'succeeded'
                ? t('page.analysisDone', { version: activity.finished.knowledge_version ?? '' })
                : t('page.analysisFailed')}
              <button type="button" onClick={activity.dismiss} aria-label={t('page.dismiss')}>
                ×
              </button>
            </div>
          )}
          <PendingReview
            projectId={projectId}
            snapshot={knowledge.data?.snapshot}
            canApply={canImprove}
            open={reviewing === 'pending'}
            onClose={() => setReviewing(null)}
          />
          {registryOpen && (
            <Dialog
              open
              className="project-review-dialog"
              onClose={() => setRegistryOpen(false)}
              title={reviewText('registry.title')}
            >
              <KnowledgeReviewWorkspace
                projectId={projectId}
                snapshot={retainedData(knowledge)?.snapshot}
                changes={retainedData(changes)?.changes ?? []}
                canEdit={canImprove}
                registry={reviewSettings}
                onOpenKnowledge={(at, version) => {
                  setRegistryOpen(false);
                  openKnowledge(at, version);
                }}
              />
            </Dialog>
          )}
          <OverlapReview
            projectId={projectId}
            snapshot={knowledge.data?.snapshot}
            open={reviewing === 'overlaps'}
            onClose={() => setReviewing(null)}
          />
          <ProposalReview
            projectId={projectId}
            snapshot={knowledge.data?.snapshot}
            canApply={canImprove}
            open={reviewing === 'proposals'}
            onClose={() => setReviewing(null)}
            onOpenKnowledge={(at) => openKnowledge(at)}
          />
          <FallthroughDialog
            projectId={projectId}
            open={passedOnOpen}
            onClose={() => setPassedOnOpen(false)}
          />
          <UploadDialog
            projectId={projectId}
            open={uploading}
            onClose={() => setUploading(false)}
            onSaved={openSource}
          />
          <ConnectDatabaseDialog
            projectId={projectId}
            open={connecting}
            onClose={() => setConnecting(false)}
            onSaved={openSource}
            onChooseCsv={() => setUploading(true)}
          />
        </div>
      </StewardDock>
    </AnswerWordingProject.Provider>
  );
}
