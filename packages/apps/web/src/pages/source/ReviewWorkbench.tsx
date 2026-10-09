import type { ReactNode, RefObject } from 'react';
import { useTranslation } from 'react-i18next';

/** Shared list/detail layout and keyboard return path for both review queues. */
export function ReviewWorkbench({
  list,
  detail,
  listRef,
  detailRef,
  onBack,
}: {
  list: ReactNode;
  detail: ReactNode;
  listRef: RefObject<HTMLUListElement | null>;
  detailRef: RefObject<HTMLElement | null>;
  onBack: () => void;
}) {
  const { t } = useTranslation('review');
  return (
    <div className="decision-workbench">
      <section className="decision-list" aria-label={t('list')}>
        {list}
      </section>
      <section className="decision-detail" aria-label={t('detail')} ref={detailRef}>
        <button
          type="button"
          className="decision-mobile-back"
          onClick={() => {
            onBack();
            requestAnimationFrame(() =>
              listRef.current?.querySelector<HTMLButtonElement>('[aria-current="true"]')?.focus(),
            );
          }}
        >
          {t('backToList')}
        </button>
        {detail}
      </section>
    </div>
  );
}
