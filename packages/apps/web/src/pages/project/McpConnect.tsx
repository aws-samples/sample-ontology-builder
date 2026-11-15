import { Cable } from 'lucide-react';
import { useId, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { Button } from '../../components/Button';
import { CopyButton } from '../../components/CopyButton';
import { Dialog } from '../../components/Dialog';
import { TabList, panelId, tabId } from '../../components/Tabs';
import { claudeMcpCommand, codexMcpCommand, mcpConnection } from '../../lib/mcp-connection';
import { QuickConnect } from './QuickConnect';
import { ScopedConnections } from './ScopedConnections';
import './mcp-connect.css';

const APPS = ['claude', 'quick', 'codex'] as const;
const NAMES = { claude: 'Claude', quick: 'Amazon Quick', codex: 'Codex' };

export function McpConnect({ projectId }: { projectId: string }) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const [app, setApp] = useState<(typeof APPS)[number]>('claude');
  const [connectionsOpen, setConnectionsOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const [quickRevision, setQuickRevision] = useState(0);
  const id = useId();
  const configured = mcpConnection();
  const config = configured?.scope === 'mcp:access' ? configured : undefined;
  const copy = (text: string, label: string) => (
    <CopyButton
      key={text}
      text={text}
      said={{ copy: label, copied: t('desk.copied'), failed: t('desk.copyFailed') }}
    />
  );
  return (
    <>
      <Button
        variant="secondary"
        className="header-mcp-connect"
        aria-label={t('mcp.open')}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => {
          // A hint only; the authorization server rechecks membership and asks for consent.
          document.cookie = `__Host-knoria-project-context=${encodeURIComponent(projectId)}; Path=/; Secure; SameSite=Lax; Max-Age=600`;
          document.cookie = `__Host-knoria-language=${locale()}; Path=/; Secure; SameSite=Lax; Max-Age=600`;
          setOpen(true);
        }}
      >
        <Cable size={17} aria-hidden="true" />
        <span>{t('mcp.open')}</span>
      </Button>
      {createPortal(
        <Dialog
          open={open}
          onClose={() => setOpen(false)}
          title={t('mcp.title')}
          className="mcp-connect-dialog"
        >
          <div className="mcp-connect-content" onKeyDown={(event) => event.stopPropagation()}>
            <p className="mcp-connect-intro">{t('mcp.oauth.intro')}</p>
            <TabList
              tabs={APPS}
              value={app}
              onChange={setApp}
              idBase={id}
              label={t('mcp.choose')}
              className="mcp-app-tabs"
              render={(key) => NAMES[key]}
            />
            <section
              role="tabpanel"
              id={panelId(id, app)}
              aria-labelledby={tabId(id, app)}
              className="mcp-app-panel"
            >
              {!config ? (
                <p role="status">{t('mcp.unavailable')}</p>
              ) : app === 'quick' ? (
                <>
                  <QuickConnect
                    key={quickRevision}
                    config={config}
                    onConnected={() => setRevision((value) => value + 1)}
                  />
                  <p className="mcp-setup-note">{t('mcp.oauth.quickLimit')}</p>
                </>
              ) : (
                <>
                  <p>{t('mcp.oauth.command')}</p>
                  <div className="mcp-copy-field">
                    <div>
                      <span>{NAMES[app]}</span>
                      {copy(
                        app === 'claude' ? claudeMcpCommand(config) : codexMcpCommand(config),
                        t(`mcp.${app}.copyCommand`),
                      )}
                    </div>
                    <pre>
                      {app === 'claude' ? claudeMcpCommand(config) : codexMcpCommand(config)}
                    </pre>
                  </div>
                  <details className="mcp-advanced">
                    <summary>{t('mcp.oauth.otherApps')}</summary>
                    <p>{t('mcp.oauth.urlInstruction')}</p>
                    <div className="mcp-copy-field">
                      <code>{config.url}</code>
                      {copy(config.url, t('mcp.copy'))}
                    </div>
                  </details>
                </>
              )}
            </section>
            {config && (
              <ScopedConnections
                revision={revision}
                open={connectionsOpen}
                onToggle={setConnectionsOpen}
                onRevoked={() => setQuickRevision((value) => value + 1)}
              />
            )}
            <a href="/connections">{t('mcp.oauth.manage')}</a>
          </div>
        </Dialog>,
        document.body,
      )}
    </>
  );
}
