import { shown, type KnowledgeSnapshot } from '../../lib/knowledge';
import { questionLabels } from './question-labels';

const normalized = (text: string) => text.replace(/\s+/g, ' ').replace(/\s+\(/g, '(').trim();
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const position = (text: string, label: string) =>
  new RegExp(`(?<![\\p{L}\\p{N}_])${escape(label)}(?![A-Za-z0-9_])`, 'u').exec(text)?.index;

/** A readable subject from names explicitly present in the question, never from a partial plan. */
export function selectionSubject(text: string, snapshot?: KnowledgeSnapshot): string {
  const full = questionLabels(text, snapshot);
  if (!snapshot) return full;
  const question = normalized(full);
  const aliases = new Map<string, { title: string; ids: Set<string> }>();
  for (const table of snapshot.tables) {
    const title = shown(table).label.trim() || table.label.trim();
    for (const label of new Set([title, table.label.trim()])) {
      const alias = normalized(label);
      if (alias.length < 3) continue;
      const known = aliases.get(alias) ?? { title, ids: new Set<string>() };
      known.ids.add(table.id);
      aliases.set(alias, known);
    }
  }
  const matches = [...aliases].flatMap(([alias, entry]) => {
    const at = position(question, alias);
    return at === undefined ? [] : [{ alias, at, ...entry }];
  });
  const specific = matches.filter(
    (match) =>
      !matches.some(
        (other) =>
          other !== match &&
          other.at <= match.at &&
          other.at + other.alias.length >= match.at + match.alias.length &&
          other.alias.length > match.alias.length,
      ),
  );
  // Ambiguous names retain the full question instead of acquiring another source's title.
  if (specific.some((match) => match.ids.size !== 1)) return full;
  if (specific.length)
    return [
      ...new Set(
        specific
          .sort((a, b) => a.at - b.at)
          .map((match) => {
            const qualifier = /^(?:\s*\([^()]*\))+/.exec(
              question.slice(match.at + match.alias.length),
            );
            return match.title + (qualifier?.[0].trim() ?? '');
          }),
      ),
    ].join(' · ');

  // Catalog siblings such as “Devices (EU)” / “Devices (US)” give us the common
  // name for a question spanning both. A qualifier written by the user stays visible.
  const families = new Map<string, Set<string>>();
  for (const [alias, entry] of aliases) {
    if (entry.ids.size !== 1) continue;
    const match = /^(.+?)\(([^()]*)\)$/.exec(alias);
    if (!match || match[1].trim().length < 3) continue;
    const stem = match[1].trim();
    const variants = families.get(stem) ?? new Set<string>();
    variants.add(match[2]);
    families.set(stem, variants);
  }
  const named = [...families].flatMap(([stem, variants]) => {
    if (variants.size < 2) return [];
    const at = position(question, stem);
    if (at === undefined) return [];
    const qualifier = /^(?:\s*\([^()]*\))+/.exec(question.slice(at + stem.length));
    return [{ at, label: stem + (qualifier?.[0].trim() ?? '') }];
  });
  return named.length === 1 ? named[0].label : full;
}
