import { Check, Link2, Sparkles } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type {
  Change,
  DefinitionRelation,
  DefinitionStructure,
  DraftWord,
  ItemRef,
  TermKnowledge,
} from '../../lib/knowledge';
import { nameKey } from './drafted-definitions';

/** What a person said a word of a definition is: an item the knowledge holds, or a new one. */
export type WordChoice = { to: ItemRef | 'new' };
export type WordChoices = Record<string, WordChoice>;
/** The value each use of a relation holds, by the use (relationUseKey): its own, never
 * another's. */
export type UseValues = Record<string, number | null>;
/** How each use's value bounds it, by the use: at most, at least, exactly. */
export type Bound = '<=' | '>=' | '=';
export type UseBounds = Record<string, Bound>;

const fold = nameKey;

/** A bound's words key (define.bound). */
export const BOUND_KEY = { '<=': 'atMost', '>=': 'atLeast', '=': 'exactly' } as const;

/** The unit codes a relation's value is in (definition_structure.Unit). */
const UNITS = [
  'm',
  'km',
  'cm',
  's',
  'min',
  'h',
  'day',
  'week',
  'month',
  'count',
  'percent',
  'currency',
  'other',
] as const;
type Unit = (typeof UNITS)[number];
const isUnit = (unit: string | null | undefined): unit is Unit =>
  (UNITS as readonly string[]).includes(unit ?? '');

/** A unit and a value in it as the reader says them: the unit's word in the screen's
 * language, the number written as that language writes numbers. A unit that is no code
 * (one kept before the codes) is shown as it was written. */
export function useUnits() {
  const { t, i18n } = useTranslation('knowledge');
  const number = new Intl.NumberFormat(i18n.language);
  return {
    word: (unit?: string | null) => (isUnit(unit) ? t(`define.unit.${unit}`) : (unit ?? '')),
    value: (value: number, unit?: string | null) =>
      isUnit(unit)
        ? t(`define.withUnit.${unit}`, { value: number.format(value), count: value })
        : `${number.format(value)}${unit ?? ''}`,
  };
}

/** One use of a relation in one definition: `owner` the definition ("" the one being
 * defined), as the sentence said it (before any word is linked). */
export const relationUseKey = (owner: string, relation: DefinitionRelation) =>
  `${fold(owner)}|${fold(relation.relation)}|${fold(relation.target)}`;

/** The named things and relations a definition is defined by (its concepts are defined in
 * turn beneath the picture: ConceptDefine), each word once. */
export function namedWords(vocabulary: DraftWord[]): DraftWord[] {
  const seen = new Set<string>();
  return vocabulary.filter((w) => {
    if (w.kind === 'concept' || seen.has(fold(w.word))) return false;
    seen.add(fold(w.word));
    return true;
  });
}

/** Each word as the knowledge holds it: the item said exactly, else new (an offer found by
 * a search is the person's to take). */
export function firstChoices(
  words: DraftWord[],
  kept: WordChoices = {},
  /** Named things and relations in the draft already, not applied yet: one a word names is
   * that one (linked), never made again. */
  pending: ItemRef[] = [],
): WordChoices {
  const out: WordChoices = {};
  for (const w of words) {
    const inDraft = pending.find(
      (p) =>
        p.kind === (w.kind === 'relation' ? 'relation' : 'individual') &&
        fold(p.id) === fold(w.word),
    );
    out[fold(w.word)] = kept[fold(w.word)] ?? { to: w.match ?? inDraft ?? 'new' };
  }
  return out;
}

/** The structure of `owner` with each word as the person said it is: a relation and what it
 * relates to by the item chosen (or the word, a new one), each use with its own value (the
 * one given, else the one the sentence stated or the relation's default). */
export function withChoices(
  structure: DefinitionStructure,
  words: DraftWord[],
  choices: WordChoices,
  values: UseValues = {},
  owner = '',
  bounds: UseBounds = {},
): DefinitionStructure {
  if (!structure.relations?.length) return structure;
  const chosen = (word: string) => {
    const w = words.find((x) => fold(x.word) === fold(word) || x.match?.id === word);
    const choice = w && choices[fold(w.word)];
    return choice && choice.to !== 'new' ? choice.to.id : (w?.word ?? word);
  };
  return {
    ...structure,
    relations: structure.relations.map((r) => {
      const key = relationUseKey(owner, r);
      const given = values[key];
      const value = given !== undefined ? given : r.value;
      return {
        ...r,
        relation: chosen(r.relation),
        target: r.target_kind === 'individual' ? chosen(r.target) : r.target,
        value,
        // A value given with no bound said is at most it (within: 근처, 거리), as asked.
        op: value == null ? null : (bounds[key] ?? r.op ?? '<='),
      };
    }),
  };
}

/** The items to make before the definitions naming them: each named thing and relation the
 * person kept as new, once; a new relation's default is its first use's value. */
export function newItems(
  words: DraftWord[],
  choices: WordChoices,
  structures: DefinitionStructure[],
): Change[] {
  return words.flatMap((w): Change[] => {
    const choice = choices[fold(w.word)];
    if (!choice || choice.to !== 'new') return [];
    if (w.kind === 'individual')
      return [{ kind: 'individual.add', individual: { name: w.word, synonyms: [] } }];
    const unit = w.unit ?? w.vague?.unit;
    const first = structures
      .flatMap((s) => s.relations ?? [])
      .find((r) => fold(r.relation) === fold(w.word) && r.value != null);
    return [
      {
        kind: 'relation_type.add',
        relation: {
          name: w.word,
          label: w.word,
          description: '',
          domain: '',
          range: '',
          source: '',
          ...(unit ? { parameter: { name: 'value', unit, default: first?.value ?? null } } : {}),
        },
      },
    ];
  });
}

