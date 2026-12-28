import { ArrowLeft, ArrowRight, ChevronRight, FileText, Network } from 'lucide-react';
import { Trans, useTranslation } from 'react-i18next';
import {
  columnName,
  tableTitle,
  type JoinKnowledge,
  type TableKnowledge,
  shownLabel,
} from '../../lib/knowledge';
import { LANES } from '../../lib/knowledge-map';
import { Coverage } from './inspector-parts';
import { ConceptDetail } from './ConceptDetail';
import type { DocumentSource } from '../../lib/concept-graph';
import type { Drill, Focus, KnowledgeScope } from './knowledge-focus';
import { KnowledgeList, conceptsToReview, listCount } from './KnowledgeLists';
import type { Found } from './knowledge-search';
import { SearchResults } from './SearchResults';
import { TableDetail } from './TableDetail';
import { DraftButton } from './KnowledgeEditor';
import { ProjectSourceDetail } from './ProjectSourceDetail';
import { ProjectKnowledgeList } from './ProjectKnowledgeList';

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
  search,
}: {
  mode: 'graph' | 'tables';
  scope: KnowledgeScope;
  /** A search in progress: with nothing opened, what it found is shown. */
  search?: { words: string; found: Found } | null;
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
  let body =
    search && scope.projectList ? (
      <ProjectKnowledgeList scope={scope} onFocus={onFocus} onOpenDocument={onOpenDocument} />
    ) : search ? (
      <SearchResults words={search.words} found={search.found} onFocus={onFocus} />
    ) : (
      <Start mode={mode} scope={scope} onFocus={onFocus} />
    );
  if (focus?.kind === 'list') {
    body =
      (focus.list === 'project' || focus.list === 'concepts') && scope.projectList ? (
        <ProjectKnowledgeList scope={scope} onFocus={onFocus} onOpenDocument={onOpenDocument} />
      ) : (
        <KnowledgeList list={focus.list} words={focus.words} scope={scope} onFocus={onFocus} />
      );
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
      body =
        info.projectNode && scope.projectGraph ? (
          <ProjectSourceDetail
            projectId={scope.projectId ?? scope.snapshot.project_id}
            manifest={scope.projectGraph.basis.manifest}
            node={info.projectNode}
            snapshot={scope.snapshot}
            onFocus={onFocus}
            onOpenDocument={onOpenDocument}
          />
        ) : (
          <ConceptDetail
            key={focus.id}
            info={info}
            graph={scope.concepts}
            documents={scope.documents}
            tables={tables}
            metrics={scope.snapshot.metrics}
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
  const { t } = useTranslation('concepts');
  const proposals = listCount('proposals', scope);
  const reviews = conceptsToReview(scope).length;
  const terms = scope.snapshot.terms ?? [];
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('start.kind')}</p>
        <h3>{t('start.title')}</h3>
      </header>
      {proposals > 0 && (
        <button
          type="button"
          className="inspector-callout attention"
          onClick={() => onFocus({ kind: 'list', list: 'proposals' })}
        >
          <span>
            <strong>{t('start.proposals', { count: proposals })}</strong>
            <small>{t('start.proposalsHint')}</small>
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
            <strong>{t('start.reviews', { count: reviews })}</strong>
            <small>{t('start.reviewsHint')}</small>
          </span>
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      )}
      <button
        type="button"
        className="inspector-callout learned"
        onClick={() => onFocus({ kind: 'list', list: 'concepts' })}
      >
        <span>
          <strong>{t('start.terms', { count: terms.length })}</strong>
          <small>
            {terms.length
              ? terms
                  .slice(-4)
                  .reverse()
                  .map((term) => `#${term.term}`)
                  .join(' ')
              : t('start.termsEmpty')}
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
  const { t } = useTranslation('concepts');
  const label = (name: string) =>
    shownLabel(scope.concepts.concepts.find((c) => c.concept.name === name)?.concept ?? {}, name);
  const shown = new Set(scope.concepts.concepts.map((c) => c.concept.name));
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('document.kind')}</p>
        <h3>{doc.name}</h3>
        {doc.summary && <p className="inspector-lead">{doc.summary}</p>}
        {onOpen && (
          <button type="button" className="inspector-drill" onClick={() => onOpen(doc.id)}>
            <FileText size={14} aria-hidden="true" />
            {t('document.open')}
          </button>
        )}
      </header>
      <div className="item-refs">
        <h6>{t('document.concepts')}</h6>
        {doc.concepts.map((name) =>
          shown.has(name) ? (
            <button key={name} type="button" onClick={() => onFocus({ kind: 'concept', id: name })}>
              {label(name)}
            </button>
          ) : (
            <span key={name} className="tag warning" title={t('document.pendingTitle')}>
              {t('document.pending', { name })}
            </span>
          ),
        )}
      </div>
      {!!doc.tables?.length && (
        <div className="item-refs">
          <h6>{t('lists.tables')}</h6>
          {doc.tables.map((id) => {
            const table = scope.tables.find((item) => item.id === id);
            return table ? (
              <button key={id} type="button" onClick={() => onFocus({ kind: 'table', id })}>
                {tableTitle(table)}
              </button>
            ) : null;
          })}
        </div>
      )}
    </div>
  );
}

