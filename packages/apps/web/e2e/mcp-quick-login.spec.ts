import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

for (const width of [1440, 390]) {
  test(`MCP project selection replaces the copied connection at ${width}px`, async ({
    page,
    context,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const ids: string[] = [];
    try {
      for (const name of ['Scope first', 'Scope second']) {
        const made = await page.request.post('/api/projects', { data: { name } });
        ids.push((await made.json()).id);
      }
      await showcase(page, ids[0]);
      await context.route('**/config.json', (route) =>
        route.fulfill({
          json: {
            auth: 'dev',
            mcp: {
              url: 'https://knoria.example/api/mcp',
              issuer: 'https://login.example',
              clientId: 'all-client',
              scope: 'knoria/access',
              callbackUrls: ['http://localhost:8765/callback'],
            },
          },
        }),
      );
      await context.route(`**/api/projects/${ids[0]}/mcp-connections`, (route) => {
        const body = route.request().postDataJSON();
        expect(body).toEqual({ mode: 'selected', project_ids: ids });
        return route.fulfill({
          json: { client_id: 'selected-client', project_ids: ids, subject: 'test-user' },
        });
      });
      await page.goto(`/projects/${ids[0]}`);
      if (width < 800) await page.locator('.conversation-menu-toggle').click();
      await page.locator('.sidebar-account-trigger:visible').click();
      await page.getByRole('button', { name: '앱에 연결', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: '다른 앱에서 Knoria 사용' });
      await expect(dialog.getByRole('radio', { name: '현재 프로젝트만' })).toBeChecked();
      await dialog.getByRole('radio', { name: '여러 프로젝트 선택' }).click();
      await expect(dialog.getByRole('checkbox', { name: 'Scope first' })).toBeChecked();
      await dialog.getByRole('checkbox', { name: 'Scope second' }).check();
      await dialog.getByRole('button', { name: '이 범위로 연결 준비' }).click();
      await dialog.getByRole('tab', { name: 'Codex' }).click();
      await expect(dialog.locator('pre').first()).toContainText(
        '--oauth-client-id selected-client',
      );
      await page.screenshot({ path: info.outputPath('mcp-selected.png'), animations: 'disabled' });
      await dialog.getByRole('radio', { name: '전체 프로젝트' }).click();
      await expect(dialog.locator('pre').first()).toContainText('--oauth-client-id all-client');
      await expect(dialog.locator('pre').first()).not.toContainText('selected-client');
      expect(
        await page.evaluate(() => ({
          width: document.documentElement.scrollWidth > innerWidth,
          height: document.documentElement.scrollHeight > innerHeight,
        })),
      ).toEqual({ width: false, height: false });
      await dialog.getByRole('radio', { name: '현재 프로젝트만' }).click();
      await expect(dialog.locator('pre')).toHaveCount(0);
    } finally {
      for (const [index, id] of ids.entries())
        await page.request.delete(`/api/projects/${id}`, {
          data: { confirm: index === 0 ? 'Scope first' : 'Scope second' },
        });
    }
  });

  test(`Quick signs in through a popup and copies authenticated JSON at ${width}px`, async ({
    page,
    context,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    const made = await page.request.post('/api/projects', { data: { name: 'Quick web login' } });
    const { id } = await made.json();
    try {
      await showcase(page, id);
      const keys = generateKeyPairSync('rsa', { modulusLength: 2048 });
      const jwk = {
        ...keys.publicKey.export({ format: 'jwk' }),
        kid: 'test-key',
        alg: 'RS256',
        use: 'sig',
      };
      const issuer = 'https://mcp-login.example';
      const mcp = {
        url: 'https://knoria.example/api/mcp',
        issuer,
        clientId: 'test-mcp-client',
        scope: 'knoria/access',
      };
      let origin = '';
      let authorization: URLSearchParams | undefined;
      let access = '';
      let exchanges = 0;
      const jwt = (claims: object) => {
        const payload = [{ alg: 'RS256', kid: 'test-key' }, claims]
          .map((part) => Buffer.from(JSON.stringify(part)).toString('base64url'))
          .join('.');
        return `${payload}.${sign('RSA-SHA256', Buffer.from(payload), keys.privateKey).toString('base64url')}`;
      };
      await context.route('**/config.json', (route) => {
        origin = new URL(route.request().url()).origin;
        return route.fulfill({
          json: {
            auth: 'dev',
            mcp: {
              ...mcp,
              clientId: 'all-projects-client',
              callbackUrls: [`${origin}/mcp/callback`],
            },
          },
        });
      });
      await context.route(`**/api/projects/${id}/mcp-connections`, (route) => {
        expect(route.request().postDataJSON().mode).toBe('current');
        return route.fulfill({
          json: { client_id: mcp.clientId, project_ids: [id], subject: 'test-user' },
        });
      });
      await context.route(`${issuer}/**`, async (route) => {
        const url = new URL(route.request().url());
        const headers = { 'access-control-allow-origin': '*', 'cache-control': 'no-store' };
        if (url.pathname === '/.well-known/openid-configuration') {
          await route.fulfill({
            headers,
            json: {
              issuer,
              authorization_endpoint: `${issuer}/authorize`,
              token_endpoint: `${issuer}/token`,
              jwks_uri: `${issuer}/keys`,
              response_types_supported: ['code'],
            },
          });
        } else if (url.pathname === '/authorize') {
          authorization = url.searchParams;
          expect(authorization.get('client_id')).toBe(mcp.clientId);
          expect(authorization.get('resource')).toBe(mcp.url);
          expect(authorization.get('code_challenge_method')).toBe('S256');
          expect(authorization.get('redirect_uri')).toBe(`${origin}/mcp/callback`);
          await route.fulfill({
            status: 302,
            headers: {
              location: `${origin}/mcp/callback?code=test-code&state=${encodeURIComponent(authorization.get('state')!)}`,
            },
          });
        } else if (url.pathname === '/token') {
          exchanges++;
          const form = new URLSearchParams(route.request().postData()!);
          expect(form.get('client_id')).toBe(mcp.clientId);
          expect(form.get('resource')).toBe(mcp.url);
          expect(form.get('redirect_uri')).toBe(`${origin}/mcp/callback`);
          expect(createHash('sha256').update(form.get('code_verifier')!).digest('base64url')).toBe(
            authorization!.get('code_challenge'),
          );
          const now = Math.floor(Date.now() / 1000);
          access = jwt({
            iss: issuer,
            sub: 'test-user',
            client_id: mcp.clientId,
            aud: mcp.url,
            token_use: 'access',
            scope: mcp.scope,
            iat: now,
            exp: now + 900,
          });
          await route.fulfill({
            headers,
            json: {
              access_token: access,
              token_type: 'Bearer',
              expires_in: 900,
              refresh_token: 'test-refresh-never-store',
              id_token: jwt({
                iss: issuer,
                aud: mcp.clientId,
                sub: 'test-user',
                iat: now,
                exp: now + 900,
                nonce: authorization!.get('nonce'),
              }),
            },
          });
        } else if (url.pathname === '/keys') {
          await route.fulfill({ headers, json: { keys: [jwk] } });
        } else throw new Error(`Unexpected test issuer route: ${url.pathname}`);
      });
      await page.goto(`/projects/${id}`);
      if (width < 800) await page.locator('.conversation-menu-toggle').click();
      await page.locator('.sidebar-account-trigger:visible').click();
      await page.getByRole('button', { name: '앱에 연결', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: '다른 앱에서 Knoria 사용' });
      await expect(dialog.getByRole('radio', { name: '현재 프로젝트만' })).toBeChecked();
      await dialog.getByRole('button', { name: '이 범위로 연결 준비' }).click();
      await dialog.getByRole('tab', { name: 'Amazon Quick' }).click();
      await page.screenshot({ path: info.outputPath('quick-login.png'), animations: 'disabled' });
      await dialog.getByRole('button', { name: '로그인하고 JSON 복사' }).click();
      await expect(dialog.getByText('Quick용 JSON을 복사했습니다')).toBeVisible();
      const copied = JSON.parse(await page.evaluate(() => navigator.clipboard.readText()));
      expect(copied).toEqual({
        mcpServers: { Knoria: { url: mcp.url, headers: { Authorization: `Bearer ${access}` } } },
      });
      expect(await dialog.innerText()).not.toContain(access);
      const storage = await page.evaluate(() =>
        JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]),
      );
      expect(storage).not.toContain(access);
      expect(storage).not.toContain('test-refresh-never-store');
      await dialog.getByRole('button', { name: 'Quick JSON 다시 복사' }).click();
      expect(exchanges).toBe(1);
      await page.screenshot({ path: info.outputPath('quick-ready.png'), animations: 'disabled' });
      await dialog.locator('.dialog-close').click();
      await page.getByRole('button', { name: '앱에 연결', exact: true }).click();
      await dialog.getByRole('button', { name: '이 범위로 연결 준비' }).click();
      await expect(dialog.getByRole('button', { name: '로그인하고 JSON 복사' })).toBeVisible();
    } finally {
      await page.request.delete(`/api/projects/${id}`, { data: { confirm: 'Quick web login' } });
    }
  });
}