/** Terms with the words chosen and each use's value, each in its structure. */
export function termsWithChoices(
  terms: TermKnowledge[],
  words: DraftWord[],
  choices: WordChoices,
  values: UseValues = {},
  bounds: UseBounds = {},
): TermKnowledge[] {
  return terms.map((term) =>
    term.structure
      ? {
          ...term,
          structure: withChoices(term.structure, words, choices, values, term.term, bounds),
        }
      : term,
  );
}

/** A value as typed: none when emptied or no number, never below zero (a distance, a time,
 * a count is no negative; `min` alone lets one be typed). */
export function valueTyped(typed: string): number | null {
  if (typed.trim() === '') return null;
  const value = Number(typed);
  return Number.isFinite(value) ? Math.max(0, value) : null;
}

/** A use of a relation, as the window lists it beneath its word. */
export type RelationUse = {
  key: string;
  owner: string;
  relation: DefinitionRelation;
};

/**
 * The named things and relations of a definition, beneath its picture: each linked to the
 * item the knowledge holds (said exactly), offered one a search found ("같은가요?"), or kept as
 * new; each use of a relation with its own value, asked in place when the sentence left it
 * unstated, the relation's default prefilled.
 */
export function DefinitionWords({
  words,
  choices,
  uses,
  values,
  bounds,
  onChoose,
  onValue,
  onBound,
}: {
  words: DraftWord[];
  choices: WordChoices;
  /** Every use of the words' relations, in the definitions being defined. */
  uses: RelationUse[];
  values: UseValues;
  bounds: UseBounds;
  onChoose: (choices: WordChoices) => void;
  onValue: (values: UseValues) => void;
  onBound: (bounds: UseBounds) => void;
}) {
  const { t } = useTranslation('knowledge');
  const units = useUnits();
  if (!words.length) return null;
  const set = (w: DraftWord, to: WordChoice['to']) =>
    onChoose({ ...choices, [fold(w.word)]: { to } });
  return (
    <section className="define-words" aria-label={t('define.words.title')}>
      <span className="define-words-title">{t('define.words.title')}</span>
      <ul>
        {words.map((w) => {
          const choice = choices[fold(w.word)] ?? { to: 'new' };
          const linked = choice.to !== 'new' ? choice.to : null;
          const unit = w.unit ?? w.vague?.unit;
          // Named things and relations only (namedWords).
          const kind = w.kind === 'relation' ? 'relation' : 'individual';
          const mine =
            w.kind === 'relation'
              ? uses.filter((u) => fold(u.relation.relation) === fold(w.word))
              : [];
          return (
            <li key={w.word} className="define-word" data-kind={w.kind}>
              <span className="define-word-name">
                {linked ? (
                  <Link2 size={13} aria-hidden="true" />
                ) : (
                  <Sparkles size={13} aria-hidden="true" />
                )}
                <strong>{w.word}</strong>
                <em>{t(`define.words.kind.${kind}`)}</em>
              </span>
              <span className="define-word-state">
                {linked
                  ? t('define.words.linked', { label: linked.label })
                  : t(`define.words.new.${kind}`)}
              </span>
              {!linked &&
                (w.candidates ?? []).map((c) => (
                  <button
                    key={`${c.kind}:${c.id}`}
                    type="button"
                    className="define-word-offer"
                    onClick={() => set(w, c)}
                  >
                    <Check size={12} aria-hidden="true" />
                    {t('define.words.same', { label: c.label })}
                  </button>
                ))}
              {linked && !w.match && (
                <button type="button" className="define-word-offer" onClick={() => set(w, 'new')}>
                  {t('define.words.unlink')}
                </button>
              )}
              {unit && mine.length > 0 && (
                <div className="define-word-uses">
                  {mine.map((u) => {
                    const given = values[u.key];
                    const value = given !== undefined ? given : (u.relation.value ?? null);
                    const where = t('define.words.use', {
                      target: u.relation.target,
                      relation: w.word,
                    });
                    return (
                      <label key={u.key} className="define-word-value">
                        <span>{value == null && w.vague ? w.vague.asks : where}</span>
                        <input
                          type="number"
                          inputMode="decimal"
                          min={0}
                          aria-label={t('define.words.valueLabel', {
                            word: where,
                            unit: units.word(unit),
                          })}
                          value={value ?? ''}
                          placeholder={w.default != null ? String(w.default) : ''}
                          onChange={(event) =>
                            onValue({ ...values, [u.key]: valueTyped(event.target.value) })
                          }
                        />
                        <span>{units.word(unit)}</span>
                        <select
                          aria-label={t('define.words.boundLabel', { word: where })}
                          value={bounds[u.key] ?? u.relation.op ?? '<='}
                          onChange={(event) =>
                            onBound({ ...bounds, [u.key]: event.target.value as Bound })
                          }
                        >
                          {(['<=', '>=', '='] as const).map((op) => (
                            <option key={op} value={op}>
                              {t(`define.bound.${BOUND_KEY[op]}`)}
                            </option>
                          ))}
                        </select>
                      </label>
                    );
                  })}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
