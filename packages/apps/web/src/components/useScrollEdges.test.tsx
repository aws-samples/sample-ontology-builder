import { fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { useScrollEdges } from './useScrollEdges';

function Frame() {
  const ref = useRef<HTMLDivElement>(null);
  const more = useScrollEdges(ref);
  return (
    <div
      ref={ref}
      role="region"
      aria-label="frame"
      data-more-left={more.left || undefined}
      data-more-right={more.right || undefined}
    >
      <table />
    </div>
  );
}

// jsdom lays nothing out: the frame's widths are given, as a browser would measure them.
const widths = (scroll: number, client: number) => {
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(scroll);
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(client);
};

afterEach(() => vi.restoreAllMocks());

test('a table that fits says no more beyond either edge', () => {
  widths(400, 400);
  render(<Frame />);
  const frame = screen.getByRole('region');
  expect(frame).not.toHaveAttribute('data-more-right');
  expect(frame).not.toHaveAttribute('data-more-left');
});

test('a table wider than its frame says more to the right, then to the left as it is scrolled', () => {
  widths(800, 400);
  render(<Frame />);
  const frame = screen.getByRole('region');
  expect(frame).toHaveAttribute('data-more-right');
  expect(frame).not.toHaveAttribute('data-more-left');

  frame.scrollLeft = 200;
  fireEvent.scroll(frame);
  expect(frame).toHaveAttribute('data-more-right');
  expect(frame).toHaveAttribute('data-more-left');

  frame.scrollLeft = 400;
  fireEvent.scroll(frame);
  expect(frame).not.toHaveAttribute('data-more-right');
  expect(frame).toHaveAttribute('data-more-left');
});
