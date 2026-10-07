import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { WindowBoundary } from './WindowBoundary';

function Throws(): never {
  throw new TypeError("Cannot read properties of undefined (reading 'join')");
}

test('a view that throws while drawing says so in its window, and closing leads out', async () => {
  const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
  const onClose = vi.fn();
  render(
    <main>
      <p>the page under the window</p>
      <WindowBoundary onClose={onClose}>
        <Throws />
      </WindowBoundary>
    </main>,
  );
  expect(screen.getByRole('alert')).toHaveTextContent('이 창을 그리다 문제가 생겼습니다');
  expect(screen.getByText('the page under the window')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '닫기' }));
  expect(onClose).toHaveBeenCalledOnce();
  quiet.mockRestore();
});
