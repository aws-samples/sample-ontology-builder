import { Cable } from 'lucide-react';
import { useId, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { CopyButton } from '../../components/CopyButton';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { TabList, panelId, tabId } from '../../components/Tabs';
import {
  claudeMcpCommand,
  mcpCallbackPort,
  codexMcpCommand,
  codexMcpLoginCommand,
  quickMcpLoginCommand,
  mcpConnection,
  type McpConnection,
} from '../../lib/mcp-connection';
import './mcp-connect.css';
import { QuickConnect } from './QuickConnect';
import { McpAccessScope } from './McpAccessScope';

const APPS = ['claude', 'quick', 'codex'] as const;
const NAMES = { claude: 'Claude', quick: 'Amazon Quick', codex: 'Codex' };
const CLAUDE_CALLBACK = 'https://claude.ai/api/mcp/auth_callback';

export function McpConnect({ projectId }: { projectId: string }) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const [app, setApp] = useState<(typeof APPS)[number]>('claude');
  const id = useId();
  const baseConfig = mcpConnection();
  const [config, setConfig] = useState<McpConnection | null>(null);
  const close = () => {
    setOpen(false);
    setConfig(null);
  };
  const copy = (text: string, label: string = t('mcp.copy'), copied: string = t('desk.copied')) => (
    <CopyButton
      key={text}
      text={text}
      said={{ copy: label, copied, failed: t('desk.copyFailed') }}
    />
  );
  const field = (label: string, value: string) => (
    <div className="mcp-copy-field">
      <div>
        <span>{label}</span>
        {copy(value, t('mcp.copyField', { field: label }))}
      </div>
      <code>{value}</code>
    </div>
  );
  const callbackReady = config && app !== 'codex' && Boolean(mcpCallbackPort(config));
  return (
    <>
      <Button
        variant="secondary"
        className="header-mcp-connect"
        title={t('mcp.open')}
        aria-label={t('mcp.open')}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
      >
        <Cable size={17} aria-hidden="true" />
        <span>{t('mcp.open')}</span>
      </Button>
      {createPortal(
        <Dialog open={open} onClose={close} title={t('mcp.title')} className="mcp-connect-dialog">
          <div className="mcp-connect-content" onKeyDown={(event) => event.stopPropagation()}>
            <p className="mcp-connect-intro">{t('mcp.intro')}</p>
            {baseConfig && (
              <McpAccessScope projectId={projectId} config={baseConfig} onPrepared={setConfig} />
            )}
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
              {!baseConfig ? (
                <p className="mcp-setup-note" role="status">
                  {t('mcp.unavailable')}
                </p>
              ) : config ? (
                <>
                  <p>
                    {t(app === 'claude' ? 'mcp.claude.codeInstruction' : `mcp.${app}.instruction`)}
                  </p>
                  {!callbackReady && app !== 'quick' && (
                    <p className="mcp-setup-note" role="status">
                      {t(app === 'claude' ? 'mcp.claude.codeSetup' : `mcp.${app}.setup`)}
                    </p>
                  )}
                  {app === 'claude' ? (
                    <>
                      <div className="mcp-copy-field">
                        <div>
                          <span>Claude Code</span>
                          {copy(claudeMcpCommand(config), t('mcp.claude.copyCommand'))}
                        </div>
                        <pre>{claudeMcpCommand(config)}</pre>
                      </div>
                      <details className="mcp-advanced">
                        <summary>{t('mcp.claude.webTitle')}</summary>
                        <p>{t('mcp.claude.instruction')}</p>
                        {!config.callbackUrls.includes(CLAUDE_CALLBACK) && (
                          <p className="mcp-setup-note" role="status">
                            {t('mcp.claude.setup')}
                          </p>
                        )}
                        {field(t('mcp.url'), config.url)}
                        {field('OAuth Client ID', config.clientId)}
                        {field(t('mcp.callback'), CLAUDE_CALLBACK)}
                      </details>
                    </>
                  ) : app === 'codex' ? (
                    <>
                      <div className="mcp-copy-field">
                        <div>
                          <span>Codex</span>
                          {copy(codexMcpCommand(config), t('mcp.codex.copyCommand'))}
                        </div>
                        <pre>{codexMcpCommand(config)}</pre>
                      </div>
                    </>
                  ) : (
                    <QuickConnect key={config.clientId} config={config} />
                  )}
                  {app === 'quick' && <p className="mcp-setup-note">{t('mcp.quick.expiry')}</p>}
                  <details className="mcp-advanced">
                    <summary>{t('mcp.advanced')}</summary>
                    {field('Authorization server', config.issuer)}
                    {field('OAuth scope', config.scope)}
                    {app === 'quick' && field(t('mcp.url'), config.url)}
                    {app === 'quick' && field('OAuth Client ID', config.clientId)}
                    {app === 'codex' && field(t('mcp.codex.login'), codexMcpLoginCommand(config))}
                    {app === 'claude' &&
                      mcpCallbackPort(config) &&
                      field(
                        t('mcp.callback'),
                        `http://localhost:${mcpCallbackPort(config)}/callback`,
                      )}
                    {app === 'quick' && <p>{t('mcp.quick.callback')}</p>}
                    {app === 'quick' &&
                      field(t('mcp.quick.terminalAlternative'), quickMcpLoginCommand(config))}
                    <p>{t('mcp.publicClient')}</p>
                  </details>
                  <p className="mcp-signin-note">{t('mcp.signin')}</p>
                </>
              ) : null}
            </section>
            <div className="mcp-project-prompt">
              <span>{t('mcp.start')}</span>
              <p>{t('mcp.prompt', { projectId: config?.projectIds?.[0] ?? projectId })}</p>
              {copy(
                t('mcp.prompt', { projectId: config?.projectIds?.[0] ?? projectId }),
                t('mcp.copyPrompt'),
              )}
            </div>
          </div>
        </Dialog>,
        document.body,
      )}
    </>
  );
}
