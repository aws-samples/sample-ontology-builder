import { WebStorageStateStore } from 'oidc-client-ts';
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import i18n from '../i18n';
import { AuthProvider, useAuth } from 'react-oidc-context';
import { Button } from '../components/Button';
import { setAccessTokenSource, setUnauthorizedHandler } from '../lib/api';
import { EntryFrame, Landing } from './Landing';
import type { RuntimeConfig } from '../lib/config';

export type Session = { name: string; signOut?: () => void };

/**
 * Where the sign-in is kept: this tab only (sessionStorage), gone when the browser closes,
 * never in localStorage where a 30-day refresh token would outlive the session and every
 * tab and script on the origin could read it for weeks.
 */
export const tokenStore = () => new WebStorageStateStore({ store: window.sessionStorage });

/** A sign-in an earlier release kept in localStorage is removed, not read. */
export function clearKeptTokens(store: Storage = window.localStorage) {
  for (const key of Object.keys(store)) if (key.startsWith('oidc.')) store.removeItem(key);
}

type Leaving = {
  revokeTokens: (types?: ('access_token' | 'refresh_token')[]) => Promise<void>;
  removeUser: () => Promise<void>;
};

/**
 * Signing out ends the sign-in everywhere it lives: the refresh token is revoked at
 * Cognito (so a copy of it is worth nothing), the tab forgets the user and what was being
 * written, and the hosted sign-in's own session is ended. A revocation that fails does not
 * keep the person signed in here: the rest still happens.
 */
export async function signOutOf(
  auth: Leaving,
  config: Extract<RuntimeConfig, { auth: 'cognito' }>,
  go: (url: URL) => void = (url) => window.location.assign(url),
) {
  await auth.revokeTokens(['refresh_token']).catch(() => undefined);
  await auth.removeUser().catch(() => undefined);
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith('knoria-draft:')) sessionStorage.removeItem(key);
  }
  const logout = new URL('/logout', config.cognitoDomain);
  logout.searchParams.set('client_id', config.clientId);
  logout.searchParams.set('logout_uri', `${window.location.origin}/`);
  go(logout);
}

/** Where the person is: kept across a sign-in a page asked for, so that page opens again. */
const here = () => window.location.pathname + window.location.search + window.location.hash;

/** Whether this page was opened at its address: a link followed, or an address pasted or typed. */
function openedAtLink() {
  const [entry] = performance.getEntriesByType?.('navigation') ?? [];
  return (entry as PerformanceNavigationTiming | undefined)?.type === 'navigate';
}

/**
 * Where a sign-in the person begins themselves (the landing's button, "sign in again")
 * comes back to: the projects. Only a link into the app that this page was opened at is
 * kept, as the page it points to asked for the sign-in: a link to a project opens that
 * project. A page come back to (reloaded, or through the history: a tab restored, back
 * from the hosted sign-in) is only where the person last was, and is not kept.
 */
export function signInDestination(): string {
  return openedAtLink() ? here() : '/';
}

/**
 * What a sign-in is begun with: where to come back to, and the app's language for the
 * hosted sign-in (Managed Login reads `lang`), so it speaks as the app does.
 */
const signinArgs = (returnTo: string) => ({
  state: { returnTo },
  extraQueryParams: { lang: i18n.resolvedLanguage ?? 'ko' },
});

/**
 * An address to come back to after signing in, if it is one of this app's own: read as the
 * browser reads it (which drops tabs and turns backslashes into slashes), and kept only when
 * it stays on this origin, so the sign-in cannot be made to lead elsewhere.
 */
export function returnTo(state: unknown): string {
  const to = (state as { returnTo?: unknown } | null)?.returnTo;
  if (typeof to !== 'string' || !to.startsWith('/')) return '/';
  try {
    const url = new URL(to, window.location.origin);
    return url.origin === window.location.origin ? url.pathname + url.search + url.hash : '/';
  } catch {
    return '/';
  }
}

// A sign-in begun again for a refused request within this long is not begun again: the
// API refusing a fresh sign-in is a fault to show, not a reason to loop through the login.
const AGAIN_AFTER_MS = 30_000;
const AGAIN_KEY = 'knoria-signin-again';

// A sign-in that came back stale is begun again once in the tab; the same again is said.
const RETRIED_KEY = 'knoria-signin-retried';
// What the hosted sign-in puts on the address it comes back to.
const CALLBACK = ['code', 'state', 'error', 'error_description', 'session_state', 'iss'];

/**
 * A sign-in that failed as it came back stale: the address still has the hosted sign-in's
 * answer, and the sign-in it answers is not this tab's (an address opened again from the
 * history or pasted, a sign-in begun in another tab) or was already used.
 */
export function cameBackStale(error: Error, search: string): boolean {
  const query = new URLSearchParams(search);
  if (!query.has('code') && !query.has('state')) return false;
  const code = (error as { error?: unknown }).error;
  return code === 'invalid_grant' || /no matching state|invalid_grant/i.test(error.message);
}

/** The hosted sign-in's answer taken off the address, the rest of it kept. */
export function leaveCallback() {
  const url = new URL(window.location.href);
  for (const key of CALLBACK) url.searchParams.delete(key);
  window.history.replaceState({}, '', url.pathname + url.search + url.hash);
}

type SigningIn = {
  clearStaleState: () => Promise<void>;
  removeUser: () => Promise<void>;
  signinRedirect: (args?: {
    state?: unknown;
    extraQueryParams?: Record<string, string>;
  }) => Promise<void>;
};

