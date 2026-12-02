import { useTranslation } from 'react-i18next';
import type { Decision } from '../../lib/decision-display';

/** What choosing changes in answers, beside where the card waits: now (as answers read the
 * word today) and each choice (the document's words, the data's figure). */
export function DecisionConsequence({ decision }: { decision: Decision }) {
  const { t } = useTranslation('review');
  const definitions = decision.definitions;
  if (!definitions) return null;
  const term = definitions.terms?.[0];
  const lines: string[] = [];
  if (definitions.data.length) {
    lines.push(t('worklist.consequence.nowAsks'));
    for (const document of definitions.documents)
      lines.push(
        t('worklist.consequence.pickDocument', {
          document: document.document_name || document.document_id,
          meaning: document.meaning,
        }),
      );
    for (const metric of definitions.data)
      lines.push(
        t('worklist.consequence.pickMetric', {
          label: metric.label,
          conditions: metric.conditions || '-',
        }),
      );
  } else if (term) {
    lines.push(t('worklist.consequence.nowTerm', { term: term.term }));
    lines.push(t('worklist.consequence.pickDocumentTerm'));
  }
  const note =
    decision.section === 'in_flow'
      ? t('worklist.consequence.inFlow')
      : decision.section === 'quiet'
        ? t('worklist.consequence.quiet')
        : '';
  if (!lines.length && !note) return null;
  return (
    <section className="decision-consequence" aria-label={t('worklist.consequence.label')}>
      <span className="decision-section-label">{t('worklist.consequence.label')}</span>
      <ul>
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {note && <p className="decision-consequence-note">{note}</p>}
    </section>
  );
}
