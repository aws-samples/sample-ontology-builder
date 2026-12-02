import i18n from '../i18n';
import type { KeptTexts } from './display-text';
import ko from '../i18n/locales/ko/review';
import { shownLabel, tableTitle, type Change, type KnowledgeSnapshot } from './knowledge';

/** What a card is, in the reader's words (review_sections.category). */
export type DecisionCategory =
  | 'document_vs_metric'
  | 'document_vs_term'
  | 'calculation'
  | 'same_name'
  | 'exclusion'
  | 'identity'
  | 'no_value'
  | 'prepared_change'
  | 'other';
/** Where a card waits: now, asked when a question needs it, or answers unchanged. */
export type DecisionSection = 'now' | 'in_flow' | 'quiet';

export type Decision = {
  blocked?: boolean;
  category?: DecisionCategory;
  origin?: 'document' | 'person' | 'analysis';
  section?: DecisionSection;
  group?: {
    id: string;
    count: number;
    members: string[];
    kind?: 'comparisons' | 'calculations' | 'single' | 'unchanged';
    subjects?: string[];
    preview?: { items: Decision[]; total: number; next: number | null };
    titles?: string[];
  };
  id: string;
  title: string;
  reason: string;
  members: string[];
  kind: string;
  impact: 'measured' | 'unknown';
  basis: string;
  state: 'open' | 'deferred';
  state_revision: number;
  assignee: string;
  defer_reason?: string;
  aliases?: string[];
  changes?: Change[];
  /** A registry decision's title and reason as code says them (registration.Said). */
  said?: { code: string; params: Record<string, string | number> };
  definitions?: {
    word: string;
    documents: {
      document_id: string;
      document_name: string;
      meaning: string;
      citations?: string[];
      quotes?: string[];
      /** Its word and meaning in the project's languages, as prepared with its analysis. */
      texts?: KeptTexts;
    }[];
    data: { metric: string; label: string; conditions: string }[];
    /** The terms it conflicts with, and whose words they are. */
    terms?: { term: string; meaning: string; from: 'source' | 'links' | 'document' | 'person' }[];
  };
};

/** Presentation only: IDs, evidence, state and change payloads keep the server's values. */
export function decisionDisplay(decision: Decision, snapshot?: KnowledgeSnapshot) {
  const metric = (id: string) => snapshot?.metrics.find((m) => m.id === id);
  const column = (member: string) => {
    const table = snapshot?.tables.find((t) => member.startsWith(`${t.id}.`));
    return table?.columns.find((c) => member === `${table.id}.${c.name}`);
  };
  const metrics = (
    decision.definitions?.data.map((d) => d.metric) ??
    (decision.id.startsWith('definition_pair:')
      ? decision.members
      : decision.id.startsWith('metric:')
        ? [decision.id.slice(7)]
        : [])
  ).flatMap((id) => {
    const found = metric(id);
    return found ? [found] : [];
  });
  const metricNames = [...new Set(metrics.map((m) => shownLabel(m, m.name)))].join(' · ');
  let title = decision.title;
  let reason = decision.reason;
  if (decision.definitions) {
    title = metricNames
      ? i18n.t('review:decisionText.definitionTitle', { name: metricNames })
      : i18n.t('review:decisionText.definitionGeneric');
    // A word a term defines is read by the term: no question asks it back.
    reason = i18n.t(
      decision.definitions.data.length
        ? 'review:decisionText.definitionReason'
        : 'review:decisionText.definitionTermReason',
    );
  } else if (decision.kind === 'proposals') {
    const kind = decision.id.split(':')[0];
    const name = decision.members.map(column).find((c) => c !== undefined);
    const columnLabel = name ? shownLabel(name, name.name) : i18n.t('review:decisionText.column');
    switch (kind) {
      case 'metric':
        title = i18n.t('review:decisionText.calculationTitle', {
          name: metricNames || i18n.t('review:decisionText.metric'),
        });
        reason = i18n.t('review:decisionText.calculationReason');
        break;
      case 'definition_pair':
        title = i18n.t('review:decisionText.pairTitle');
        if (metricNames) title += ` · ${metricNames}`;
        reason = i18n.t('review:decisionText.pairReason');
        break;
      case 'exclusion':
        title = i18n.t('review:decisionText.exclusionTitle', { name: columnLabel });
        reason = i18n.t('review:decisionText.exclusionReason');
        break;
      case 'exclusion_scope':
        title = i18n.t('review:decisionText.scopeTitle', { name: columnLabel });
        reason = i18n.t('review:decisionText.scopeReason');
        break;
      case 'value':
        title = i18n.t('review:decisionText.valueTitle');
        reason = i18n.t('review:decisionText.valueReason');
        break;
      case 'identity': {
        const change = decision.changes?.find((c) => c.kind === 'row_identity.add');
        const identifier =
          change?.kind === 'row_identity.add'
            ? column(`${change.table}.${change.column}`)
            : undefined;
        title = i18n.t('review:decisionText.identityTitle', {
          name: identifier ? shownLabel(identifier, identifier.name) : columnLabel,
        });
        reason = i18n.t('review:decisionText.identityReason');
        break;
      }
    }
  } else if (decision.kind === 'registry' && decision.said?.code === 'metric_change') {
    const { metric: id, name } = decision.said.params;
    const found = metric(String(id));
    title = i18n.t('review:decisionText.metricChangeTitle', {
      name: found ? shownLabel(found, found.name) : name,
    });
    reason = i18n.t('review:decisionText.metricChangeReason');
  } else if (decision.kind === 'registry' && decision.said?.code === 'default_filter_spread') {
    const { term, count, columns } = decision.said.params;
    title = i18n.t('review:decisionText.defaultFilterSpreadTitle', { term, count });
    reason = i18n.t('review:decisionText.defaultFilterSpreadReason', { term, columns });
  } else if (decision.kind === 'pending' && decision.reason === ko.decisionText.pendingReason) {
    reason = i18n.t('review:decisionText.pendingReason');
  }
  const memberLabel = (id: string) => {
    const m = metric(id);
    if (m) return shownLabel(m, m.name);
    const table = snapshot?.tables.find((t) => t.id === id);
    if (table) return tableTitle(table);
    const c = column(id);
    if (c) return shownLabel(c, c.name);
    return (
      decision.definitions?.documents.find((d) => `document:${d.document_id}` === id)
        ?.document_name || id
    );
  };
  return { title, reason, metrics, memberLabel };
}
