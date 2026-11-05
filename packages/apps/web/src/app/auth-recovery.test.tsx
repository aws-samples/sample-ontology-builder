import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { AuthBoundary } from './auth';
import { waitUntil } from '../test-wait';
import { request } from '../lib/api';

// The sign-in library, as this tab sees it: what useAuth says, and what AuthProvider is given.
const auth = {
  isLoading: false,
  isAuthenticated: false,
  activeNavigator: undefined as string | undefined,
  error: undefined as Error | undefined,
  user: undefined as unknown,
  signinRedirect: vi.fn(async () => {}),
  clearStaleState: vi.fn(async () => {}),
  removeUser: vi.fn(async () => {}),
  revokeTokens: vi.fn(async () => {}),
};
let given: { onSigninCallback?: (user: unknown) => void } = {};
vi.mock('react-oidc-context', () => ({
  useAuth: () => auth,
  AuthProvider: (props: { children: ReactNode; onSigninCallback?: (user: unknown) => void }) => {
    given = props;
    return props.children;
  },
}));

const cognito = {
  auth: 'cognito' as const,
  region: 'ap-northeast-2',
  userPoolId: 'pool',
  clientId: 'client-1',
  cognitoDomain: 'https://sign-in.example',
};

const page = () =>
  render(
    <AuthBoundary config={cognito}>
      <p>the app</p>
    </AuthBoundary>,
  );

beforeEach(() => {
  Object.assign(auth, {
    isLoading: false,
    isAuthenticated: false,
    activeNavigator: undefined,
    error: undefined,
    user: undefined,
  });
  for (const f of [auth.signinRedirect, auth.clearStaleState, auth.removeUser]) f.mockClear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
  window.history.replaceState({}, '', '/');
});

test('a sign-in answer opened again is begun afresh once, quietly, its answer taken off the address', async () => {
  window.history.replaceState({}, '', '/projects/p1?code=old&state=gone#ask');
  auth.error = new Error('No matching state found in storage');
  page();
  await waitUntil(() => expect(auth.signinRedirect).toHaveBeenCalledTimes(1));
  expect(window.location.search).toBe('');
  expect(auth.signinRedirect).toHaveBeenCalledWith({
    state: { returnTo: '/projects/p1#ask' },
    extraQueryParams: { lang: 'ko' },
  });
  expect(screen.getByText('로그인 중')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

test('stale again after its one retry, it is said, with a way to sign in again, and no loop', async () => {
  window.history.replaceState({}, '', '/?code=old&state=gone');
  auth.error = new Error('No matching state found in storage');
  const first = page();
  await waitUntil(() => expect(auth.signinRedirect).toHaveBeenCalledTimes(1));
  first.unmount();
  // Back from the hosted sign-in, and stale again.
  window.history.replaceState({}, '', '/?code=again&state=gone');
  page();
  expect(await screen.findByRole('alert')).toHaveTextContent(
    '로그인에 실패했습니다: No matching state found in storage',
  );
  expect(auth.signinRedirect).toHaveBeenCalledTimes(1);

  sessionStorage.setItem('oidc.user:x', '{}');
  await userEvent.click(screen.getByRole('button', { name: '다시 로그인' }));
  expect(auth.clearStaleState).toHaveBeenCalled();
  expect(auth.removeUser).toHaveBeenCalled();
  expect(sessionStorage.getItem('oidc.user:x')).toBeNull();
  expect(sessionStorage.getItem('knoria-signin-retried')).toBeNull();
  expect(window.location.search).toBe('');
  expect(auth.signinRedirect).toHaveBeenCalledTimes(2);
  expect(auth.signinRedirect).toHaveBeenLastCalledWith({
    state: { returnTo: '/' },
    extraQueryParams: { lang: 'ko' },
  });
});

test('any other sign-in failure is said with the way to sign in again, not retried', async () => {
  auth.error = new Error('Network down');
  page();
  expect(await screen.findByRole('alert')).toHaveTextContent('Network down');
  expect(screen.getByRole('button', { name: '다시 로그인' })).toBeInTheDocument();
  expect(auth.signinRedirect).not.toHaveBeenCalled();
});

test.each([
  ['an external address', { state: { returnTo: 'https://other.example/projects/p1' } }],
  ['a protocol-relative address', { state: { returnTo: '//other.example/projects/p1' } }],
  ['a path normalized to an authority', { state: { returnTo: '/a/..//other.example/p1' } }],
  ['a backslash authority', { state: { returnTo: '/\\other.example/projects/p1' } }],
  ['a control character', { state: { returnTo: '/\n/other.example/projects/p1' } }],
  ['a script URL', { state: { returnTo: 'javascript:alert(1)' } }],
  ['a relative address', { state: { returnTo: 'projects/p1' } }],
  ['a non-string destination', { state: { returnTo: {} } }],
  ['a non-object state', { state: '/projects/p1' }],
  ['missing state', {}],
  ['a missing user', undefined],
])('a completed sign-in opens the project list despite %s', (_name, user) => {
  window.history.replaceState({}, '', '/?code=fresh&state=s1#old-project');
  auth.isAuthenticated = true;
  auth.user = { profile: { email: 'a@example.com' } };
  page();
  expect(given.onSigninCallback).toBeDefined();
  given.onSigninCallback?.(user);
  expect(window.location.pathname + window.location.search + window.location.hash).toBe('/');
  expect(screen.getByText('the app')).toBeInTheDocument();
  expect(auth.signinRedirect).not.toHaveBeenCalled();
});

test('a 401 signs in again once and restores the open project, query and fragment', async () => {
  const address = '/projects/p1?open=knowledge#ask';
  window.history.replaceState({}, '', address);
  auth.isAuthenticated = true;
  auth.user = { profile: { email: 'a@example.com' }, access_token: 'expired' };
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ detail: 'Expired' }, { status: 401 })),
  );
  page();
  for (let attempt = 0; attempt < 2; attempt++) {
    await expect(request('/projects/p1')).rejects.toMatchObject({ status: 401 });
  }
  expect(auth.signinRedirect).toHaveBeenCalledExactlyOnceWith({
    state: { returnTo: address },
    extraQueryParams: { lang: 'ko' },
  });
  window.history.replaceState({}, '', '/?code=fresh&state=s1');
  given.onSigninCallback?.({ state: { returnTo: address } });
  expect(window.location.pathname + window.location.search + window.location.hash).toBe(address);
});

test('restoring an app address removes sign-in response parameters', () => {
  page();
  given.onSigninCallback?.({
    state: { returnTo: '/projects/p1?open=knowledge&code=old&state=s1&error=old#ask' },
  });
  expect(window.location.pathname + window.location.search + window.location.hash).toBe(
    '/projects/p1?open=knowledge#ask',
  );
});

test('an already authenticated project visit or refresh keeps its current address', () => {
  const address = '/projects/p1?open=knowledge#ask';
  window.history.replaceState({}, '', address);
  auth.isAuthenticated = true;
  auth.user = { profile: { email: 'a@example.com' } };
  for (let visit = 0; visit < 2; visit++) {
    const shown = page();
    expect(window.location.pathname + window.location.search + window.location.hash).toBe(address);
    expect(screen.getByText('the app')).toBeInTheDocument();
    expect(auth.signinRedirect).not.toHaveBeenCalled();
    shown.unmount();
  }
});
