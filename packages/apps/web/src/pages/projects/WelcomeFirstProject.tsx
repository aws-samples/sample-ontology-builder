import { Plus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';

/**
 * The whole projects screen when the user has no projects yet. It replaces the
 * heading and the grid: an "all projects" list over nothing reads as broken.
 *
 * Lines rise one after another at the line level, never per character, which
 * would break Hangul apart mid-animation. Reduced motion shows the final state.
 */
export function WelcomeFirstProject({ name, onCreate }: { name: string; onCreate: () => void }) {
  const { t } = useTranslation('projects');
  const greeting = name.trim()
    ? t('welcome.greetingName', { name: name.trim() })
    : t('welcome.greeting');
  return (
    <section className="welcome">
      <div
        className="welcome-rise welcome-mark"
        style={{ animationDelay: '50ms' }}
        aria-hidden="true"
      >
        <span />
        <img src="/brand-mark.svg" alt="" />
        <span />
      </div>
      <p className="welcome-rise welcome-greeting" style={{ animationDelay: '150ms' }}>
        {greeting}
      </p>
      <h1 className="welcome-rise welcome-title" style={{ animationDelay: '300ms' }}>
        {t('welcome.title')}
      </h1>
      <p className="welcome-rise welcome-lede" style={{ animationDelay: '450ms' }}>
        {t('welcome.lede')}
      </p>
      <div className="welcome-rise" style={{ animationDelay: '600ms' }}>
        <Button className="welcome-create" onClick={onCreate}>
          <Plus size={18} aria-hidden="true" />
          {t('welcome.create')}
        </Button>
      </div>
    </section>
  );
}
