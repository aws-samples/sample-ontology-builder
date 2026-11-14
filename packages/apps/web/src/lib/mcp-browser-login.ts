import { InMemoryWebStorage, UserManager, WebStorageStateStore } from 'oidc-client-ts';
import type { McpConnection } from './mcp-connection';

export const MCP_CALLBACK_PATH = '/mcp/callback';
export type QuickConnection = { json: string; expiresAt: number };
type SigningKey = JsonWebKey & { kid?: string };

export function browserMcpCallback(config: McpConnection, origin = window.location.origin) {
  const callback = `${origin}${MCP_CALLBACK_PATH}`;
  return config.callbackUrls.includes(callback) ? callback : undefined;
}

function manager(config: McpConnection) {
  const callback = browserMcpCallback(config);
  if (!callback) throw new Error('Web MCP callback is not registered');
  return new UserManager({
    authority: config.issuer,
    client_id: config.clientId,
    redirect_uri: callback,
    popup_redirect_uri: callback,
    response_type: 'code',
    scope: `openid ${config.scope}`,
    resource: config.url,
    extraTokenParams: { resource: config.url },
    loadUserInfo: false,
    automaticSilentRenew: false,
    monitorSession: false,
    disablePKCE: false,
    // A dedicated login, isolated from the web app's session and all persistent storage.
    userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
    stateStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
  });
}

function bytes(value: string): Uint8Array<ArrayBuffer> {
  const decoded = atob(value.replaceAll('-', '+').replaceAll('_', '/'));
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}

/** Verify Cognito's signature and the same resource/client/scope binding as the MCP server. */
export async function verifiedQuickConnection(
  token: string,
  config: McpConnection,
  keys: SigningKey[],
  subject: string,
  now = Date.now(),
): Promise<QuickConnection> {
  const invalid = () => new Error('Invalid MCP access token');
  if (!token || token.length > 16_000) throw invalid();
  const parts = token.split('.');
  if (parts.length !== 3) throw invalid();
  try {
    const header = JSON.parse(new TextDecoder().decode(bytes(parts[0])));
    const claims = JSON.parse(new TextDecoder().decode(bytes(parts[1])));
    if (
      header.alg !== 'RS256' ||
      typeof header.kid !== 'string' ||
      claims.iss !== config.issuer ||
      claims.aud !== config.url ||
      claims.client_id !== config.clientId ||
      claims.token_use !== 'access' ||
      !subject ||
      (config.subject !== undefined && config.subject !== subject) ||
      claims.sub !== subject ||
      typeof claims.exp !== 'number' ||
      !Number.isSafeInteger(claims.exp) ||
      claims.exp * 1000 <= now ||
      typeof claims.scope !== 'string' ||
      !claims.scope.split(/\s+/).includes(config.scope) ||
      (typeof claims.nbf === 'number' && claims.nbf * 1000 > now)
    )
      throw invalid();
    const matches = keys.filter((key) => key.kid === header.kid && key.kty === 'RSA');
    if (matches.length !== 1) throw invalid();
    const key = await crypto.subtle.importKey(
      'jwk',
      matches[0],
      { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
      false,
      ['verify'],
    );
    if (
      !(await crypto.subtle.verify(
        'RSASSA-PKCS1-v1_5',
        key,
        bytes(parts[2]),
        new TextEncoder().encode(`${parts[0]}.${parts[1]}`),
      ))
    )
      throw invalid();
    return {
      expiresAt: claims.exp * 1000,
      json: JSON.stringify(
        {
          mcpServers: {
            Knoria: { url: config.url, headers: { Authorization: `Bearer ${token}` } },
          },
        },
        null,
        2,
      ),
    };
  } catch {
    throw invalid();
  }
}

export async function loginForQuick(config: McpConnection, signal: AbortSignal) {
  const login = manager(config);
  try {
    const user = await login.signinPopup({
      nonce: crypto.randomUUID(),
      popupSignal: signal,
      popupAbortOnClose: true,
      popupWindowFeatures: { width: 520, height: 680, closePopupWindowAfterInSeconds: 300 },
    });
    if (signal.aborted || user.token_type.toLowerCase() !== 'bearer')
      throw new Error('Sign-in cancelled');
    const keys = await login.metadataService.getSigningKeys();
    const result = await verifiedQuickConnection(
      user.access_token,
      config,
      keys ?? [],
      user.profile.sub,
    );
    if (signal.aborted) throw new Error('Sign-in cancelled');
    return result;
  } finally {
    await login.removeUser();
    await login.clearStaleState();
  }
}

/** The popup returns its response to the opener; it never enters the normal app session. */
export async function completeMcpLogin(config: McpConnection) {
  const url = window.location.href;
  window.history.replaceState({}, '', MCP_CALLBACK_PATH);
  await manager(config).signinPopupCallback(url);
}
