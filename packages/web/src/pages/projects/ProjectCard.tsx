import { ArrowRight, CalendarDays, Pencil, Trash2 } from 'lucide-react';
import { useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { locale } from '../../i18n';
import type { Project } from '../../lib/projects';
import { DeleteProjectDialog, EditProjectDialog } from './ProjectDialogs';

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
  const [dialog, setDialog] = useState<'edit' | 'delete' | null>(null);
  const canEdit = project.role !== 'viewer';
  return (
    <article className="project-card" onPointerMove={trackGlow}>
      {canEdit && (
        <div className="project-card-actions">
          <button
            type="button"
            aria-label={t('card.edit', { name: project.name })}
            title={t('card.editShort')}
            onClick={() => setDialog('edit')}
          >
            <Pencil size={14} aria-hidden="true" />
          </button>
          {project.role === 'owner' && (
            <button
              type="button"
              className="danger"
              aria-label={t('card.delete', { name: project.name })}
              title={t('card.deleteShort')}
              onClick={() => setDialog('delete')}
            >
              <Trash2 size={14} aria-hidden="true" />
            </button>
          )}
        </div>
      )}
      {dialog === 'edit' && <EditProjectDialog project={project} onClose={() => setDialog(null)} />}
      {dialog === 'delete' && (
        <DeleteProjectDialog project={project} onClose={() => setDialog(null)} />
      )}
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
