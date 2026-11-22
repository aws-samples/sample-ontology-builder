import i18n from '../i18n';
import messages from '../i18n/locales/ko/server';

// These are the application's own error messages, not source content. Exact matching
// also covers saved errors from older releases without translating arbitrary prose.
const keys = new Set(Object.keys(messages));
const parameter = /\{\{(\w+)\}\}/g;
const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const templates = Object.keys(messages)
  .filter((key) => key.includes('{{'))
  // Some service messages insert another host sentence. Match their full form
  // before a general wrapper so only actual names/counts remain as parameters.
  .sort((a, b) => b.replace(parameter, '').length - a.replace(parameter, '').length)
  .map((key) => {
    const names: string[] = [];
    let expression = '^';
    let offset = 0;
    for (const match of key.matchAll(parameter)) {
      expression += escape(key.slice(offset, match.index)) + '([\\s\\S]*?)';
      names.push(match[1]);
      offset = match.index + match[0].length;
    }
    // A key ending in a value wraps another host message there ("변경 {{value0}}: …").
    const tail = offset === key.length ? names[names.length - 1] : undefined;
    return {
      key,
      names,
      tail,
      expression: new RegExp(expression + escape(key.slice(offset)) + '$'),
    };
  });
const HANGUL = /[가-힣]/;
const CODE = /^\[[a-z_]+(?:\.[a-z_]+)+\]\s*/;

/** Undefined means this is not a known host message: preserve it as received. */
export function serverMessage(text: string): string | undefined {
  let key = text;
  let values: Record<string, string> = {};
  if (!keys.has(key)) {
    const matched = templates.find((template) => template.expression.test(text));
    if (!matched) return undefined;
    const parts = matched.expression.exec(text)!;
    key = matched.key;
    values = Object.fromEntries(matched.names.map((name, index) => [name, parts[index + 1]]));
    // The wrapped message in the reader's language too; a name or a diagnostic as written.
    const { tail } = matched;
    const inner = tail ? values[tail] : '';
    if (tail && inner.length < text.length && HANGUL.test(inner)) {
      values[tail] = serverMessage(inner.replace(CODE, '')) ?? inner;
    }
  }
  return i18n.t(key as never, {
    ns: 'server',
    keySeparator: false,
    nsSeparator: false,
    ...values,
    defaultValue: text,
    interpolation: { escapeValue: false },
  }) as string;
}

/** A change set's title in the reader's language where code wrote it (a term learned in
 * a conversation, a steward conversation, a DB link, a count of changes); a person's own
 * title as written. */
export const changeSetTitle = (title: string): string => serverMessage(title) ?? title;
