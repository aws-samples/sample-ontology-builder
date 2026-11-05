import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { signInAgain as refusedForSignIn } from '../lib/api';
import { AuthBoundary } from './auth';

// Signed out, a visitor is shown what Knoria is before the hosted sign-in, never sent
// there unasked; the button begins it and preserves the app address they opened.
const auth = {
  isLoading: false,
  isAuthenticated: false,
  activeNavigator: undefined as string | undefined,
  error: undefined as Error | undefined,
  user: undefined as unknown,
  signinRedirect: vi.fn<(args?: { state?: unknown; extraQueryParams?: unknown }) => Promise<void>>(
    async () => {},
  ),
  clearStaleState: vi.fn(async () => {}),
  removeUser: vi.fn(async () => {}),
  revokeTokens: vi.fn(async () => {}),
};
vi.mock('react-oidc-context', () => ({
  useAuth: () => auth,
  AuthProvider: (props: { children: ReactNode }) => props.children,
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
  auth.signinRedirect.mockClear();
});
afterEach(() => {
  window.history.replaceState({}, '', '/');
  sessionStorage.clear();
  vi.restoreAllMocks();
});

/** How this page was reached, as the browser's navigation timing says. */
const reached = (type: NavigationTimingType) =>
  vi
    .spyOn(performance, 'getEntriesByType')
    .mockReturnValue([{ type } as PerformanceNavigationTiming]);
const signIn = () => userEvent.click(screen.getByRole('button', { name: /로그인하고 시작하기/ }));
const cameBackTo = () =>
  (auth.signinRedirect.mock.calls.at(-1)?.[0]?.state as { returnTo: string }).returnTo;

test('signed out, the landing is shown and nothing is begun until it is asked', () => {
  page();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('데이터를 지식으로');
  expect(screen.queryByText('the app')).toBeNull();
  expect(auth.signinRedirect).not.toHaveBeenCalled();
});

test('opened at a project link, its button begins the hosted sign-in and preserves the full address', async () => {
  reached('navigate');
  window.history.replaceState({}, '', '/projects/p1?open=knowledge#ask');
  page();
  await signIn();
  expect(auth.signinRedirect).toHaveBeenCalledWith({
    state: { returnTo: '/projects/p1?open=knowledge#ask' },
    // The hosted sign-in in the app's language.
    extraQueryParams: { lang: 'ko' },
  });
  // On its way: said, and not begun twice.
  expect(screen.getByRole('button', { name: /로그인 화면으로 가는 중/ })).toBeDisabled();
});

test('while the sign-in is read, the same frame says so instead of the landing', () => {
  auth.isLoading = true;
  page();
  expect(screen.getByRole('status')).toHaveTextContent('로그인 중');
  expect(screen.queryByRole('button', { name: /로그인하고 시작하기/ })).toBeNull();
});

test('signed in, the app is shown', () => {
  auth.isAuthenticated = true;
  auth.user = { profile: { email: 'a@example.com' } };
  page();
  expect(screen.getByText('the app')).toBeInTheDocument();
});

test('a fresh sign-in from the landing at the start comes back to the projects', async () => {
  reached('navigate');
  page();
  await signIn();
  expect(cameBackTo()).toBe('/');
});

test('a reloaded or revisited page keeps its address through sign-in', async () => {
  const address = '/projects/p1?open=knowledge';
  window.history.replaceState({}, '', address);
  for (const type of ['reload', 'back_forward'] as const) {
    reached(type);
    const shown = page();
    await signIn();
    expect(cameBackTo()).toBe(address);
    shown.unmount();
  }
  // A browser need not report how the page was reached to preserve its address.
  vi.spyOn(performance, 'getEntriesByType').mockReturnValue([]);
  page();
  await signIn();
  expect(cameBackTo()).toBe(address);
});

test('a request refused for its sign-in preserves the project, without a redirect loop', () => {
  reached('reload');
  window.history.replaceState({}, '', '/projects/p1?open=knowledge');
  auth.isAuthenticated = true;
  auth.user = { profile: { email: 'a@example.com' } };
  page();
  // What a request refused for its sign-in calls (lib/api.ts).
  refusedForSignIn();
  expect(cameBackTo()).toBe('/projects/p1?open=knowledge');
  refusedForSignIn();
  expect(auth.signinRedirect).toHaveBeenCalledTimes(1);
});
