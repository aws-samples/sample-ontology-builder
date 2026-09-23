import { ArrowRight, CalendarDays } from 'lucide-react';
import type { PointerEvent } from 'react';
import { Link } from 'react-router';
import type { Project } from '../../lib/projects';

const dateFormat = new Intl.DateTimeFormat('ko', { dateStyle: 'medium' });

/** The glow follows the pointer; touch input has no hover, so it is skipped. */
function trackGlow(event: PointerEvent<HTMLElement>) {
  if (event.pointerType === 'touch') return;
  const card = event.currentTarget;
  const rect = card.getBoundingClientRect();
  card.style.setProperty('--glow-x', `${event.clientX - rect.left}px`);
  card.style.setProperty('--glow-y', `${event.clientY - rect.top}px`);
}

export function ProjectCard({ project }: { project: Project }) {
  const mark = Array.from(project.name.trim()).slice(0, 2).join('').toLocaleUpperCase('ko');
  return (
    <article className="project-card" onPointerMove={trackGlow}>
      <Link
        className="project-card-link"
        to={`/projects/${encodeURIComponent(project.id)}`}
        aria-label={`${project.name} 프로젝트 열기`}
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
          {project.description || '아직 설명이 없습니다.'}
        </p>
        <footer>
          <span className="project-card-date">
            <CalendarDays size={14} aria-hidden="true" />
            <span className="visually-hidden">업데이트</span>
            <time dateTime={project.updated_at}>
              {dateFormat.format(new Date(project.updated_at))}
            </time>
          </span>
          <span className="project-card-open">
            열기 <ArrowRight size={14} aria-hidden="true" />
          </span>
        </footer>
      </Link>
    </article>
  );
}
