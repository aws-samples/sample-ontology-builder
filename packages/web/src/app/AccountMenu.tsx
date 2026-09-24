import { LogOut } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../i18n';
import { useSession } from './auth';

export function AccountMenu() {
  const { t } = useTranslation();
  const { name, signOut } = useSession();
  const [open, setOpen] = useState(false);
  const initial = Array.from(name.trim())[0]?.toLocaleUpperCase(locale()) ?? '?';

  return (
    <div
      className="account-menu"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => event.key === 'Escape' && setOpen(false)}
    >
      <button
        type="button"
        className="avatar"
        aria-label={t('account.label', { name })}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {initial}
      </button>
      {open && (
        <div className="account-popover" role="menu">
          <p className="account-name">{name}</p>
          {signOut && (
            <button type="button" role="menuitem" onClick={signOut}>
              <LogOut size={15} aria-hidden="true" />
              {t('account.signOut')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
