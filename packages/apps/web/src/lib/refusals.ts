import type { TFunction } from 'i18next';
import messages from '../i18n/locales/ko/refusals';
import type { Answer } from './questions';
import koCommon from '../i18n/locales/ko/common';
import { serverMessage } from './server-messages';

export type QueryRefusal = NonNullable<Answer['refusal']>;
export type HostRefusal = QueryRefusal & { text: string };

const canonical = koCommon.refusalParameters;
const WORDS: Record<string, Record<string, keyof typeof canonical>> = {
  'date.form_unknown.use': {
    [canonical.period]: 'period',
    [canonical.partition]: 'partition',
    [canonical.referenceDay]: 'referenceDay',
    [canonical.timeGrain]: 'timeGrain',
  },
  'derive.not_additive.what': {
    [canonical.share]: 'share',
    [canonical.cumulative]: 'cumulative',
    [canonical.sum]: 'sum',
  },
  'derive.snapshot_days.what': {
    [canonical.share]: 'share',
    [canonical.cumulative]: 'cumulative',
    [canonical.sum]: 'sum',
  },
  'spec.over_dimension.kind': { [canonical.dimension]: 'dimension' },
  'spec.over_measure.kind': {
    [canonical.measure]: 'measure',
    [canonical.condition]: 'condition',
  },
  'period.relative_fields.needs': { [canonical.none]: 'none' },
  'period.relative_fields.extra': { [canonical.none]: 'none' },
};
const SENTENCES: Record<string, string> = {
  'answer.unanswerable.reason': canonical.unanswerable,
  'rows_in.not_yet.hint': canonical.nextPeriodUnavailable,
};
const HOST_SLOTS = new Set([
  'measure.incomplete.hint',
  'spec.over_dimension.hint',
  'spec.over_measure.hint',
  'derive.snapshot_days.hint',
  'rows_in.subject.hint',
  'window.empty.text',
  'window.anchor_self.text',
  'period.key_condition.said',
]);

/** Only these compiler-owned slots contain host words; labels and source values stay verbatim. */
function parameter(t: TFunction<'refusals'>, code: string, name: string, value: string): string {
  const slot = `${code}.${name}`;
  const words = WORDS[slot];
  const word = words && Object.hasOwn(words, value) ? words[value] : undefined;
  if (word) return t(`refusalParameters.${word}` as never, { ns: 'common' }) as string;
  if (HOST_SLOTS.has(slot) || SENTENCES[slot] === value) return serverMessage(value) ?? value;
  return value;
}

/** Unknown or incomplete metadata keeps its original diagnostic instead of exposing placeholders. */
export function sayRefusal(
  t: TFunction<'refusals'>,
  refusal: QueryRefusal | null | undefined,
): string | undefined {
  if (!refusal || !Object.hasOwn(messages, refusal.code)) return undefined;
  const template = messages[refusal.code as keyof typeof messages];
  if (/(?<!\{)\{\w+(?:![ars])?(?::[^{}]+)?\}(?!\})/.test(template)) return undefined;
  const names = [...template.matchAll(/\{\{(\w+)\}\}/g)].map((match) => match[1]);
  const values: Record<string, string | number> = {};
  for (const name of names) {
    const value = refusal.params?.[name];
    if (typeof value !== 'string' && !(typeof value === 'number' && Number.isFinite(value)))
      return undefined;
    values[name] = typeof value === 'string' ? parameter(t, refusal.code, name, value) : value;
  }
  return t(refusal.code as never, {
    ...values,
    keySeparator: false,
    nsSeparator: false,
    interpolation: { escapeValue: false },
  }) as string;
}
