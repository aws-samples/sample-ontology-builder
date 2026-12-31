import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef, useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { ToEndButton, useStickToBottom, type Reading } from './StickToBottom';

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

type Block = { id: string; tall: number };

/** A thread of results, each `tall` high, of which 400 is shown. jsdom lays nothing out: where
 * each stands is told from the heights and from how far the thread is scrolled. */
function Results({
  blocks,
  said = 900,
  ...how
}: { blocks: Block[]; said?: number } & Partial<Reading>) {
  const { attach, atEnd, toEnd, spacer } = useStickToBottom<HTMLDivElement>(
    [blocks.map(({ id }) => id).join()],
    undefined,
    {
      rows: 'data-result-id',
      values: 'table',
      lead: () => {
        const from = document.querySelector('[data-lead]')!;
        return { from, to: from };
      },
      ...how,
    },
  );
  return (
    <div ref={attach} data-testid="thread">
      <p data-tall={said}>what was said before</p>
      <div data-lead>
        {blocks.map(({ id, tall }) => (
          <section key={id} data-result-id={id} data-tall={tall}>
            <button type="button">{id}</button>
            <table />
          </section>
        ))}
      </div>
      <div ref={spacer} data-room />
      <ToEndButton shown={!atEnd} onClick={toEnd} />
    </div>
  );
}

const SHOWN = 400;
function laidOut() {
  const height = (thread: Element) =>
    [...thread.querySelectorAll<HTMLElement>('[data-tall]')].reduce(
      (sum, one) => sum + Number(one.dataset.tall),
      parseFloat(thread.querySelector<HTMLElement>('[data-room]')!.style.height) || 0,
    );
  const above = (thread: Element, element: Element) =>
    [...thread.querySelectorAll<HTMLElement>('[data-tall]')]
      .filter(
        (one) =>
          !one.contains(element) &&
          !element.contains(one) &&
          one.compareDocumentPosition(element) & Node.DOCUMENT_POSITION_FOLLOWING,
      )
      .reduce((sum, one) => sum + Number(one.dataset.tall), 0);
  const box = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: Element,
  ) {
    const thread = this.closest('[data-testid="thread"]');
    if (!thread || thread === this) return new DOMRect(0, 0, 800, SHOWN);
    const tall = Number(this.closest<HTMLElement>('[data-tall]')?.dataset.tall ?? 10);
    return new DOMRect(0, above(thread, this) - thread.scrollTop, 800, tall);
  });
  const boxes = vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (
    this: Element,
  ) {
    return [this.getBoundingClientRect()] as unknown as DOMRectList;
  });
  // A browser never says that a thread is shorter than what is shown of it.
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(function (this: Element) {
    return this.matches('[data-testid="thread"]') ? Math.max(SHOWN, height(this)) : 0;
  });
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.matches('[data-testid="thread"]') ? SHOWN : 0;
  });
  // A browser stops at the end, also of a thread that has become shorter; jsdom takes any number.
  const { get, set } = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop')!;
  vi.spyOn(Element.prototype, 'scrollTop', 'get').mockImplementation(function (this: Element) {
    const end = Math.max(0, this.scrollHeight - this.clientHeight);
    if ((get!.call(this) as number) > end) set!.call(this, end);
    return get!.call(this) as number;
  });
  return { box, boxes };
}
const stands = (id: string) =>
  document.querySelector(`[data-result-id="${id}"] table`)!.getBoundingClientRect().top;

test('the first results are led to once, and what comes after them moves nothing being read', () => {
  const sized = layouts();
  laidOut();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  const { rerender } = render(<Results blocks={[]} live />);
  const thread = screen.getByTestId('thread');
  sized.forEach((tell) => tell());
  // Near the top of what is shown, with room under them for those that come.
  rerender(<Results blocks={[{ id: 'b', tall: 120 }]} live report="turn" />);
  expect(stands('b')).toBe(16);
  expect(thread.style.overflowAnchor).toBe('none');

  // One laid out under it, then one over it, then the words: it stands where it stood.
  rerender(
    <Results
      blocks={[
        { id: 'b', tall: 120 },
        { id: 'c', tall: 500 },
      ]}
      live
      report="turn"
    />,
  );
  sized.forEach((tell) => tell());
  expect(stands('b')).toBe(16);
  rerender(
    <Results
      blocks={[
        { id: 'a', tall: 260 },
        { id: 'b', tall: 120 },
        { id: 'c', tall: 500 },
      ]}
      live
      report="turn"
    />,
  );
  sized.forEach((tell) => tell());
  expect(stands('b')).toBe(16);
  expect(stands('a')).toBe(16 - 260);

  // Asked for, the end is gone to.
  fireEvent.click(screen.getByRole('button', { name: '맨 아래로' }));
  expect(thread.scrollTop).toBe(thread.scrollHeight - SHOWN);
  now.mockRestore();
  vi.restoreAllMocks();
});

