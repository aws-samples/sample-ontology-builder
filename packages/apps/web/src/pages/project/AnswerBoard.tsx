import { onPress } from '../../components/press';
import {
  ChevronLeft,
  ChevronRight,
  Database,
  GitBranch,
  ListFilter,
  Maximize2,
  Minus,
  Plus,
  Table2,
} from 'lucide-react';
import { useId, useMemo, useState, useLayoutEffect, useRef, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { boardValues, prefersFlatView, type BoardValue } from './answer-board';
import { mapNeighborhood, type AnswerMapEdge, type AnswerMapNode } from './answer-map';
import type { MapSelection } from './AnswerMap';
import { AnswerSingleResult } from './AnswerSingleResult';
import { AnswerInfographic } from './AnswerInfographic';
import { AnswerMeasureOrigins } from './AnswerMeasureOrigins';
import './answer-board.css';

const short = (text: string, length = 26) =>
  text.length > length ? `${text.slice(0, length - 1)}…` : text;
const activate = (event: KeyboardEvent<SVGGElement>, action: () => void) => onPress(action)(event);

/** A tabletop view: equal source pieces behind, actual result values in front. */
export function AnswerBoard({
  answer,
  snapshot,
  nodes,
  edges,
  selected,
  selectedRow,
  selectedValue,
  onSelect,
  onSelectValue,
  onOpenData,
  onClearValue,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  nodes: AnswerMapNode[];
  edges: AnswerMapEdge[];
  selected: MapSelection;
  selectedRow: number | null;
  selectedValue: string | null;
  onSelect: (selection: MapSelection) => void;
  onSelectValue: (value: BoardValue) => void;
  onOpenData: () => void;
  onClearValue: () => void;
}) {
  const { t } = useTranslation('project');
  const id = useId().replace(/:/g, '');
  const [column, setColumn] = useState<number>();
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [hovered, setHovered] = useState<string | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  const data = useMemo(() => boardValues(answer, snapshot, column), [answer, snapshot, column]);
  const singleResult = data.values.length === 1;
  useLayoutEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setWide(entry.contentRect.width >= 720));
    observer.observe(element);
    return () => observer.disconnect();
  }, [singleResult]);
  const sourceFocus = selected?.kind === 'node' ? selected.id : undefined;
  const shown = useMemo(
    () => mapNeighborhood(nodes, edges, sourceFocus, 9),
    [nodes, edges, sourceFocus],
  );
  const pageSize = wide ? 8 : 4;
  const count = Math.ceil(data.values.length / pageSize);
  const current = Math.min(page, Math.max(0, count - 1));
  const values = data.values.slice(current * pageSize, (current + 1) * pageSize);
  const sourceRows = Math.ceil(shown.length / 3);
  const sourceHeight = Math.max(100, sourceRows * 85);
  const resultBase = 335 + sourceHeight;
  const height = resultBase + 100;
  const positions = new Map(
    shown.map((node, index) => {
      const row = Math.floor(index / 3);
      const inRow = Math.min(3, shown.length - row * 3);
      return [
        node.id,
        {
          x: 400 + ((index % 3) - (inRow - 1) / 2) * 216,
          y: 116 + row * 85,
        },
      ];
    }),
  );
  const edge = selected?.kind === 'edge' ? edges.find((e) => e.id === selected.id) : undefined;
  const active = hovered ?? sourceFocus;
  const related = new Set(active ? [active] : edge ? [edge.from, edge.to] : []);
  if (active)
    edges.forEach((edge) => {
      if (edge.from === active || edge.to === active) {
        related.add(edge.from);
        related.add(edge.to);
      }
    });
  const lane = 168 + sourceHeight;
  const plotted = values.map((value, index) => ({
    value,
    x:
      400 +
      (index - (values.length - 1) / 2) * (values.length > 4 ? 650 / (values.length - 1) : 174),
    lift:
      data.comparable && data.max > 0 && value.number !== null
        ? (value.number / data.max) * 146
        : 0,
  }));
  const timePoints = data.timeline
    ? data.values.map((value) => ({
        value,
        x:
          96 +
          ((value.time! - data.values[0].time!) /
            (data.values.at(-1)!.time! - data.values[0].time!)) *
            608,
        y:
          value.number == null
            ? null
            : resultBase -
              12 -
              ((value.number - data.minNumber) / (data.maxNumber - data.minNumber || 1)) * 145,
      }))
    : [];
  const timePath = timePoints
    .map((point, index) =>
      point.y == null
        ? ''
        : `${index > 0 && timePoints[index - 1].y != null ? 'L' : 'M'}${point.x},${point.y}`,
    )
    .join(' ');
  const landmarks = new Set(
    Array.from({ length: Math.min(5, timePoints.length) }, (_, index) =>
      Math.round(
        (index * (timePoints.length - 1)) / Math.max(1, Math.min(5, timePoints.length) - 1),
      ),
    ),
  );
  const observed = timePoints.flatMap((point, index) => (point.y == null ? [] : [index]));
  if (observed.length) {
    landmarks.add(observed[0]);
    landmarks.add(observed.at(-1)!);
  }
  if (singleResult) {
    return (
      <AnswerSingleResult
        answer={answer}
        snapshot={snapshot}
        nodes={nodes}
        value={data.values[0]}
        selected={selected}
        selectedValue={selectedValue === data.values[0].id || selectedRow === data.values[0].row}
        onSelect={onSelect}
        onSelectValue={onSelectValue}
        onOpenData={onOpenData}
      />
    );
  }
  if (data.single && prefersFlatView(answer, data.values.length))
    return (
      <AnswerMeasureOrigins
        answer={answer}
        snapshot={snapshot}
        values={data.values}
        nodes={nodes}
        onSelect={onSelect}
        onSelectValue={onSelectValue}
        onOpenData={onOpenData}
      />
    );
  if (
    !data.single &&
    !data.timeline &&
    data.measured.length === 1 &&
    data.groupLabel &&
    data.comparable &&
    data.max > 0 &&
    data.values.every((value) => value.number !== null) &&
    prefersFlatView(answer, data.values.length)
  )
    return (
      <AnswerInfographic
        data={data}
        nodes={nodes}
        edges={edges}
        selected={selected}
        selectedRow={selectedRow}
        selectedValue={selectedValue}
        onSelect={onSelect}
        onSelectValue={onSelectValue}
        onOpenData={onOpenData}
      />
    );
  // Values without a comparable scale stay exact; the model remains in the tools.
  if ((data.single || data.measured.length <= 1) && prefersFlatView(answer, data.values.length))
    return (
      <AnswerFlatValues
        data={data}
        selectedRow={selectedRow}
        selectedValue={selectedValue}
        onSelectValue={onSelectValue}
        onOpenData={onOpenData}
      />
    );
  return (
    <section className="answer-board" aria-label={t('explorer.board.title')}>
      <div className="answer-board-toolbar">
        <div className="answer-board-subject">
          {data.measured.length > 1 && !data.single ? (
            <select
              value={data.metric}
              aria-label={t('explorer.board.measure')}
              onChange={(e) => {
                setColumn(Number(e.target.value));
                setPage(0);
                onClearValue();
              }}
            >
              {data.measured.map((index) => (
                <option key={index} value={index}>
                  {answer.columns[index]}
                </option>
              ))}
            </select>
          ) : (
            <strong>
              {data.metricLabel ||
                t(data.single ? 'explorer.board.comparison' : 'explorer.board.results')}
            </strong>
          )}
          {data.groupLabel && (
            <span>
              <ListFilter size={12} />
              {data.groupLabel}
            </span>
          )}
        </div>
        <div className="answer-board-zoom">
          <button
            type="button"
            aria-label={t('explorer.board.zoomOut')}
            disabled={zoom <= 1}
            onClick={() => setZoom((z) => Math.max(1, z - 0.2))}
          >
            <Minus size={14} />
          </button>
          <button type="button" aria-label={t('explorer.board.fit')} onClick={() => setZoom(1)}>
            <Maximize2 size={13} />
          </button>
          <button
            type="button"
            aria-label={t('explorer.board.zoomIn')}
            disabled={zoom >= 1.8}
            onClick={() => setZoom((z) => Math.min(1.8, z + 0.2))}
          >
            <Plus size={14} />
          </button>
        </div>
      </div>
      {nodes.length > 9 && (
        <select
          className="answer-board-focus"
          aria-label={t('explorer.focus')}
          value={sourceFocus ?? ''}
          onChange={(e) => onSelect({ kind: 'node', id: e.target.value })}
        >
          <option value="" disabled>
            {t('explorer.mapLimited', { shown: shown.length, count: nodes.length })}
          </option>
          {nodes.map((node) => (
            <option value={node.id} key={node.id}>
              {node.label} · {node.sourceLabel}
            </option>
          ))}
        </select>
      )}
      <div
        ref={viewport}
        className="answer-board-viewport"
        tabIndex={0}
        aria-label={t('explorer.board.title')}
      >
        <svg
          className="answer-board-scene"
          data-fit={zoom === 1 || undefined}
          viewBox={`0 0 800 ${height}`}
          style={{ width: `${zoom * 100}%` }}
          role="group"
          aria-label={t('explorer.board.title')}
        >
          <defs>
            <linearGradient id={`${id}-floor`} x1="0" y1="0" x2="0" y2="1">
              <stop stopColor="var(--scene-floor-hi)" />
              <stop offset="1" stopColor="var(--scene-floor-lo)" />
            </linearGradient>
            <linearGradient id={`${id}-top`} x1="0" y1="0" x2="1" y2="1">
              <stop stopColor="var(--scene-cap-hi)" />
              <stop offset="1" stopColor="var(--scene-cap-lo)" />
            </linearGradient>
            <linearGradient id={`${id}-bar`} x1="0" y1="0" x2=".8" y2="1">
              <stop stopColor="var(--scene-bar-hi)" />
              <stop offset="1" stopColor="var(--scene-bar-lo)" />
            </linearGradient>
            <linearGradient id={`${id}-side`}>
              <stop stopColor="var(--scene-block-side)" />
              <stop offset="1" stopColor="var(--scene-block-deep)" />
            </linearGradient>
            <filter id={`${id}-shadow`} x="-30%" y="-50%" width="160%" height="220%">
              <feDropShadow
                dx="0"
                dy="10"
                stdDeviation="9"
                floodColor="var(--scene-shadow)"
                floodOpacity=".28"
              />
            </filter>
            <marker
              id={`${id}-arrow`}
              viewBox="0 0 8 8"
              refX="7"
              refY="4"
              markerWidth="5"
              markerHeight="5"
              orient="auto"
            >
              <path d="M0 0L8 4L0 8" fill="var(--scene-line)" />
            </marker>
          </defs>
          <g aria-hidden="true">
            <path
              d={`M90 68 L710 68 L780 ${height - 52} L766 ${height - 28} L34 ${height - 28} L20 ${height - 52} Z`}
              fill="var(--scene-shadow)"
              filter={`url(#${id}-shadow)`}
            />
            <path
              d={`M90 52 L710 52 L780 ${height - 52} L20 ${height - 52} Z`}
              fill={`url(#${id}-floor)`}
              stroke="var(--scene-floor-edge)"
              strokeWidth="1.5"
            />
            {[0, 1, 2, 3, 4].map((v) => (
              <path
                key={v}
                d={`M${90 + v * 155} 52 L${20 + v * 190} ${height - 52}`}
                stroke="var(--scene-grain)"
                opacity=".045"
              />
            ))}
            <path
              d={`M60 ${lane} H740`}
              stroke="var(--scene-grain)"
              opacity=".4"
              strokeDasharray="3 9"
            />
            <text x="104" y="42" className="board-zone">
              {t('explorer.board.sources')}
            </text>
            {!shown.length && (
              <text x="400" y="124" className="board-empty">
                {t(answer.read ? 'basis.noTables' : 'basis.notRecorded')}
              </text>
            )}
            <text x="54" y={lane + 32} className="board-zone">
              {t('explorer.board.results')}
            </text>
          </g>
          {edges.map((edge, index) => {
            const a = positions.get(edge.from),
              b = positions.get(edge.to);
            if (!a || !b) return null;
            const sameRow = a.y === b.y;
            const direction = b.x >= a.x ? 1 : -1;
            const x1 = sameRow ? a.x + 64 * direction : a.x;
            const x2 = sameRow ? b.x - 64 * direction : b.x;
            const y1 = a.y + 2,
              y2 = b.y + 2;
            const path =
              edge.from === edge.to
                ? `M${a.x + 60} ${a.y} C${a.x + 150} ${a.y - 88} ${a.x - 150} ${a.y - 88} ${a.x - 60} ${a.y}`
                : sameRow && Math.abs(b.x - a.x) > 250
                  ? `M${x1} ${y1} C${x1} ${y1 - 76} ${x2} ${y2 - 76} ${x2} ${y2}`
                  : `M${x1} ${y1} C${x1} ${(y1 + y2) / 2} ${x2} ${(y1 + y2) / 2} ${x2} ${y2}`;
            return (
              <g
                key={edge.id}
                className="answer-board-road"
                role="button"
                tabIndex={0}
                aria-label={`${edge.label || t(edge.kind === 'dimension' ? 'explorer.groupBy' : 'explorer.connection')}: ${edge.columns}`}
                aria-pressed={selected?.kind === 'edge' && selected.id === edge.id}
                onClick={() => onSelect({ kind: 'edge', id: edge.id })}
                onKeyDown={(e) => activate(e, () => onSelect({ kind: 'edge', id: edge.id }))}
                data-lit={(related.has(edge.from) && related.has(edge.to)) || undefined}
              >
                <title>{edge.label || edge.columns}</title>
                <path d={path} className="board-road-bed" />
                <path d={path} className="board-road-line" markerEnd={`url(#${id}-arrow)`} />
                <path d={path} className="board-road-hit" />
                {selected?.id === edge.id && (
                  <text
                    x={(a.x + b.x) / 2}
                    y={Math.min(a.y, b.y) - 48 - (index % 2) * 14}
                    className="board-edge-label"
                  >
                    {short(edge.label || edge.columns, 34)}
                  </text>
                )}
              </g>
            );
          })}
          {shown.map((node) => {
            const { x, y } = positions.get(node.id)!;
            const repeated = nodes.some(
              (other) => other.id !== node.id && other.label === node.label,
            );
            const caption = repeated
              ? node.measures.length === 1
                ? node.measures[0]
                : node.sourceLabel
              : node.label;
            return (
              <g
                key={node.id}
                className="answer-board-source"
                role="button"
                tabIndex={0}
                aria-label={`${node.label} · ${node.sourceLabel}`}
                aria-pressed={selected?.kind === 'node' && selected.id === node.id}
                data-lit={related.has(node.id) || undefined}
                data-kind={node.field ? 'dimension' : 'source'}
                onPointerEnter={() => setHovered(node.id)}
                onPointerLeave={() => setHovered(null)}
                onClick={() => onSelect({ kind: 'node', id: node.id })}
                onKeyDown={(e) => activate(e, () => onSelect({ kind: 'node', id: node.id }))}
              >
                <title>{`${node.label} · ${node.sourceLabel}`}</title>
                <g transform={`translate(${x},${y})`}>
                  <ellipse
                    cx="0"
                    cy="23"
                    rx="69"
                    ry="16"
                    fill="var(--scene-shadow)"
                    opacity=".35"
                  />
                  {[18, 10, 2].map((offset) => (
                    <g key={offset} transform={`translate(0,${offset})`}>
                      <path d="M-65 -7 L-20 -27 L65 -8 L20 12 Z" className="board-source-top" />
                      <path d="M-65 -7 L20 12 L20 18 L-65 -1 Z" fill="var(--scene-block-side)" />
                      <path d="M20 12 L65 -8 L65 -2 L20 18 Z" fill="var(--scene-block-deep)" />
                    </g>
                  ))}
                  <g transform="translate(-12,-27)" className="board-source-symbol">
                    {node.field ? (
                      <ListFilter size={24} />
                    ) : node.concept ? (
                      <GitBranch size={24} />
                    ) : (
                      <Database size={24} />
                    )}
                  </g>
                  <text y="48" className="board-source-label">
                    {short(caption, 23)}
                  </text>
                </g>
              </g>
            );
          })}
          {data.timeline && (
            <g className="board-timeline">
              <path
                d={`M72 ${resultBase + 20} L728 ${resultBase + 20} L746 ${resultBase + 42} L54 ${resultBase + 42} Z`}
                fill="var(--scene-block)"
                stroke="var(--scene-block-edge)"
              />
              {[0, 0.5, 1].map((ratio) => (
                <path
                  key={ratio}
                  d={`M85 ${resultBase - 12 - ratio * 145} H716`}
                  stroke="var(--scene-line)"
                  opacity=".18"
                  strokeDasharray="3 6"
                />
              ))}
              <path
                d={timePath}
                fill="none"
                stroke="var(--scene-road-bed)"
                strokeWidth="11"
                strokeLinejoin="round"
              />
              <path
                d={timePath}
                fill="none"
                stroke="var(--scene-line)"
                strokeWidth="4"
                strokeLinejoin="round"
              />
              {timePoints.map(({ value, x, y }, index) => {
                if (y == null) return null;
                const labeled = landmarks.has(index) || selectedValue === value.id;
                return (
                  <g
                    key={value.id}
                    role="button"
                    tabIndex={0}
                    className="answer-board-value"
                    aria-label={t('explorer.board.selectValue', {
                      label: value.label,
                      value: value.exact,
                    })}
                    aria-pressed={selectedValue === value.id}
                    onClick={() => onSelectValue(value)}
                    onKeyDown={(event) => activate(event, () => onSelectValue(value))}
                  >
                    <title>
                      {value.label} · {value.exact}
                    </title>
                    {labeled && (
                      <path
                        d={`M${x} ${y} V${resultBase + 24}`}
                        stroke="var(--scene-line)"
                        strokeWidth="1"
                        opacity=".5"
                      />
                    )}
                    <circle cx={x} cy={y} r="16" fill="transparent" />
                    <circle
                      className="board-time-point"
                      cx={x}
                      cy={y}
                      r={selectedValue === value.id ? 7 : labeled ? 5 : 3}
                      fill="var(--scene-lit)"
                      stroke="var(--scene-halo)"
                      strokeWidth="2"
                    />
                    <text
                      x={x}
                      y={y - 18}
                      className="board-time-value"
                      data-labeled={labeled || undefined}
                    >
                      {short(value.value, 13)}
                    </text>
                    <text
                      x={x}
                      y={resultBase + 63}
                      className="board-time-label"
                      data-labeled={labeled || undefined}
                    >
                      {short(value.label, 15)}
                    </text>
                  </g>
                );
              })}
            </g>
          )}
          {!data.timeline &&
            plotted.map(({ value, x, lift }) => {
              const top = resultBase - lift;
              const measured = data.measured.includes(value.column);
              const isSelected = selectedValue
                ? value.id === selectedValue
                : selectedRow === value.row;
              return (
                <g
                  key={value.id}
                  role="button"
                  tabIndex={0}
                  className="answer-board-value"
                  aria-label={t('explorer.board.selectValue', {
                    label: value.label,
                    value: value.exact,
                  })}
                  aria-pressed={isSelected}
                  data-selected={isSelected || undefined}
                  onClick={() => onSelectValue(value)}
                  onKeyDown={(e) => activate(e, () => onSelectValue(value))}
                >
                  <title>{`${value.label}: ${value.exact}${value.detail ? ` · ${value.detail}` : ''}`}</title>
                  <g
                    transform={
                      values.length > 4
                        ? `translate(${x},${resultBase}) scale(.66) translate(0,${-resultBase})`
                        : `translate(${x},0)`
                    }
                  >
                    <ellipse
                      cx="0"
                      cy={resultBase + 25}
                      rx="74"
                      ry="20"
                      fill="var(--scene-shadow)"
                      opacity=".5"
                    />
                    <path
                      d={`M-68 ${resultBase - 14} L-18 ${resultBase - 37} L68 ${resultBase - 14} L18 ${resultBase + 13} Z`}
                      className="board-plot-top"
                    />
                    <path
                      d={`M-68 ${resultBase - 14} L18 ${resultBase + 13} L18 ${resultBase + 28} L-68 ${resultBase + 1} Z`}
                      fill="var(--scene-block-side)"
                    />
                    <path
                      d={`M18 ${resultBase + 13} L68 ${resultBase - 14} L68 ${resultBase + 1} L18 ${resultBase + 28} Z`}
                      fill="var(--scene-block-deep)"
                    />
                    {lift > 0 ? (
                      <g className="board-tower">
                        <path
                          d={`M-42 ${resultBase - 17} L8 ${resultBase + 1} L8 ${top + 1} L-42 ${top - 17} Z`}
                          fill={`url(#${id}-bar)`}
                        />
                        <path
                          d={`M8 ${resultBase + 1} L45 ${resultBase - 17} L45 ${top - 17} L8 ${top + 1} Z`}
                          fill={`url(#${id}-side)`}
                        />
                        <path
                          d={`M-42 ${top - 17} L-5 ${top - 35} L45 ${top - 17} L8 ${top + 1} Z`}
                          fill={`url(#${id}-top)`}
                          stroke="var(--scene-cap-edge)"
                          strokeOpacity=".45"
                        />
                      </g>
                    ) : !measured ? (
                      <g transform={`translate(0,${resultBase - 29})`} className="board-record">
                        <rect
                          x="-46"
                          y="-65"
                          width="92"
                          height="72"
                          rx="7"
                          fill="var(--scene-block)"
                          stroke="var(--scene-block-edge)"
                        />
                        <path
                          d="M-29 -47H7 M-29 -32H28 M-29 -17H18"
                          stroke="var(--scene-line)"
                          strokeWidth="3"
                          opacity=".7"
                        />
                      </g>
                    ) : null}
                    <text
                      y={measured ? top - 52 : resultBase - 105}
                      className="board-value-label"
                      data-record={!measured || undefined}
                    >
                      {short(value.value, measured ? 16 : 20)}
                    </text>
                    <text y={resultBase + 55} className="board-value-caption">
                      {short(value.label, values.length > 4 ? 11 : 23)}
                    </text>
                    {!measured && (
                      <text y={resultBase + 73} className="board-value-detail">
                        {short(value.detail, 29)}
                      </text>
                    )}
                    {isSelected && (
                      <path
                        d={`M-68 ${resultBase - 14} L-18 ${resultBase - 37} L68 ${resultBase - 14} L18 ${resultBase + 13} Z`}
                        fill="none"
                        stroke="var(--scene-lit)"
                        strokeWidth="2.5"
                      />
                    )}
                  </g>
                </g>
              );
            })}
          {!values.length && (
            <g>
              <rect
                x="267"
                y={resultBase - 100}
                width="266"
                height="98"
                rx="16"
                fill="var(--scene-block)"
                stroke="var(--scene-floor-edge)"
                strokeDasharray="6 7"
              />
              <text x="400" y={resultBase - 46} className="board-empty">
                {t(data.unavailable ? 'explorer.board.unavailable' : 'answer.empty')}
              </text>
            </g>
          )}
        </svg>
      </div>
      <footer className="answer-board-footer">
        <span>
          {data.timeline
            ? t('explorer.board.timeline')
            : data.comparable
              ? t('explorer.board.scale')
              : t('explorer.board.exact')}
        </span>
        <div>
          {!data.timeline && count > 1 && (
            <>
              <button
                type="button"
                aria-label={t('explorer.board.previous')}
                disabled={current === 0}
                onClick={() => {
                  setPage(current - 1);
                  onClearValue();
                }}
              >
                <ChevronLeft size={15} />
              </button>
              <small>
                {current + 1} / {count}
              </small>
              <button
                type="button"
                aria-label={t('explorer.board.next')}
                disabled={current >= count - 1}
                onClick={() => {
                  setPage(current + 1);
                  onClearValue();
                }}
              >
                <ChevronRight size={15} />
              </button>
            </>
          )}
          <button type="button" className="board-open-data" onClick={onOpenData}>
            <Table2 size={13} />
            {t('explorer.board.table')}
          </button>
        </div>
      </footer>
      {answer.read && !answer.read.joins_complete && (
        <p className="answer-map-note">{t('basis.joinsIncomplete')}</p>
      )}
    </section>
  );
}

