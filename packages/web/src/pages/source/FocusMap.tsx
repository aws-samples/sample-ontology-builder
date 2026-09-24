import { ArrowLeft, ChevronRight } from 'lucide-react';
import { useMemo, type KeyboardEvent, type ReactNode } from 'react';
import {
  TABLE_ROLE,
  tableTitle,
  type JoinKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { FOCUS_ROW, layoutFocus, type FocusCard, type FocusRow } from '../../lib/knowledge-map';
import type { Focus } from './knowledge-focus';
import { ArrowMarker, MapCanvas } from './MapCanvas';

/** Cuts text to about `width` pixels: Hangul runs about 1em wide, Latin and digits about 0.6em. */
export function fit(text: string, width: number, size: number): string {
  let used = 0;
  for (let i = 0; i < text.length; i++) {
    used += (/[ㄱ-힝]/.test(text[i]) ? 1 : 0.6) * size;
    if (used > width) return `${text.slice(0, Math.max(1, i - 1))}…`;
  }
  return text;
}

export const press = (action: () => void) => (event: KeyboardEvent) => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    action();
  }
};

/**
 * One table drilled into: every column, the tables on either side with the columns they
 * join on, and a line from column to column.
 */
export function FocusMap({
  table,
  tables,
  joins,
  focus,
  words,
  onFocus,
  onDrill,
  overview = '전체 지도',
  onOverview,
  onBackground,
}: {
  table: TableKnowledge;
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  focus: Focus | null;
  /** A search; its matching columns are marked. */
  words: string;
  onFocus: (focus: Focus) => void;
  onDrill: (table: string) => void;
  /** What going up returns to: the whole map, or the knowledge graph. */
  overview?: string;
  onOverview: () => void;
  onBackground: () => void;
}) {
  const layout = useMemo(() => layoutFocus(table, tables, joins), [table, tables, joins]);
  const column =
    focus?.kind === 'table' && focus.id === table.id && focus.tab === 'columns'
      ? focus.item
      : undefined;
  const joinId = focus?.kind === 'join' ? focus.id : undefined;
  const choosing = Boolean(column || joinId);
  const lit = layout.links.filter((l) =>
    column ? l.focusColumn === column : joinId ? l.join.id === joinId : true,
  );
  const litRows = new Set(lit.map((l) => `${l.other}:${l.otherRow}`));
  const litColumns = new Set(lit.map((l) => l.focusColumn));
  const sideOf = new Map(layout.cards.map((c) => [c.table.id, c.side]));
  const knobs = new Map<string, Set<'left' | 'right'>>();
  for (const link of layout.links) {
    const side = sideOf.get(link.other) as 'left' | 'right';
    knobs.set(link.focusColumn, (knobs.get(link.focusColumn) ?? new Set()).add(side));
  }
  const keys = new Set(table.key_columns);
  const byName = new Map(table.columns.map((c) => [c.name, c]));
  const matches = (name: string) => {
    const c = byName.get(name);
    return Boolean(words && c && `${c.label} ${c.name}`.toLocaleLowerCase('ko').includes(words));
  };
  const pickColumn = (name: string) =>
    onFocus({ kind: 'table', id: table.id, tab: 'columns', item: name });

  const left = layout.cards.filter((c) => c.side === 'left').length;
  const right = layout.cards.length - left;
  // Only the sides that hold tables take room, so a table with one side reads larger.
  const from = left ? 0 : layout.centre.x;
  const to = right ? layout.width : layout.centre.x + layout.centre.width;

  return (
    <MapCanvas
      bounds={{ x: from - 20, y: -20, width: to - from + 40, height: layout.height + 40 }}
      label={`${tableTitle(table)}의 컬럼과 연결`}
      defs={<ArrowMarker id="focus-arrow" />}
      hint={[
        left ? `왼쪽 ${left}개 표가 이 표를 가리킵니다.` : '',
        right ? `이 표는 오른쪽 ${right}개 표를 가리킵니다.` : '',
        !left && !right ? '이 표와 측정으로 이어진 표가 없습니다.' : '',
        '컬럼을 누르면 그 컬럼의 뜻과 연결을, 옆 표 이름을 누르면 그 표로 들어갑니다.',
      ]
        .filter(Boolean)
        .join(' ')}
      overlay={
        <nav className="map-crumbs" aria-label="지도 위치">
          <button type="button" onClick={onOverview}>
            <ArrowLeft size={14} aria-hidden="true" />
            {overview}
          </button>
          <ChevronRight size={13} aria-hidden="true" />
          <strong>{tableTitle(table)}</strong>
        </nav>
      }
      onBackground={onBackground}
    >
      {layout.links.map((link, i) => (
        <g
          key={`${link.join.id}:${link.focusColumn}:${i}`}
          data-selectable
          className={`map-join${!choosing || lit.includes(link) ? ' lit' : ''}${link.join.inner_safe ? '' : ' partial'}${joinId === link.join.id ? ' selected' : ''}`}
          onClick={() => onFocus({ kind: 'join', id: link.join.id })}
        >
          <path d={link.path} className="map-join-hit" />
          <path d={link.path} className="map-join-line" markerEnd="url(#focus-arrow)" />
        </g>
      ))}

      <Card card={layout.centre} centre>
        {layout.centre.rows.map((row) => {
          const c = byName.get(row.column)!;
          const tag = keys.has(c.name)
            ? '키'
            : c.excludes_rows_when
              ? '제외'
              : c.partition_key
                ? '파티션'
                : '';
          return (
            <Row
              key={row.key}
              card={layout.centre}
              row={row}
              label={c.label || c.name}
              name={c.name}
              tag={tag}
              tagKind={tag === '제외' ? 'warning' : tag === '키' ? 'key' : 'muted'}
              selected={column === c.name}
              dim={choosing && !litColumns.has(c.name) && column !== c.name}
              match={matches(c.name)}
              knobs={knobs.get(c.name)}
              title={[c.label, c.name, c.type, c.description].filter(Boolean).join(' · ')}
              onPick={() => pickColumn(c.name)}
            />
          );
        })}
      </Card>

      {layout.cards.map((card) => {
        const byColumn = new Map(card.table.columns.map((c) => [c.name, c]));
        const dim = choosing && !card.rows.some((r) => litRows.has(`${card.table.id}:${r.key}`));
        return (
          <Card key={card.table.id} card={card} dim={dim} onOpen={() => onDrill(card.table.id)}>
            {card.rows.map((row) => {
              const c = byColumn.get(row.column);
              const join = layout.links.find(
                (l) => l.other === card.table.id && l.otherRow === row.key,
              )!.join;
              return (
                <Row
                  key={row.key}
                  card={card}
                  row={row}
                  label={c?.label || row.column}
                  name={row.column}
                  tag={
                    row.scope.length > 1
                      ? `${row.scope[0][1]} +${row.scope.length - 1}`
                      : (row.scope[0]?.[1] ?? '')
                  }
                  tagKind="scope"
                  selected={joinId === join.id}
                  dim={choosing && !litRows.has(`${card.table.id}:${row.key}`)}
                  match={false}
                  title={[
                    c?.label,
                    row.column,
                    ...row.scope.map(([k, v]) => `${k} = ${v}`),
                    c?.description,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                  onPick={() => onFocus({ kind: 'join', id: join.id })}
                />
              );
            })}
          </Card>
        );
      })}
    </MapCanvas>
  );
}

export function Card({
  card,
  centre = false,
  dim = false,
  onOpen,
  children,
}: {
  card: FocusCard;
  centre?: boolean;
  dim?: boolean;
  /** A neighbour's header opens that table. */
  onOpen?: () => void;
  children: ReactNode;
}) {
  const { table } = card;
  const head = (
    <>
      <text x={16} y={25} className="focus-card-title">
        {fit(tableTitle(table), card.width - (centre ? 110 : 44), centre ? 15 : 13.5)}
      </text>
      <text x={16} y={43} className="focus-card-name">
        {fit(table.name, card.width - 32, 10.5)}
      </text>
      {centre ? (
        <text x={card.width - 14} y={25} textAnchor="end" className="focus-card-meta">
          {TABLE_ROLE[table.role]} · 컬럼 {table.columns.length}
        </text>
      ) : (
        <text x={card.width - 14} y={26} textAnchor="end" className="focus-card-open">
          ›
        </text>
      )}
    </>
  );
  return (
    <g
      transform={`translate(${card.x} ${card.y})`}
      data-role={table.role}
      className={`focus-card${centre ? ' centre' : ''}${dim ? ' dim' : ''}`}
    >
      <rect width={card.width} height={card.height} rx={14} className="focus-card-body" />
      <rect width={4} height={30} x={0} y={12} rx={2} className="map-node-role" />
      {onOpen ? (
        <g
          data-selectable
          className="focus-card-head"
          role="button"
          tabIndex={0}
          aria-label={`${tableTitle(table)} 펼쳐 보기`}
          onClick={onOpen}
          onKeyDown={press(onOpen)}
        >
          <rect width={card.width} height={50} rx={14} className="focus-card-head-hit" />
          {head}
          <title>{`${tableTitle(table)} — 눌러서 이 표의 컬럼과 연결을 봅니다`}</title>
        </g>
      ) : (
        head
      )}
      <g transform={`translate(0 ${-card.y})`}>{children}</g>
    </g>
  );
}

export function Row({
  card,
  row,
  label,
  name,
  tag,
  tagKind,
  selected,
  dim,
  match,
  knobs,
  title,
  onPick,
}: {
  card: FocusCard;
  row: FocusRow;
  label: string;
  name: string;
  tag: string;
  tagKind: 'key' | 'warning' | 'muted' | 'scope';
  selected: boolean;
  dim: boolean;
  match: boolean;
  /** Joined columns of the drilled table show where their lines attach. */
  knobs?: Set<'left' | 'right'>;
  title: string;
  onPick: () => void;
}) {
  const top = row.y - FOCUS_ROW / 2;
  const labelWidth = card.side === 'centre' ? 132 : 104;
  const nameX = 16 + labelWidth + 8;
  const tagWidth = tag ? Math.min(90, tag.length * 7 + 14) : 0;
  const nameWidth = card.width - nameX - 14 - tagWidth;
  return (
    <g
      data-selectable
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      aria-label={`${label} ${name}`}
      className={`focus-row${selected ? ' selected' : ''}${dim ? ' dim' : ''}${match ? ' match' : ''}`}
      onClick={onPick}
      onKeyDown={press(onPick)}
    >
      <rect x={6} y={top + 1} width={card.width - 12} height={FOCUS_ROW - 2} rx={7} />
      <text x={16} y={row.y + 4} className="focus-row-label">
        {fit(label, labelWidth, 12.5)}
      </text>
      <text x={nameX} y={row.y + 4} className="focus-row-name">
        {fit(name, nameWidth, 10.5)}
      </text>
      {tag && (
        <text
          x={card.width - 14}
          y={row.y + 4}
          textAnchor="end"
          className={`focus-row-tag ${tagKind}`}
        >
          {fit(tag, 90, 10.5)}
        </text>
      )}
      {knobs?.has('left') && <circle cx={0} cy={row.y} r={3.5} className="focus-knob" />}
      {knobs?.has('right') && <circle cx={card.width} cy={row.y} r={3.5} className="focus-knob" />}
      <title>{title}</title>
    </g>
  );
}
