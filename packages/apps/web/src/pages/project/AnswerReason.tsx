import { useLayoutEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

/**
 * How the question was read, on the answer itself (the user, 2026-10-05: "중요한 내용이라서.
 * 근데 색상은 은은하게"): the server's words for the reader (reason_shown), quiet, two lines
 * at most and the rest a click away when there is more.
 */
export function AnswerReason({ text }: { text: string }) {
  const { t } = useTranslation('project');
  const box = useRef<HTMLParagraphElement>(null);
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState(false);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el || open) return;
    // Whether the clamped lines hold it all, again as the width changes.
    const measure = () => setMore(el.scrollHeight > el.clientHeight + 1);
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, [text, open]);
  if (!text) return null;
  return (
    <div className="answer-reason">
      <p ref={box} data-open={open || undefined}>
        {text}
      </p>
      {(more || open) && (
        <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          {open ? t('answer.reasonLess') : t('answer.reasonMore')}
        </button>
      )}
    </div>
  );
}
