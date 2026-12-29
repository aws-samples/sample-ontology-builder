import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';

/** A sum inside a fraction needs grouping. A function call or a nested
 * fraction already has its own parentheses. */
function operand(value: string) {
  value = value.trim();
  let depth = 0;
  for (const char of value) {
    if (char === '(') depth++;
    if (char === ')') depth--;
    if (!depth && '+-×÷ '.includes(char)) return '(' + value + ')';
  }
  return value;
}

/** A plain-text reading of a standalone equation. Keep every fraction grouped and
 * decline the entire preview for unknown commands, markup or deep nesting. */
function readableEquation(text: string): string | null {
  if (text.length > 1024 || !text.includes('\\') || !/^[\p{L}\p{N}_]+ *=/u.test(text)) return null;
  let preview = text
    .replace(/\\text\{([\p{L}\p{N}_]+)\}/gu, '$1')
    .replace(/\\times(?![a-zA-Z])/g, '×');
  for (let depth = 0; depth < 8 && preview.includes('\\frac'); depth++) {
    preview = preview.replace(
      /\\frac\{([^{}]+)\}\{([^{}]+)\}/g,
      (_, numerator: string, denominator: string) =>
        '(' + operand(numerator) + ' ÷ ' + operand(denominator) + ')',
    );
  }
  return /^[\p{L}\p{N}_ =+×÷().,-]+$/u.test(preview) ? preview : null;
}

export function DocumentQuote({ text }: { text: string }) {
  const { t } = useTranslation('project');
  const label = t('answer.documentQuote');
  const preview = readableEquation(text);
  if (preview)
    return (
      <>
        <code className="answer-document-formula">{preview}</code>
        <details className="answer-document-explanation">
          <summary>{label}</summary>
          <blockquote className="answer-document-quote" aria-label={label}>
            {text}
          </blockquote>
        </details>
      </>
    );
  return (
    <blockquote className="answer-document-quote" aria-label={label}>
      <ModelMarkdown text={text} />
    </blockquote>
  );
}
