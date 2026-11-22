import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { BookOpen, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  projectGraphApi,
  type IdentityJudgment,
  type ProjectGraphLink,
  type ProjectGraphNode,
} from '../../lib/project-graph';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import { projectFocus, type Focus } from './knowledge-focus';
import { useState } from 'react';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { SourceMapping } from './SourceMapping';
import { keys } from '../../lib/query-keys';
import { nodeText } from '../../lib/unified-concept-graph';
import { Button } from '../../components/Button';

/** Source knowledge uses the existing inspector; it is not an executable concept edit. */
export function ProjectSourceDetail({
  projectId,
  manifest,
  node,
  snapshot,
  onFocus,
  onOpenDocument,
}: {
  projectId: string;
  manifest: string;
  node: ProjectGraphNode;
  snapshot: KnowledgeSnapshot;
  onFocus: (focus: Focus) => void;
  onOpenDocument?: (id: string) => void;
}) {
  const { t } = useTranslation('concepts');
  const draft = useDraft();
  const [mapping, setMapping] = useState(false);
  const read = useInfiniteQuery({
    queryKey: [...keys.projectGraph(projectId), manifest, 'evidence', node.id],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      projectGraphApi.read(
        projectId,
        { manifest, node: node.id, limit: 100, offset: pageParam },
        signal,
      ),
    getNextPageParam: (last) => last.next ?? undefined,
    retry: false,
  });
  const nodes = read.data?.pages.flatMap((page) => page.nodes) ?? [];
  const selected = read.data?.pages[0].focus ?? nodes.find((n) => n.id === node.id) ?? node;
  const source = selected.provenance.find((p) => p.kind === 'source');
  const mappingNode =
    selected.kind === 'concept' &&
    source?.analysis_version &&
    typeof selected.properties.source_page === 'number' &&
    typeof selected.properties.source_concept === 'string'
      ? {
          id: selected.id,
          concept: selected.properties.source_concept,
          page: selected.properties.source_page,
          source: { document_id: source.document_id, analysis_version: source.analysis_version },
        }
      : null;
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">
          {t(`projectGraph.kinds.${node.kind}`, { defaultValue: node.kind })} ·{' '}
          {t('projectGraph.sourceBased')}
        </p>
        <div className="inspector-title">
          <h3>{nodeText(selected).label}</h3>
        </div>
        {nodeText(selected).description && (
          <p className="inspector-lead">{nodeText(selected).description}</p>
        )}
        {selected.scope && Object.values(selected.scope).some(Boolean) && (
          <div className="item-refs" aria-label={t('sourceGraph.context')}>
            {Object.entries(selected.scope)
              .filter(([, value]) => value)
              .map(([key, value]) => (
                <span key={key} className="tag">
                  {t(`projectGraph.scopeLabels.${key}`, { defaultValue: key })}: {value}
                </span>
              ))}
          </div>
        )}
        {draft?.canApply && snapshot.tables.length > 0 && mappingNode && (
          <button type="button" className="inspector-drill" onClick={() => setMapping(true)}>
            {t('sourceGraph.bind')}
          </button>
        )}
      </header>
      {read.isError ? (
        <LoadError error={read.error} onRetry={() => void read.refetch()} />
      ) : read.isPending ? (
        <DocumentLoading />
      ) : (
        <>
          <section className="item-group">
            <h5>{t('projectGraph.connections')}</h5>
            <ul className="item-list">
              {nodes
                .filter((n) => n.id !== node.id)
                .map((neighbor) => (
                  <li key={neighbor.id} className="item">
                    <button
                      type="button"
                      className="item-head"
                      onClick={() => {
                        if (neighbor.kind === 'document') onOpenDocument?.(neighbor.origin_id);
                        else {
                          const focus = projectFocus(neighbor, snapshot);
                          if (focus) onFocus(focus);
                        }
                      }}
                    >
                      <span>
                        <strong>{nodeText(neighbor).label}</strong>
                      </span>
                      <ChevronRight size={14} className="item-chevron" />
                    </button>
                  </li>
                ))}
            </ul>
            {read.hasNextPage && (
              <Button
                variant="secondary"
                disabled={read.isFetchingNextPage}
                onClick={() => void read.fetchNextPage()}
              >
                {t('projectGraph.more')}
              </Button>
            )}
          </section>
          <Namesakes
            projectId={projectId}
            node={node.id}
            links={read.data?.pages.flatMap((page) => page.links) ?? []}
            nodes={nodes}
            canDecide={Boolean(draft?.canApply)}
            onOpenDocument={onOpenDocument}
          />
          <section className="item-group">
            <h5>{t('projectGraph.evidence')}</h5>
            {selected.provenance
              .filter((p) => p.kind === 'source')
              .map((proof, index) => (
                <div key={`${proof.document_id}:${proof.segment}:${index}`} className="item">
                  {proof.quote && <p className="item-body">{proof.quote}</p>}
                  {onOpenDocument && (
                    <button
                      type="button"
                      className="knowledge-version-changes"
                      onClick={() => onOpenDocument(proof.document_id)}
                    >
                      <BookOpen size={14} />
                      {t('projectGraph.openSource')}
                    </button>
                  )}
                </div>
              ))}
          </section>
        </>
      )}
      {mapping && mappingNode && (
        <SourceMapping
          projectId={projectId}
          node={mappingNode}
          snapshot={snapshot}
          onClose={() => setMapping(false)}
        />
      )}
    </div>
  );
}

