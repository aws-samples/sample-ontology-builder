import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';

export function DocumentLoading({ label }: { label?: string }) {
  const { t } = useTranslation('documents');
  return (
    <div className="document-source-loading" role="status">
      <LoaderMark />
      <span>{label ?? t('detail.loading')}</span>
    </div>
  );
}
