import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createInterface } from 'node:readline';
import path from 'node:path';
import { expect, test } from '@playwright/test';

test.describe('native consent form submissions', () => {
  let server: ChildProcess;
  let origin: string;
  let callback: string;
  test.use({ ignoreHTTPSErrors: true });
  test.beforeEach(async ({ request }) => {
    const root = path.resolve(process.cwd(), '../../..');
    server = spawn(
      path.join(root, '.venv/bin/python'),
      [path.resolve('e2e/fixtures/mcp_consent_server.py')],
      { cwd: root, stdio: ['ignore', 'pipe', 'inherit'] },
    );
    const address = await new Promise<string>((resolve, reject) => {
      const lines = createInterface({ input: server.stdout! });
      lines.once('line', resolve);
      server.once('exit', (code) => reject(new Error(`Consent server exited: ${code}`)));
    });
    ({ origin, callback } = JSON.parse(address));
    await expect
      .poll(async () => {
        try {
          return (await request.get(`${origin}/.well-known/oauth-authorization-server`)).status();
        } catch {
          return 0;
        }
      })
      .toBe(200);
  });
  test.afterEach(async () => {
    if (server && server.exitCode === null && server.signalCode === null) {
      await new Promise<void>((resolve) => {
        const force = setTimeout(() => server.kill('SIGKILL'), 2000);
        server.once('exit', () => {
          clearTimeout(force);
          resolve();
        });
        server.kill('SIGTERM');
      });
    }
  });

  test('invalid external authorization stays on a working local error page', async ({ page }) => {
    const parameters = new URLSearchParams({
      client_id: 'app',
      redirect_uri: callback,
      response_type: 'code',
      scope: 'mcp:access',
      state: 'invalid-request',
      resource: 'https://another.example/api/mcp',
      code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
    });
    const response = await page.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
    expect(response?.status()).toBe(400);
    await expect(page.getByRole('alert')).toBeVisible();
    expect(page.url().startsWith(origin + '/oauth/mcp/authorize')).toBe(true);
    expect(await page.context().cookies(`${origin}/oauth/mcp`)).toHaveLength(0);
  });

  test('a separate link preview cannot invalidate the visible login form', async ({
    page,
    request,
  }) => {
    const parameters = new URLSearchParams({
      client_id: 'app',
      redirect_uri: callback,
      response_type: 'code',
      scope: 'mcp:access',
      state: 'preview',
      ui_locales: 'en',
      resource: `${origin}/api/mcp`,
      code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
    });
    await page.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
    expect((await request.get(page.url())).status()).toBe(200);
    await page.getByRole('button', { name: 'Sign in to connect this app' }).click();
    await expect(page.getByRole('button', { name: 'Allow and connect' })).toBeVisible();
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect.poll(() => page.url().startsWith(callback + '?')).toBe(true);
  });

  test('a copied flow URL cannot connect another browser account', async ({ page, browser }) => {
    const parameters = new URLSearchParams({
      client_id: 'app',
      redirect_uri: callback,
      response_type: 'code',
      scope: 'mcp:access',
      state: 'bound-browser',
      resource: `${origin}/api/mcp`,
      code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
      ui_locales: 'en',
    });
    await page.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
    const otherContext = await browser.newContext({ ignoreHTTPSErrors: true });
    try {
      const other = await otherContext.newPage();
      await other.goto(page.url());
      await other.getByRole('button', { name: 'Sign in to connect this app' }).click();
      await expect(other.getByRole('alert')).toBeVisible();
      await page.getByRole('button', { name: 'Sign in to connect this app' }).click();
      await expect(page.getByRole('button', { name: 'Allow and connect' })).toBeVisible();
      await page.getByRole('combobox').selectOption('one');
      await page.getByRole('button', { name: 'Allow and connect' }).click();
      await expect.poll(() => page.url().startsWith(callback + '?')).toBe(true);
      expect(new URL(page.url()).searchParams.get('code')).toBeTruthy();
    } finally {
      await otherContext.close();
    }
  });

  test('repeated authorize navigations keep at most eight flow cookies outside the API path', async ({
    page,
    context,
  }) => {
    const parameters = new URLSearchParams({
      client_id: 'app',
      redirect_uri: callback,
      response_type: 'code',
      scope: 'mcp:access',
      resource: `${origin}/api/mcp`,
      code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
      ui_locales: 'en',
    });
    for (let i = 0; i < 12; i++) {
      await page.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
      expect((await context.cookies(`${origin}/oauth/mcp`)).length).toBeLessThanOrEqual(8);
    }
    expect(await context.cookies(`${origin}/oauth/mcp`)).toHaveLength(8);
    expect(await context.cookies(`${origin}/api/mcp`)).toHaveLength(0);
    await page.getByRole('button', { name: 'Sign in to connect this app' }).click();
    await expect(page.getByRole('button', { name: 'Allow and connect' })).toBeVisible();
  });

  test('two tabs keep their own login and consent sessions', async ({ page, context }) => {
    const second = await context.newPage();
    const parameters = new URLSearchParams({
      client_id: 'app',
      redirect_uri: callback,
      response_type: 'code',
      scope: 'mcp:access',
      state: 'two-tabs',
      resource: `${origin}/api/mcp`,
      code_challenge_method: 'S256',
      code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
      ui_locales: 'en',
    });
    for (const tab of [page, second]) {
      await tab.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
      await tab.getByRole('button', { name: 'Sign in to connect this app' }).click();
      await expect(tab.getByRole('button', { name: 'Allow and connect' })).toBeVisible();
    }
    const cookies = (await context.cookies(`${origin}/oauth/mcp`)).filter((cookie) =>
      cookie.name.startsWith('__Secure-knoria-mcp-'),
    );
    expect(cookies).toHaveLength(2);
    expect(
      cookies.every((cookie) => cookie.path === '/oauth/mcp' && cookie.secure && cookie.httpOnly),
    ).toBe(true);
    expect(
      (await context.cookies(`${origin}/api/mcp`)).filter((cookie) =>
        cookie.name.startsWith('__Secure-knoria-mcp-'),
      ),
    ).toHaveLength(0);
    const codes = [];
    for (const tab of [page, second]) {
      await tab.getByRole('combobox').selectOption('one');
      await tab.getByRole('button', { name: 'Allow and connect' }).click();
      await expect.poll(() => tab.url().startsWith(callback + '?')).toBe(true);
      codes.push(new URL(tab.url()).searchParams.get('code'));
    }
    expect(
      (await context.cookies(`${origin}/oauth/mcp`)).filter((cookie) =>
        cookie.name.startsWith('__Secure-knoria-mcp-'),
      ),
    ).toHaveLength(0);
    expect(codes[0]).toBeTruthy();
    expect(codes[1]).toBeTruthy();
    expect(codes[0]).not.toBe(codes[1]);
    await second.close();
  });

  for (const width of [1440, 390]) {
    for (const action of ['approve', 'deny'] as const) {
      test(`browser submits login and ${action} at ${width}px`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 });
        const posts: { origin: string | undefined; status: number }[] = [];
        page.on('response', (response) => {
          if (
            response.url() === `${origin}/oauth/mcp/consent` &&
            response.request().method() === 'POST'
          ) {
            posts.push({
              origin: response.request().headers()['origin'],
              status: response.status(),
            });
          }
        });
        // All navigations and native form submissions reach real local HTTP(S)
        // endpoints. Only the upstream identity verification uses an in-memory fake.
        const parameters = new URLSearchParams({
          client_id: 'app',
          redirect_uri: callback,
          response_type: 'code',
          scope: 'mcp:access',
          state: 'browser-state',
          resource: `${origin}/api/mcp`,
          code_challenge_method: 'S256',
          code_challenge: createHash('sha256').update('v'.repeat(43)).digest('base64url'),
          ui_locales: 'en',
        });
        await page.goto(`${origin}/oauth/mcp/authorize?${parameters}`);
        expect(await page.context().cookies(`${origin}/oauth/mcp`)).toHaveLength(1);
        await expect(page.getByText('Unverified app', { exact: true })).toBeVisible();
        await page.getByRole('button', { name: 'Sign in to connect this app' }).click();
        await expect(page.getByRole('button', { name: 'Allow and connect' })).toBeVisible();
        if (action === 'approve') await page.getByRole('combobox').selectOption('one');
        await page
          .getByRole('button', {
            name: action === 'approve' ? 'Allow and connect' : 'Cancel',
            exact: true,
          })
          .click();
        await expect.poll(() => page.url().startsWith(callback + '?')).toBe(true);
        expect(await page.context().cookies(`${origin}/oauth/mcp`)).toHaveLength(0);
        const result = new URL(page.url()).searchParams;
        expect(result.get('state')).toBe('browser-state');
        expect(result.get('iss')).toBe(origin);
        if (action === 'approve') expect(result.get('code')).toBeTruthy();
        else expect(result.get('error')).toBe('access_denied');
        expect(posts).toEqual([
          { origin, status: 303 },
          { origin, status: 303 },
        ]);
      });
    }
  }
});

