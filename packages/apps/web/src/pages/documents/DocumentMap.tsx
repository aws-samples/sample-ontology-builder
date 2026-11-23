import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LoadError } from '../../components/LoadError';
import { pressable } from '../../components/press';
import { settle, type SettleLink, type SettleNode } from '../../lib/graph-settle';
import { briefText, projectGraphApi, type DocumentMap as Read } from '../../lib/project-graph';
import { keys } from '../../lib/query-keys';
import { fit } from '../source/FocusMap';
import { MapCanvas } from '../source/MapCanvas';
import './document-map.css';

const CARD = { width: 168, height: 38 };
const PILL = { width: 120, height: 24 };
// Cards and pills are wide: each keeps others a half width and a gap from its centre
// (else two cards side by side lie over each other), a line between two at that length.
export const CARD_KEEP = CARD.width / 2 + 22;
const PILL_KEEP = PILL.width / 2 + 12;

type Placed = { id: string; x: number; y: number };

/** Where each document and datum rests: the same map always draws the same picture. */
export function layout(read: Read, conflicts: boolean) {
  const documents = conflicts ? read.documents.filter((d) => d.differs) : read.documents;
  const shown = new Set(documents.map((d) => d.document_id));
  const links = read.links.filter(
    (l) => shown.has(l.a) && shown.has(l.b) && (!conflicts || l.differs),
  );
  const data = conflicts
    ? []
    : read.data.filter((d) => d.documents.filter((id) => shown.has(id)).length > 0);
  const nodes: SettleNode[] = [
    ...documents.map((d, i) => ({
      id: `d:${d.document_id}`,
      kind: 'concept' as const,
      r: 40,
      collide: CARD_KEEP,
      x: 140 * Math.cos(i * 2.399963) * Math.sqrt(i + 1),
      y: 140 * Math.sin(i * 2.399963) * Math.sqrt(i + 1),
    })),
    ...data.map((d, i) => ({
      id: `t:${d.id}`,
      kind: 'table' as const,
      r: 16,
      collide: PILL_KEEP,
      x: 90 * Math.cos(i * 2.399963 + 1) * Math.sqrt(i + 1),
      y: 90 * Math.sin(i * 2.399963 + 1) * Math.sqrt(i + 1),
    })),
  ];
  const ties: SettleLink[] = [
    ...links.map((l) => ({
      source: `d:${l.a}`,
      target: `d:${l.b}`,
      kind: 'relation' as const,
      distance: CARD_KEEP * 2 + 40,
    })),
    ...data.flatMap((d) =>
      d.documents
        .filter((id) => shown.has(id))
        .map((id) => ({
          source: `d:${id}`,
          target: `t:${d.id}`,
          kind: 'document' as const,
          distance: CARD_KEEP + PILL_KEEP + 30,
        })),
    ),
  ];
  const positions = nodes.length ? settle(nodes, ties) : [];
  const at = new Map<string, Placed>(
    nodes.map((n, i) => [n.id, { id: n.id, x: positions[2 * i], y: positions[2 * i + 1] }]),
  );
  const xs = [...at.values()].map((p) => p.x);
  const ys = [...at.values()].map((p) => p.y);
  const pad = 120;
  const bounds = xs.length
    ? {
        x: Math.min(...xs) - pad,
        y: Math.min(...ys) - pad,
        width: Math.max(...xs) - Math.min(...xs) + pad * 2,
        height: Math.max(...ys) - Math.min(...ys) + pad * 2,
      }
    : { x: -200, y: -150, width: 400, height: 300 };
  return { documents, data, links, at, bounds, shown };
}

/**
 * The project's documents and the data they name, as a map of cards: a line between two
 * documents for what connects them (the same data, a namesake, a term), drawn otherwise
 * where a term is worded otherwise; a document's lines to the data it names. "Conflicts
 * only" keeps the documents defining a term otherwise and those lines alone.
 */