/** How to read the concept graph, and what will join it later. */
function GraphLegend({ scope }: { scope: KnowledgeScope }) {
  const { t } = useTranslation('concepts');
  return (
    <section className="inspector-legend" aria-label={t('graphLegend.label')}>
      <h4>{t('graphLegend.label')}</h4>
      <ul>
        <li className="legend-shape">
          <svg width="34" height="22" aria-hidden="true">
            <circle cx="17" cy="11" r="9" className="legend-concept" />
          </svg>
          {/* What the shape means; how many there are is said once, above the map. */}
          <strong>{t('graphLegend.concepts')}</strong>
          <span>{t('graphLegend.conceptsHint')}</span>
        </li>
        <li className="legend-line">
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 30 5" />
            <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
          </svg>
          <span>{t('graphLegend.arrow')}</span>
        </li>
        <li className="legend-line stated">
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 30 5" />
            <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
          </svg>
          <span>{t('graphLegend.stated')}</span>
        </li>
        {!!scope.concepts.kinds?.length && (
          <li className="legend-line kind">
            <svg width="34" height="10" aria-hidden="true">
              <path d="M 1 5 L 26 5" />
              <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
            </svg>
            <span>{t('graphLegend.kind', { count: scope.concepts.kinds.length })}</span>
          </li>
        )}
        <li className="legend-shape">
          <svg width="34" height="22" aria-hidden="true">
            <circle cx="17" cy="11" r="9" className="legend-concept isolated" />
          </svg>
          <strong>{t('graphLegend.isolated')}</strong>
          <span>{t('graphLegend.isolatedHint')}</span>
        </li>
        <li className="legend-shape">
          <svg width="34" height="22" aria-hidden="true">
            <circle cx="17" cy="11" r="8" className="legend-concept recent" />
          </svg>
          <strong>{t('graphLegend.recent')}</strong>
          <span>{t('graphLegend.recentHint')}</span>
        </li>
        {LANES.map(({ lane, title }) => (
          <li key={lane} data-lane={lane} className="legend-shape">
            <svg width="34" height="14" aria-hidden="true">
              <rect x="11" y="1" width="12" height="12" rx="3" className="legend-table" />
            </svg>
            <strong>{t('graphLegend.table', { title })}</strong>
            <span>{t('graphLegend.tableHint')}</span>
          </li>
        ))}
        <li className="legend-shape">
          <svg width="34" height="14" aria-hidden="true">
            <text x="17" y="11" textAnchor="middle" className="legend-term">
              #
            </text>
          </svg>
          <strong>{t('graphLegend.term')}</strong>
          <span>{t('graphLegend.termHint')}</span>
        </li>
      </ul>
      <p className="inspector-note">{t('graphLegend.later')}</p>
    </section>
  );
}

/** How to read the table map of a database. */
function MapLegend() {
  const { t } = useTranslation('concepts');
  return (
    <section className="inspector-legend" aria-label={t('mapLegend.label')}>
      <h4>{t('mapLegend.label')}</h4>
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
          <span>{t('mapLegend.join')}</span>
        </li>
        <li className="legend-line partial">
          <svg width="34" height="10" aria-hidden="true">
            <path d="M 1 5 L 30 5" />
            <path d="M 26 1.5 L 32 5 L 26 8.5 z" className="head" />
          </svg>
          <span>{t('mapLegend.partial')}</span>
        </li>
      </ul>
      <p className="inspector-note">{t('mapLegend.note')}</p>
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
  const { t } = useTranslation('concepts');
  const child = tables.get(join.child_table);
  const parent = tables.get(join.parent_table);
  const drilled = drill === join.child_table || drill === join.parent_table;
  const names = {
    child: child ? tableTitle(child) : join.child_table,
    parent: parent ? tableTitle(parent) : join.parent_table,
  };
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('join.kind', { cardinality: join.cardinality })}</p>
        <h3>
          {child ? tableTitle(child) : join.child_table}
          <ArrowRight size={15} className="inline-arrow" aria-hidden="true" />
          {parent ? tableTitle(parent) : join.parent_table}
        </h3>
        <p className="inspector-lead">
          {join.cardinality === '1:1' ? (
            <Trans t={t} i18nKey="join.leadOne" values={names} components={{ b: <strong /> }} />
          ) : (
            <Trans t={t} i18nKey="join.leadMany" values={names} components={{ b: <strong /> }} />
          )}
        </p>
        <div className="item-edit">
          <DraftButton change={{ kind: 'join.remove', join: join.id }} tone="reject">
            {t('join.remove')}
          </DraftButton>
        </div>
        {!drilled && (
          <button
            type="button"
            className="inspector-drill"
            onClick={() => onDrill(join.child_table)}
          >
            <Network size={14} aria-hidden="true" />
            {t('join.drill')}
          </button>
        )}
      </header>
      <dl className="inspector-facts">
        <div>
          <dt>{t('join.condition')}</dt>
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
          <dt>{t('join.matched')}</dt>
          <dd>
            <Coverage share={join.coverage} partial={!join.inner_safe} />
            <span className="inspector-note">
              {join.inner_safe ? t('join.safe') : t('join.partial')}
            </span>
          </dd>
        </div>
        {join.parent_conditions.length > 0 && (
          <div>
            <dt>{t('join.codeGroup')}</dt>
            <dd>{t('join.codeGroupHint')}</dd>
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
