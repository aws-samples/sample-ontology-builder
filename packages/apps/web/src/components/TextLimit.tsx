import { useTranslation } from 'react-i18next';
import { locale } from '../i18n';
import { QUESTION_CHARACTERS, questionLength } from '../lib/question-limit';
import './ui.css';

/** From this share of the limit, how long it is shows as it is written. */
const NEAR = 0.9;

/**
 * How long what is written is against the question limit (lib/question-limit), said before
 * it is sent: near the limit a count, past it the length, the limit and that it must be
 * shortened. What is written is never cut; sending waits until it fits.
 */
export function TextLimit({ text, className }: { text: string; className?: string }) {
  const { t } = useTranslation('common');
  const length = questionLength(text);
  if (length < QUESTION_CHARACTERS * NEAR) return null;
  const over = length > QUESTION_CHARACTERS;
  const words = {
    length: length.toLocaleString(locale()),
    limit: QUESTION_CHARACTERS.toLocaleString(locale()),
  };
  return (
    <p
      className={['text-limit', className].filter(Boolean).join(' ')}
      data-over={over || undefined}
      role={over ? 'alert' : undefined}
    >
      {t(over ? 'textLimit.over' : 'textLimit.count', words)}
    </p>
  );
}
