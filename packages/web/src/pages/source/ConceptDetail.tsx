import { ArrowLeft, ArrowRight, ChevronRight, Network } from 'lucide-react';
import type { ConceptGraph, ConceptInfo } from '../../lib/concept-graph';
import { describeMetric, tableTitle, type TableKnowledge } from '../../lib/knowledge';
import type { ConceptTab, Drill, Focus } from './knowledge-focus';

type Go = (focus: Focus, replace?: boolean) => void;

/** One concept: what it is called, what it refers to, where it lives, and what is counted of it. */
export function ConceptDetail({
  info,
  graph,
  tables,
  tab = 'overview',
  drilled,
  onFocus,
  onDrill,
}: {
  info: ConceptInfo;
  graph: ConceptGraph;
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
        <h3>{concept.label}</h3>
        <p className="inspector-lead">
          테이블 {info.tables.length}개의 컬럼 {info.identifiers.length}개가 {concept.label} 하나를
          가리킵니다.
          {info.records.length > 0 &&
            ` 그중 ${info.records.length}개 테이블은 한 행이 ${concept.label}에 대한 기록입니다.`}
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
                            <small>{link.tables.map(title).join(' · ')}</small>
                          </span>
                          <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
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
              <p className="inspector-note">측정으로 이어진 다른 개념이 없습니다.</p>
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
                  {info.records.includes(id) && (
                    <span className="item-tags">
                      <span className="tag key">기록</span>
                    </span>
                  )}
                  <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                </button>
                <div className="item-body item-refs">
                  {info.identifiers
                    .filter((i) => i.table === id)
                    .map((i) => (
                      <button
                        key={i.column}
                        type="button"
                        onClick={() =>
                          onFocus({ kind: 'table', id, tab: 'columns', item: i.column })
                        }
                      >
                        {tables.get(id)?.columns.find((c) => c.name === i.column)?.label ||
                          i.column}
                        <code>{i.column}</code>
                      </button>
                    ))}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
