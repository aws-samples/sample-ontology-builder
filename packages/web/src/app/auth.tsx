import { WebStorageStateStore } from 'oidc-client-ts';
import { createContext, useContext, useEffect, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { AuthProvider, useAuth } from 'react-oidc-context';
import { setAccessTokenSource, setUnauthorizedHandler } from '../lib/api';
import type { RuntimeConfig } from '../lib/config';

export type Session = { name: string; signOut?: () => void };

/** Where the person was: kept across the hosted sign-in, so a link opens where it points. */
const here = () => window.location.pathname + window.location.search + window.location.hash;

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

  // Every page needs a user; start the hosted login instead of showing a login screen.
  useEffect(() => {
    if (!auth.isLoading && !auth.isAuthenticated && !auth.activeNavigator && !auth.error) {
      void auth.signinRedirect({ state: { returnTo: here() } });
    }
  }, [auth]);
  // A request refused for its sign-in (expired, revoked): sign in again, back to here.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      const last = Number(sessionStorage.getItem(AGAIN_KEY) ?? 0);
      if (Date.now() - last < AGAIN_AFTER_MS) return;
      sessionStorage.setItem(AGAIN_KEY, String(Date.now()));
      void auth.signinRedirect({ state: { returnTo: here() } });
    });
    return () => setUnauthorizedHandler(() => {});
  }, [auth]);

  if (auth.error) {
    return <p className="auth-status">{t('auth.failed', { message: auth.error.message })}</p>;
  }
  if (!auth.isAuthenticated) return <p className="auth-status">{t('auth.signingIn')}</p>;

  const profile = auth.user?.profile;
  const signOut = () => {
    void auth.removeUser();
    const logout = new URL('/logout', config.cognitoDomain);
    logout.searchParams.set('client_id', config.clientId);
    logout.searchParams.set('logout_uri', `${window.location.origin}/`);
    window.location.assign(logout);
  };
  return (
    <SessionContext.Provider
      value={{ name: String(profile?.['cognito:username'] ?? profile?.email ?? ''), signOut }}
    >
      {children}
    </SessionContext.Provider>
  );
}

export function AuthBoundary({ config, children }: { config: RuntimeConfig; children: ReactNode }) {
  if (config.auth === 'dev') {
    return (
      <SessionContext.Provider value={{ name: 'Developer' }}>{children}</SessionContext.Provider>
    );
  }
  return (
    <AuthProvider
      authority={`https://cognito-idp.${config.region}.amazonaws.com/${config.userPoolId}`}
      client_id={config.clientId}
      redirect_uri={`${window.location.origin}/`}
      scope="openid email profile"
      userStore={new WebStorageStateStore({ store: window.localStorage })}
      // Back where the sign-in began; the router, made after this, reads that address.
      onSigninCallback={(user) => window.history.replaceState({}, '', returnTo(user?.state))}
    >
      <CognitoSession config={config}>{children}</CognitoSession>
    </AuthProvider>
  );
}
