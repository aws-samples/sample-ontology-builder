import { ArrowRight, MessageSquareText, Network, ScrollText } from 'lucide-react';
import { motion } from 'motion/react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { AuroraField } from '../components/AuroraField';
import { KnowledgeMark } from '../components/KnowledgeMark';
import { LineField } from '../components/LineField';
import { spring } from '../components/motion';
import { LanguageMenu } from './LanguageMenu';
import './landing.css';

/**
 * The frame a visitor sees before they are signed in: the backdrop with its field of
 * joined points, the brand, the language. The landing, the sign-in being checked, and a
 * sign-in that failed are each shown in it, so nothing jumps between them.
 */
export function EntryFrame({
  children,
  drawing = false,
}: {
  children: ReactNode;
  drawing?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="entry">
      <AuroraField />
      <LineField />
      <header className="entry-header">
        <span className="brand">
          <img src="/brand-mark.svg" alt="" />
          <span>Knoria</span>
        </span>
        <LanguageMenu />
      </header>
      <main className="entry-main">
        <KnowledgeMark drawing={drawing} className="entry-mark" />
        {children}
      </main>
      <footer className="entry-footer">{t('landing.footer')}</footer>
    </div>
  );
}

const CHIPS = [
  { key: 'knowledge', icon: Network },
  { key: 'ask', icon: MessageSquareText },
  { key: 'basis', icon: ScrollText },
] as const;

/**
 * What Knoria is, in a sentence or two, and the one thing to do: sign in. The button
 * begins the hosted sign-in (`onSignIn`), which comes back to the projects, or to the link
 * the visitor opened (auth.tsx signInDestination).
 */
export function Landing({ busy, onSignIn }: { busy: boolean; onSignIn: () => void }) {
  const { t } = useTranslation();
  const arrive = (n: number) => ({
    initial: { opacity: 0, y: 14 },
    animate: { opacity: 1, y: 0 },
    transition: { ...spring.gentle, delay: 0.15 + n * 0.09 },
  });
  return (
    <EntryFrame>
      <motion.h1 className="entry-title" {...arrive(0)}>
        {t('landing.title')}
      </motion.h1>
      <motion.p className="entry-pitch" {...arrive(1)}>
        {t('landing.pitch')}
      </motion.p>
      <motion.ul className="entry-chips" {...arrive(2)}>
        {CHIPS.map(({ key, icon: Icon }) => (
          <li key={key}>
            <Icon size={14} aria-hidden="true" />
            {t(`landing.chip.${key}`)}
          </li>
        ))}
      </motion.ul>
      <motion.div {...arrive(3)}>
        <button
          type="button"
          className="entry-signin"
          onClick={onSignIn}
          disabled={busy}
          aria-busy={busy}
        >
          {busy ? t('landing.going') : t('landing.signIn')}
          <ArrowRight size={17} aria-hidden="true" />
        </button>
      </motion.div>
    </EntryFrame>
  );
}