export function DocumentMap({
  projectId,
  onOpenDocument,
}: {
  projectId: string;
  onOpenDocument: (documentId: string) => void;
}) {
  const { t } = useTranslation('documents');
  const [conflicts, setConflicts] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const read = useQuery({
    queryKey: [...keys.projectGraph(projectId), 'document-map'],
    queryFn: ({ signal }) => projectGraphApi.documentMap(projectId, signal),
  });
  const drawn = useMemo(
    () => (read.data ? layout(read.data, conflicts) : null),
    [read.data, conflicts],
  );
  if (read.isPending) return <p className="sources-empty-copy">{t('map.loading')}</p>;
  if (read.isError) return <LoadError error={read.error} onRetry={() => void read.refetch()} />;
  if (!drawn) return null;
  const names = new Map(read.data.documents.map((d) => [d.document_id, d.name]));
  const near = (id: string) =>
    !selected ||
    id === selected ||
    drawn.links.some((l) => (l.a === selected && l.b === id) || (l.b === selected && l.a === id));
  const describe = (kinds: Read['links'][number]['kinds']) =>
    (Object.entries(kinds) as [keyof typeof kinds, number][])
      .map(([kind, count]) => t(`map.kind.${kind}`, { count }))
      .join(' · ');

  return (
    <div className="document-map">
      <div className="document-map-tools">
        <label>
          <input
            type="checkbox"
            checked={conflicts}
            onChange={(event) => {
              setConflicts(event.target.checked);
              setSelected(null);
            }}
          />
          {t('map.conflictsOnly')}
        </label>
        <span className="document-map-legend">
          <i data-line="connected" aria-hidden="true" />
          {t('map.legendConnected')}
          <i data-line="differs" aria-hidden="true" />
          {t('map.legendDiffers')}
          <i data-line="data" aria-hidden="true" />
          {t('map.legendData')}
        </span>
        {read.data.truncated && <span className="inspector-note">{t('map.truncated')}</span>}
      </div>
      {drawn.documents.length === 0 ? (
        <p className="sources-empty-copy">{t(conflicts ? 'map.noConflicts' : 'map.empty')}</p>
      ) : (
        <MapCanvas
          whole
          bounds={drawn.bounds}
          label={t('map.label')}
          hint={t('map.hint')}
          onBackground={() => setSelected(null)}
        >
          {drawn.data.flatMap((d) =>
            d.documents
              .filter((id) => drawn.shown.has(id))
              .map((id) => {
                const a = drawn.at.get(`d:${id}`)!;
                const b = drawn.at.get(`t:${d.id}`)!;
                return (
                  <line
                    key={`${id}>${d.id}`}
                    x1={a.x}
                    y1={a.y}
                    x2={b.x}
                    y2={b.y}
                    className={`document-map-data-line${selected && id !== selected ? ' dim' : ''}`}
                  />
                );
              }),
          )}
          {drawn.links.map((l) => {
            const a = drawn.at.get(`d:${l.a}`)!;
            const b = drawn.at.get(`d:${l.b}`)!;
            const lit = !selected || l.a === selected || l.b === selected;
            return (
              <g key={`${l.a}:${l.b}`} className={`document-map-link${lit ? '' : ' dim'}`}>
                <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} data-differs={l.differs || undefined} />
                <title>{`${names.get(l.a)} — ${names.get(l.b)}: ${describe(l.kinds)}`}</title>
              </g>
            );
          })}
          {drawn.data.map((d) => {
            const p = drawn.at.get(`t:${d.id}`)!;
            const lit = !selected || d.documents.includes(selected);
            return (
              <g
                key={d.id}
                transform={`translate(${p.x - PILL.width / 2} ${p.y - PILL.height / 2})`}
                className={`document-map-data${lit ? '' : ' dim'}`}
              >
                <rect width={PILL.width} height={PILL.height} rx={PILL.height / 2} />
                <text x={PILL.width / 2} y={16} textAnchor="middle">
                  {fit(briefText(d).label, PILL.width - 18, 10.5)}
                </text>
                <title>{`${t(`connections.kind.${d.kind}`, d.kind)} · ${briefText(d).label}`}</title>
              </g>
            );
          })}
          {drawn.documents.map((d) => {
            const p = drawn.at.get(`d:${d.document_id}`)!;
            const choose = () =>
              selected === d.document_id
                ? onOpenDocument(d.document_id)
                : setSelected(d.document_id);
            return (
              <g
                key={d.document_id}
                data-selectable
                transform={`translate(${p.x - CARD.width / 2} ${p.y - CARD.height / 2})`}
                className={`document-map-card${near(d.document_id) ? '' : ' dim'}${selected === d.document_id ? ' selected' : ''}`}
                data-differs={d.differs || undefined}
                {...pressable(choose, d.name)}
              >
                <rect width={CARD.width} height={CARD.height} rx={10} />
                <rect width={4} height={20} x={0} y={9} rx={2} className="document-map-mark" />
                <text x={14} y={24}>
                  {fit(d.name, CARD.width - 26, 12)}
                </text>
                <title>
                  {selected === d.document_id ? t('map.openTitle', { name: d.name }) : d.name}
                </title>
              </g>
            );
          })}
        </MapCanvas>
      )}
    </div>
  );
}
