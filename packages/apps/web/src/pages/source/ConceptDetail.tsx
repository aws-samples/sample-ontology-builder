import { useId } from 'react';
import { ArrowLeft, ArrowRight, ChevronRight, Network, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ConceptGraph, ConceptInfo, DocumentSource } from '../../lib/concept-graph';
import {
  shown,
  shownLabel,
  describeMetric,
  tableTitle,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { useSteward } from '../project/StewardDock';
import { ConceptBindButton, ConceptEdit, DraftButton } from './KnowledgeEditor';
import type { ConceptTab, Drill, Focus } from './knowledge-focus';
import { panelId, TabList, tabId } from '../../components/Tabs';

type Go = (focus: Focus, replace?: boolean) => void;

/** One concept: what it is called, what it refers to, where it lives, and what is counted of it. */
export function ConceptDetail({
  info,
  graph,
  documents = [],
  tables,
  metrics = [],
  tab = 'overview',
  drilled,
  onFocus,
  onDrill,
}: {
  info: ConceptInfo;
  graph: ConceptGraph;
  documents?: DocumentSource[];
  tables: Map<string, TableKnowledge>;
  /** Every metric, for the ones a ratio is divided by. */
  metrics?: MetricKnowledge[];
  tab?: ConceptTab;
  drilled: boolean;
  onFocus: Go;
  onDrill: (drill: Drill) => void;
}) {
  const { t } = useTranslation('concepts');
  const tabsId = useId();
  const openSteward = useSteward();
  const { concept } = info;
  const shownTab = info.tables.length || (tab === 'tables' && tables.size > 0) ? tab : 'overview';
  const identityScopes = [...new Set(info.bindings.map((b) => b.identity_scope).filter(Boolean))];
  /** The columns that tell one from another: in the table whose row is one of them, if any. */
  const own = info.bindings.find((b) => b.identity && b.aligned) ?? info.bindings.at(0);
  const label = (name: string) =>
    shownLabel(graph.concepts.find((c) => c.concept.name === name)?.concept ?? {}, name);
  const outgoing = graph.links.filter((l) => l.from === concept.name);
  const incoming = graph.links.filter((l) => l.to === concept.name);
  const title = (id: string) => {
    const table = tables.get(id);
    return table ? tableTitle(table) : id;
  };
  const tabs: { tab: ConceptTab; title: string; count?: number }[] = [
    { tab: 'overview', title: t('concept.tabOverview') },
    {
      tab: 'metrics',
      title: t('concept.tabMetrics'),
      count: info.metrics.filter((m) => m.status === 'valid').length,
    },
    { tab: 'tables', title: t('concept.tabTables'), count: info.tables.length },
  ];
  const open = (next: ConceptTab) =>
    onFocus({ kind: 'concept', id: concept.name, tab: next }, true);

  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind" data-kind="concept">
          {t('concept.kind')} · <code>{concept.name}</code>
        </p>
        <div className="inspector-title">
          <h3>{shownLabel(concept, concept.name)}</h3>
          <ConceptEdit
            key={`${concept.name}:${concept.label}:${concept.synonyms.join()}`}
            concept={concept}
            concepts={graph.concepts.map((c) => c.concept)}
          />
        </div>
        <p className="inspector-lead">
          {info.tables.length
            ? t('concept.appears', { count: info.tables.length })
            : t('concept.documentOnly')}
          {info.tables.length > 0 &&
            (info.records.length > 0
              ? t('concept.records', { count: info.records.length, label: shownLabel(concept) })
              : t('concept.noRecords', { label: shownLabel(concept) }))}
          {info.isolated && t('concept.isolated')}
        </p>
        <button
          type="button"
          className="concept-widen"
          onClick={() =>
            openSteward({
              about: {
                kind: 'concept',
                id: concept.name,
                title: shownLabel(concept, concept.name),
              },
              seed: t('concept.widenSeed', { label: shownLabel(concept, concept.name) }),
            })
          }
        >
          <Sparkles size={14} aria-hidden="true" />
          {t('concept.widen')}
        </button>
        {identityScopes.length ? (
          <div className="concept-key">
            <span>{t('concept.scopedKey', { count: identityScopes.length })}</span>
            {info.bindings
              .filter((binding) => binding.identity && binding.aligned)
              .map((binding) => (
                <small key={`${binding.table}:${binding.columns.join(',')}`}>
                  {title(binding.table)} · {binding.columns.join(' + ')}
                </small>
              ))}
          </div>
        ) : own ? (
          <p className="concept-key">
            <span>{t('concept.keyColumns')}</span>
            <strong title={`entity/${concept.name}/${own.columns.map((c) => `{${c}}`).join('/')}`}>
              {title(own.table)} · <code>{own.columns.join(' + ')}</code>
            </strong>
            <small>{t('concept.key', { label: shownLabel(concept, concept.name) })}</small>
          </p>
        ) : null}
        {shown(concept).synonyms.length > 0 && (
          <p className="chips" aria-label={t('concept.synonyms')}>
            {shown(concept).synonyms.map((s) => (
              <span key={s}>{s}</span>
            ))}
          </p>
        )}
        {!drilled && info.tables.length > 0 && (
          <button
            type="button"
            className="inspector-drill"
            onClick={() => onDrill({ kind: 'concept', id: concept.name })}
          >
            <Network size={14} aria-hidden="true" />
            {t('concept.drill')}
          </button>
        )}
      </header>

      <TabList
        className="inspector-tabs"
        label={t('concept.tabs')}
        idBase={tabsId}
        tabs={tabs
          .filter(
            (item) =>
              info.tables.length ||
              item.tab === 'overview' ||
              (item.tab === 'tables' && tables.size > 0),
          )
          .map((item) => item.tab)}
        value={shownTab}
        onChange={open}
        render={(key) => {
          const item = tabs.find((each) => each.tab === key)!;
          return (
            <>
              {item.title}
              {item.count !== undefined && <span>{item.count}</span>}
            </>
          );
        }}
      />

      <div
        role="tabpanel"
        className="inspector-panel"
        id={panelId(tabsId, shownTab)}
        aria-labelledby={tabId(tabsId, shownTab)}
      >
        {shownTab === 'overview' && (
          <>
            {[
              { title: t('concept.outgoing'), list: outgoing, other: 'to' as const },
              { title: t('concept.incoming'), list: incoming, other: 'from' as const },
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
                                {shownLabel(r, r.columns.join(', '))}
                                <em data-measured={r.join !== null}>
                                  {r.join
                                    ? r.coverage !== null
                                      ? t('concept.measuredShare', {
                                          share: Math.round(r.coverage * 100),
                                        })
                                      : t('concept.measured')
                                    : t('concept.judged')}
                                </em>
                                <span>{title(r.table)}</span>
                              </small>
                            ))}
                            {link.stated.map((kind) => (
                              <small key={kind.name} className="concept-relation">
                                {shownLabel(kind, kind.name)}
                                <em data-measured={false}>{t('concept.stated')}</em>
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
                <h6>{t('concept.documents')}</h6>
                {info.documents.map((id) => (
                  <button key={id} type="button" onClick={() => onFocus({ kind: 'document', id })}>
                    {documents.find((d) => d.id === id)?.name ?? id}
                  </button>
                ))}
              </div>
            )}
            {info.terms.length > 0 && (
              <div className="item-refs learned">
                <h6>{t('concept.terms')}</h6>
                {info.terms.map((term) => (
                  <button
                    key={term.term}
                    type="button"
                    onClick={() => onFocus({ kind: 'list', list: 'concepts' })}
                  >
                    #{term.term}
                  </button>
                ))}
              </div>
            )}
            {!outgoing.length && !incoming.length && (
              <p className="inspector-note">{t('concept.noLinks')}</p>
            )}
            {concept.problems.length > 0 && (
              <section className="item-group">
                <h5>
                  {t('concept.problems')} <span>{concept.problems.length}</span>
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

        {shownTab === 'metrics' &&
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
                        <strong>{shownLabel(metric, metric.name)}</strong>
                        <small>{describeMetric(metric, table, metrics)}</small>
                        <code>{title(metric.table)}</code>
                      </span>
                      <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="inspector-note">{t('concept.noMetrics')}</p>
          ))}

        {shownTab === 'tables' && (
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
                        <span className="tag key">{t('concept.record')}</span>
                      ) : (
                        <span className="tag">{t('concept.points')}</span>
                      )}
                      {info.bindings.some((b) => b.table === id && b.join) && (
                        <span className="tag">{t('concept.measured')}</span>
                      )}
                      {info.bindings.some((b) => b.table === id && !b.aligned) && (
                        <span className="tag warning">{t('concept.keyShape')}</span>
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
                                {shownLabel(
                                  tables.get(id)?.columns.find((c) => c.name === column) ?? {},
                                  column,
                                )}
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
                              {t('concept.viaJoin')}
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
                              {t('concept.unbind')}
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
