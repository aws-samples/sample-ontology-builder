import { ArrowLeft, ArrowRight, ChevronRight, Network } from 'lucide-react';
import {
  columnName,
  proposalsOf,
  tableTitle,
  type JoinKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { LANES } from '../../lib/knowledge-map';
import { Coverage } from './inspector-parts';
import type { Focus, KnowledgeScope } from './knowledge-focus';
import { KnowledgeList } from './KnowledgeLists';
import { TableDetail } from './TableDetail';

/** The right side of the knowledge view: what is selected, a list, or where to start. */
export function KnowledgeInspector({
  scope,
  focus,
  drill,
  back,
  onBack,
  onFocus,
  onDrill,
}: {
  scope: KnowledgeScope;
  focus: Focus | null;
  /** The table the map is drilled into. */
  drill: string | null;
  /** What going back returns to, if anything. */
  back: string | null;
  onBack: () => void;
  onFocus: (focus: Focus, replace?: boolean) => void;
  onDrill: (table: string, focus?: Focus) => void;
}) {
  const { snapshot } = scope;
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
  let body = <Start scope={scope} onFocus={onFocus} />;
  if (focus?.kind === 'list') {
    body = <KnowledgeList key={focus.list} list={focus.list} scope={scope} onFocus={onFocus} />;
  } else if (focus?.kind === 'join') {
    const join = snapshot.joins.find((j) => j.id === focus.id);
    if (join) {
      body = (
        <JoinDetail
          join={join}
          tables={tables}
          drill={drill}
          onFocus={onFocus}
          onDrill={(table) => onDrill(table, focus)}
        />
      );
    }
  } else if (focus?.kind === 'table') {
    const table = tables.get(focus.id);
    if (table) {
      body = (
        <TableDetail
          key={table.id}
          table={table}
          snapshot={snapshot}
          tables={tables}
          tab={focus.tab}
          item={focus.item}
          drilled={drill === table.id}
          onFocus={onFocus}
          onDrill={() => onDrill(table.id, focus)}
        />
      );
    }
  }
  return (
    <>
      {back && (
        <button type="button" className="inspector-back" onClick={onBack}>
          <ArrowLeft size={14} aria-hidden="true" />
          {back}
        </button>
      )}
      {body}
    </>
  );
}

/** Nothing selected: what needs a person first, then how to read the map. */
function Start({ scope, onFocus }: { scope: KnowledgeScope; onFocus: (focus: Focus) => void }) {
  const proposals = proposalsOf(scope.tables, scope.metrics);
  const terms = scope.snapshot.terms ?? [];
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">지식 요약</p>
        <h3>무엇을 알게 되었나</h3>
      </header>
      {proposals.length > 0 && (
        <button
          type="button"
          className="inspector-callout attention"
          onClick={() => onFocus({ kind: 'list', list: 'proposals' })}
        >
          <span>
            <strong>검토할 변경 제안 {proposals.length}</strong>
            <small>다시 분석한 결과가 지금 지식과 다른 곳입니다.</small>
          </span>
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      )}
      <button
        type="button"
        className="inspector-callout learned"
        onClick={() => onFocus({ kind: 'list', list: 'terms' })}
      >
        <span>
          <strong>배운 용어 {terms.length}</strong>
          <small>
            {terms.length
              ? terms
                  .slice(-4)
                  .reverse()
                  .map((t) => `#${t.term}`)
                  .join(' ')
              : '대화에서 사용자가 알려 준 말이 여기에 쌓입니다.'}
          </small>
        </span>
        <ChevronRight size={16} aria-hidden="true" />
      </button>
      <section className="inspector-legend" aria-label="지도 읽는 법">
        <h4>지도 읽는 법</h4>
        <ul>
          {LANES.map(({ lane, title, caption }) => (
            <li key={lane} data-lane={lane}>
              <i aria-hidden="true" />
              <strong>{title}</strong>
              <span>{caption}</span>
            </li>
          ))}
          <li className="legend-line">
            <svg width="34" height="10" aria-hidden="true">
              <path d="M 1 5 L 30 5" />
              <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
            </svg>
            <span>값을 비교해 확인한 조인. 화살표는 여러 행이 가리키는 한 행 쪽(N:1)</span>
          </li>
          <li className="legend-line partial">
            <svg width="34" height="10" aria-hidden="true">
              <path d="M 1 5 L 30 5" />
              <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
            </svg>
            <span>일부 행만 짝을 찾은 조인 (답할 때 행을 버리지 않게 LEFT JOIN)</span>
          </li>
        </ul>
        <p className="inspector-note">
          카드를 누르면 오른쪽에 설명이 열리고, 한 번 더 누르면 컬럼과 연결이 펼쳐집니다. 위의
          숫자를 누르면 그 목록을 봅니다.
        </p>
      </section>
    </div>
  );
}

function JoinDetail({
  join,
  tables,
  drill,
  onFocus,
  onDrill,
}: {
  join: JoinKnowledge;
  tables: Map<string, TableKnowledge>;
  drill: string | null;
  onFocus: (focus: Focus) => void;
  onDrill: (table: string) => void;
}) {
  const child = tables.get(join.child_table);
  const parent = tables.get(join.parent_table);
  const drilled = drill === join.child_table || drill === join.parent_table;
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">조인 · {join.cardinality}</p>
        <h3>
          {child ? tableTitle(child) : join.child_table}
          <ArrowRight size={15} className="inline-arrow" aria-hidden="true" />
          {parent ? tableTitle(parent) : join.parent_table}
        </h3>
        <p className="inspector-lead">
          <strong>{child ? tableTitle(child) : join.child_table}</strong>의{' '}
          {join.cardinality === '1:1' ? '한 행은' : '여러 행이'}{' '}
          <strong>{parent ? tableTitle(parent) : join.parent_table}</strong>의 한 행을 가리킵니다.
        </p>
        {!drilled && (
          <button
            type="button"
            className="inspector-drill"
            onClick={() => onDrill(join.child_table)}
          >
            <Network size={14} aria-hidden="true" />
            컬럼으로 보기
          </button>
        )}
      </header>
      <dl className="inspector-facts">
        <div>
          <dt>연결 조건</dt>
          <dd>
            {join.pairs.map(([c, p]) => (
              <span key={c} className="join-pair">
                {columnName(child, c)} = {columnName(parent, p)}
              </span>
            ))}
            {join.parent_conditions.map(([c, v]) => (
              <span key={c} className="join-pair join-scope">
                {columnName(parent, c)} = {v}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt>짝을 찾은 행</dt>
          <dd>
            <Coverage share={join.coverage} partial={!join.inner_safe} />
            <span className="inspector-note">
              {join.inner_safe
                ? '거의 모든 행이 짝이 있어 안전하게 연결됩니다.'
                : '짝이 없는 행이 있어, 질문에 답할 때 이 행들을 버리지 않도록 LEFT JOIN으로 연결합니다.'}
            </span>
          </dd>
        </div>
        {join.parent_conditions.length > 0 && (
          <div>
            <dt>코드 그룹</dt>
            <dd>공통 코드 표 중 이 그룹의 코드만 연결합니다.</dd>
          </div>
        )}
      </dl>
      <div className="inspector-links">
        {child && (
          <button type="button" onClick={() => onFocus({ kind: 'table', id: child.id })}>
            <ArrowLeft size={14} aria-hidden="true" />
            {tableTitle(child)}
          </button>
        )}
        {parent && (
          <button type="button" onClick={() => onFocus({ kind: 'table', id: parent.id })}>
            {tableTitle(parent)}
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}
