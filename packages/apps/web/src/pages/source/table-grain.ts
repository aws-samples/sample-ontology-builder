import i18n, { locale, type Language } from '../../i18n';
import type { KnowledgeSnapshot, TableKnowledge, Worded } from '../../lib/knowledge';

/** Localize a declared row unit using its existing names; never infer a new grain. */
export function tableGrain(
  table: TableKnowledge,
  snapshot: KnowledgeSnapshot,
  language: Language = locale(),
): string | null {
  const original = (table.grain ?? '').trim();
  if (!original) return '';
  const base = snapshot.base_language ?? 'ko';
  if (language === base) return original;
  const names = new Map<string, Set<string>>();
  const normalize = (value: string) => value.trim().replace(/\s+/g, ' ').toLocaleLowerCase();
  const add = (item: Worded, aliases: string[]) => {
    const translated = item.i18n?.[language]?.label?.trim();
    if (!translated) return;
    for (const name of [item.label, item.i18n?.[base]?.label, ...aliases]) {
      if (!name) continue;
      const key = normalize(name);
      const values = names.get(key) ?? new Set<string>();
      values.add(translated);
      names.set(key, values);
    }
  };
  add(table, [table.name]);
  for (const concept of snapshot.concepts ?? []) {
    if ((concept.bindings ?? []).some((binding) => binding.table === table.id))
      add(concept, [concept.name, ...(concept.synonyms ?? [])]);
  }
  const named = (name: string) => {
    const candidates = names.get(normalize(name));
    return candidates?.size === 1 ? [...candidates][0] : null;
  };
  const text = original.replace(/[。.]$/, '').trim();
  // These forms explicitly say one entity (or one pair), not an inferred identity.
  const one =
    /^(.+?)\s*(?:한|1)\s*(?:개|곳|건|명|대|종)(?:\s*당\s*(?:한|1)\s*행)?$/.exec(text)?.[1] ??
    /^one row (?:per|for) (.+)$/i.exec(text)?.[1] ??
    /^one (.+?)(?: per row)?$/i.exec(text)?.[1] ??
    /^(.+?)(?:ごとに|につき)(?:1|一)行$/.exec(text)?.[1];
  if (one) {
    const entity = named(one);
    if (entity) return i18n.t('sources:table.grainOne', { lng: language, entity });
  }
  const pair =
    /^(.+?)\s*(?:한|1)\s*(?:개|곳|건|명|대|종)(?:와|과)\s*(.+?)\s*(?:한|1)\s*(?:개|곳|건|명|대|종)의\s*조합$/.exec(
      text,
    );
  if (pair) {
    const a = named(pair[1]);
    const b = named(pair[2]);
    if (a && b)
      return i18n.t('sources:table.grainCombination', {
        lng: language,
        entities: new Intl.ListFormat(language, { type: 'conjunction' }).format([a, b]),
      });
  }
  // The published grain columns are explicit metadata. Use their translated labels
  // or their real identifiers, without claiming unverified uniqueness or a new entity.
  if (table.grain_columns?.length) {
    const columns = table.grain_columns.map((name) => {
      const column = table.columns.find((c) => c.name === name);
      return column?.i18n?.[language]?.label || name;
    });
    return i18n.t('sources:table.grainColumns', {
      lng: language,
      columns: new Intl.ListFormat(language, { type: 'conjunction' }).format(columns),
    });
  }
  // The caller can disclose the original rather than silently mixing UI languages.
  return null;
}
