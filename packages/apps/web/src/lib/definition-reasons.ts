import i18n, { locale } from '../i18n';
import ko from '../i18n/locales/ko/sources';

// The phrases code writes a comparison's reason with, longest first: a phrase inside
// another is said after it.
const phrases = (
  Object.entries(ko.definitionReason) as [keyof typeof ko.definitionReason, string][]
).sort(([, a], [, b]) => b.length - a.length);

/**
 * A metric comparison's reason (core.knowledge.definition_structure,
 * application.knowledge.document_definitions) in the reader's language. Code writes it in
 * Korean from a closed set of phrases around names, conditions and figures, stored as it
 * was written: each phrase is said in the reader's language, the names and figures kept.
 */
export function reasonText(reason: string, language: string = locale()): string {
  if (!reason || language === 'ko') return reason;
  if (reason.startsWith(ko.definitionReason.documentAdds)) {
    // Related-row conditions in old comparisons store the table, absence flag
    // and optional time window as a phrase rather than separate API fields.
    const parts = reason.slice(ko.definitionReason.documentAdds.length).split('; ');
    const rows = parts.map((part) => /^(.+)의 행( 없음)?(?: \(최근 (\d+)일, (.+)\))?$/.exec(part));
    if (rows.every((row) => row !== null)) {
      const describe = rows.map(([, table, absent, count, column]) => {
        const text = i18n.t(absent ? 'sources:relatedRows.none' : 'sources:relatedRows.some', {
          lng: language,
          table,
        });
        return count
          ? i18n.t('sources:relatedRows.within', { lng: language, text, days: count, column })
          : text;
      });
      return (
        i18n.t('sources:definitionReason.documentAdds', { lng: language }) + describe.join('; ')
      );
    }
  }
  let said = reason;
  for (const [key, phrase] of phrases)
    if (said.includes(phrase))
      said = said.split(phrase).join(i18n.t(`sources:definitionReason.${key}`, { lng: language }));
  return said;
}
