import type { Page, Route } from '@playwright/test';

/**
 * What the runtime is asked, given to `asked`. The page also wakes it once as a chat is
 * opened (useAgentWake): that call asks nothing, so it is answered here as the runtime
 * answers it, and counted apart.
 */
export async function routeRuntime(page: Page, asked: (route: Route) => unknown) {
  let wakes = 0;
  await page.route('**/answerer/**', async (route) => {
    if (route.request().postDataJSON()?.action !== 'wake') return void (await asked(route));
    wakes++;
    await route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"done"}\n\n' });
  });
  return { wakes: () => wakes };
}
