import { useTranslation } from 'react-i18next';
import './ui.css';
import type { Picked } from '../lib/display-text';

/**
 * Said beside words shown in their own language because the screen's is still being
 * prepared (display-text.pickText `preparing`): the reader sees which language they are
 * reading, never the base words passed off as theirs.
 */
export function PreparingMark({ picked }: { picked: Pick<Picked, 'state'> }) {
  const { t } = useTranslation('common');
  if (picked.state !== 'preparing') return null;
  return (
    <small className="text-preparing" title={t('textPreparingNote')}>
      {t('textPreparing')}
    </small>
  );
}
