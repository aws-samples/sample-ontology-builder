import { WebStorageStateStore } from 'oidc-client-ts';
import { createContext, useContext, useEffect, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { AuthProvider, useAuth } from 'react-oidc-context';
import { setAccessTokenSource } from '../lib/api';
import type { RuntimeConfig } from '../lib/config';

export type Session = { name: string; signOut?: () => void };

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
      void auth.signinRedirect();
    }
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
      onSigninCallback={() => window.history.replaceState({}, '', window.location.pathname)}
    >
      <CognitoSession config={config}>{children}</CognitoSession>
    </AuthProvider>
  );
}
