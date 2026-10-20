import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';

/** The evaluation page's one loading state: a tab, a run list, or a run's results. */
export function EvaluationLoading({ label }: { label?: string }) {
  const { t } = useTranslation();
  return (
    <div className="evaluation-loading" role="status" aria-label={label}>
      <LoaderMark />
      <span>{t('loading')}</span>
    </div>
  );
}
