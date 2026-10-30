import { useQuery } from '@tanstack/react-query';
import { AlertCircle, ArrowDownUp, FolderOpen, Plus, RefreshCw, Search, X } from 'lucide-react';
import { useReducedMotion } from 'motion/react';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSession } from '../../app/auth';
import { Button } from '../../components/Button';
import { KnowledgeLoader } from '../../components/KnowledgeLoader';
import { locale } from '../../i18n';
import { useGrownOnce } from '../../lib/grown-once';
import { projectsApi, type Project } from '../../lib/projects';
import { CreateProjectDialog } from './CreateProjectDialog';
import { ProjectCard } from './ProjectCard';
import { WelcomeFirstProject } from './WelcomeFirstProject';
import './projects.css';
import { keys } from '../../lib/query-keys';

type Sort = 'recent' | 'name';

function visibleProjects(projects: Project[], filter: string, sort: Sort) {
  const lang = locale();
  const collator = new Intl.Collator(lang, { sensitivity: 'base', numeric: true });
  const search = filter.trim().toLocaleLowerCase(lang);
  return projects
    .filter((p) => `${p.name} ${p.description}`.toLocaleLowerCase(lang).includes(search))
    .sort((a, b) =>
      sort === 'name' ? collator.compare(a.name, b.name) : b.updated_at.localeCompare(a.updated_at),
    );
}

export function ProjectsPage() {
  const { t } = useTranslation('projects');
  const headingId = useId();
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState<Sort>('recent');
  const [creating, setCreating] = useState(false);
  const projects = useQuery({
    queryKey: keys.projects,
    queryFn: ({ signal }) => projectsApi.list(signal),
  });
  // The cards rise in the first time the list is shown in this tab, not on every return.
  // With less motion asked for, they are simply there.
  const grown = useGrownOnce('projects-list');
  const still = useReducedMotion() ?? false;
  const entered = grown || still;

  const { name } = useSession();
  const all = projects.data?.projects ?? [];
  const shown = visibleProjects(all, filter, sort);
  const dialog = <CreateProjectDialog open={creating} onClose={() => setCreating(false)} />;

  // Loading shows nothing layout-shaped: the list and the welcome screen differ so
  // much that guessing one would flash it before the other replaces it.
  if (projects.isPending) {
    return (
      <div className="page-loading">
        <KnowledgeLoader label={t('loading')} />
      </div>
    );
  }
  if (projects.isSuccess && all.length === 0) {
    return (
      <>
        <WelcomeFirstProject name={name} onCreate={() => setCreating(true)} />
        {dialog}
      </>
    );
  }

  return (
    <div className="projects-page">
      <div className="page-heading">
        <div>
          <h1>{t('heading')}</h1>
          <p>{t('lede')}</p>
        </div>
      </div>

      <div className="projects-toolbar">
        <h2 id={headingId}>
          {t('shell.allProjects', { ns: 'common' })}
          {projects.isSuccess && <span className="projects-total">{all.length}</span>}
        </h2>
        <div className="projects-controls">
          <div className="projects-search">
            <Search size={17} aria-hidden="true" />
            <input
              type="search"
              aria-label={t('search')}
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder={t('searchPlaceholder')}
            />
            {filter && (
              <button
                type="button"
                className="projects-clear"
                aria-label={t('clearSearch')}
                onClick={() => setFilter('')}
              >
                <X size={16} aria-hidden="true" />
              </button>
            )}
          </div>
          <label className="projects-sort">
            <ArrowDownUp size={16} aria-hidden="true" />
            <select
              aria-label={t('sort')}
              value={sort}
              onChange={(event) => setSort(event.target.value as Sort)}
            >
              <option value="recent">{t('sortRecent')}</option>
              <option value="name">{t('sortName')}</option>
            </select>
          </label>
        </div>
        <Button className="projects-create" onClick={() => setCreating(true)}>
          <Plus size={17} aria-hidden="true" />
          {t('new')}
        </Button>
      </div>

      {projects.isError ? (
        <div className="projects-error" role="alert">
          <AlertCircle size={21} aria-hidden="true" />
          <div>
            <strong>{t('errorTitle')}</strong>
            <p>{projects.error.message}</p>
          </div>
          <Button variant="secondary" onClick={() => void projects.refetch()}>
            <RefreshCw size={15} aria-hidden="true" />
            {t('retry')}
          </Button>
        </div>
      ) : shown.length === 0 ? (
        <div className="projects-empty">
          <FolderOpen size={27} aria-hidden="true" />
          <h3>{t('noMatch')}</h3>
          <p>{t('noMatchHint')}</p>
          <Button variant="secondary" onClick={() => setFilter('')}>
            {t('clearSearch')}
          </Button>
        </div>
      ) : (
        <section className="projects-grid" aria-labelledby={headingId}>
          {shown.map((project, index) => (
            <ProjectCard key={project.id} project={project} index={index} enter={!entered} />
          ))}
        </section>
      )}

      {dialog}
    </div>
  );
}
