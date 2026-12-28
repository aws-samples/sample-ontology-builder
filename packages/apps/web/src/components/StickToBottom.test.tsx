import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef, useState } from 'react';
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

/** The box below takes room from the thread, or gives it back: this much of it is shown. */
function shows(thread: HTMLElement, height: number, sized: (() => void)[]) {
  Object.defineProperty(thread, 'clientHeight', { configurable: true, value: height });
  for (const tell of sized) tell();
}

/** What waits to be told that something was laid out. */
function layouts() {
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
  return sized;
}

afterEach(() => void vi.unstubAllGlobals());

test('what came is followed while it is laid out, and not what the reader opens', () => {
  const sized = layouts();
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

test('the last lines stay over a box that grows, unless the reader is elsewhere', () => {
  const sized = layouts();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  render(<Growing />);
  const thread = screen.getByTestId('thread');
  shows(thread, 200, []);
  grows(thread, 1000, sized);
  // A browser stops at the end; jsdom takes any number.
  thread.scrollTop = 800;
  fireEvent.scroll(thread);

  // Long after the last of it came, a longer message is written under it.
  now.mockReturnValue(9000);
  shows(thread, 120, sized);
  expect(thread.scrollTop).toBe(1000);

  // What the reader opened grew downwards from there: they are not at the end of it.
  thread.scrollTop = 880;
  fireEvent.scroll(thread);
  grows(thread, 1400, sized);
  shows(thread, 90, sized);
  expect(thread.scrollTop).toBe(880);

  thread.scrollTop = 300;
  fireEvent.scroll(thread);
  shows(thread, 60, sized);
  expect(thread.scrollTop).toBe(300);
  now.mockRestore();
});

/** A thread that ends in a question back, whose first line is 600 down it. */
function Asked() {
  const first = useRef<HTMLParagraphElement>(null);
  const { attach } = useStickToBottom<HTMLDivElement>([], () => first.current);
  return (
    <div ref={attach} data-testid="thread">
      <p ref={first}>which one?</p>
    </div>
  );
}

test('a question back longer than the thread shows is followed to its first line', () => {
  const sized = layouts();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  render(<Asked />);
  const thread = screen.getByTestId('thread');
  const first = screen.getByText('which one?');
  first.getClientRects = () => [{}] as unknown as DOMRectList;
  let above = 600;
  first.getBoundingClientRect = () => ({ top: above - thread.scrollTop }) as DOMRect;
  shows(thread, 200, []);
  grows(thread, 700, sized);
  expect(thread.scrollTop).toBe(600);
  // It is longer still once it is laid out, and its first line stays where it is read from.
  grows(thread, 1000, sized);
  expect(thread.scrollTop).toBe(600);
  shows(thread, 150, sized);
  expect(thread.scrollTop).toBe(600);
  // A card over it settles a little shorter than it glided open.
  above = 589;
  grows(thread, 989, sized);
  expect(thread.scrollTop).toBe(589);

  // Read to its end, the end is what is followed.
  thread.scrollTop = 839;
  fireEvent.scroll(thread);
  now.mockReturnValue(9000);
  shows(thread, 100, sized);
  expect(thread.scrollTop).toBe(989);
  now.mockRestore();
});
