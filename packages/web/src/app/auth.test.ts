import { expect, test } from 'vitest';
import { clearKeptTokens, returnTo, signOutOf, tokenStore } from './auth';

test('the sign-in comes back to the address it began at, query and hash included', () => {
  for (const to of ['/', '/projects/p1', '/projects/p1?open=knowledge&version=3#q2']) {
    expect(returnTo({ returnTo: to }), to).toBe(to);
  }
});

test('the sign-in never leads to another origin, however the address is written', () => {
  for (const to of [
    '//evil.example/x',
    '/\\evil.example/x',
    '/\t/evil.example/x',
    '/\n/evil.example',
    '\\\\evil.example',
    'https://evil.example/',
    'javascript:alert(1)',
    'projects/p1',
    '',
  ]) {
    expect(returnTo({ returnTo: to }), JSON.stringify(to)).toBe('/');
  }
  for (const state of [undefined, null, {}, { returnTo: 42 }, 'x']) {
    expect(returnTo(state)).toBe('/');
  }
});

const cognito = {
  auth: 'cognito' as const,
  region: 'ap-northeast-2',
  userPoolId: 'pool',
  clientId: 'client-1',
  cognitoDomain: 'https://sign-in.example',
};

test('signing out revokes the refresh token first, then forgets the user and the drafts', async () => {
  const done: string[] = [];
  sessionStorage.setItem('knoria-draft:p1:c1', 'half a question');
  sessionStorage.setItem('other', 'kept');
  const gone: URL[] = [];
  await signOutOf(
    {
      revokeTokens: async (types) => void done.push(`revoke ${types?.join(',')}`),
      removeUser: async () => void done.push('remove'),
    },
    cognito,
    (url) => gone.push(url),
  );
  expect(done).toEqual(['revoke refresh_token', 'remove']);
  expect(sessionStorage.getItem('knoria-draft:p1:c1')).toBeNull();
  expect(sessionStorage.getItem('other')).toBe('kept');
  expect(gone[0].origin + gone[0].pathname).toBe('https://sign-in.example/logout');
  expect(gone[0].searchParams.get('client_id')).toBe('client-1');
});

test('a revocation that fails still signs the person out here', async () => {
  const done: string[] = [];
  const gone: URL[] = [];
  await signOutOf(
    {
      revokeTokens: async () => {
        throw new Error('network');
      },
      removeUser: async () => void done.push('remove'),
    },
    cognito,
    (url) => gone.push(url),
  );
  expect(done).toEqual(['remove']);
  expect(gone).toHaveLength(1);
});

test('the sign-in is kept for the tab only, and one an earlier release kept is removed', async () => {
  await tokenStore().set('user:probe', 'token');
  expect(sessionStorage.getItem('oidc.user:probe')).toBe('token');
  expect(localStorage.getItem('oidc.user:probe')).toBeNull();
  sessionStorage.removeItem('oidc.user:probe');
  localStorage.setItem('oidc.user:https://idp:client-1', '{"refresh_token":"old"}');
  localStorage.setItem('knoria-steward-browser', 'b1');
  clearKeptTokens();
  expect(localStorage.getItem('oidc.user:https://idp:client-1')).toBeNull();
  expect(localStorage.getItem('knoria-steward-browser')).toBe('b1');
});
