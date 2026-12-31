import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { setAccessTokenSource } from '../../lib/api';
import { useResponseTiming } from './useResponseTiming';

let frames: FrameRequestCallback[] = [];

beforeEach(() => {
  frames = [];
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
    frames.push(callback);
    return frames.length;
  });
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue({
    length: 1,
    item: () => new DOMRect(),
    [Symbol.iterator]: function* () {
      yield new DOMRect();
    },
  } as DOMRectList);
  setAccessTokenSource(() => 'token');
});

afterEach(() => {
  cleanup();
  setAccessTokenSource(() => undefined);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function paint() {
  act(() => {
    const callbacks = frames;
    frames = [];
    for (const callback of callbacks) callback(performance.now());
  });
}

function Frame({
  id,
  finished = false,
  result = false,
}: {
  id: string;
  finished?: boolean;
  result?: boolean;
}) {
  const ref = useResponseTiming(id, !finished, finished, 'project', id);
  return (
    <div ref={ref}>
      <span data-response-step="searching_schema">Searching relevant data</span>
      {result && (
        <div data-certified-result data-result-id="checked">
          <div className="qa-answer">Verified 12</div>
        </div>
      )}
    </div>
  );
}

test('posts only after a visible terminal DOM, with actual feedback and result milestones', () => {
  const fetch = vi.fn().mockResolvedValue({ status: 204 });
  vi.stubGlobal('fetch', fetch);
  const screen = render(<Frame id="hook-visible" />);
  paint();
  expect(fetch).not.toHaveBeenCalled();
  screen.rerender(<Frame id="hook-visible" finished result />);
  paint();
  expect(fetch).toHaveBeenCalledTimes(1);
  const body = JSON.parse(fetch.mock.calls[0][1].body);
  expect(body.origin).toBe('resume');
  expect(body.first_feedback_ms).toEqual(expect.any(Number));
  expect(body.first_result_ms).toEqual(expect.any(Number));
  expect(body.total_ms).toBeGreaterThanOrEqual(body.first_result_ms);
  expect(body.backgrounded).toBe(false);
});

test('a hidden tab never claims visible completion, and returning is marked backgrounded', () => {
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  const fetch = vi.fn().mockResolvedValue({ status: 204 });
  vi.stubGlobal('fetch', fetch);
  const screen = render(<Frame id="hook-hidden" />);
  paint();
  screen.rerender(<Frame id="hook-hidden" finished result />);
  paint();
  expect(fetch).not.toHaveBeenCalled();
  visibility.mockReturnValue('visible');
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  paint();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(JSON.parse(fetch.mock.calls[0][1].body).backgrounded).toBe(true);
});

test('reading a previously completed answer does not create a latency sample', () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  render(<Frame id="hook-history" finished result />);
  paint();
  expect(fetch).not.toHaveBeenCalled();
});

test('the places of results are feedback, and none of them is a result', () => {
  const fetch = vi.fn().mockResolvedValue({ status: 204 });
  vi.stubGlobal('fetch', fetch);
  const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
  const Places = ({ state, finished = false }: { state: string; finished?: boolean }) => {
    const ref = useResponseTiming('hook-places', !finished, finished, 'project', 'hook-places');
    return (
      <div ref={ref}>
        <section data-place="counts">
          Top 5 of them <span data-state={state} />
        </section>
      </div>
    );
  };
  const screen = render(<Places state="calculating" />);
  clock.mockReturnValue(3000);
  paint();
  clock.mockReturnValue(8000);
  screen.rerender(<Places state="another" />);
  document.dispatchEvent(new Event('visibilitychange'));
  paint();
  clock.mockReturnValue(11_000);
  screen.rerender(<Places state="another" finished />);
  paint();
  const body = JSON.parse(fetch.mock.calls[0][1].body);
  expect(body).toMatchObject({
    first_feedback_ms: 2000,
    first_result_ms: null,
    // From one state to the next, not from the first of them to the end.
    max_silence_ms: 5000,
    total_ms: 10_000,
  });
});
