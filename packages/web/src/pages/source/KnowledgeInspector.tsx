import { ArrowLeft, ArrowRight, ChevronRight, FileText, Network } from 'lucide-react';
import {
  columnName,
  proposalsOf,
  tableTitle,
  type JoinKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { LANES } from '../../lib/knowledge-map';
import { Coverage } from './inspector-parts';
import { ConceptDetail } from './ConceptDetail';
import type { DocumentSource } from '../../lib/concept-graph';
import type { Drill, Focus, KnowledgeScope } from './knowledge-focus';
import { KnowledgeList, conceptsToReview } from './KnowledgeLists';
import { TableDetail } from './TableDetail';
import { DraftButton } from './KnowledgeEditor';

/** The right side of the knowledge view: what is selected, a list, or where to start. */
export function KnowledgeInspector({
  mode,
  scope,
  focus,
  drill,
  back,
  onBack,
  onFocus,
  onDrill,
  onOpenDocument,
}: {
  mode: 'graph' | 'tables';
  scope: KnowledgeScope;
  focus: Focus | null;
  /** What the map is drilled into. */
  drill: Drill | null;
  /** What going back returns to, if anything. */
  back: string | null;
  onBack: () => void;
  onFocus: (focus: Focus, replace?: boolean) => void;
  onDrill: (drill: Drill, focus?: Focus) => void;
  onOpenDocument?: (id: string) => void;
}) {
  const { snapshot } = scope;
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
  const drilledTable = drill?.kind === 'table' ? drill.id : null;
  let body = <Start mode={mode} scope={scope} onFocus={onFocus} />;
  if (focus?.kind === 'list') {
    body = <KnowledgeList list={focus.list} words={focus.words} scope={scope} onFocus={onFocus} />;
  } else if (focus?.kind === 'join') {
    const join = snapshot.joins.find((j) => j.id === focus.id);
    if (join) {
      body = (
        <JoinDetail
          join={join}
          tables={tables}
          drill={drilledTable}
          onFocus={onFocus}
          onDrill={(table) => onDrill({ kind: 'table', id: table }, focus)}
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
          drilled={drilledTable === table.id}
          onFocus={onFocus}
          onDrill={() => onDrill({ kind: 'table', id: table.id }, focus)}
        />
      );
    }
  } else if (focus?.kind === 'document') {
    const doc = scope.documents.find((d) => d.id === focus.id);
    if (doc) {
      body = <DocumentBrief doc={doc} scope={scope} onFocus={onFocus} onOpen={onOpenDocument} />;
    }
  } else if (focus?.kind === 'concept') {
    const info = scope.concepts.concepts.find((c) => c.concept.name === focus.id);
    if (info) {
      body = (
        <ConceptDetail
          key={focus.id}
          info={info}
          graph={scope.concepts}
          documents={scope.documents}
          tables={tables}
          tab={focus.tab}
          drilled={drill?.kind === 'concept' && drill.id === focus.id}
          onFocus={onFocus}
          onDrill={(next) => onDrill(next, focus)}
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
function Start({
  mode,
  scope,
  onFocus,
}: {
  mode: 'graph' | 'tables';
  scope: KnowledgeScope;
  onFocus: (focus: Focus) => void;
}) {
  const proposals = proposalsOf(scope.tables, scope.metrics);
  const reviews = conceptsToReview(scope).length;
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
      {mode === 'graph' && reviews > 0 && (
        <button
          type="button"
          className="inspector-callout attention"
          onClick={() => onFocus({ kind: 'list', list: 'reviews' })}
        >
          <span>
            <strong>확인할 개념 {reviews}</strong>
            <small>측정이 분석과 맞지 않았거나, 다른 개념과 이어지지 않은 개념입니다.</small>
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
      {mode === 'graph' ? <GraphLegend scope={scope} /> : <MapLegend />}
    </div>
  );
}

/** A document on the graph: what it says, and the concepts it speaks of. */
function DocumentBrief({
  doc,
  scope,
  onFocus,
  onOpen,
}: {
  doc: DocumentSource;
  scope: KnowledgeScope;
  onFocus: (focus: Focus) => void;
  onOpen?: (id: string) => void;
}) {
  const label = (name: string) =>
    scope.concepts.concepts.find((c) => c.concept.name === name)?.concept.label ?? name;
  const shown = new Set(scope.concepts.concepts.map((c) => c.concept.name));
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">문서</p>
        <h3>{doc.name}</h3>
        {doc.summary && <p className="inspector-lead">{doc.summary}</p>}
        {onOpen && (
          <button type="button" className="inspector-drill" onClick={() => onOpen(doc.id)}>
            <FileText size={14} aria-hidden="true" />
            원문과 분석 보기
          </button>
        )}
      </header>
      <div className="item-refs">
        <h6>이 문서가 말하는 개념</h6>
        {doc.concepts.map((name) =>
          shown.has(name) ? (
            <button key={name} type="button" onClick={() => onFocus({ kind: 'concept', id: name })}>
              {label(name)}
            </button>
          ) : (
            <span key={name} className="tag warning" title="검토를 기다리는 새 개념">
              {name} · 제안
            </span>
          ),
        )}
      </div>
    </div>
  );
}

/** How to read the concept graph, and what will join it later. */
function GraphLegend({ scope }: { scope: KnowledgeScope }) {
  return (
    <section className="inspector-legend" aria-label="그래프 읽는 법">
      <h4>그래프 읽는 법</h4>
      <ul>
        <li className="legend-shape">
          <svg width="34" height="22" aria-hidden="true">
            <circle cx="17" cy="11" r="9" className="legend-concept" />
          </svg>
          <strong>개념 {scope.concepts.concepts.length}</strong>
          <span>유저·결제·상품처럼 업무에서 부르는 것. 클수록 여러 테이블에 있습니다.</span>
        </li>
        <li className="legend-line">
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 30 5" />
            <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
          </svg>
          <span>한 개념이 다른 개념을 가리킵니다 (결제 → 유저: 결제 기록에 유저가 적혀 있음)</span>
        </li>
        <li className="legend-line stated">
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 30 5" />
            <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
          </svg>
          <span>흐린 화살표는 분석이 판단한 관계입니다 (값을 비교해 측정한 조인은 아님)</span>
        </li>
        <li className="legend-shape">
          <svg width="34" height="22" aria-hidden="true">
            <circle cx="17" cy="11" r="9" className="legend-concept isolated" />
          </svg>
          <strong>점선 원</strong>
          <span>다른 개념과 이어지지 않은 개념</span>
        </li>
        {LANES.map(({ lane, title }) => (
          <li key={lane} data-lane={lane} className="legend-shape">
            <svg width="34" height="14" aria-hidden="true">
              <rect x="11" y="1" width="12" height="12" rx="3" className="legend-table" />
            </svg>
            <strong>{title} 테이블</strong>
            <span>그 개념을 기록하는 테이블</span>
          </li>
        ))}
        <li className="legend-shape">
          <svg width="34" height="14" aria-hidden="true">
            <text x="17" y="11" textAnchor="middle" className="legend-term">
              #
            </text>
          </svg>
          <strong>배운 용어</strong>
          <span>대화에서 사용자가 알려 준 말</span>
        </li>
      </ul>
      <p className="inspector-note">
        문서와 API를 연결하면, 같은 개념에 문서 조각과 API가 테이블처럼 붙습니다.
      </p>
    </section>
  );
}

/** How to read the table map of a database. */
function MapLegend() {
  return (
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
        카드를 누르면 오른쪽에 설명이 열리고, 한 번 더 누르면 컬럼과 연결이 펼쳐집니다. 위의 숫자를
        누르면 그 목록을 봅니다.
      </p>
    </section>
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
        <div className="item-edit">
          <DraftButton change={{ kind: 'join.remove', join: join.id }} tone="reject">
            잘못된 조인이면 삭제
          </DraftButton>
        </div>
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
