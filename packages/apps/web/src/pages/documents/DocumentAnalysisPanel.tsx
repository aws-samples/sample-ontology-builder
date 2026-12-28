import { ArrowRight } from 'lucide-react';
import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { PreparingMark } from '../../components/PreparingMark';
import { pickText } from '../../lib/display-text';
import {
  linkKind,
  shortIri,
  analysisWords,
  documentText,
  readingNote,
  type DocumentAnalysis,
  type DocumentEntity,
  type Box,
  type PageAnalysis,
  type Segment,
} from '../../lib/documents';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DraftProvider } from '../source/DraftContext';
import { PendingChanges } from '../source/PendingChanges';
import { SegmentReading } from './PageReading';
import { DocumentConnections } from './DocumentConnections';
import { DocumentDigest } from './DocumentDigest';
import type { Chosen, Tab } from './document-marks';
import { panelId, TabList, tabId } from '../../components/Tabs';

const STATEMENT = {
  definition: 'statement.definition',
  rule: 'statement.rule',
  metric: 'statement.metric',
  fact: 'statement.fact',
} as const;

const statementKey = (kind: string) =>
  kind in STATEMENT ? STATEMENT[kind as keyof typeof STATEMENT] : undefined;

/** What the analysis read in the document, a tab each (summary, the page's reading,
 * entities, relations, definitions and rules, proposals, and what it is connected to):
 * choosing one lights its words. */