const NAMESAKE_BASES = new Set(['same-concept-and-name', 'person-decision']);

/** The same name in other documents: maybe the same thing, never taken as one until an
 * editor says so (core/project_graph/namesakes.py). */
function Namesakes({
  projectId,
  node,
  links,
  nodes,
  canDecide,
  onOpenDocument,
}: {
  projectId: string;
  node: string;
  links: ProjectGraphLink[];
  nodes: ProjectGraphNode[];
  canDecide: boolean;
  onOpenDocument?: (id: string) => void;
}) {
  const { t } = useTranslation('concepts');
  const queryClient = useQueryClient();
  const decide = useMutation({
    mutationFn: (body: { subject: string; object: string; judgment: IdentityJudgment }) =>
      projectGraphApi.decideIdentity(projectId, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.projectGraph(projectId) }),
  });
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const pairs = [
    ...new Map(
      links
        .filter(
          (e) =>
            e.kind === 'entity_identity' &&
            NAMESAKE_BASES.has(e.basis ?? '') &&
            (e.subject === node || e.object === node),
        )
        .map((e) => [e.subject === node ? e.object : e.subject, e]),
    ).entries(),
  ];
  if (!pairs.length) return null;
  return (
    <section className="item-group namesakes" aria-label={t('projectGraph.namesakes.title')}>
      <h5>{t('projectGraph.namesakes.title')}</h5>
      <p className="item-body">{t('projectGraph.namesakes.lead')}</p>
      <ul className="item-list">
        {pairs.map(([other, edge]) => {
          const found = byId.get(other);
          const document = found?.provenance.find((p) => p.kind === 'source')?.document_id;
          const ask = (judgment: IdentityJudgment) =>
            decide.mutate({ subject: node, object: other, judgment });
          return (
            <li key={other} className="item namesake" data-judgment={edge.judgment}>
              <div className="namesake-head">
                <strong>{found ? nodeText(found).label : other}</strong>
                <span className="tag">{t(`projectGraph.namesakes.${edge.judgment}`)}</span>
                {document && onOpenDocument && (
                  <button
                    type="button"
                    className="knowledge-version-changes"
                    onClick={() => onOpenDocument(document)}
                  >
                    <BookOpen size={14} />
                    {t('projectGraph.openSource')}
                  </button>
                )}
              </div>
              {canDecide && (
                <div className="namesake-actions">
                  {edge.judgment !== 'confirmed' && (
                    <Button
                      variant="secondary"
                      disabled={decide.isPending}
                      onClick={() => ask('confirmed')}
                    >
                      {t('projectGraph.namesakes.same')}
                    </Button>
                  )}
                  {edge.judgment !== 'distinct' && (
                    <Button
                      variant="ghost"
                      disabled={decide.isPending}
                      onClick={() => ask('distinct')}
                    >
                      {t('projectGraph.namesakes.different')}
                    </Button>
                  )}
                  {edge.judgment !== 'candidate' && (
                    <Button variant="ghost" disabled={decide.isPending} onClick={() => ask('open')}>
                      {t('projectGraph.namesakes.undo')}
                    </Button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {decide.isError && (
        <p className="create-project-error" role="alert">
          {decide.error.message}
        </p>
      )}
    </section>
  );
}
