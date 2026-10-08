import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test } from 'vitest';
import { ToEndButton, useStickToBottom } from './StickToBottom';

function Thread({ lines }: { lines: number }) {
  const { attach, atEnd, toEnd } = useStickToBottom<HTMLDivElement>([lines]);
  return (
    <div ref={attach} data-testid="thread">
      {Array.from({ length: lines }, (_, i) => (
        <p key={i}>{i}</p>
      ))}
      <ToEndButton shown={!atEnd} onClick={toEnd} />
    </div>
  );
}

function Growing() {
  const [lines, setLines] = useState(3);
  return (
    <>
      <button type="button" onClick={() => setLines((n) => n + 1)}>
        more
      </button>
      <Thread lines={lines} />
    </>
  );
}

test('the thread follows new lines at its end, and stays where its reader scrolled up to', async () => {
  render(<Growing />);
  const thread = screen.getByTestId('thread');
  // jsdom lays nothing out: the thread is 1000 tall and shows 200 of it.
  Object.defineProperty(thread, 'scrollHeight', { configurable: true, value: 1000 });
  Object.defineProperty(thread, 'clientHeight', { configurable: true, value: 200 });

  await userEvent.click(screen.getByRole('button', { name: 'more' }));
  expect(thread.scrollTop).toBe(1000);
  expect(screen.queryByRole('button', { name: '맨 아래로' })).toBeNull();

  thread.scrollTop = 100;
  fireEvent.scroll(thread);
  await userEvent.click(screen.getByRole('button', { name: 'more' }));
  expect(thread.scrollTop).toBe(100);

  await userEvent.click(screen.getByRole('button', { name: '맨 아래로' }));
  expect(thread.scrollTop).toBe(1000);
  expect(screen.queryByRole('button', { name: '맨 아래로' })).toBeNull();
});