export function DocumentAnalysisPanel({
  projectId,
  documentId,
  analysis,
  pageAnalysis,
  pageSegment,
  version,
  onShowFigure,
  snapshot,
  canEdit,
  tab,
  chosen,
  onTab,
  onChoose,
  onOpenDocument,
}: {
  projectId: string;
  documentId: string;
  analysis: DocumentAnalysis;
  pageAnalysis?: PageAnalysis | null;
  pageSegment?: Segment;
  version?: number;
  onShowFigure?: (box: Box) => void;
  snapshot: KnowledgeSnapshot | undefined;
  canEdit: boolean;
  tab: Tab;
  chosen: Chosen;
  onTab: (tab: Tab) => void;
  onChoose: (chosen: Chosen, tab?: Tab) => void;
  /** Opens another document, from its connections. */
  onOpenDocument?: (documentId: string) => void;
}) {
  const { t } = useTranslation('documents');
  const tabsId = useId();
  const conceptLabel = (name: string) =>
    snapshot?.concepts?.find((c) => c.name === name)?.label ??
    analysis.class_proposals.find((c) => c.name === name)?.label ??
    name;
  const relationLabel = (name: string) =>
    snapshot?.relation_types?.find((r) => r.name === name)?.label ??
    snapshot?.concept_relations?.find((r) => r.id === name)?.label ??
    analysis.relation_proposals.find((r) => r.name === name)?.label ??
    name;
  const entity = (id: string) => analysis.entities.find((e) => e.id === id);
  const proposals = analysis.class_proposals.length + analysis.relation_proposals.length;
  const legacySchema =
    analysis.model.startsWith('source-context-') &&
    /^(?:스키마 설명 자료\s*)+$/.test(analysis.summary.trim());
  const schemaDocument = legacySchema || (analysis.overview?.schema_tables ?? 0) > 0;
  const summary = pickText(
    analysisWords(analysis, { description: analysis.summary }, analysis.summary_i18n),
  );
  const tabs: { tab: Tab; title: string; count?: number }[] = [
    { tab: 'summary', title: t('analysis.tabs.summary') },
    { tab: 'page', title: t('analysis.tabs.page') },
    { tab: 'entities', title: t('analysis.tabs.entities'), count: analysis.entities.length },
    { tab: 'relations', title: t('analysis.tabs.relations'), count: analysis.relations.length },
    { tab: 'statements', title: t('analysis.tabs.statements'), count: analysis.statements.length },
    { tab: 'proposals', title: t('analysis.tabs.proposals'), count: proposals },
    { tab: 'connections', title: t('analysis.tabs.connections') },
  ];
  // Its other words (overview, relations' labels, attributes' names) as the reader reads them.
  const said = (id: string, text: string) => documentText(analysis, id, text).description;
  const isChosen = (kind: NonNullable<Chosen>['kind'], id: string) =>
    chosen?.kind === kind && chosen.id === id;

  // Entities by what they are: the data's concepts first, proposed kinds after.
  const groups = new Map<string, DocumentEntity[]>();
  for (const e of [...analysis.entities].sort(
    (a, b) => Number(a.proposed_concept) - Number(b.proposed_concept),
  )) {
    groups.set(e.concept, [...(groups.get(e.concept) ?? []), e]);
  }

  return (
    <div className="inspector">
      <TabList
        className="inspector-tabs"
        label={t('analysis.tablist')}
        idBase={tabsId}
        tabs={tabs.map((item) => item.tab)}
        value={tab}
        onChange={onTab}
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
        id={panelId(tabsId, tab)}
        aria-labelledby={tabId(tabsId, tab)}
      >
        {tab === 'page' &&
          (pageAnalysis && pageSegment ? (
            <SegmentReading
              projectId={projectId}
              documentId={documentId}
              segment={pageSegment}
              version={version}
              onShowFigure={onShowFigure}
              words={(field, text) => said(`page/${pageSegment.index}/${field}`, text)}
            />
          ) : (
            <p className="inspector-lead">{t('reading.noAnalysis')}</p>
          ))}
        {tab === 'summary' && (
          <>
            {canEdit && <DocumentDigest projectId={projectId} documentId={documentId} />}
            <p className="inspector-lead">
              {legacySchema
                ? t('analysis.schemaLegacySummary')
                : analysis.overview?.findings.length
                  ? said('overview/purpose', analysis.overview.purpose)
                  : summary.description}
              {!legacySchema && !analysis.overview?.findings.length && (
                <PreparingMark picked={summary} />
              )}
            </p>
            {analysis.overview && (
              <dl className="inspector-facts">
                <div>
                  <dt>{t('analysis.documentType')}</dt>
                  <dd>
                    {analysis.overview.document_type
                      ? said('overview/type', analysis.overview.document_type)
                      : t('analysis.none')}
                  </dd>
                </div>
                {analysis.overview.schema_tables > 0 && (
                  <div>
                    <dt>{t('analysis.schemaStructure')}</dt>
                    <dd>
                      {t('analysis.schemaCounts', {
                        tables: analysis.overview.schema_tables,
                        fields: analysis.overview.schema_fields,
                      })}
                    </dd>
                    <details>
                      <summary>{t('analysis.schemaNames')}</summary>
                      <ul>
                        {analysis.overview.schema_names.map((name, i) => (
                          <li key={`${i}:${name}`}>{name}</li>
                        ))}
                      </ul>
                    </details>
                  </div>
                )}
                {!!analysis.overview.topics.length && (
                  <div>
                    <dt>{t('analysis.topics')}</dt>
                    <dd>
                      {analysis.overview.topics
                        .map((topic, i) => said(`overview/topic/${i}`, topic))
                        .join(' · ')}
                    </dd>
                  </div>
                )}
              </dl>
            )}
            {analysis.quality && (
              <section className="document-reading-quality" data-state={analysis.quality.state}>
                <strong>{t(`analysis.quality.${analysis.quality.state}`)}</strong>
                <p>{t('analysis.readingCounts', analysis.quality)}</p>
                {analysis.quality.notes.map((note, i) => (
                  <p key={i}>{readingNote(analysis, note)}</p>
                ))}
                {!!analysis.quality.issues.length && (
                  <details>
                    <summary>
                      {t('analysis.readingIssues', { count: analysis.quality.issues.length })}
                    </summary>
                    <ul>
                      {analysis.quality.issues.map((issue, i) => (
                        <li key={i}>{readingNote(analysis, issue)}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </section>
            )}
            {!!analysis.overview?.findings.length && (
              <section>
                <h5>{t('analysis.groundedFindings')}</h5>
                <ul className="item-list">
                  {analysis.overview.findings.map((finding, index) => (
                    <li key={index} className="item" data-open={isChosen('finding', String(index))}>
                      <button
                        className="item-head"
                        type="button"
                        onClick={() => onChoose({ kind: 'finding', id: String(index) })}
                      >
                        <span>{said(`overview/finding/${index}`, finding.text)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <dl className="inspector-facts">
              {(!schemaDocument || analysis.entities.length > 0) && (
                <div>
                  <dt>{t('analysis.linkedEntities')}</dt>
                  <dd>
                    {t('analysis.linkedCount', {
                      linked: analysis.entities.filter((e) =>
                        ['data', 'model', 'term'].includes(linkKind(e.link)),
                      ).length,
                      total: analysis.entities.length,
                    })}
                  </dd>
                </div>
              )}
              {(!schemaDocument || proposals > 0) && (
                <div>
                  <dt>{t('analysis.proposedTitle')}</dt>
                  <dd>
                    {t('analysis.proposedCount', {
                      concepts: analysis.class_proposals.length,
                      relations: analysis.relation_proposals.length,
                    })}
                    <span className="inspector-note">{t('analysis.proposedNote')}</span>
                  </dd>
                </div>
              )}
              {analysis.rejected.length > 0 && (
                <div>
                  <dt>{t('analysis.rejected')}</dt>
                  <dd>
                    {analysis.rejected.map((r) => (
                      <span key={r} className="inspector-note">
                        {r}
                      </span>
                    ))}
                  </dd>
                </div>
              )}
              <div>
                <dt>{t('analysis.analysisTitle')}</dt>
                <dd>
                  <span className="inspector-note">
                    {analysis.knowledge_version
                      ? t('analysis.readWith', {
                          version: analysis.version,
                          knowledge: analysis.knowledge_version,
                        })
                      : t('analysis.readBefore', { version: analysis.version })}
                  </span>
                </dd>
              </div>
            </dl>
          </>
        )}

        {tab === 'entities' &&
          [...groups].map(([concept, entities]) => (
            <section key={concept} className="item-group">
              <h5>
                {conceptLabel(concept)} <span>{entities.length}</span>
                {entities[0].proposed_concept && (
                  <em className="tag warning">{t('analysis.newConceptTag')}</em>
                )}
              </h5>
              <ul className="item-list">
                {entities.map((e) => {
                  const kind = linkKind(e.link);
                  const open = isChosen('entity', e.id);
                  return (
                    <li key={e.id} className="item" data-open={open}>
                      <button
                        type="button"
                        className="item-head"
                        aria-expanded={open}
                        onClick={() => onChoose(open ? null : { kind: 'entity', id: e.id })}
                      >
                        <span>
                          <strong>{e.name}</strong>
                          <small>
                            {t('analysis.mentions', { count: e.mentions.length })}
                            {e.aliases.length > 0 && ` · ${e.aliases.join(', ')}`}
                          </small>
                        </span>
                        <span className="document-link" data-kind={kind}>
                          {t(`link.${kind}.label`)}
                        </span>
                      </button>
                      {open && (
                        <div className="item-body">
                          <dl className="item-facts">
                            <div>
                              <dt>{t('analysis.thisEntity')}</dt>
                              <dd>
                                <code>
                                  {e.link.iri ? shortIri(e.link.iri) : t('analysis.none')}
                                </code>
                              </dd>
                            </div>
                            <div>
                              <dt>{t('analysis.foundBy')}</dt>
                              <dd>
                                {t(`link.${kind}.note`)}
                                {e.link.reason && (
                                  <span className="inspector-note">{e.link.reason}</span>
                                )}
                              </dd>
                            </div>
                            {e.link.candidates.length > 0 && (
                              <div>
                                <dt>{t('analysis.candidates')}</dt>
                                <dd>
                                  {e.link.candidates.map((c) => (
                                    <code key={c}>{shortIri(c)}</code>
                                  ))}
                                </dd>
                              </div>
                            )}
                            {e.attributes.map((a) => (
                              <div key={`${a.name}:${a.value}`}>
                                <dt>{said(`attribute/${a.name.trim()}`, a.name)}</dt>
                                <dd>{a.value}</dd>
                              </div>
                            ))}
                          </dl>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}

        {tab === 'relations' &&
          (analysis.relations.length ? (
            <ul className="item-list">
              {analysis.relations.map((r) => (
                <li key={r.id} className="item" data-open={isChosen('relation', r.id)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'relation', id: r.id })}
                  >
                    <span>
                      <strong className="document-relation">
                        {entity(r.subject)?.name ?? r.subject}
                        <em>
                          {r.label ? said(`relation/${r.id}`, r.label) : relationLabel(r.predicate)}
                          <ArrowRight size={12} aria-hidden="true" />
                        </em>
                        {entity(r.object)?.name ?? r.object}
                      </strong>
                      <small>“{r.evidence.quote}”</small>
                    </span>
                    {r.proposed_predicate && (
                      <span className="tag warning">{t('analysis.newRelationTag')}</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="inspector-note">{t('analysis.noRelations')}</p>
          ))}

        {tab === 'statements' && (
          <ul className="item-list">
            {analysis.statements.map((s) => {
              const said = pickText(
                analysisWords(analysis, { label: s.term, description: s.text }, s.i18n),
              );
              return (
                <li key={s.id} className="item" data-open={isChosen('statement', s.id)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'statement', id: s.id })}
                  >
                    <span>
                      <strong>
                        <em className="tag" data-kind={s.kind}>
                          {statementKey(s.kind) && t(statementKey(s.kind)!)}
                        </em>{' '}
                        {said.label}
                      </strong>
                      <small lang={said.language}>{said.description}</small>
                      <PreparingMark picked={said} />
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        {tab === 'connections' && (
          <DocumentConnections
            projectId={projectId}
            documentId={documentId}
            onOpenDocument={onOpenDocument}
          />
        )}

        {tab === 'proposals' && (
          <>
            <p className="inspector-note">{t('analysis.proposalsIntro')}</p>
            <ul className="item-list">
              {analysis.class_proposals.map((p) => {
                const said = pickText(
                  analysisWords(analysis, { label: p.label, description: p.description }, p.i18n),
                );
                return (
                  <li
                    key={p.name}
                    className="item proposal"
                    data-open={isChosen('proposal', p.name)}
                  >
                    <button
                      type="button"
                      className="item-head"
                      onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                    >
                      <span>
                        <small className="proposal-kind">{t('analysis.newConcept')}</small>
                        <strong>
                          {said.label} <code>{p.name}</code>
                        </strong>
                        {said.description && <small>{said.description}</small>}
                        <PreparingMark picked={said} />
                      </span>
                    </button>
                  </li>
                );
              })}
              {analysis.relation_proposals.map((p) => (
                <li key={p.name} className="item proposal" data-open={isChosen('proposal', p.name)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                  >
                    <span>
                      <small className="proposal-kind">{t('analysis.newRelation')}</small>
                      <strong className="document-relation">
                        {conceptLabel(p.domain)}
                        <em>
                          {pickText(analysisWords(analysis, { label: p.label }, p.i18n)).label}
                          <ArrowRight size={12} aria-hidden="true" />
                        </em>
                        {conceptLabel(p.range)}
                      </strong>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {snapshot && (
              <DraftProvider projectId={projectId} canApply={canEdit}>
                <PendingChanges
                  projectId={projectId}
                  snapshot={snapshot}
                  origin={`document:${documentId}`}
                  title={t('analysis.pendingTitle')}
                />
              </DraftProvider>
            )}
          </>
        )}
      </div>
    </div>
  );
}
