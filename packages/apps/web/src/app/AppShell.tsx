import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Outlet, useMatch } from 'react-router';
import { AuroraField } from '../components/AuroraField';
import { projectsApi } from '../lib/projects';
import { ApiError } from '../lib/api';
import { useRealtimeQuery } from '../lib/useRealtime';
import { AccountMenu } from './AccountMenu';
import { LanguageMenu } from './LanguageMenu';
import { HeaderSlotContext } from './HeaderSlot';
import './app-shell.css';
import { keys } from '../lib/query-keys';

/** Inside a project the header carries the way back to all projects. */
function HeaderProject({ projectId }: { projectId: string }) {
  const { t } = useTranslation();
  const realtime = useRealtimeQuery(projectId, 'access', keys.projectDetail(projectId));
  const project = useQuery({
    queryKey: keys.projectDetail(projectId),
    enabled: realtime !== 'connecting',
    queryFn: ({ signal }) => projectsApi.get(projectId, signal),
  });
  // The initial subscription clears pre-authority reads. Show the actual name only
  // after that check, without substituting loading text. Background reads keep it.
  const pending = project.isPending || realtime === 'connecting';
  const unavailable =
    realtime === 'denied' ||
    (project.error instanceof ApiError && [401, 403, 404].includes(project.error.status));
  const name = pending
    ? undefined
    : unavailable
      ? t('shell.allProjects')
      : (project.data?.name ?? t('shell.allProjects'));
  return (
    <Link
      className="header-project"
      to="/"
      aria-busy={pending || undefined}
      aria-label={t('shell.backToProjects', { name: name ?? t('shell.allProjects') })}
    >
      <ArrowLeft size={16} aria-hidden="true" />
      <strong>{name}</strong>
    </Link>
  );
}

export function AppShell() {
  const projectId = useMatch('/projects/:projectId/*')?.params.projectId;
  const { t } = useTranslation();
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  return (
    <HeaderSlotContext.Provider value={slot}>
      <div className="app-shell">
        <AuroraField />
        <header className="global-header">
          <div className="global-header-left">
            <Link className="brand" to="/" aria-label={t('shell.brand')}>
              <img src="/brand-mark.svg" alt="" />
              <span>Knoria</span>
            </Link>
            <span className="header-divider" aria-hidden="true" />
            {projectId && <HeaderProject key={projectId} projectId={projectId} />}
          </div>
          <div className="global-header-right">
            {/* A page puts its own controls here (the conversations of a project). */}
            <div ref={setSlot} className="header-slot" />
            <LanguageMenu />
            <AccountMenu />
          </div>
        </header>
        <main id="main-content">
          <Outlet />
        </main>
      </div>
    </HeaderSlotContext.Provider>
  );
}
