import { ArrowRight, CalendarDays } from 'lucide-react';
import type { PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { locale } from '../../i18n';
import type { Project } from '../../lib/projects';

/** The glow follows the pointer; touch input has no hover, so it is skipped. */
function trackGlow(event: PointerEvent<HTMLElement>) {
  if (event.pointerType === 'touch') return;
  const card = event.currentTarget;
  const rect = card.getBoundingClientRect();
  card.style.setProperty('--glow-x', `${event.clientX - rect.left}px`);
  card.style.setProperty('--glow-y', `${event.clientY - rect.top}px`);
}

export function ProjectCard({ project }: { project: Project }) {
  const { t } = useTranslation('projects');
  const lang = locale();
  const mark = Array.from(project.name.trim()).slice(0, 2).join('').toLocaleUpperCase(lang);
  return (
    <article className="project-card" onPointerMove={trackGlow}>
      <Link
        className="project-card-link"
        to={`/projects/${encodeURIComponent(project.id)}`}
        aria-label={t('card.open', { name: project.name })}
      >
        <div className="project-card-mark" aria-hidden="true">
          {mark}
        </div>
        <h3>{project.name}</h3>
        <p
          className={
            project.description ? 'project-card-description' : 'project-card-description empty'
          }
        >
          {project.description || t('card.noDescription')}
        </p>
        <footer>
          <span className="project-card-date">
            <CalendarDays size={14} aria-hidden="true" />
            <span className="visually-hidden">{t('card.updated')}</span>
            <time dateTime={project.updated_at}>
              {new Intl.DateTimeFormat(lang, { dateStyle: 'medium' }).format(
                new Date(project.updated_at),
              )}
            </time>
          </span>
          <span className="project-card-open">
            {t('card.openShort')} <ArrowRight size={14} aria-hidden="true" />
          </span>
        </footer>
      </Link>
    </article>
  );
}
