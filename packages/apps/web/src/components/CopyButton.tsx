import { AlertTriangle, Check, Copy } from 'lucide-react';
import { useEffect, useState } from 'react';

type Said = { copy: string; copied: string; failed: string };

/**
 * Copies text and says what happened only once it has: "copied" after the clipboard took
 * it, "not copied" when the browser refused (no permission, no secure context). What it
 * says is announced to a screen reader too.
 */
export function CopyButton({ text, said }: { text: string; said: Said }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle');
  useEffect(() => {
    if (state === 'idle') return;
    const back = setTimeout(() => setState('idle'), state === 'copied' ? 1500 : 4000);
    return () => clearTimeout(back);
  }, [state]);
  const copy = async () => {
    try {
      if (!navigator.clipboard) throw new Error('no clipboard');
      await navigator.clipboard.writeText(text);
      setState('copied');
    } catch {
      setState('failed');
    }
  };
  const Icon = state === 'copied' ? Check : state === 'failed' ? AlertTriangle : Copy;
  const label = state === 'idle' ? said.copy : said[state];
  return (
    <button type="button" aria-label={label} data-state={state} onClick={() => void copy()}>
      <Icon size={13} aria-hidden="true" />
      <span role="status">{label}</span>
    </button>
  );
}
