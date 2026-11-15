import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ScopedConnections } from './ScopedConnections';
import './mcp-connect.css';

export function McpConnectionsPage() {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(true);
  return (
    <section className="mcp-connections-page">
      <h1>{t('mcp.oauth.manage')}</h1>
      <p>{t('mcp.oauth.manageHint')}</p>
      <ScopedConnections revision={0} open={open} onToggle={setOpen} onRevoked={() => {}} />
    </section>
  );
}
