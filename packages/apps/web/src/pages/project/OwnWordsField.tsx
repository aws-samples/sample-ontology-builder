import type { KeyboardEvent } from 'react';
import { TextLimit } from '../../components/TextLimit';
import './own-words.css';

/**
 * Where a question back is answered in one's own words. It is as tall as what stands in it, so an
 * answer to several points is read whole while it is written; past its tallest it scrolls.
 */
export function OwnWordsField({
  text,
  label,
  hint,
  rows,
  disabled = false,
  autoFocus = false,
  onChange,
  onSend,
}: {
  text: string;
  label: string;
  /** What to write, where no choice beside it says so. */
  hint?: string;
  rows: number;
  disabled?: boolean;
  autoFocus?: boolean;
  onChange: (text: string) => void;
  /** Enter sends, where the field stands beside its own send button; Shift+Enter goes on. */
  onSend?: () => void;
}) {
  const send = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (!onSend || event.key !== 'Enter' || event.shiftKey) return;
    // The Enter that ends a word an input method is still composing is not one to send with.
    // Safari ends the composition first and says so only by this code.
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    onSend();
  };
  return (
    <div className="own-words">
      <div className="own-words-field" data-text={text || hint}>
        <textarea
          rows={rows}
          autoFocus={autoFocus}
          aria-label={label}
          placeholder={hint}
          value={text}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={send}
        />
      </div>
      <TextLimit text={text} />
    </div>
  );
}
