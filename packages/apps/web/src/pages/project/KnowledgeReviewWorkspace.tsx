import {
  ArrowLeft,
  BookOpen,
  CheckCheck,
  MessageSquare,
  ScanSearch,
  SlidersHorizontal,
} from 'lucide-react';
import { useId, useLayoutEffect, useMemo, useRef, useState, type ComponentProps } from 'react';
import { useTranslation } from 'react-i18next';
import { TabList, panelId, tabId } from '../../components/Tabs';
import { conceptGraph } from '../../lib/concept-graph';
import {
  initialKnowledge,
  overlapping,
  proposalsOf,
  type ChangeSet,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import { useProjectAccessEpoch } from '../../lib/useRealtime';
import { DraftProvider } from '../source/DraftContext';
import { EvidenceReview } from '../source/EvidenceReview';
import { conceptsToReview } from '../source/KnowledgeLists';
import type { View } from '../source/knowledge-focus';
import { ProposalWorkspace } from '../source/ProposalWorkspace';
import { DecisionInbox } from './DecisionInbox';
import { FallthroughReport } from './FallthroughDialog';
import { GapQueue } from './GapQueue';
import { KnowledgeReviewCase, KnowledgeReviewInbox } from './KnowledgeReviewInbox';
import { KnowledgeReviewTools } from './KnowledgeReviewTools';
import { OverlapReviewContent } from './OverlapReview';
import { PendingReviewContent } from './PendingReview';
import './knowledge-review-workspace.css';

type Tab = 'decisions' | 'definitions' | 'questions' | 'gaps';
type Detail = { kind: 'registry' | 'pending' | 'proposals' | 'overlaps'; id: string };
const ICON = {
  decisions: CheckCheck,
  definitions: BookOpen,
  questions: MessageSquare,
  gaps: ScanSearch,
};
const stayInWorkspace = () => {};

export function KnowledgeReviewWorkspace(props: ComponentProps<typeof ReviewWorkspace>) {
  const epoch = useProjectAccessEpoch(props.projectId);
  return (
    <DraftProvider
      key={`${props.projectId}:${epoch}`}
      projectId={props.projectId}
      canApply={props.canEdit}
    >
      <ReviewWorkspace {...props} />
    </DraftProvider>
  );
}

/** One decision queue, its review details, and the evidence or questions that inform it. */
function ReviewWorkspace({
  projectId,
  snapshot,
  changes,
  canEdit,
  registry,
  onOpenKnowledge,
}: {
  projectId: string;
  snapshot: KnowledgeSnapshot | undefined;
  changes: ChangeSet[];
  canEdit: boolean;
  registry?: { enabled: boolean; mode: string; manual_review?: boolean };
  onOpenKnowledge: (at?: View, version?: number) => void;
}) {
  const { t } = useTranslation('review');
  const { t: projectText } = useTranslation('project');
  const [tab, setTab] = useState<Tab>('decisions');
  const [detail, setDetail] = useState<Detail | null>(null);
  const tabs: Tab[] = [
    'decisions',
    ...(registry?.enabled ? (['definitions'] as const) : []),
    'questions',
    ...(canEdit ? (['gaps'] as const) : []),
  ];
  const id = useId();
  const tools = useRef<HTMLDetailsElement>(null);
  const queue = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (detail) back.current?.focus();
  }, [detail]);
  const canReviewDefinitions =
    canEdit && Boolean(registry?.manual_review || registry?.mode === 'review');
  const knowledge = useMemo(() => snapshot ?? initialKnowledge(projectId), [snapshot, projectId]);
  const pending = changes.filter((change) => change.status === 'pending');
  const repeated = overlapping(pending).length;
  const proposals = proposalsOf(
    knowledge.tables,
    knowledge.metrics,
    knowledge.definition_pairs,
  ).length;
  const doubted = useMemo(
    () =>
      conceptsToReview({
        snapshot: knowledge,
        tables: knowledge.tables,
        joins: knowledge.joins,
        metrics: knowledge.metrics,
        concepts: conceptGraph(knowledge, knowledge.tables),
        documents: [],
        pending: [],
      }).length,
    [knowledge],
  );
  const openDetail = (kind: string, itemId: string) => {
    if (tools.current) tools.current.open = false;
    setTab('decisions');
    setDetail({
      kind: kind === 'registry' || kind === 'pending' || kind === 'overlaps' ? kind : 'proposals',
      id: itemId,
    });
  };
  const backToQueue = () => {
    setDetail(null);
    requestAnimationFrame(() =>
      queue.current?.querySelector<HTMLButtonElement>('.decision-inbox-actionbar button')?.focus(),
    );
  };
  const toolsAvailable = pending.length > 0 || proposals > 0 || repeated > 0 || doubted > 0;
  return (
    <div className="review-workspace">
      <div className="review-workspace-nav">
        <TabList
          label={t('workspace.navigation')}
          tabs={tabs}
          value={tab}
          idBase={id}
          className="review-workspace-tabs"
          onChange={(next) => {
            if (tools.current) tools.current.open = false;
            setTab(next);
            setDetail(null);
          }}
          render={(key) => {
            const Icon = ICON[key];
            return (
              <>
                <Icon size={16} aria-hidden="true" />
                {t(`workspace.tabs.${key}`)}
              </>
            );
          }}
        />
        {(toolsAvailable || registry?.enabled) && (
          <details
            ref={tools}
            className="review-workspace-tools"
            onKeyDown={(event) => {
              if (event.key === 'Escape' && tools.current?.open) {
                event.preventDefault();
                event.stopPropagation();
                tools.current.open = false;
                tools.current.querySelector('summary')?.focus();
              }
            }}
          >
            <summary title={t('workspace.tools')}>
              <SlidersHorizontal size={15} aria-hidden="true" />
              <span>{t('workspace.tools')}</span>
            </summary>
            <div className="review-workspace-tools-menu">
              {pending.length > 0 && (
                <button type="button" onClick={() => openDetail('pending', '')}>
                  {projectText('panel.pendingChanges')} <span>{pending.length}</span>
                </button>
              )}
              {proposals > 0 && (
                <button type="button" onClick={() => openDetail('proposals', '')}>
                  {projectText('panel.changedMetrics')} <span>{proposals}</span>
                </button>
              )}
              {repeated > 0 && (
                <button type="button" onClick={() => openDetail('overlaps', '')}>
                  {projectText('panel.repeated')} <span>{repeated}</span>
                </button>
              )}
              {doubted > 0 && (
                <button
                  type="button"
                  onClick={() =>
                    onOpenKnowledge({ focus: { kind: 'list', list: 'reviews' }, drill: null })
                  }
                >
                  {projectText('panel.doubtedConcepts')} <span>{doubted}</span>
                </button>
              )}
              {registry?.enabled && (
                <>
                  <EvidenceReview projectId={projectId} canEdit={canReviewDefinitions} />
                  {canReviewDefinitions && <KnowledgeReviewTools projectId={projectId} />}
                </>
              )}
            </div>
          </details>
        )}
      </div>
      <p className="review-workspace-purpose">{t(`workspace.intro.${tab}`)}</p>
      <div
        id={panelId(id, 'decisions')}
        role="tabpanel"
        aria-labelledby={tabId(id, 'decisions')}
        className="review-workspace-panel"
        hidden={tab !== 'decisions'}
      >
        {/* Keep the selected decision, filters and page when returning from its review. */}
        <div ref={queue} className="review-workspace-queue" hidden={detail !== null}>
          <DecisionInbox
            projectId={projectId}
            snapshot={snapshot}
            changes={changes}
            canEdit={canEdit}
            embedded
            onClose={stayInWorkspace}
            onOpen={openDetail}
          />
        </div>
        {detail && (
          <div className="review-workspace-drill">
            <button
              ref={back}
              type="button"
              className="review-workspace-back"
              onClick={backToQueue}
            >
              <ArrowLeft size={15} aria-hidden="true" />
              {t('workspace.back')}
            </button>
            <div className="review-workspace-detail" key={`${detail.kind}:${detail.id}`}>
              {detail.kind === 'registry' &&
                (registry?.enabled ? (
                  <KnowledgeReviewCase
                    projectId={projectId}
                    id={detail.id}
                    canEdit={canReviewDefinitions}
                  />
                ) : (
                  <p>{t('workspace.definitionsUnavailable')}</p>
                ))}
              {detail.kind === 'pending' && (
                <PendingReviewContent
                  projectId={projectId}
                  snapshot={knowledge}
                  canApply={canEdit}
                  initialChange={detail.id.replace(/^change:/, '') || undefined}
                />
              )}
              {detail.kind === 'proposals' && (
                <ProposalWorkspace
                  projectId={projectId}
                  snapshot={knowledge}
                  initialDecision={detail.id || undefined}
                  singleDecision={Boolean(detail.id)}
                  onFocus={(focus) => onOpenKnowledge({ focus, drill: null })}
                />
              )}
              {detail.kind === 'overlaps' && (
                <OverlapReviewContent projectId={projectId} snapshot={knowledge} />
              )}
            </div>
          </div>
        )}
      </div>
      {registry?.enabled && (
        <div
          id={panelId(id, 'definitions')}
          role="tabpanel"
          aria-labelledby={tabId(id, 'definitions')}
          className="review-workspace-panel"
          hidden={tab !== 'definitions'}
        >
          {tab === 'definitions' && (
            <KnowledgeReviewInbox
              projectId={projectId}
              canEdit={canReviewDefinitions}
              observe={registry.mode === 'observe' && !registry.manual_review}
              embedded
            />
          )}
        </div>
      )}
      <div
        id={panelId(id, 'questions')}
        role="tabpanel"
        aria-labelledby={tabId(id, 'questions')}
        className="review-workspace-panel review-workspace-questions"
        hidden={tab !== 'questions'}
      >
        {tab === 'questions' && <FallthroughReport projectId={projectId} />}
      </div>
      {canEdit && (
        <div
          id={panelId(id, 'gaps')}
          role="tabpanel"
          aria-labelledby={tabId(id, 'gaps')}
          className="review-workspace-panel"
          hidden={tab !== 'gaps'}
        >
          {tab === 'gaps' && <GapQueue projectId={projectId} snapshot={snapshot} />}
        </div>
      )}
    </div>
  );
}
