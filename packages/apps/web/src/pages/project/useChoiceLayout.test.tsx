import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { useChoiceLayout } from './useChoiceLayout';

function Choice({ active, enabled = true }: { active: string; enabled?: boolean }) {
  const { attach } = useChoiceLayout(active, enabled);
  return (
    <div className="question-thread" style={{ scrollPaddingTop: 16, scrollPaddingBottom: 16 }}>
      <section ref={attach} className="scope-selection">
        <div className="scope-selection-tabs">
          <button type="button" role="tab">
            Review
          </button>
        </div>
        <div className="scope-selection-panel" role="tabpanel">
          {active}
        </div>
        <footer className="scope-selection-footer">
          <button type="button">Continue</button>
        </footer>
      </section>
    </div>
  );
}

beforeEach(() => {
  vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('question-thread') ? 224 : 0;
  });
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    if (this.classList.contains('question-thread')) return new DOMRect(0, 20, 390, 224);
    const thread = this.closest('.question-thread');
    const top = 75 - (thread?.scrollTop ?? 0);
    if (this.classList.contains('scope-selection')) return new DOMRect(0, top, 390, 370);
    if (this.classList.contains('scope-selection-panel'))
      return new DOMRect(0, top + 200, 390, 120);
    if (this.classList.contains('scope-selection-footer'))
      return new DOMRect(0, top + 320, 390, 50);
    if (this.getAttribute('role') === 'tab') return new DOMRect(0, top + 144, 90, 40);
    if (this.closest('footer')) return new DOMRect(200, top + 325, 90, 40);
    return new DOMRect();
  });
});

afterEach(() => vi.restoreAllMocks());

test('revealing review controls does not scroll the focused tab above a short conversation', () => {
  const { container, rerender } = render(<Choice active="one" />);
  const thread = container.querySelector<HTMLElement>('.question-thread')!;
  thread.scrollTop = 180;
  const tab = screen.getByRole('tab');
  tab.focus();
  rerender(<Choice active="review" />);
  expect(tab).toHaveFocus();
  expect(tab.getBoundingClientRect().top).toBeGreaterThanOrEqual(
    thread.getBoundingClientRect().top,
  );
  expect(
    screen.getByRole('button', { name: 'Continue' }).getBoundingClientRect().bottom,
  ).toBeLessThanOrEqual(thread.getBoundingClientRect().bottom);
});

test('submitted content releases its fixed layout and preserves ordinary document flow', () => {
  const { container, rerender } = render(<Choice active="one" />);
  const card = container.querySelector<HTMLElement>('.scope-selection')!;
  expect(card).toHaveAttribute('data-choice-layout');
  expect(card.style.getPropertyValue('--choice-layout-height')).not.toBe('');
  rerender(<Choice active="one" enabled={false} />);
  expect(card).not.toHaveAttribute('data-choice-layout');
  expect(card.style.getPropertyValue('--choice-layout-height')).toBe('');
});

test('content growth and shrinkage update wheel containment without changing the active item', async () => {
  let contentHeight = 100;
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('question-thread') ? 224 : 120;
  });
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('scope-selection-panel') ? contentHeight : 0;
  });
  const { container, rerender } = render(<Choice active="one" />);
  const panel = container.querySelector<HTMLElement>('.scope-selection-panel')!;
  expect(panel).not.toHaveAttribute('data-choice-scrollable');

  const input = document.createElement('textarea');
  contentHeight = 300;
  panel.append(input);
  await waitFor(() => expect(panel).toHaveAttribute('data-choice-scrollable'));

  contentHeight = 100;
  input.remove();
  await waitFor(() => expect(panel).not.toHaveAttribute('data-choice-scrollable'));

  contentHeight = 300;
  panel.append(input);
  await waitFor(() => expect(panel).toHaveAttribute('data-choice-scrollable'));
  rerender(<Choice active="one" enabled={false} />);
  expect(panel).not.toHaveAttribute('data-choice-scrollable');
});

test('the card is as tall as its longest question from the start; what opens in one adds to it, a review never does', () => {
  let content = 100;
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(function (this: Element) {
    return this.classList.contains('question-thread') ? 900 : 0;
  });
  // The card is 150 taller than its panel; the panel holds the active question or the review.
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const tall = this.getAttribute('data-choice-size');
    if (tall) return new DOMRect(0, 0, 390, Number(tall));
    if (this.classList.contains('question-thread')) return new DOMRect(0, 0, 390, 900);
    if (this.classList.contains('scope-selection')) return new DOMRect(0, 0, 390, 350);
    if (this.classList.contains('scope-selection-panel')) return new DOMRect(0, 100, 390, 200);
    if (this.classList.contains('content')) return new DOMRect(0, 100, 390, content);
    return new DOMRect();
  });
  function Questions({ active }: { active: string }) {
    const { attach, sizing } = useChoiceLayout(active, true, {
      items: 'short|long',
      reviewing: active === 'review',
    });
    return (
      <div className="question-thread">
        <section ref={attach} className="scope-selection">
          <div className="scope-selection-panel">
            <div className="content">{active}</div>
          </div>
          {sizing && (
            <>
              <div className="scope-selection-panel" data-choice-size="100" />
              <div className="scope-selection-panel" data-choice-size="260" />
            </>
          )}
          <footer className="scope-selection-footer" />
        </section>
      </div>
    );
  }
  const { container, rerender } = render(<Questions active="short" />);
  const card = container.querySelector<HTMLElement>('.scope-selection')!;
  const height = () => card.style.getPropertyValue('--choice-layout-height');
  expect(height()).toBe('410px');
  expect(container.querySelector('[data-choice-size]')).toBeNull();
  content = 700;
  rerender(<Questions active="review" />);
  expect(height()).toBe('410px');
  content = 300;
  rerender(<Questions active="long" />);
  expect(height()).toBe('450px');
  // The field closed again: the buttons under it stay where they are.
  content = 260;
  rerender(<Questions active="short" />);
  expect(height()).toBe('450px');
});
