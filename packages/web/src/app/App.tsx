import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiError } from '../lib/api';
import { createBrowserRouter, RouterProvider } from 'react-router';
import { ProjectPage } from '../pages/project/ProjectPage';
import { ProjectsPage } from '../pages/projects/ProjectsPage';
import { SourcePage } from '../pages/source/SourcePage';
import { AppShell } from './AppShell';

const router = createBrowserRouter([
  {
    element: <AppShell />,
    children: [
      { index: true, element: <ProjectsPage /> },
      { path: 'projects/:projectId', element: <ProjectPage /> },
      { path: 'projects/:projectId/sources/:sourceId', element: <SourcePage /> },
    ],
  },
]);

export function App() {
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
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
