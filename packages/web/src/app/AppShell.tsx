import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Link, Outlet, useMatch } from 'react-router';
import { projectsApi } from '../lib/projects';
import { AccountMenu } from './AccountMenu';
import './app-shell.css';

/** Inside a project the header carries the way back to all projects. */
function HeaderProject({ projectId }: { projectId: string }) {
  const project = useQuery({
    queryKey: ['projects', projectId],
    queryFn: () => projectsApi.get(projectId),
  });
  const name = project.data?.name ?? (project.isError ? '모든 프로젝트' : '불러오는 중');
  return (
    <Link className="header-project" to="/" aria-label={`모든 프로젝트로 돌아가기: ${name}`}>
      <ArrowLeft size={16} aria-hidden="true" />
      <strong>{name}</strong>
    </Link>
  );
}

export function AppShell() {
  const projectId = useMatch('/projects/:projectId/*')?.params.projectId;
  return (
    <div className="app-shell">
      <header className="global-header">
        <div className="global-header-left">
          <Link className="brand" to="/" aria-label="Knoria 프로젝트">
            <img src="/brand-mark.svg" alt="" />
            <span>Knoria</span>
          </Link>
          <span className="header-divider" aria-hidden="true" />
          {projectId && <HeaderProject projectId={projectId} />}
        </div>
        <div className="global-header-right">
          <AccountMenu />
        </div>
      </header>
      <main id="main-content">
        <Outlet />
      </main>
    </div>
  );
}
