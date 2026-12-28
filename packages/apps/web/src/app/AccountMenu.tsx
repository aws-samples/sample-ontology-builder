import { Cable, LogOut } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../i18n';
import { useSession } from './auth';
import { ThemeChoices } from './ThemeChoices';

export function AccountMenu() {
  const { t } = useTranslation();
  const { t: projectText } = useTranslation('project');
  const { name, signOut } = useSession();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  const management = useRef<HTMLAnchorElement>(null);
  const panelId = useId();
  // Opened, its one action has the focus; Escape gives it back to the avatar.
  useEffect(() => {
    if (open) (first.current ?? management.current)?.focus();
  }, [open]);
  const initial = Array.from(name.trim())[0]?.toLocaleUpperCase(locale()) ?? '?';

  return (
    <div
      className="account-menu"
      // Safari gives a pressed button no focus: without this it leaves the menu, which closes.
      tabIndex={-1}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !open) return;
        setOpen(false);
        trigger.current?.focus();
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="avatar"
        aria-label={t('account.label', { name })}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        {initial}
      </button>
      {open && (
        <div className="account-popover" id={panelId} role="region" aria-label={name}>
          <p className="account-name">{name}</p>
          <ThemeChoices />
          {signOut && (
            <button type="button" ref={first} onClick={signOut}>
              <LogOut size={18} aria-hidden="true" />
              {t('account.signOut')}
            </button>
          )}
          <a ref={management} href="/connections">
            <Cable size={18} aria-hidden="true" />
            {projectText('mcp.oauth.manage')}
          </a>
        </div>
      )}
    </div>
  );
}
