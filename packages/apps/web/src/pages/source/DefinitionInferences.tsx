import { AlertTriangle, Check, GitMerge, Network } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { InferenceSaid } from '../../lib/knowledge';

/** An inference as the screen says it: its words and the one it may be confirmed as (a kind
 * of, its `broader`), keyed so a confirmed one is said taken. */
const WHY = ['range', 'value_out', 'values', 'rows', 'tables'] as const;

export const inferenceKey = (i: InferenceSaid) => `${i.kind}|${i.term}|${i.other}`;

/**
 * What the engine reads of definitions (core.knowledge.concept_inference), said beside them:
 * a kind of which (offered, "반영" confirms it as a change), the same as which (said), and no
 * thing at all (said, the parts named). Drawn apart from what a person said: an inference is
 * never written unasked.
 */
export function DefinitionInferences({
  inferences,
  taken,
  name,
  onTake,
}: {
  inferences: InferenceSaid[];
  /** The kinds a person confirmed here (inferenceKey). */
  taken?: Set<string>;
  /** The name of the one being defined, said in place of its draft's ("?"). */
  name?: string;
  onTake?: (inference: InferenceSaid) => void;
}) {
  const { t } = useTranslation('knowledge');
  if (!inferences.length) return null;
  const shown = (word: string) => (word === '?' ? name || t('define.unnamed') : word);
  // A reason's code and values (concept_inference.WHY), in the reader's language.
  const reason = (said: string) => {
    const [code, first = '', second = ''] = said.split('|');
    if (!WHY.includes(code as (typeof WHY)[number])) return said;
    return t(`define.inferred.why.${code as (typeof WHY)[number]}`, { first, second });
  };
  return (
    <section className="define-inferred" aria-label={t('define.inferred.title')}>
      <span className="define-words-title">{t('define.inferred.title')}</span>
      <ul>
        {inferences.map((i) => {
          const key = inferenceKey(i);
          const done = taken?.has(key);
          return (
            <li key={key} className="define-inference" data-kind={i.kind}>
              {i.kind === 'contradiction' ? (
                <AlertTriangle size={14} aria-hidden="true" />
              ) : i.kind === 'same' ? (
                <GitMerge size={14} aria-hidden="true" />
              ) : (
                <Network size={14} aria-hidden="true" />
              )}
              <span>
                {i.kind === 'contradiction'
                  ? t('define.inferred.contradiction', {
                      term: shown(i.term),
                      why: i.why.map((w) => reason(w)).join('; '),
                    })
                  : t(`define.inferred.${i.kind}`, { term: shown(i.term), other: shown(i.other) })}
                {i.kind !== 'contradiction' && <em>{t('define.inferred.mark')}</em>}
              </span>
              {i.kind === 'kind_of' &&
                onTake &&
                (done ? (
                  <span className="define-inference-taken">
                    <Check size={12} aria-hidden="true" />
                    {t('define.inferred.taken')}
                  </span>
                ) : (
                  <button
                    type="button"
                    className="define-word-offer"
                    aria-label={t('define.inferred.takeLabel', {
                      term: shown(i.term),
                      other: shown(i.other),
                    })}
                    onClick={() => onTake(i)}
                  >
                    {t('define.inferred.take')}
                  </button>
                ))}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
