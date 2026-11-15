import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { claudeMcpCommand, codexMcpCommand, setMcpConnection } from '../../lib/mcp-connection';
import { McpConnect } from './McpConnect';

const config = {
  url: 'https://knoria.example/api/mcp',
  clientId: 'knoria-quick',
  issuer: 'https://knoria.example',
  scope: 'mcp:access',
  callbackUrls: [`${window.location.origin}/mcp/callback`],
};
afterEach(() => {
  setMcpConnection(undefined);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test('copy starts OAuth in the external app without preparing a Cognito client', async () => {
  setMcpConnection(config);
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ connections: [], count: 0, limit: 50 })),
  );
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  render(<McpConnect projectId="project-123" />);
  await user.click(screen.getByRole('button', { name: '앱에 연결' }));
  expect(screen.queryByRole('radio')).toBeNull();
  await user.click(screen.getByRole('button', { name: '연결 명령어 복사' }));
  expect(write).toHaveBeenLastCalledWith(claudeMcpCommand(config));
  await user.click(screen.getByRole('tab', { name: 'Codex' }));
  await user.click(screen.getByRole('button', { name: '연결 명령어 복사' }));
  expect(write).toHaveBeenLastCalledWith(codexMcpCommand(config));
  expect(codexMcpCommand(config)).not.toContain('--oauth-client-id');
  await user.click(screen.getByRole('tab', { name: 'Amazon Quick' }));
  expect(screen.getByRole('button', { name: '로그인하고 JSON 복사' })).toBeInTheDocument();
  expect(screen.getByText(/자동 갱신되지 않습니다/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '내 앱 연결 관리' })).toHaveAttribute(
    'href',
    '/connections',
  );
});

test('missing or legacy connection metadata does not offer an unusable command', async () => {
  setMcpConnection({ ...config, scope: 'legacy/access' });
  const user = userEvent.setup();
  render(<McpConnect projectId="project-123" />);
  await user.click(screen.getByRole('button', { name: '앱에 연결' }));
  expect(screen.getByRole('tabpanel')).toHaveTextContent(
    '외부 MCP 연결 정보가 아직 설정되지 않았습니다',
  );
  expect(screen.queryByRole('button', { name: '연결 명령어 복사' })).toBeNull();
});
