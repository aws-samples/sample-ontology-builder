import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { AuthBoundary } from './auth';

// Signed out, a visitor is shown what Knoria is before the hosted sign-in, never sent
// there unasked; the button begins it, back to the address that was opened.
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
afterEach(() => window.history.replaceState({}, '', '/'));

test('signed out, the landing is shown and nothing is begun until it is asked', () => {
  page();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('데이터를 지식으로');
  expect(screen.queryByText('the app')).toBeNull();
  expect(auth.signinRedirect).not.toHaveBeenCalled();
});

test('its button begins the hosted sign-in, back to the address that was opened', async () => {
  window.history.replaceState({}, '', '/projects/p1?open=knowledge#ask');
  page();
  await userEvent.click(screen.getByRole('button', { name: /로그인하고 시작하기/ }));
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
