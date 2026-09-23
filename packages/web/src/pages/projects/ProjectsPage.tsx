import { useQuery } from '@tanstack/react-query';
import { AlertCircle, ArrowDownUp, FolderOpen, Plus, RefreshCw, Search, X } from 'lucide-react';
import { useId, useState } from 'react';
import { useSession } from '../../app/auth';
import { Button } from '../../components/Button';
import { projectsApi, type Project } from '../../lib/projects';
import { CreateProjectDialog } from './CreateProjectDialog';
import { ProjectCard } from './ProjectCard';
import { WelcomeFirstProject } from './WelcomeFirstProject';
import './projects.css';

type Sort = 'recent' | 'name';

const collator = new Intl.Collator('ko', { sensitivity: 'base', numeric: true });

function visibleProjects(projects: Project[], filter: string, sort: Sort) {
  const search = filter.trim().toLocaleLowerCase('ko');
  return projects
    .filter((p) => `${p.name} ${p.description}`.toLocaleLowerCase('ko').includes(search))
    .sort((a, b) =>
      sort === 'name' ? collator.compare(a.name, b.name) : b.updated_at.localeCompare(a.updated_at),
    );
}

export function ProjectsPage() {
  const headingId = useId();
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState<Sort>('recent');
  const [creating, setCreating] = useState(false);
  const projects = useQuery({ queryKey: ['projects'], queryFn: projectsApi.list });

  const { name } = useSession();
  const all = projects.data?.projects ?? [];
  const shown = visibleProjects(all, filter, sort);
  const dialog = <CreateProjectDialog open={creating} onClose={() => setCreating(false)} />;

  // Loading shows nothing layout-shaped: the list and the welcome screen differ so
  // much that guessing one would flash it before the other replaces it.
  if (projects.isPending) {
    return (
      <p className="projects-loading" role="status">
        프로젝트를 불러오는 중
      </p>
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
          <h1>지식을 연결하고, 답을 발견하세요.</h1>
          <p>데이터·문서·API를 하나의 맥락으로 엮어, 질문을 근거 있는 답으로 이어갑니다.</p>
        </div>
        <Button className="projects-create" onClick={() => setCreating(true)}>
          <Plus size={17} aria-hidden="true" />새 프로젝트
        </Button>
      </div>

      <div className="projects-toolbar">
        <h2 id={headingId}>
          모든 프로젝트
          {projects.isSuccess && <span className="projects-total">{all.length}</span>}
        </h2>
        <div className="projects-controls">
          <div className="projects-search">
            <Search size={17} aria-hidden="true" />
            <input
              type="search"
              aria-label="프로젝트 검색"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="이름 또는 설명으로 검색"
            />
            {filter && (
              <button
                type="button"
                className="projects-clear"
                aria-label="검색 지우기"
                onClick={() => setFilter('')}
              >
                <X size={16} aria-hidden="true" />
              </button>
            )}
          </div>
          <label className="projects-sort">
            <ArrowDownUp size={16} aria-hidden="true" />
            <select
              aria-label="프로젝트 정렬"
              value={sort}
              onChange={(event) => setSort(event.target.value as Sort)}
            >
              <option value="recent">최근 업데이트</option>
              <option value="name">이름순</option>
            </select>
          </label>
        </div>
      </div>

      {projects.isError ? (
        <div className="projects-error" role="alert">
          <AlertCircle size={21} aria-hidden="true" />
          <div>
            <strong>확인이 필요합니다</strong>
            <p>{projects.error.message}</p>
          </div>
          <Button variant="secondary" onClick={() => void projects.refetch()}>
            <RefreshCw size={15} aria-hidden="true" />
            다시 시도
          </Button>
        </div>
      ) : shown.length === 0 ? (
        <div className="projects-empty">
          <FolderOpen size={27} aria-hidden="true" />
          <h3>일치하는 프로젝트가 없습니다</h3>
          <p>다른 검색어를 입력해 주세요.</p>
          <Button variant="secondary" onClick={() => setFilter('')}>
            검색 지우기
          </Button>
        </div>
      ) : (
        <section className="projects-grid" aria-labelledby={headingId}>
          {shown.map((project) => (
            <ProjectCard key={project.id} project={project} />
          ))}
        </section>
      )}

      {dialog}
    </div>
  );
}