/**
 * Signing in afresh, from a sign-in that failed: what the tab kept of it (a sign-in begun,
 * a user, the one retry) is forgotten, the answer taken off the address, and the hosted
 * sign-in begun again, back to here.
 */
export async function signInAgain(auth: SigningIn) {
  sessionStorage.removeItem(RETRIED_KEY);
  await auth.clearStaleState().catch(() => undefined);
  await auth.removeUser().catch(() => undefined);
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith('oidc.')) sessionStorage.removeItem(key);
  }
  leaveCallback();
  await auth.signinRedirect(signinArgs(signInDestination()));
}

export const SessionContext = createContext<Session>({ name: '' });
export const useSession = () => useContext(SessionContext);

function CognitoSession({
  config,
  children,
}: {
  config: Extract<RuntimeConfig, { auth: 'cognito' }>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const auth = useAuth();
  // Registered during render, not in an effect: child queries start before parent effects run.
  setAccessTokenSource(() => auth.user?.access_token);

  // Signed out, the landing says what Knoria is; its button begins the hosted sign-in,
  // back to the projects, or to the link the page was opened at (signInDestination).
  const [starting, setStarting] = useState(false);
  const signIn = () => {
    setStarting(true);
    auth.signinRedirect(signinArgs(signInDestination())).catch(() => setStarting(false));
  };
  // A request refused for its sign-in (expired, revoked): the page open asked for it, so
  // the sign-in comes back to it.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      const last = Number(sessionStorage.getItem(AGAIN_KEY) ?? 0);
      if (Date.now() - last < AGAIN_AFTER_MS) return;
      sessionStorage.setItem(AGAIN_KEY, String(Date.now()));
      void auth.signinRedirect(signinArgs(here()));
    });
    return () => setUnauthorizedHandler(() => {});
  }, [auth]);

  // Stale, it is begun again once, quietly; the address's answer taken off first. While
  // that sign-in is on its way (activeNavigator), it is not said to have failed.
  const stale =
    Boolean(auth.error) &&
    cameBackStale(auth.error!, window.location.search) &&
    !sessionStorage.getItem(RETRIED_KEY);
  useEffect(() => {
    if (!stale) return;
    sessionStorage.setItem(RETRIED_KEY, String(Date.now()));
    leaveCallback();
    void auth.signinRedirect(signinArgs(here()));
  }, [stale, auth]);
  useEffect(() => {
    if (auth.isAuthenticated) sessionStorage.removeItem(RETRIED_KEY);
  }, [auth.isAuthenticated]);

  if (auth.error && !stale && !auth.activeNavigator) {
    return (
      <EntryFrame>
        <p className="entry-status" role="alert">
          {t('auth.failed', { message: auth.error.message })}
        </p>
        <Button variant="secondary" onClick={() => void signInAgain(auth)}>
          {t('auth.again')}
        </Button>
      </EntryFrame>
    );
  }
  // The sign-in being read (from this tab, or back from the hosted sign-in), or begun
  // again quietly after a stale one: the mark draws while it is.
  if (auth.isLoading || stale || (auth.activeNavigator && !starting)) {
    return (
      <EntryFrame drawing>
        <p className="entry-status" role="status">
          {t('auth.signingIn')}
        </p>
      </EntryFrame>
    );
  }
  if (!auth.isAuthenticated) {
    return <Landing busy={starting || Boolean(auth.activeNavigator)} onSignIn={signIn} />;
  }

  const profile = auth.user?.profile;
  const signOut = () => void signOutOf(auth, config);
  return (
    <SessionContext.Provider
      value={{ name: String(profile?.['cognito:username'] ?? profile?.email ?? ''), signOut }}
    >
      {children}
    </SessionContext.Provider>
  );
}

/**
 * How the app signs in with Cognito. The sign-in begun (its state, kept while the person is
 * at the hosted sign-in) lives in this tab's sessionStorage like the sign-in itself: left
 * to the library it is localStorage, under the `oidc.` prefix clearKeptTokens removes at
 * every load, so it was gone by the time the hosted sign-in came back and no new sign-in
 * could finish ("No matching state found in storage").
 */
export const oidcSettings = (config: Extract<RuntimeConfig, { auth: 'cognito' }>) => ({
  authority: `https://cognito-idp.${config.region}.amazonaws.com/${config.userPoolId}`,
  client_id: config.clientId,
  redirect_uri: `${window.location.origin}/`,
  scope: 'openid email profile',
  userStore: tokenStore(),
  stateStore: tokenStore(),
  // Cognito's discovery document does not name its revocation endpoint.
  metadataSeed: { revocation_endpoint: `${config.cognitoDomain}/oauth2/revoke` },
  revokeTokenTypes: ['refresh_token' as const],
});

export function AuthBoundary({ config, children }: { config: RuntimeConfig; children: ReactNode }) {
  if (config.auth === 'dev') {
    return (
      <SessionContext.Provider value={{ name: 'Developer' }}>{children}</SessionContext.Provider>
    );
  }
  return (
    <AuthProvider
      {...oidcSettings(config)}
      // Back where the sign-in began; the router, made after this, reads that address.
      onSigninCallback={(user) => window.history.replaceState({}, '', returnTo(user?.state))}
    >
      <CognitoSession config={config}>{children}</CognitoSession>
    </AuthProvider>
  );
}
