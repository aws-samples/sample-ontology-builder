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
import { SidebarAccountMenu } from './SidebarAccountMenu';
import { LanguageMenu } from './LanguageMenu';
import { PromptShortcut } from './PromptShortcut';
import { HeaderSlotContext, WorkspaceChromeContext } from './HeaderSlot';
import './app-shell.css';
import { keys } from '../lib/query-keys';
import { KnowledgeMark } from '../components/KnowledgeMark';

/** The project's name once its access is confirmed (undefined until then): never a name
 * read before the realtime subscription's authority check. */
export function useProjectName(projectId: string): {
  name: string | undefined;
  pending: boolean;
  unavailable: boolean;
} {
  const { t } = useTranslation();
  const realtime = useRealtimeQuery(projectId, 'access', keys.projectDetail(projectId));
  const project = useQuery({
    queryKey: keys.projectDetail(projectId),
    enabled: realtime !== 'connecting',
    queryFn: ({ signal }) => projectsApi.get(projectId, signal),
  });
  const pending = project.isPending || realtime === 'connecting';
  const unavailable =
    realtime === 'denied' ||
    (project.error instanceof ApiError && [401, 403, 404].includes(project.error.status));
  const name = pending
    ? undefined
    : unavailable
      ? t('shell.allProjects')
      : (project.data?.name ?? t('shell.allProjects'));
  return { name, pending, unavailable };
}

/** The project the page asked for did not open (not there, not this person's, or a failed
 * read). Its page says so (ProjectPage); this only watches that read and never makes it. */
function useProjectFailed(projectId: string): boolean {
  return useQuery({
    queryKey: keys.projectDetail(projectId),
    queryFn: ({ signal }) => projectsApi.get(projectId, signal),
    enabled: false,
  }).isError;
}

/** The authorized project name and way back, in the sidebar or header. */
function HeaderProject({
  projectId,
  titleOnly = false,
}: {
  projectId: string;
  titleOnly?: boolean;
}) {
  const { t } = useTranslation();
  const { name, pending, unavailable } = useProjectName(projectId);
  if (titleOnly) {
    return (
      <strong aria-busy={pending || undefined} title={!pending && !unavailable ? name : undefined}>
        {!pending && !unavailable ? name : undefined}
      </strong>
    );
  }
  return (
    <Link
      className="header-project"
      to="/"
      data-history-stop
      title={t('shell.allProjects')}
      aria-busy={pending || undefined}
      aria-label={t('shell.backToProjects', { name: name ?? t('shell.allProjects') })}
    >
      <ArrowLeft size={16} aria-hidden="true" />
      {/* The way back, said as such; the project's own name heads its knowledge card. */}
      <strong>{t('shell.projectList')}</strong>
    </Link>
  );
}

export function AppShell() {
  const projectId = useMatch('/projects/:projectId/*')?.params.projectId;
  // A project that did not open has no workspace, so no sidebar to carry the brand, the
  // language and the account: those stand in the header, as on any other page.
  const conversation = Boolean(useMatch('/projects/:projectId'));
  const failed = useProjectFailed(projectId ?? '') && conversation;
  const workspace = conversation && !failed;
  const { t } = useTranslation();
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  return (
    <HeaderSlotContext.Provider value={slot}>
      <WorkspaceChromeContext.Provider
        value={
          workspace && projectId
            ? {
                project: <HeaderProject key={projectId} projectId={projectId} titleOnly />,
                controls: (
                  <SidebarAccountMenu>
                    <div ref={setSlot} className="workspace-project-controls" />
                  </SidebarAccountMenu>
                ),
              }
            : null
        }
      >
        <div className="app-shell" data-workspace={workspace || undefined}>
          <AuroraField />
          {!workspace && (
            <header className="global-header">
              <div className="global-header-left">
                <Link className="brand" to="/" aria-label={t('shell.brand')}>
                  <KnowledgeMark drawing={false} />
                  <span>Knoria</span>
                </Link>
                {projectId && !failed && (
                  <>
                    <span className="header-divider" aria-hidden="true" />
                    <HeaderProject key={projectId} projectId={projectId} />
                  </>
                )}
              </div>
              <div className="global-header-right">
                {/* A page puts its own controls here (the conversations of a project). */}
                <div ref={setSlot} className="header-slot" />
                <LanguageMenu />
                <AccountMenu />
              </div>
            </header>
          )}
          <main id="main-content">
            <Outlet />
          </main>
          <PromptShortcut />
        </div>
      </WorkspaceChromeContext.Provider>
    </HeaderSlotContext.Provider>
  );
}
