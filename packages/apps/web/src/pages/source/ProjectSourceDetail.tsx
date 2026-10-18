import { useInfiniteQuery } from '@tanstack/react-query';
import { BookOpen, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { projectGraphApi, type ProjectGraphNode } from '../../lib/project-graph';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import { projectFocus, type Focus } from './knowledge-focus';
import { useState } from 'react';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { useDraft } from './DraftContext';
import { SourceMapping } from './SourceMapping';
import { keys } from '../../lib/query-keys';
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
          <h3>{selected.label}</h3>
        </div>
        {selected.description && <p className="inspector-lead">{selected.description}</p>}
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
                        <strong>{neighbor.label}</strong>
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
