import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { loginForQuick } from '../../lib/mcp-browser-login';
import { QuickConnect } from './QuickConnect';

vi.mock('../../lib/mcp-browser-login', async (original) => ({
  ...(await original<typeof import('../../lib/mcp-browser-login')>()),
  loginForQuick: vi.fn(),
}));
const config = {
  url: 'https://knoria.example/api/mcp',
  issuer: 'https://issuer.example',
  clientId: 'mcp-client',
  scope: 'knoria/access',
  callbackUrls: [`${window.location.origin}/mcp/callback`],
};
const connection = {
  json: '{"private":"test-token-never-rendered"}',
  expiresAt: Date.now() + 600_000,
};
afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(loginForQuick).mockReset();
});

test('sign in once, automatically copy, and copy again without exposing the token on screen', async () => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  vi.spyOn(window, 'focus').mockImplementation(() => {});
  vi.mocked(loginForQuick).mockResolvedValue(connection);
  const { container } = render(<QuickConnect config={config} />);
  await user.click(screen.getByRole('button', { name: '로그인하고 JSON 복사' }));
  expect(await screen.findByText('Quick용 JSON을 복사했습니다')).toBeVisible();
  expect(write).toHaveBeenCalledWith(connection.json);
  expect(container).not.toHaveTextContent('test-token-never-rendered');
  await user.click(screen.getByRole('button', { name: 'Quick JSON 다시 복사' }));
  expect(write).toHaveBeenCalledTimes(2);
  expect(loginForQuick).toHaveBeenCalledOnce();
});

test('clipboard refusal keeps the authenticated JSON available for an explicit copy click', async () => {
  const user = userEvent.setup();
  vi.spyOn(window, 'focus').mockImplementation(() => {});
  const write = vi
    .spyOn(navigator.clipboard, 'writeText')
    .mockRejectedValueOnce(new Error('denied'));
  vi.mocked(loginForQuick).mockResolvedValue(connection);
  render(<QuickConnect config={config} />);
  await user.click(screen.getByRole('button', { name: '로그인하고 JSON 복사' }));
  expect(await screen.findByText('로그인 완료 · JSON 복사 버튼을 눌러주세요')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Quick JSON 다시 복사' }));
  expect(write).toHaveBeenCalledTimes(2);
  expect(screen.getByText('Quick용 JSON을 복사했습니다')).toBeVisible();
});

test('closing the dialog aborts sign-in and does not copy a late token', async () => {
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, 'writeText');
  let finish!: (value: typeof connection) => void;
  vi.mocked(loginForQuick).mockReturnValue(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  const { unmount } = render(<QuickConnect config={config} />);
  await user.click(screen.getByRole('button', { name: '로그인하고 JSON 복사' }));
  const signal = vi.mocked(loginForQuick).mock.calls[0][1];
  unmount();
  expect(signal.aborted).toBe(true);
  await act(async () => finish(connection));
  expect(write).not.toHaveBeenCalled();
});