for (const width of [1440, 390]) {
  test(`the consent form keeps scope choices usable under its CSP at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const root = path.resolve(process.cwd(), '../../..');
    const script = `import json,sys
from knoria_mcp.oauth_login import LoginFlow
from knoria_mcp.oauth_pages import consent_page
flow=LoginFlow(client_id='https://client.example/client.json',client_name='Test app <script>',client_metadata_hash='hash',redirect_uri='http://127.0.0.1:8765/callback',external_state='s',challenge='x'*43,resource='https://knoria.example/api/mcp',expires_at=9999999999,stage='consent',owner='test-user',owner_label='Test user',project_hint='one',language='ko')
response=consent_page(flow,'flow','csrf',[('one','One'),('two','Two')],sys.argv[1],'https://cognito.example')
print(json.dumps({'body':response.body.decode(),'headers':dict(response.headers)}))`;
    const response = JSON.parse(
      execFileSync(path.join(root, '.venv/bin/python'), ['-c', script, baseURL!], {
        cwd: root,
        encoding: 'utf8',
      }),
    );
    await page.route('**/consent-preview', (route) => route.fulfill(response));
    await page.goto('/consent-preview');
    await expect(page.getByRole('radio', { name: '현재 프로젝트만' })).toBeChecked();
    await expect(page.getByRole('combobox')).toHaveValue('one');
    await page.getByRole('radio', { name: '여러 프로젝트 선택' }).check();
    await expect(page.getByRole('combobox')).toBeHidden();
    await page.getByRole('checkbox', { name: 'One', exact: true }).check();
    await page.getByRole('checkbox', { name: 'Two', exact: true }).check();
    await page.screenshot({
      path: info.outputPath('consent-selected.png'),
      animations: 'disabled',
    });
    await page.getByRole('radio', { name: '전체 프로젝트', exact: true }).check();
    await expect(page.getByText(/현재와 앞으로 이 계정/)).toBeVisible();
    await expect(page.locator('script')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
