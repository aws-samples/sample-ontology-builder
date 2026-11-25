import { SunMoon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { setTheme, useTheme, type ThemeChoice } from '../lib/theme';
import './theme-choices.css';

const CHOICES: ThemeChoice[] = ['system', 'light', 'dark'];

/** The screen's theme, one of three: the system's, light, dark (lib/theme.ts). */
export function ThemeChoices() {
  const { t } = useTranslation();
  const { choice: current } = useTheme();
  return (
    <div className="theme-choices" role="group" aria-label={t('theme.label')}>
      <SunMoon size={18} aria-hidden="true" />
      <span>{t('account.theme')}</span>
      <div className="theme-choices-options">
        {CHOICES.map((choice) => (
          <button
            key={choice}
            type="button"
            aria-pressed={current === choice}
            onClick={() => setTheme(choice)}
          >
            {t(`theme.${choice}`)}
          </button>
        ))}
      </div>
    </div>
  );
}
