import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MotionConfig } from 'motion/react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { GlassDefs } from '../components/Glass';
import { KnowledgeLoader } from '../components/KnowledgeLoader';
import { ApiError } from '../lib/api';
import { RealtimeProvider } from '../lib/useRealtime';
import { createBrowserRouter, RouterProvider, type RouteObject } from 'react-router';
import { AppShell } from './AppShell';
import { NotFound, RouteError } from './RouteError';

// Each page's code is fetched when the page is first visited, so the list of projects
// does not wait for the knowledge graph, SQL highlighting or model markdown.
const projectsPage = () =>
  import('../pages/projects/ProjectsPage').then((m) => ({ Component: m.ProjectsPage }));
const projectPage = () =>
  import('../pages/project/ProjectPage').then((m) => ({ Component: m.ProjectPage }));

export const routes: RouteObject[] = [
  {
    element: <AppShell />,
    // The shell itself failing: the error page alone.
    errorElement: <RouteError />,
    // Before the first page's code has come: the page's own waiting line.
    hydrateFallbackElement: <PageLoading />,
    children: [
      {
        // A page failing, or no page for the address: said inside the shell.
        errorElement: <RouteError />,
        children: [
          { index: true, lazy: projectsPage },
          { path: 'projects/:projectId', lazy: projectPage },
          {
            path: 'connections',
            lazy: () =>
              import('../pages/project/McpConnectionsPage').then((m) => ({
                Component: m.McpConnectionsPage,
              })),
          },
          { path: '*', element: <NotFound /> },
        ],
      },
    ],
  },
];

function PageLoading() {
  const { t } = useTranslation();
  return (
    <div className="page-loading">
      <KnowledgeLoader label={t('loading')} />
    </div>
  );
}

export function App() {
  // Made once signed in, after the callback has selected the project list address.
  // An already authenticated page load keeps its current route.
  const [router] = useState(() => createBrowserRouter(routes));
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 15_000,
            // A 4xx answer will not change on retry; only transient failures are retried once.
            retry: (count, error) =>
              count < 1 && !(error instanceof ApiError && error.status < 500),
          },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <RealtimeProvider>
        {/* Every motion is instant for a reader who asks for less of it. */}
        <MotionConfig reducedMotion="user">
          <GlassDefs />
          <RouterProvider router={router} />
        </MotionConfig>
      </RealtimeProvider>
    </QueryClientProvider>
  );
}