/** A small result, flat: figure tiles for one row of measures, else one bar per value. */
function AnswerFlatValues({
  data,
  selectedRow,
  selectedValue,
  onSelectValue,
  onOpenData,
}: {
  data: ReturnType<typeof boardValues>;
  selectedRow: number | null;
  selectedValue: string | null;
  onSelectValue: (value: BoardValue) => void;
  onOpenData: () => void;
}) {
  const { t } = useTranslation('project');
  const tiles = data.single;
  return (
    <section
      className="answer-board answer-flat"
      aria-label={t('explorer.board.title')}
      data-layout={tiles ? 'tiles' : 'bars'}
    >
      <header className="answer-flat-heading">
        <span>
          <strong>{data.metricLabel || t('explorer.board.results')}</strong>
          {data.groupLabel && <small>{data.groupLabel}</small>}
        </span>
        <button type="button" className="board-open-data" onClick={onOpenData}>
          <Table2 size={13} />
          {t('explorer.board.table')}
        </button>
      </header>
      <ul className="answer-flat-values">
        {data.values.map((value) => {
          const share =
            data.comparable && data.max > 0 && value.number !== null
              ? value.number / data.max
              : null;
          return (
            <li key={value.id}>
              <button
                type="button"
                className="answer-flat-value"
                aria-label={t('explorer.board.selectValue', {
                  label: value.label,
                  value: value.exact,
                })}
                aria-pressed={selectedValue === value.id || (!tiles && selectedRow === value.row)}
                onClick={() => onSelectValue(value)}
              >
                <span className="answer-flat-label">{value.label}</span>
                <strong>{value.exact}</strong>
                {!tiles && share !== null && (
                  <span
                    className="answer-flat-bar"
                    aria-hidden="true"
                    style={{ ['--share' as string]: share.toFixed(4) }}
                  />
                )}
                {value.detail && <small>{value.detail}</small>}
              </button>
            </li>
          );
        })}
      </ul>
      <footer className="answer-board-footer">
        <span>
          {t(data.comparable && !tiles ? 'explorer.board.flatScale' : 'explorer.board.exact')}
        </span>
      </footer>
    </section>
  );
}
