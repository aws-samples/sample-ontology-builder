import { generateKeyPairSync, sign, webcrypto } from 'node:crypto';
import { afterAll, beforeAll, expect, test, vi } from 'vitest';
import { browserMcpCallback, verifiedQuickConnection } from './mcp-browser-login';

const config = {
  url: 'https://knoria.example/api/mcp',
  issuer: 'https://knoria.example',
  clientId: 'mcp-client',
  scope: 'mcp:access',
  callbackUrls: ['https://app.example/mcp/callback'],
};
const now = Date.now();
const pair = generateKeyPairSync('rsa', { modulusLength: 2048 });
const jwk = { ...pair.publicKey.export({ format: 'jwk' }), kid: 'test-key' };
const claims = {
  iss: config.issuer,
  aud: config.url,
  sub: 'user-a',
  client_id: config.clientId,
  scope: config.scope,
  connection_id: 'connection-1',
  connection_version: 1,
  owner_epoch: 1,
  iat: Math.floor(now / 1000),
  nbf: Math.floor(now / 1000),
  exp: Math.floor(now / 1000) + 300,
};
const encoded = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
function token(patch = {}) {
  const input = `${encoded({ alg: 'RS256', typ: 'at+jwt', kid: 'test-key' })}.${encoded({ ...claims, ...patch })}`;
  return `${input}.${sign('RSA-SHA256', Buffer.from(input), pair.privateKey).toString('base64url')}`;
}
beforeAll(() => vi.stubGlobal('crypto', webcrypto));
afterAll(() => vi.unstubAllGlobals());

test('only a signed token for this MCP resource, client and user becomes Quick JSON', async () => {
  const access = token();
  const result = await verifiedQuickConnection(access, config, [jwk], 'user-a', now);
  expect(JSON.parse(result.json)).toEqual({
    mcpServers: { Knoria: { url: config.url, headers: { Authorization: `Bearer ${access}` } } },
  });
  expect(result.expiresAt).toBe(claims.exp * 1000);
});

test.each([
  { aud: 'https://another.example/mcp' },
  { iss: 'https://another.example' },
  { client_id: 'web-client' },
  { sub: 'user-b' },
  { connection_id: '' },
  { scope: 'openid' },
  { exp: 1 },
])('rejects a token with an invalid binding: %j', async (patch) => {
  await expect(verifiedQuickConnection(token(patch), config, [jwk], 'user-a', now)).rejects.toThrow(
    'Invalid MCP access token',
  );
});

test('tampered signatures and unknown signing keys are rejected', async () => {
  const parts = token().split('.');
  parts[2] = (parts[2][0] === 'A' ? 'B' : 'A') + parts[2].slice(1);
  await expect(
    verifiedQuickConnection(parts.join('.'), config, [jwk], 'user-a', now),
  ).rejects.toThrow();
  await expect(
    verifiedQuickConnection(token(), config, [{ ...jwk, kid: 'other' }], 'user-a', now),
  ).rejects.toThrow();
});

test('OAuth access-only responses need no ID token but still need a signed subject', async () => {
  await expect(
    verifiedQuickConnection(token(), config, [jwk], undefined, now),
  ).resolves.toBeDefined();
  await expect(
    verifiedQuickConnection(token({ sub: '' }), config, [jwk], undefined, now),
  ).rejects.toThrow();
});

test('web redirects must match the current origin and exact registered callback', () => {
  expect(browserMcpCallback(config, 'https://app.example')).toBe(
    'https://app.example/mcp/callback',
  );
  expect(browserMcpCallback(config, 'https://other.example')).toBeUndefined();
});

test('an isolated popup does not end the Quick sign-in: Cognito sends COOP same-origin', async () => {
  // Cognito's page isolates the popup (it reads as closed here, and the callback has no
  // opener); the response returns on oidc-client's BroadcastChannel. Waiting on the
  // popup instead, every Quick sign-in ended with "로그인을 완료하지 못했습니다" while the
  // popup was still open.
  const { UserManager } = await import('oidc-client-ts');
  const { loginForQuick } = await import('./mcp-browser-login');
  const popup = vi
    .spyOn(UserManager.prototype, 'signinPopup')
    .mockRejectedValue(new Error('stop here'));
  vi.spyOn(UserManager.prototype, 'removeUser').mockResolvedValue();
  vi.spyOn(UserManager.prototype, 'clearStaleState').mockResolvedValue();
  Object.defineProperty(window, 'location', {
    value: new URL('https://app.example/projects'),
    configurable: true,
  });
  await expect(loginForQuick(config, new AbortController().signal)).rejects.toThrow('stop here');
  expect(popup.mock.calls[0][0]).toMatchObject({ popupAbortOnClose: false });
});
