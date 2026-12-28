import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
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

/** Its content grows by itself, as jsdom never tells: what came is laid out only now. */
function grows(thread: HTMLElement, height: number, sized: (() => void)[]) {
  Object.defineProperty(thread, 'scrollHeight', { configurable: true, value: height });
  for (const tell of sized) tell();
}

afterEach(() => void vi.unstubAllGlobals());

test('what came is followed while it is laid out, and not what the reader opens', () => {
  const sized: (() => void)[] = [];
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(tell: () => void) {
        sized.push(tell);
      }
      observe() {}
      disconnect() {}
    },
  );
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  render(<Growing />);
  const thread = screen.getByTestId('thread');
  Object.defineProperty(thread, 'clientHeight', { configurable: true, value: 200 });
  now.mockReturnValue(900);
  grows(thread, 1000, sized);
  expect(thread.scrollTop).toBe(1000);
  // That scroll is told only after more came below: the reader has not left the end.
  thread.scrollTop = 800;
  fireEvent.scroll(thread);
  grows(thread, 1100, []);
  fireEvent.scroll(thread);
  expect(screen.queryByRole('button', { name: '맨 아래로' })).toBeNull();
  grows(thread, 1100, sized);
  expect(thread.scrollTop).toBe(1100);

  // A table opened under a press grows from where it was pressed.
  fireEvent.pointerDown(screen.getByText('2'));
  grows(thread, 1400, sized);
  expect(thread.scrollTop).toBe(1100);

  // The next lines are followed again, for a while.
  fireEvent.click(screen.getByRole('button', { name: 'more' }));
  expect(thread.scrollTop).toBe(1400);
  grows(thread, 1500, sized);
  expect(thread.scrollTop).toBe(1500);
  // Going up leaves the end at once, with no press in the thread (its scroll bar dragged).
  thread.scrollTop = 1200;
  fireEvent.scroll(thread);
  grows(thread, 1600, sized);
  expect(thread.scrollTop).toBe(1200);
  thread.scrollTop = 1400;
  fireEvent.scroll(thread);
  // Long after it came, nothing is followed.
  now.mockReturnValue(9000);
  grows(thread, 1700, sized);
  expect(thread.scrollTop).toBe(1400);
  now.mockRestore();
});
