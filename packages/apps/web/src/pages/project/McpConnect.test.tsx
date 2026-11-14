import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { claudeMcpCommand, codexMcpCommand, setMcpConnection } from '../../lib/mcp-connection';
import { McpConnect } from './McpConnect';

const config = {
  url: 'https://knoria.example/api/mcp',
  clientId: 'public-client',
  issuer: 'https://cognito-idp.example/pool',
  scope: 'knoria/access',
  callbackUrls: ['http://localhost:8765/callback', `${window.location.origin}/mcp/callback`],
};
afterEach(() => {
  setMcpConnection(undefined);
  vi.restoreAllMocks();
});

test('app tabs copy actual connection settings and keep registration requirements visible', async () => {
  setMcpConnection(config);
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  render(<McpConnect projectId="project-123" />);
  await user.click(screen.getByRole('button', { name: '앱에 연결' }));
  const dialog = screen.getByRole('dialog', { name: '다른 앱에서 Knoria 사용' });
  expect(within(dialog).getByRole('radio', { name: '현재 프로젝트만' })).toBeChecked();
  await user.click(within(dialog).getByRole('radio', { name: '전체 프로젝트' }));
  await user.click(within(dialog).getByRole('button', { name: '연결 명령어 복사' }));
  expect(write).toHaveBeenLastCalledWith(claudeMcpCommand(config));
  expect(within(dialog).queryByText(/Claude Code가 받을 로컬 로그인 콜백/)).toBeNull();
  await user.click(within(dialog).getByText('Claude 웹·데스크톱에서 연결'));
  expect(within(dialog).getByRole('tabpanel')).toHaveTextContent(
    'Claude의 로그인 콜백이 아직 등록되지 않았습니다',
  );
  await user.click(within(dialog).getByRole('button', { name: 'MCP 서버 URL 복사' }));
  expect(write).toHaveBeenLastCalledWith(config.url);
  await user.click(within(dialog).getByRole('tab', { name: 'Amazon Quick' }));
  expect(within(dialog).getByRole('button', { name: '로그인하고 JSON 복사' })).toBeEnabled();
  expect(within(dialog).queryByRole('button', { name: '터미널 명령어 복사' })).toBeNull();
  await user.click(within(dialog).getByRole('tab', { name: 'Codex' }));
  expect(within(dialog).getByRole('tabpanel')).not.toHaveTextContent('config.toml');
  await user.click(within(dialog).getByRole('button', { name: '연결 명령어 복사' }));
  expect(write).toHaveBeenLastCalledWith(codexMcpCommand(config));
  await user.click(within(dialog).getByRole('button', { name: '시작 문구 복사' }));
  expect(write.mock.calls.at(-1)?.[0]).toContain('project-123');
});

test('clipboard failure is reported and an unconfigured deployment never invents an endpoint', async () => {
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'));
  render(<McpConnect projectId="p" />);
  await user.click(screen.getByRole('button', { name: '앱에 연결' }));
  expect(screen.getByRole('tabpanel')).toHaveTextContent(
    '외부 MCP 연결 정보가 아직 설정되지 않았습니다',
  );
  expect(screen.queryByRole('button', { name: 'MCP 서버 URL 복사' })).toBeNull();
  await user.click(screen.getByRole('button', { name: '시작 문구 복사' }));
  expect(screen.getByRole('button', { name: /복사.*못|복사.*실패/ })).toBeInTheDocument();
});
