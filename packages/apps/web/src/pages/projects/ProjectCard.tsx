import { ArrowRight, Clock, Pencil, Trash2 } from 'lucide-react';
import { motion } from 'motion/react';
import { useId, useMemo, useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { locale } from '../../i18n';
import { sinceWhen } from '../../lib/format';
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

/** An identity-seeded constellation: fine connections, soft depth and a luminous hub. */
function ProjectCover({ id }: { id: string }) {
  const mesh = useMemo(() => projectMesh(id), [id]);
  const drawn = useGrownOnce(`project-cover:${id}`);
  const paintId = useId();
  const linksId = `${paintId}-links`;
  const glowId = `${paintId}-glow`;
  return (
    <div className="project-card-cover" data-drawn={drawn || undefined} aria-hidden="true">
      <svg viewBox={`0 0 ${MESH_WIDTH} ${MESH_HEIGHT}`} preserveAspectRatio="xMidYMid meet">
        <defs>
          <linearGradient id={linksId} x1="0" y1="1" x2="1" y2="0">
            <stop offset="0" stopColor="var(--mark-1)" stopOpacity="0.1" />
            <stop offset="0.5" stopColor="var(--mark-2)" stopOpacity="0.7" />
            <stop offset="1" stopColor="var(--mark-3)" stopOpacity="0.25" />
          </linearGradient>
          <radialGradient id={glowId}>
            <stop stopColor="var(--mark-3)" stopOpacity="0.5" />
            <stop offset="0.3" stopColor="var(--mark-2)" stopOpacity="0.15" />
            <stop offset="1" stopColor="var(--mark-2)" stopOpacity="0" />
          </radialGradient>
        </defs>
        <g className="project-card-orbits">
          <ellipse cx="174" cy="52" rx="125" ry="33" transform="rotate(-14 174 52)" />
          <ellipse cx="174" cy="52" rx="94" ry="43" transform="rotate(16 174 52)" />
        </g>
        <g className="project-card-links" stroke={`url(#${linksId})`}>
          {mesh.links.map((link) => (
            <path
              key={link.order}
              d={link.d}
              pathLength={1}
              style={{ ['--i' as string]: link.order }}
            />
          ))}
        </g>
        {mesh.nodes.map((node) => (
          <g
            key={node.order}
            className={
              node.lane === null ? 'project-cover-node project-cover-hub' : 'project-cover-node'
            }
            data-lane={node.lane ?? undefined}
            style={{
              ['--i' as string]: node.order,
              ['--node-opacity' as string]: 0.45 + node.depth * 0.55,
            }}
          >
            {node.lane === null ? (
              <>
                <circle cx={node.x} cy={node.y} r="25" fill={`url(#${glowId})`} />
                <circle className="project-hub-orbit" cx={node.x} cy={node.y} r="12" />
                <circle className="project-node-ring" cx={node.x} cy={node.y} r="6" />
                <circle className="project-node-core" cx={node.x} cy={node.y} r="2.8" />
              </>
            ) : (
              <>
                <circle
                  className="project-node-halo"
                  fill={`url(#${glowId})`}
                  cx={node.x}
                  cy={node.y}
                  r={node.r * 3.5}
                />
                {node.depth > 0.65 && (
                  <circle className="project-node-ring" cx={node.x} cy={node.y} r={node.r + 2.2} />
                )}
                <circle className="project-node-core" cx={node.x} cy={node.y} r={node.r} />
              </>
            )}
          </g>
        ))}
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
          <h3 title={project.name}>{project.name}</h3>
          {project.description?.trim() && (
            <p className="project-card-description" title={project.description}>
              {project.description}
            </p>
          )}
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
