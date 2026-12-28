import { Check, ChevronDown, ChevronRight, ChevronUp, Languages, LogOut } from 'lucide-react';
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { LANGUAGES, locale } from '../i18n';
import { useSession } from './auth';
import { ThemeChoices } from './ThemeChoices';
import './sidebar-account.css';

/** The sidebar's account row; only available actions are supplied by the current page. */
export function SidebarAccountMenu({ children }: { children?: ReactNode }) {
  const { t, i18n } = useTranslation();
  const { name, signOut } = useSession();
  const [open, setOpen] = useState(false);
  const [languages, setLanguages] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const languageTrigger = useRef<HTMLButtonElement>(null);
  const languagePanel = useRef<HTMLDivElement>(null);
  const focusLanguage = useRef(false);
  const id = useId();
  const initial = Array.from(name.trim())[0]?.toLocaleUpperCase(locale()) ?? '?';
  const close = () => {
    setOpen(false);
    setLanguages(false);
  };
  useLayoutEffect(() => {
    if (!languages) return;
    const submenu = languagePanel.current;
    const anchor = languageTrigger.current;
    const parent = panel.current;
    if (!submenu || !anchor || !parent) return;
    // The top layer also keeps the flyout outside the mobile drawer's clipping area.
    submenu.showPopover?.();
    const position = () => {
      const row = anchor.getBoundingClientRect();
      const menu = parent.getBoundingClientRect();
      const box = submenu.getBoundingClientRect();
      const margin = 8;
      const right = menu.right + margin;
      const left =
        right + box.width <= window.innerWidth - margin
          ? right
          : menu.left - margin - box.width >= margin
            ? menu.left - margin - box.width
            : window.innerWidth - margin - box.width;
      submenu.style.left = `${Math.max(margin, left)}px`;
      submenu.style.top = `${Math.max(margin, Math.min(row.top, window.innerHeight - box.height - margin))}px`;
    };
    position();
    const observer = new ResizeObserver(position);
    observer.observe(parent);
    if (focusLanguage.current) {
      submenu.querySelector<HTMLButtonElement>('button[aria-pressed="true"], button')?.focus();
      focusLanguage.current = false;
    }
    window.addEventListener('resize', position);
    window.addEventListener('scroll', position, true);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', position);
      window.removeEventListener('scroll', position, true);
    };
  }, [languages]);
  useEffect(() => {
    if (!open) return;
    panel.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus();
    const outside = (event: PointerEvent) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const dialog = target.closest('dialog[open]');
      if (dialog && !dialog.contains(root.current)) return;
      if (!root.current?.contains(target)) {
        setOpen(false);
        setLanguages(false);
      }
    };
    const element = root.current;
    // Page controls arrive through a React portal; listen on their actual DOM parent
    // so keyboard dismissal and focus leaving work for those controls too.
    const focusLeft = (event: FocusEvent) => {
      const target = event.relatedTarget;
      if (!(target instanceof Element)) return;
      const dialog = target.closest('dialog[open]');
      if (dialog && !dialog.contains(element)) return;
      if (!element?.contains(target)) {
        setOpen(false);
        setLanguages(false);
      }
    };
    const escape = (event: KeyboardEvent) => {
      if (
        event.key !== 'Escape' ||
        !(event.target instanceof Element) ||
        element?.contains(event.target.closest('dialog[open]'))
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      if (languagePanel.current) {
        setLanguages(false);
        languageTrigger.current?.focus();
        return;
      }
      setOpen(false);
      setLanguages(false);
      trigger.current?.focus();
    };
    document.addEventListener('pointerdown', outside);
    element?.addEventListener('focusout', focusLeft);
    element?.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      element?.removeEventListener('focusout', focusLeft);
      element?.removeEventListener('keydown', escape);
    };
  }, [open]);
  return (
    // Safari gives a pressed button no focus: it goes to the nearest thing around it that
    // takes it. On a phone that was the drawer, which read as leaving this menu.
    <div ref={root} className="sidebar-account" tabIndex={-1}>
      {/* Keep page controls mounted so opening/closing this menu cannot reset a dialog. */}
      <div
        ref={panel}
        id={id}
        className="sidebar-account-popover"
        data-languages-open={languages || undefined}
        role="region"
        aria-label={t('account.label', { name })}
        hidden={!open}
      >
        <p className="sidebar-account-heading">{name}</p>
        <div className="sidebar-account-actions">{children}</div>
        <button
          ref={languageTrigger}
          type="button"
          className="sidebar-account-language"
          aria-expanded={languages}
          aria-controls={languages ? `${id}-languages` : undefined}
          onClick={() => setLanguages((value) => !value)}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowRight') return;
            event.preventDefault();
            if (languages)
              languagePanel.current?.querySelector<HTMLButtonElement>('button')?.focus();
            else {
              focusLanguage.current = true;
              setLanguages(true);
            }
          }}
        >
          <Languages size={18} aria-hidden="true" />
          <span>{t('account.language')}</span>
          <ChevronRight size={16} aria-hidden="true" />
        </button>
        {languages && (
          <div
            ref={languagePanel}
            id={`${id}-languages`}
            className="sidebar-account-languages"
            popover="manual"
            role="group"
            aria-label={t('language.label')}
            onKeyDown={(event) => {
              if (event.key === 'ArrowLeft') {
                event.preventDefault();
                setLanguages(false);
                languageTrigger.current?.focus();
              } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const buttons = Array.from(event.currentTarget.querySelectorAll('button'));
                const current = buttons.indexOf(document.activeElement as HTMLButtonElement);
                const next =
                  event.key === 'Home'
                    ? 0
                    : event.key === 'End'
                      ? buttons.length - 1
                      : (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) %
                        buttons.length;
                buttons[next]?.focus();
              }
            }}
          >
            {LANGUAGES.map((language) => (
              <button
                key={language.code}
                type="button"
                aria-pressed={i18n.resolvedLanguage === language.code}
                onClick={() => {
                  void i18n.changeLanguage(language.code);
                  close();
                  trigger.current?.focus();
                }}
              >
                <span>{language.label}</span>
                {i18n.resolvedLanguage === language.code && <Check size={15} aria-hidden="true" />}
              </button>
            ))}
          </div>
        )}
        <ThemeChoices />
        {signOut && (
          <div className="sidebar-account-signout">
            <button type="button" onClick={signOut}>
              <LogOut size={18} aria-hidden="true" />
              <span>{t('account.signOut')}</span>
            </button>
          </div>
        )}
      </div>
      <button
        ref={trigger}
        type="button"
        className="sidebar-account-trigger"
        aria-label={t('account.label', { name })}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          if (open) close();
          else setOpen(true);
        }}
      >
        <span className="sidebar-account-avatar" aria-hidden="true">
          {initial}
        </span>
        <span className="sidebar-account-user">{name}</span>
        {open ? (
          <ChevronDown size={17} aria-hidden="true" />
        ) : (
          <ChevronUp size={17} aria-hidden="true" />
        )}
      </button>
    </div>
  );
}
