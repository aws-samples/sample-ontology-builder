import { useEffect, useRef, useState } from 'react';
import { Check, Copy, Loader2, LogIn } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { locale } from '../../i18n';
import type { McpConnection } from '../../lib/mcp-connection';
import {
  browserMcpCallback,
  loginForQuick,
  type QuickConnection,
} from '../../lib/mcp-browser-login';

export function QuickConnect({
  config,
  onConnected,
}: {
  config: McpConnection;
  onConnected?: () => void;
}) {
  const { t } = useTranslation('project');
  const [ready, setReady] = useState<QuickConnection | null>(null);
  const [pending, setPending] = useState(false);
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const attempt = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      attempt.current?.abort();
      attempt.current = null;
    },
    [],
  );
  useEffect(() => {
    if (!ready) return;
    const timer = setTimeout(
      () => {
        setReady(null);
        setCopied(false);
      },
      Math.max(0, ready.expiresAt - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [ready]);
  const copy = async (value: QuickConnection) => {
    if (value.expiresAt <= Date.now()) {
      setReady(null);
      setCopied(false);
      return;
    }
    try {
      await navigator.clipboard.writeText(value.json);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  const start = async () => {
    if (pending) return;
    setFailed(false);
    if (ready && ready.expiresAt > Date.now()) {
      await copy(ready);
      return;
    }
    setPending(true);
    setCopied(false);
    const controller = new AbortController();
    attempt.current = controller;
    try {
      const value = await loginForQuick(config, controller.signal);
      if (attempt.current !== controller) return;
      setReady(value);
      onConnected?.();
      window.focus();
      await copy(value);
    } catch {
      if (attempt.current === controller) setFailed(true);
    } finally {
      if (attempt.current === controller) {
        attempt.current = null;
        setPending(false);
      }
    }
  };
  const available = Boolean(browserMcpCallback(config));
  const Icon = pending ? Loader2 : copied ? Check : ready ? Copy : LogIn;
  return (
    <div className="mcp-quick-connect">
      <Button onClick={() => void start()} disabled={pending || !available}>
        <Icon size={16} aria-hidden="true" className={pending ? 'spin' : undefined} />
        {t(pending ? 'mcp.quick.signingIn' : ready ? 'mcp.quick.copyJson' : 'mcp.quick.signInCopy')}
      </Button>
      {!available && <p className="mcp-setup-note">{t('mcp.quick.webSetup')}</p>}
      {failed && (
        <p className="form-error" role="alert">
          {t('mcp.quick.loginFailed')}
        </p>
      )}
      {ready && (
        <div className="mcp-quick-ready" role="status">
          <strong>{t(copied ? 'mcp.quick.jsonCopied' : 'mcp.quick.jsonReady')}</strong>
          <p>{t('mcp.quick.pasteJson')}</p>
          <small>
            {t('mcp.quick.validUntil', {
              time: new Intl.DateTimeFormat(locale(), {
                hour: '2-digit',
                minute: '2-digit',
              }).format(ready.expiresAt),
            })}
          </small>
        </div>
      )}
    </div>
  );
}
