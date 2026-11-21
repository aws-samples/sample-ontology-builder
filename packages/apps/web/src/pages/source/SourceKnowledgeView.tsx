import { keys } from '../../lib/query-keys';
import { useMemo, useState } from 'react';
import { useQuery, useMutation } from '@tanstack/react-query';
import { BookOpen, ChevronRight, Network, Search } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { LoadError } from '../../components/LoadError';
import { DocumentLoading } from '../documents/DocumentLoading';
import {
  sourceKnowledgeApi,
  useSourceKnowledge,
  type SourceNode,
} from '../../lib/source-knowledge';
import { useKnowledge } from './KnowledgeView';
import { pickText } from '../../lib/display-text';
import { shown, shownLabel } from '../../lib/knowledge';
import './source-knowledge.css';
import { SourceMapping } from './SourceMapping';

/** A node's words as the reader reads them: its form in the screen's language, prepared
 * with its document's analysis, where it has one (display-text.pickText). */
function shownNode(node: SourceNode): SourceNode {
  const picked = pickText({ label: node.label, description: node.description, forms: node.i18n });
  return { ...node, label: picked.label, description: picked.description };
}

export function SourceKnowledgeView({
  projectId,
  onCanonical,
  onDocument,
  canEdit = false,
}: {
  projectId: string;
  onCanonical: () => void;
  onDocument?: (id: string) => void;
  canEdit?: boolean;
}) {
  const { t } = useTranslation('concepts');
  const [cursor, setCursor] = useState('');
  const [selected, setSelected] = useState<SourceNode | null>(null);
  const [search, setSearch] = useState('');
  const [mapping, setMapping] = useState(false);
  const neighbors = useMutation({
    mutationFn: (node: SourceNode) => sourceKnowledgeApi.neighbors(projectId, node),
  });
  const read = useSourceKnowledge(projectId, true, cursor);
  const canonical = useKnowledge(projectId);
  const nodes = read.isSuccess
    ? [
        ...new Map(
          [
            ...read.data.nodes,
            ...(neighbors.data?.nodes.filter((node) =>
              read.data.source_revisions.some(
                (source) =>
                  source.document_id === node.source.document_id &&
                  source.analysis_version === node.source.analysis_version,
              ),
            ) ?? []),
          ].map((node) => [node.id, shownNode(node)]),
        ).values(),
      ]
    : [];
  const projectNodes = (
    canonical.isSuccess && !read.isError ? (canonical.data?.snapshot.concepts ?? []) : []
  )
    .slice(0, 24)
    .map((concept) => ({
      id: `canonical:${concept.name}`,
      label: shownLabel(concept, concept.name),
      description: shown(concept).description,
      kind: 'concept' as const,
      basis: 'project' as const,
    }));
  const edges = [
    ...new Map(
      [
        ...(read.isSuccess ? read.data.edges : []),
        ...(neighbors.data?.edges.filter(
          (edge) =>
            read.isSuccess &&
            read.data.source_revisions.some(
              (source) =>
                source.document_id === edge.source.document_id &&
                source.analysis_version === edge.source.analysis_version,
            ),
        ) ?? []),
      ].map((edge) => [
        edge.id,
        { ...edge, label: pickText({ label: edge.label, forms: edge.i18n }).label },
      ]),
    ).values(),
  ];
  const visible = [...nodes, ...projectNodes].filter((node) =>
    `${node.label} ${node.description} ${'source' in node ? node.source.name : ''}`
      .toLocaleLowerCase()
      .includes(search.trim().toLocaleLowerCase()),
  );
  const coordinates = useMemo(
    () =>
      new Map(
        visible.map((node, index) => [
          node.id,
          {
            x: 90 + (index % 4) * 180,
            y: 65 + Math.floor(index / 4) * 105,
          },
        ]),
      ),
    [visible],
  );
  const height = Math.max(330, Math.ceil(visible.length / 4) * 105 + 30);
  const selection =
    selected &&
    nodes.find(
      (node) =>
        node.id === selected.id &&
        node.source.analysis_version === selected.source.analysis_version,
    );
  const evidence = useQuery({
    queryKey: keys.sourceEvidence(projectId, selection?.id, selection?.source.analysis_version),
    queryFn: () => sourceKnowledgeApi.evidence(projectId, selection!),
    enabled: Boolean(selection),
    retry: false,
    staleTime: 0,
  });
  return (
    <section className="source-knowledge-view" aria-label={t('sourceGraph.title')}>
      <header className="source-knowledge-header">
        <div>
          <h2>{t('sourceGraph.title')}</h2>
          <p>{t('sourceGraph.intro')}</p>
        </div>
        {canonical.data && (
          <Button variant="secondary" onClick={onCanonical}>
            {t('sourceGraph.canonical', { version: canonical.data.version.version })}
          </Button>
        )}
      </header>
      {read.data && (
        <div className="source-knowledge-status">
          <BookOpen size={17} aria-hidden="true" />
          <span>
            {t('sourceGraph.available', {
              documents: read.data.indexed.documents,
              nodes: read.data.indexed.nodes,
              edges: read.data.indexed.edges,
            })}
          </span>
          <span>{t('sourceGraph.noApproval')}</span>
        </div>
      )}
      <label className="source-knowledge-search">
        <Search size={16} aria-hidden="true" />
        <input
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          aria-label={t('sourceGraph.search')}
          placeholder={t('sourceGraph.search')}
        />
      </label>
      <div className="source-knowledge-workspace">
        <div className="source-knowledge-canvas">
          {read.isPending && <DocumentLoading />}
          {read.isError && (
            <LoadError
              error={read.error}
              onRetry={() => {
                setCursor('');
                void read.refetch();
              }}
            />
          )}
          {!!visible.length && (
            <svg viewBox={`0 0 760 ${height}`} role="group" aria-label={t('sourceGraph.title')}>
              <defs>
                <marker
                  id="source-arrow"
                  markerWidth="7"
                  markerHeight="7"
                  refX="6"
                  refY="3.5"
                  orient="auto"
                >
                  <path d="M0,0 L7,3.5 L0,7" fill="currentColor" />
                </marker>
              </defs>
              {[
                ...edges,
                ...(canonical.data?.snapshot.relation_types ?? []).map((edge) => ({
                  id: `canonical:${edge.name}`,
                  subject: `canonical:${edge.domain}`,
                  object: `canonical:${edge.range}`,
                  label: edge.label,
                })),
              ].map((edge) => {
                const from = coordinates.get(edge.subject),
                  to = coordinates.get(edge.object);
                const length = from && to ? Math.hypot(to.x - from.x, to.y - from.y) || 1 : 1;
                const dx = from && to ? (to.x - from.x) / length : 0;
                const dy = from && to ? (to.y - from.y) / length : 0;
                return from && to ? (
                  <g key={edge.id} className="source-knowledge-edge">
                    <line
                      x1={from.x + dx * 25}
                      y1={from.y + dy * 25}
                      x2={to.x - dx * 28}
                      y2={to.y - dy * 28}
                      markerEnd="url(#source-arrow)"
                    />
                    <text x={(from.x + to.x) / 2} y={(from.y + to.y) / 2 - 9} textAnchor="middle">
                      {edge.label.length > 18 ? edge.label.slice(0, 18) + '…' : edge.label}
                    </text>
                    <title>{edge.label}</title>
                  </g>
                ) : null;
              })}
              {visible.map((node) => {
                const at = coordinates.get(node.id)!;
                return (
                  <g
                    key={node.id}
                    transform={`translate(${at.x},${at.y})`}
                    role="button"
                    tabIndex={0}
                    aria-label={node.label}
                    onClick={() => (node.basis === 'project' ? onCanonical() : setSelected(node))}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        if (node.basis === 'project') onCanonical();
                        else setSelected(node);
                      }
                    }}
                    className="source-knowledge-node"
                    data-selected={selection?.id === node.id}
                    data-basis={node.basis}
                  >
                    <circle r="23" />
                    <text textAnchor="middle" y="4">
                      {node.kind === 'entity' ? '●' : node.kind === 'concept' ? '◇' : '≡'}
                    </text>
                    <text textAnchor="middle" y="44">
                      {node.label.length > 19 ? `${node.label.slice(0, 18)}…` : node.label}
                    </text>
                    <title>
                      {node.label} ·{' '}
                      {'source' in node ? node.source.name : t('sourceGraph.projectBasis')}
                    </title>
                  </g>
                );
              })}
            </svg>
          )}
          {!read.isPending && !read.isError && !visible.length && <p>{t('sourceGraph.empty')}</p>}
        </div>
        <aside className="source-knowledge-inspector">
          {selection ? (
            <>
              <span className="source-knowledge-badge">{t('sourceGraph.sourceClaim')}</span>
              <h3>{selection.label}</h3>
              <p>{selection.description}</p>
              <p>
                {selection.source.name} ·{' '}
                {t('sourceGraph.analysisVersion', { version: selection.source.analysis_version })}
              </p>
              {selection.source.coverage && (
                <p>
                  {t('sourceGraph.coverage', {
                    read: selection.source.coverage.grounded_segments.length,
                    total: selection.source.coverage.segments_total,
                    failed: selection.source.coverage.failed_batches,
                  })}
                </p>
              )}
              {evidence.isSuccess && evidence.data.mapping && (
                <p>
                  {t('sourceGraph.mapping')}: {evidence.data.mapping.label}
                </p>
              )}
              {selection.canonical_iri && (
                <p>
                  {t('sourceGraph.mapping')}: {selection.mapping_basis}
                </p>
              )}
              <Button
                variant="secondary"
                disabled={neighbors.isPending}
                onClick={() => neighbors.mutate(selection)}
              >
                {t('sourceGraph.expand')}
              </Button>
              {neighbors.isError && <LoadError error={neighbors.error} />}
              {canEdit &&
                selection.kind === 'concept' &&
                Boolean(canonical.data?.snapshot.tables.length) && (
                  <Button variant="secondary" onClick={() => setMapping(true)}>
                    {t('sourceGraph.bind')}
                  </Button>
                )}
              <h4>{t('sourceGraph.context')}</h4>
              <dl>
                {Object.entries(selection.source.scope)
                  .filter(([key]) => !['document_id', 'collection_id'].includes(key))
                  .map(([key, value]) => (
                    <div key={key}>
                      <dt>{key}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
              </dl>
              <h4>{t('sourceGraph.evidence')}</h4>
              {evidence.isPending && <DocumentLoading />}
              {evidence.isError && (
                <LoadError error={evidence.error} onRetry={() => void evidence.refetch()} />
              )}
              {evidence.isSuccess &&
                evidence.data.evidence.map((entry, index) => (
                  <blockquote key={index}>
                    <p>{entry.quote}</p>
                    <small>{t('sourceGraph.segment', { number: entry.segment + 1 })}</small>
                  </blockquote>
                ))}
              {onDocument && (
                <Button
                  variant="secondary"
                  onClick={() => onDocument(selection.source.document_id)}
                >
                  {t('sourceGraph.openDocument')}
                  <ChevronRight size={15} />
                </Button>
              )}
              <h4>{t('sourceGraph.relationships')}</h4>
              {edges
                .filter((edge) => edge.subject === selection.id || edge.object === selection.id)
                .map((edge) => (
                  <p key={edge.id}>
                    <Network size={13} /> {edge.label} · {t('sourceGraph.sourceClaim')}
                  </p>
                ))}
            </>
          ) : (
            <div className="source-knowledge-placeholder">
              <BookOpen size={28} />
              <p>{t('sourceGraph.select')}</p>
            </div>
          )}
        </aside>
      </div>
      {mapping && selection && canonical.data && (
        <SourceMapping
          projectId={projectId}
          node={selection}
          snapshot={canonical.data.snapshot}
          onClose={() => setMapping(false)}
        />
      )}
      <footer className="source-knowledge-footer">
        <span>{t('sourceGraph.pageHint')}</span>
        <Button variant="secondary" disabled={!cursor} onClick={() => setCursor('')}>
          {t('sourceGraph.first')}
        </Button>
        <Button disabled={!read.data?.next} onClick={() => setCursor(read.data!.next!)}>
          {t('sourceGraph.next')}
        </Button>
      </footer>
    </section>
  );
}
