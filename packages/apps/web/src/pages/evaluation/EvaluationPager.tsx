import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

/** One compact, centred previous · position · next control for an evaluation list. */
export function EvaluationPager({
  label,
  position,
  hasPrevious,
  hasNext,
  onPrevious,
  onNext,
}: {
  label: string;
  position: ReactNode;
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
}) {
  const { t } = useTranslation('evaluation');
  return (
    <nav className="evaluation-pager" aria-label={label}>
      <button type="button" disabled={!hasPrevious} onClick={onPrevious}>
        <ChevronLeft size={14} aria-hidden="true" />
        {t('previous')}
      </button>
      <span aria-live="polite">{position}</span>
      <button type="button" disabled={!hasNext} onClick={onNext}>
        {t('next')}
        <ChevronRight size={14} aria-hidden="true" />
      </button>
    </nav>
  );
}
