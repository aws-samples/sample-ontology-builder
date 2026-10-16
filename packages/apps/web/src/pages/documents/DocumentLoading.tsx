import { useTranslation } from 'react-i18next';
import { LoaderMark } from '../../components/LoaderMark';

export function DocumentLoading() {
  const { t } = useTranslation('documents');
  return (
    <div className="document-source-loading" role="status">
      <LoaderMark />
      <span>{t('detail.loading')}</span>
    </div>
  );
}
