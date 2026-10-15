import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

/** A preference belongs to one question and survives additional progress events. */
export function useProgressExpansion(id: string): [boolean, (expanded: boolean) => void] {
  const [choice, setChoice] = useState({ id, expanded: false });
  return [choice.id === id && choice.expanded, (expanded) => setChoice({ id, expanded })];
}

/** Keep the beginning and the four latest steps; the user can opt into the full history. */
export function CollapsibleProgress({
  items,
  label,
  expanded,
  onExpandedChange,
}: {
  items: ReactNode[];
  label: string;
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const hidden = Math.max(0, items.length - 5);
  return (
    <ol className="question-progress-steps" aria-label={label} id={id}>
      {hidden === 0 ? (
        items
      ) : (
        <>
          {items[0]}
          <li className="question-progress-gap">
            <button
              type="button"
              aria-expanded={expanded}
              aria-controls={id}
              onClick={() => onExpandedChange(!expanded)}
            >
              <span aria-hidden="true">{expanded ? '−' : '⋯'}</span>
              {expanded ? t('progressCollapse') : t('progressExpand', { count: hidden })}
            </button>
          </li>
          {expanded ? items.slice(1) : items.slice(-4)}
        </>
      )}
    </ol>
  );
}
