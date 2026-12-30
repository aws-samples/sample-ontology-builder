import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { expect, test } from '@playwright/test';
import { showcase } from './showcase';

// Only Chromium lets a test read what was copied.
test.skip(({ browserName }) => browserName !== 'chromium');
for (const width of [1440, 390]) {
  test(`Quick copies a signed OAuth access-only response at ${width}px`, async ({
    page,
    context,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    const made = await page.request.post('/api/projects', { data: { name: 'Quick OAuth test' } });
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
        clientId: 'knoria-quick',
        scope: 'mcp:access',
      };
      let origin = '',
        access = '';
      let authorization: URLSearchParams | undefined;
      const jwt = (claims: object) => {
        const payload = [{ alg: 'RS256', typ: 'at+jwt', kid: 'test-key' }, claims]
          .map((p) => Buffer.from(JSON.stringify(p)).toString('base64url'))
          .join('.');
        return `${payload}.${sign('RSA-SHA256', Buffer.from(payload), keys.privateKey).toString('base64url')}`;
      };
      await context.route('**/config.json', (route) => {
        origin = new URL(route.request().url()).origin;
        return route.fulfill({
          json: { auth: 'dev', mcp: { ...mcp, callbackUrls: [`${origin}/mcp/callback`] } },
        });
      });
      await context.route(`${issuer}/**`, async (route) => {
        const url = new URL(route.request().url());
        const headers = { 'access-control-allow-origin': '*', 'cache-control': 'no-store' };
        if (url.pathname === '/.well-known/oauth-authorization-server')
          await route.fulfill({
            headers,
            json: {
              issuer,
              authorization_endpoint: `${issuer}/authorize`,
              token_endpoint: `${issuer}/token`,
              jwks_uri: `${issuer}/keys`,
              response_types_supported: ['code'],
              code_challenge_methods_supported: ['S256'],
              token_endpoint_auth_methods_supported: ['none'],
            },
          });
        else if (url.pathname === '/authorize') {
          authorization = url.searchParams;
          expect(authorization.get('client_id')).toBe(mcp.clientId);
          expect(authorization.get('scope')).toBe('mcp:access');
          expect(authorization.get('resource')).toBe(mcp.url);
          await route.fulfill({
            status: 302,
            headers: {
              location: `${origin}/mcp/callback?code=test-code&state=${encodeURIComponent(authorization.get('state')!)}&iss=${encodeURIComponent(issuer)}`,
            },
          });
        } else if (url.pathname === '/token') {
          const form = new URLSearchParams(route.request().postData()!);
          expect(createHash('sha256').update(form.get('code_verifier')!).digest('base64url')).toBe(
            authorization!.get('code_challenge'),
          );
          expect(form.get('resource')).toBe(mcp.url);
          const now = Math.floor(Date.now() / 1000);
          access = jwt({
            iss: issuer,
            aud: mcp.url,
            sub: 'test-user',
            client_id: mcp.clientId,
            scope: mcp.scope,
            connection_id: 'test-connection',
            connection_version: 1,
            owner_epoch: 1,
            iat: now,
            nbf: now,
            exp: now + 600,
            jti: 'test',
          });
          // OAuth, not OpenID Connect: no ID token or refresh token is returned.
          await route.fulfill({
            headers,
            json: { access_token: access, token_type: 'Bearer', expires_in: 600, scope: mcp.scope },
          });
        } else if (url.pathname === '/keys')
          await route.fulfill({ headers, json: { keys: [jwk] } });
        else throw new Error(`Unexpected OAuth route ${url.pathname}`);
      });
      await page.goto(`/projects/${id}`);
      if (width < 800) await page.locator('.conversation-menu-toggle').click();
      await page.locator('.sidebar-account-trigger:visible').click();
      await page.getByRole('button', { name: '앱에 연결', exact: true }).click();
      const dialog = page.getByRole('dialog', { name: '다른 앱에서 Knoria 사용' });
      await expect(dialog.getByRole('radio')).toHaveCount(0);
      await dialog.getByRole('tab', { name: 'Amazon Quick' }).click();
      await dialog.getByRole('button', { name: '로그인하고 JSON 복사' }).click();
      await expect(dialog.getByText('Quick용 JSON을 복사했습니다')).toBeVisible();
      expect(JSON.parse(await page.evaluate(() => navigator.clipboard.readText()))).toEqual({
        mcpServers: { Knoria: { url: mcp.url, headers: { Authorization: `Bearer ${access}` } } },
      });
      expect(await dialog.innerText()).not.toContain(access);
      expect(
        await page.evaluate(() =>
          JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)]),
        ),
      ).not.toContain(access);
      await page.screenshot({
        path: info.outputPath('quick-oauth-ready.png'),
        animations: 'disabled',
      });
      await dialog.locator('.dialog-close').click();
      await page.getByRole('button', { name: '앱에 연결', exact: true }).click();
      await expect(dialog.getByRole('button', { name: '로그인하고 JSON 복사' })).toBeVisible();
    } finally {
      await page.request.delete(`/api/projects/${id}`, { data: { confirm: 'Quick OAuth test' } });
    }
  });
}
