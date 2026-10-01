import { ArrowRight, Clock, Pencil, Trash2 } from 'lucide-react';
import { motion } from 'motion/react';
import { useMemo, useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { locale } from '../../i18n';
import { useGrownOnce } from '../../lib/grown-once';
import type { Project } from '../../lib/projects';
import { MESH_HEIGHT, MESH_WIDTH, projectMesh } from './project-mesh';
import { DeleteProjectDialog, EditProjectDialog } from './ProjectDialogs';

/**
 * The glow follows the pointer, and the cover's mesh leans a little away from it;
 * touch input has no hover, so it is skipped.
 */
function trackGlow(event: PointerEvent<HTMLElement>) {
  if (event.pointerType === 'touch') return;
  const card = event.currentTarget;
  const rect = card.getBoundingClientRect();
  const x = event.clientX - rect.left;
  const y = event.clientY - rect.top;
  card.style.setProperty('--glow-x', `${x}px`);
  card.style.setProperty('--glow-y', `${y}px`);
  card.style.setProperty('--lean-x', (x / rect.width - 0.5).toFixed(3));
  card.style.setProperty('--lean-y', (y / rect.height - 0.5).toFixed(3));
}

const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['minute', 60],
  ['hour', 24],
  ['day', 30],
  ['month', 12],
  ['year', Infinity],
];

/** How long ago, in the reader's language ("3일 전", "yesterday"). */
export function sinceWhen(iso: string, lang: string, now = Date.now()) {
  let value = (new Date(iso).getTime() - now) / 60_000;
  let unit: Intl.RelativeTimeFormatUnit = 'minute';
  for (const [step, size] of STEPS) {
    unit = step;
    if (Math.abs(value) < size) break;
    value /= size;
  }
  return new Intl.RelativeTimeFormat(lang, { numeric: 'auto' }).format(Math.round(value), unit);
}

/** The project's own mesh, drawn in from its hub the first time it is shown in this tab. */
function ProjectCover({ id }: { id: string }) {
  const mesh = useMemo(() => projectMesh(id), [id]);
  const drawn = useGrownOnce(`project-cover:${id}`);
  return (
    <div className="project-card-cover" data-drawn={drawn || undefined} aria-hidden="true">
      <svg viewBox={`0 0 ${MESH_WIDTH} ${MESH_HEIGHT}`} preserveAspectRatio="xMidYMid meet">
        <g className="project-card-links">
          {mesh.links.map((l) => (
            <path key={l.order} d={l.d} pathLength={1} style={{ ['--i' as string]: l.order }} />
          ))}
        </g>
        {mesh.nodes.map((n) =>
          n.lane === null ? (
            <circle
              key={n.order}
              className="hub"
              cx={n.x}
              cy={n.y}
              r={5}
              style={{ ['--i' as string]: n.order }}
            />
          ) : (
            <rect
              key={n.order}
              data-lane={n.lane}
              x={n.x - n.w / 2}
              y={n.y - 3.5}
              width={n.w}
              height={7}
              rx={2.5}
              style={{ ['--i' as string]: n.order }}
            />
          ),
        )}
      </svg>
    </div>
  );
}

/** `index` and `enter`: the list's first showing in this tab rises in, one card after another. */
export function ProjectCard({
  project,
  index = 0,
  enter = false,
}: {
  project: Project;
  index?: number;
  enter?: boolean;
}) {
  const { t } = useTranslation('projects');
  const lang = locale();
  const mark = Array.from(project.name.trim()).slice(0, 2).join('').toLocaleUpperCase(lang);
  const [dialog, setDialog] = useState<'edit' | 'delete' | null>(null);
  const canEdit = project.role !== 'viewer';
  return (
    <motion.article
      className="project-card"
      onPointerMove={trackGlow}
      initial={enter ? { opacity: 0, y: 18 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.46, delay: Math.min(index, 11) * 0.055, ease: [0.22, 1, 0.36, 1] }}
    >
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
        <ProjectCover id={project.id} />
        <div className="project-card-body">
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
              <Clock size={13} aria-hidden="true" />
              <time
                dateTime={project.updated_at}
                title={new Intl.DateTimeFormat(lang, { dateStyle: 'long' }).format(
                  new Date(project.updated_at),
                )}
              >
                {t('card.updatedWhen', { when: sinceWhen(project.updated_at, lang) })}
              </time>
            </span>
            <span className="project-card-role" data-role={project.role}>
              {t(`card.role.${project.role}`)}
            </span>
            <span className="project-card-open">
              {t('card.openShort')} <ArrowRight size={14} aria-hidden="true" />
            </span>
          </footer>
        </div>
      </Link>
    </motion.article>
  );
}
