import { ArrowLeft, ArrowRight, ChevronRight, Network } from 'lucide-react';
import type { ConceptGraph, ConceptInfo, DocumentSource } from '../../lib/concept-graph';
import { describeMetric, tableTitle, type TableKnowledge } from '../../lib/knowledge';
import { ConceptBindButton, ConceptEdit, DraftButton } from './KnowledgeEditor';
import type { ConceptTab, Drill, Focus } from './knowledge-focus';

type Go = (focus: Focus, replace?: boolean) => void;

/** One concept: what it is called, what it refers to, where it lives, and what is counted of it. */
export function ConceptDetail({
  info,
  graph,
  documents = [],
  tables,
  tab = 'overview',
  drilled,
  onFocus,
  onDrill,
}: {
  info: ConceptInfo;
  graph: ConceptGraph;
  documents?: DocumentSource[];
  tables: Map<string, TableKnowledge>;
  tab?: ConceptTab;
  drilled: boolean;
  onFocus: Go;
  onDrill: (drill: Drill) => void;
}) {
  const { concept } = info;
  const label = (name: string) =>
    graph.concepts.find((c) => c.concept.name === name)?.concept.label ?? name;
  const outgoing = graph.links.filter((l) => l.from === concept.name);
  const incoming = graph.links.filter((l) => l.to === concept.name);
  const title = (id: string) => {
    const table = tables.get(id);
    return table ? tableTitle(table) : id;
  };
  const tabs: { tab: ConceptTab; title: string; count?: number }[] = [
    { tab: 'overview', title: '개요' },
    {
      tab: 'metrics',
      title: '지표',
      count: info.metrics.filter((m) => m.status === 'valid').length,
    },
    { tab: 'tables', title: '테이블', count: info.tables.length },
  ];
  const open = (next: ConceptTab) =>
    onFocus({ kind: 'concept', id: concept.name, tab: next }, true);

  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind" data-kind="concept">
          개념 · <code>{concept.name}</code>
        </p>
        <div className="inspector-title">
          <h3>{concept.label}</h3>
          <ConceptEdit
            key={`${concept.name}:${concept.label}:${concept.synonyms.join()}`}
            concept={concept}
            concepts={graph.concepts.map((c) => c.concept)}
          />
        </div>
        <p className="inspector-lead">
          테이블 {info.tables.length}개에 나옵니다.
          {info.records.length > 0
            ? ` 그중 ${info.records.length}개 테이블은 한 행이 ${concept.label} 하나입니다.`
            : ` 한 행이 ${concept.label} 하나인 테이블은 없고, 다른 테이블이 가리키기만 합니다.`}
          {info.isolated && ' 다른 개념과 이어진 관계는 아직 없습니다.'}
        </p>
        <p className="concept-key">
          <span>
            식별 컬럼 {concept.key_size}개 · 같은 {concept.label}는 어느 테이블에서든 한 IRI
          </span>
          <code>
            entity/{concept.name}/
            {(info.bindings.find((b) => b.identity && b.aligned) ?? info.bindings[0])?.columns
              .map((c) => `{${c}}`)
              .join('/')}
          </code>
        </p>
        {concept.synonyms.length > 0 && (
          <p className="chips" aria-label="이렇게도 부릅니다">
            {concept.synonyms.map((s) => (
              <span key={s}>{s}</span>
            ))}
          </p>
        )}
        {!drilled && (
          <button
            type="button"
            className="inspector-drill"
            onClick={() => onDrill({ kind: 'concept', id: concept.name })}
          >
            <Network size={14} aria-hidden="true" />
            어느 테이블의 어느 컬럼인지 펼쳐 보기
          </button>
        )}
      </header>

      <div className="inspector-tabs" role="tablist" aria-label="개념 지식">
        {tabs.map((t) => (
          <button
            key={t.tab}
            type="button"
            role="tab"
            aria-selected={tab === t.tab}
            onClick={() => open(t.tab)}
          >
            {t.title}
            {t.count !== undefined && <span>{t.count}</span>}
          </button>
        ))}
      </div>

      <div role="tabpanel" className="inspector-panel">
        {tab === 'overview' && (
          <>
            {[
              { title: '이 개념이 가리키는 것', list: outgoing, other: 'to' as const },
              { title: '이 개념을 가리키는 것', list: incoming, other: 'from' as const },
            ]
              .filter((group) => group.list.length)
              .map((group) => (
                <section key={group.title} className="item-group">
                  <h5>
                    {group.title} <span>{group.list.length}</span>
                  </h5>
                  <ul className="item-list">
                    {group.list.map((link) => (
                      <li key={`${link.from}>${link.to}`} className="item">
                        <button
                          type="button"
                          className="item-head"
                          onClick={() => onFocus({ kind: 'concept', id: link[group.other] })}
                        >
                          {group.other === 'to' ? (
                            <ArrowRight size={14} className="item-lead-icon" aria-hidden="true" />
                          ) : (
                            <ArrowLeft size={14} className="item-lead-icon" aria-hidden="true" />
                          )}
                          <span>
                            <strong>{label(link[group.other])}</strong>
                            {link.relations.map((r) => (
                              <small key={r.id} className="concept-relation">
                                {r.label || r.columns.join(', ')}
                                <em data-measured={r.join !== null}>
                                  {r.join
                                    ? `측정된 조인${r.coverage !== null ? ` ${Math.round(r.coverage * 100)}%` : ''}`
                                    : '분석 판단'}
                                </em>
                                <span>{title(r.table)}</span>
                              </small>
                            ))}
                            {link.stated.map((kind) => (
                              <small key={kind.name} className="concept-relation">
                                {kind.label}
                                <em data-measured={false}>문서가 말함</em>
                              </small>
                            ))}
                          </span>
                          <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            {info.documents.length > 0 && (
              <div className="item-refs">
                <h6>이 개념을 말하는 문서</h6>
                {info.documents.map((id) => (
                  <button key={id} type="button" onClick={() => onFocus({ kind: 'document', id })}>
                    {documents.find((d) => d.id === id)?.name ?? id}
                  </button>
                ))}
              </div>
            )}
            {info.terms.length > 0 && (
              <div className="item-refs learned">
                <h6>대화에서 배운 용어</h6>
                {info.terms.map((t) => (
                  <button
                    key={t.term}
                    type="button"
                    onClick={() => onFocus({ kind: 'list', list: 'terms' })}
                  >
                    #{t.term}
                  </button>
                ))}
              </div>
            )}
            {!outgoing.length && !incoming.length && (
              <p className="inspector-note">
                이 개념과 이어진 다른 개념이 없습니다: 이 개념의 테이블을 가리키는 측정된 조인도, 이
                개념의 테이블에 있는 다른 개념의 식별 컬럼도 없습니다. 실제로 연결이 있다면 지식
                편집에서 식별 컬럼을 이어 주세요.
              </p>
            )}
            {concept.problems.length > 0 && (
              <section className="item-group">
                <h5>
                  확인이 필요한 점 <span>{concept.problems.length}</span>
                </h5>
                <ul className="concept-problems">
                  {concept.problems.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}

        {tab === 'metrics' &&
          (info.metrics.length ? (
            <ul className="item-list">
              {info.metrics.map((metric) => {
                const table = tables.get(metric.table);
                return (
                  <li key={metric.id} className="item" data-status={metric.status}>
                    <button
                      type="button"
                      className="item-head"
                      onClick={() =>
                        onFocus({
                          kind: 'table',
                          id: metric.table,
                          tab: 'metrics',
                          item: metric.id,
                        })
                      }
                    >
                      <span>
                        <strong>{metric.label}</strong>
                        <small>{describeMetric(metric, table)}</small>
                        <code>{title(metric.table)}</code>
                      </span>
                      <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="inspector-note">이 개념에서 만든 지표가 없습니다.</p>
          ))}

        {tab === 'tables' && (
          <>
            <div className="item-list-tools">
              <ConceptBindButton concept={concept} tables={[...tables.values()]} />
            </div>
            <ul className="item-list">
              {info.tables.map((id) => (
                <li key={id} className="item">
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onFocus({ kind: 'table', id })}
                  >
                    <span>
                      <strong>{title(id)}</strong>
                      <code>{id}</code>
                    </span>
                    <span className="item-tags">
                      {info.records.includes(id) ? (
                        <span className="tag key">한 행이 한 개체</span>
                      ) : (
                        <span className="tag">가리킴</span>
                      )}
                      {info.bindings.some((b) => b.table === id && b.join) && (
                        <span className="tag">측정된 조인</span>
                      )}
                      {info.bindings.some((b) => b.table === id && !b.aligned) && (
                        <span className="tag warning">키 모양 다름</span>
                      )}
                    </span>
                    <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                  </button>
                  <div className="item-body">
                    {info.bindings
                      .filter((b) => b.table === id)
                      .map((b) => (
                        <div key={b.columns.join('+')} className="concept-binding">
                          <span className="item-refs">
                            {b.columns.map((column) => (
                              <button
                                key={column}
                                type="button"
                                onClick={() =>
                                  onFocus({ kind: 'table', id, tab: 'columns', item: column })
                                }
                              >
                                {tables.get(id)?.columns.find((c) => c.name === column)?.label ||
                                  column}
                                <code>{column}</code>
                              </button>
                            ))}
                          </span>
                          {b.join ? (
                            <button
                              type="button"
                              className="concept-binding-why"
                              onClick={() => onFocus({ kind: 'join', id: b.join! })}
                            >
                              측정된 조인으로 이어짐 · 조인 보기
                            </button>
                          ) : (
                            <DraftButton
                              change={{
                                kind: 'concept.unbind',
                                concept: concept.name,
                                table: id,
                                columns: b.columns,
                              }}
                              tone="reject"
                            >
                              연결 끊기
                            </DraftButton>
                          )}
                        </div>
                      ))}
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