test('a reader elsewhere is not led to the first results', () => {
  const sized = layouts();
  laidOut();
  const { rerender } = render(<Results blocks={[]} live />);
  const thread = screen.getByTestId('thread');
  sized.forEach((tell) => tell());
  thread.scrollTop = 120;
  fireEvent.scroll(thread);
  rerender(<Results blocks={[{ id: 'b', tall: 700 }]} live report="turn" />);
  sized.forEach((tell) => tell());
  expect(thread.scrollTop).toBe(120);
  expect(screen.getByRole('button', { name: '맨 아래로' })).toBeVisible();
  vi.restoreAllMocks();
});

test('what a reader scrolls is theirs, and what a shorter thread takes back is not', () => {
  const sized = layouts();
  laidOut();
  const blocks = [
    { id: 'a', tall: 300 },
    { id: 'b', tall: 340 },
  ];
  const { rerender } = render(<Results blocks={blocks} live report="turn" />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 1100;
  fireEvent.scroll(thread);
  expect([stands('a'), stands('b')]).toEqual([-200, 100]);
  // They scroll on by 20 as another is laid out over what they read: it is told a frame late.
  rerender(<Results blocks={[{ id: 'z', tall: 50 }, ...blocks]} live report="turn" />);
  thread.scrollTop += 20;
  fireEvent.scroll(thread);
  sized.forEach((tell) => tell());
  expect(stands('a')).toBe(-220);

  // Lines folded away over it and under it leave the thread too short for where it stood: the
  // browser itself moves it to its new end. What was read is put back, with room made for it.
  const said = document.querySelector<HTMLElement>('p[data-tall]')!;
  const under = document.querySelector<HTMLElement>('[data-result-id="b"]')!;
  const from = stands('a');
  said.dataset.tall = '500';
  under.dataset.tall = '300';
  thread.scrollTop = thread.scrollHeight - SHOWN;
  fireEvent.scroll(thread);
  sized.forEach((tell) => tell());
  expect(stands('a')).toBe(from);
  vi.restoreAllMocks();
});

/** The next frame of a browser: that it was scrolled is told, then what was laid out. */
function frame(thread: HTMLElement, sized: (() => void)[]) {
  fireEvent.scroll(thread);
  sized.forEach((tell) => tell());
}

test('a thread shorter than what it shows is given all the room that what is read needs', () => {
  const sized = layouts();
  laidOut();
  const [a, b] = [
    { id: 'a', tall: 120 },
    { id: 'b', tall: 500 },
  ];
  const { rerender } = render(<Results blocks={[a, b]} said={100} live report="turn" />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 5;
  fireEvent.scroll(thread);
  expect(stands('a')).toBe(95);
  // 220 of it are left, and 400 are shown.
  rerender(<Results blocks={[a]} said={100} live report="turn" />);
  frame(thread, sized);
  expect(stands('a')).toBe(95);
  expect(document.querySelector<HTMLElement>('[data-room]')!.style.height).toBe('185px');
  vi.restoreAllMocks();
});

test('what was pressed is taken away: the result read beside it stays where it is', () => {
  const sized = layouts();
  laidOut();
  const [a, b] = [
    { id: 'a', tall: 320 },
    { id: 'b', tall: 500 },
  ];
  const { rerender } = render(<Results blocks={[a, b]} said={100} live report="turn" />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 200;
  fireEvent.scroll(thread);
  fireEvent.pointerDown(screen.getByRole('button', { name: 'b' }));
  expect([stands('a'), stands('b')]).toEqual([-100, 220]);
  // Something between them is longer: what was pressed stays, and the other is over it then.
  rerender(<Results blocks={[{ ...a, tall: 360 }, b]} said={100} live report="turn" />);
  sized.forEach((tell) => tell());
  expect([stands('a'), stands('b')]).toEqual([-140, 220]);
  rerender(<Results blocks={[{ ...a, tall: 360 }]} said={100} live report="turn" />);
  frame(thread, sized);
  expect(stands('a')).toBe(-140);
  // It is what is kept from then on.
  rerender(<Results blocks={[{ ...a, tall: 360 }]} said={180} live report="turn" />);
  sized.forEach((tell) => tell());
  expect(stands('a')).toBe(-140);
  vi.restoreAllMocks();
});

test('the result being read is taken away and comes in over another, which stays where it is', () => {
  const sized = layouts();
  laidOut();
  const [a, b] = [
    { id: 'a', tall: 200 },
    { id: 'b', tall: 400 },
  ];
  const { rerender } = render(<Results blocks={[a, b]} said={300} live report="turn" />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 250;
  screen.getByRole('button', { name: 'b' }).focus();
  fireEvent.scroll(thread);
  expect([stands('a'), stands('b')]).toEqual([50, 250]);
  rerender(<Results blocks={[a]} said={300} live report="turn" />);
  rerender(<Results blocks={[b, a]} said={300} live report="turn" />);
  frame(thread, sized);
  expect([stands('b'), stands('a')]).toEqual([-350, 50]);
  vi.restoreAllMocks();
});

test('one that comes in as another has just gone moves nothing being read', () => {
  const sized = layouts();
  laidOut();
  const [a, b, c] = [
    { id: 'a', tall: 260 },
    { id: 'b', tall: 420 },
    { id: 'c', tall: 90 },
  ];
  const { rerender } = render(<Results blocks={[b, c]} said={300} live report="turn" />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 1000;
  fireEvent.scroll(thread);
  expect([thread.scrollTop, stands('b')]).toEqual([410, -110]);
  // The thread ends sooner, is longer again before that was told, and only then comes a frame.
  rerender(<Results blocks={[b]} said={300} live report="turn" />);
  expect(thread.scrollTop + stands('b')).toBe(300);
  rerender(<Results blocks={[a, b]} said={300} live report="turn" />);
  frame(thread, sized);
  expect(stands('b')).toBe(-110);

  // What its reader scrolls just before something comes in is theirs also then.
  thread.scrollTop -= 30;
  rerender(<Results blocks={[a, b, c]} said={340} live report="turn" />);
  frame(thread, sized);
  expect(stands('b')).toBe(-80);
  vi.restoreAllMocks();
});

test('a reader who scrolls before the thread told of going to its end keeps where they went', () => {
  const sized = layouts();
  laidOut();
  const blocks = [
    { id: 'a', tall: 300 },
    { id: 'b', tall: 300 },
  ];
  const { rerender } = render(<Results blocks={blocks} live />);
  const thread = screen.getByTestId('thread');
  sized.forEach((tell) => tell());
  expect(thread.scrollTop).toBe(1100);
  // One scroll is told of both: the thread's own to its end, and its reader's up from there.
  thread.scrollTop = 900;
  fireEvent.scroll(thread);
  sized.forEach((tell) => tell());
  expect(thread.scrollTop).toBe(900);

  // The same once more has come and the end was gone to for it.
  fireEvent.click(screen.getByRole('button', { name: '맨 아래로' }));
  rerender(<Results blocks={[...blocks, { id: 'c', tall: 200 }]} live />);
  sized.forEach((tell) => tell());
  expect(thread.scrollTop).toBe(1300);
  thread.scrollTop = 1000;
  fireEvent.scroll(thread);
  sized.forEach((tell) => tell());
  expect(thread.scrollTop).toBe(1000);
  vi.restoreAllMocks();
});

test('a panel that comes beside it or goes leaves what was pressed where it was, at once', () => {
  layouts();
  laidOut();
  const blocks = [
    { id: 'a', tall: 300 },
    { id: 'b', tall: 300 },
  ];
  const { rerender } = render(<Results blocks={blocks} />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 1000;
  fireEvent.scroll(thread);
  const press = () => fireEvent.pointerDown(screen.getByRole('button', { name: 'b' }));
  press();
  expect(stands('b')).toBe(200);
  // Narrower beside it, what is over it is longer. Nothing has yet told that it was laid out.
  rerender(<Results blocks={blocks} said={1250} aside />);
  expect(stands('b')).toBe(200);
  press();
  rerender(<Results blocks={blocks} />);
  expect(stands('b')).toBe(200);
  vi.restoreAllMocks();
});

/** How far the thread is from its end. */
const left = () => {
  const thread = screen.getByTestId('thread');
  return thread.scrollHeight - SHOWN - thread.scrollTop;
};

test('another conversation is opened at its end, however the one before it was read', () => {
  const sized = layouts();
  laidOut();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  const tell = () => sized.forEach((one) => one());
  const [short, long] = [[{ id: 'a', tall: 120 }], [{ id: 'x', tall: 700 }]];
  const other = <Results thread="two" blocks={long} said={1200} />;

  // Led to its first results, and complete with room under them.
  const led = render(<Results thread="one" blocks={[]} live />);
  led.rerender(<Results thread="one" blocks={short} live report="turn" />);
  tell();
  led.rerender(<Results thread="one" blocks={short} />);
  expect(left()).toBe(0);
  expect(document.querySelector<HTMLElement>('[data-room]')!.style.height).not.toBe('0px');
  now.mockReturnValue(9000);
  led.rerender(other);
  tell();
  expect(left()).toBe(0);
  expect(document.querySelector<HTMLElement>('[data-room]')!.style.height).toBe('0px');
  led.unmount();

  // Its reader was up in it, or had looked at the details beside it.
  const read = render(<Results thread="one" blocks={long} />);
  screen.getByTestId('thread').scrollTop = 200;
  fireEvent.scroll(screen.getByTestId('thread'));
  read.rerender(<Results thread="one" blocks={long} aside />);
  read.rerender(<Results thread="one" blocks={long} />);
  now.mockReturnValue(18_000);
  read.rerender(<Results thread="one" blocks={[...long, { id: 'y', tall: 90 }]} />);
  tell();
  expect(left()).not.toBe(0);
  read.rerender(other);
  tell();
  expect(left()).toBe(0);
  now.mockRestore();
  vi.restoreAllMocks();
});

test('details looked at from the end leave it followed once they are closed', () => {
  const sized = layouts();
  laidOut();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  const tell = () => sized.forEach((one) => one());
  const come = (n: number) => Array.from({ length: n }, (_, i) => ({ id: `${i}`, tall: 200 }));
  const { rerender } = render(<Results blocks={come(1)} live />);
  const thread = screen.getByTestId('thread');
  tell();
  expect(left()).toBe(0);
  const look = (from: number, to = from) => {
    fireEvent.pointerDown(screen.getByRole('button', { name: '0' }));
    rerender(<Results blocks={come(from)} live aside />);
    tell();
    if (to !== from) rerender(<Results blocks={come(to)} live aside />);
    tell();
  };
  const close = (at: number) => {
    rerender(<Results blocks={come(at)} live />);
    tell();
    now.mockReturnValue(performance.now() + 9000);
    rerender(<Results blocks={come(at + 1)} live />);
    tell();
  };
  look(1);
  close(1);
  expect(left()).toBe(0);
  // More came meanwhile and was not followed: its reader is where they were, over it.
  look(2, 4);
  expect(left()).toBe(400);
  close(4);
  expect(left()).toBe(600);
  // Or they went up in it while the details stood beside it.
  fireEvent.click(screen.getByRole('button', { name: '맨 아래로' }));
  look(5);
  thread.scrollTop = 300;
  fireEvent.scroll(thread);
  close(5);
  expect(thread.scrollTop).toBe(300);
  now.mockRestore();
  vi.restoreAllMocks();
});

test('the end asked for beside open details is followed, a scroll told late or not', () => {
  const sized = layouts();
  laidOut();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  const tell = () => sized.forEach((one) => one());
  const one = [{ id: 'a', tall: 300 }];
  const { rerender } = render(<Results blocks={one} aside />);
  const thread = screen.getByTestId('thread');
  thread.scrollTop = 100;
  fireEvent.scroll(thread);
  // What sending a question does; more is laid out before that scroll is told.
  fireEvent.click(screen.getByRole('button', { name: '맨 아래로' }));
  rerender(<Results blocks={one} said={1020} aside />);
  fireEvent.scroll(thread);
  tell();
  expect(left()).toBe(0);
  rerender(<Results blocks={[...one, { id: 'b', tall: 500 }]} said={1020} aside />);
  tell();
  expect(left()).toBe(0);
  // Going up leaves it, and coming back down does not have it followed under the details.
  thread.scrollTop = 400;
  fireEvent.scroll(thread);
  thread.scrollTop = 1420;
  fireEvent.scroll(thread);
  rerender(<Results blocks={[...one, { id: 'b', tall: 900 }]} said={1020} aside />);
  tell();
  expect(thread.scrollTop).toBe(1420);
  now.mockRestore();
  vi.restoreAllMocks();
});

test('gone up in it just as more was followed, a reader keeps what they see then', () => {
  const sized = layouts();
  laidOut();
  const now = vi.spyOn(performance, 'now').mockReturnValue(0);
  const tell = () => sized.forEach((one) => one());
  const come = [
    { id: 'a', tall: 300 },
    { id: 'b', tall: 500 },
  ];
  const { rerender } = render(<Results blocks={come.slice(0, 1)} live />);
  const thread = screen.getByTestId('thread');
  tell();
  // More under it, and a line over it that is longer now.
  rerender(<Results blocks={come} said={1000} live />);
  tell();
  expect(left()).toBe(0);
  thread.scrollTop -= 180;
  fireEvent.scroll(thread);
  const seen = stands('b');
  rerender(<Results blocks={come} said={1040} live />);
  tell();
  expect(stands('b')).toBe(seen);
  now.mockRestore();
  vi.restoreAllMocks();
});
